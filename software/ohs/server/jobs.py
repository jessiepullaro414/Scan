"""Background jobs (processing a scan, generating the simulator demo): a small thread pool.

A job function receives a :class:`JobContext` and returns its result (a JSON-able dict).
It reports progress with ``ctx.progress(fraction, message)`` (and, during a pass over the
recording's frames, ``ctx.set_frames(...)``: the job's optional ``frames`` field) and calls ``ctx.check()`` (or reads
``ctx.cancelled``) at convenient points: cancellation is **cooperative**. ``ctx.check()`` raises
:class:`JobCancelled` once :meth:`JobRunner.cancel` was called, and the job then ends in state
``"cancelled"``. Any other exception ends it in ``"failed"``: an
:class:`~ohs.server.protocol.ApiError` gives ``error`` its detail and its hint, two sentences; any
other exception gives the fixed plain words of :data:`FAILURE_TEXT` for the job's kind, and the
exception itself goes to the log.

States: ``queued -> running -> done | failed | cancelled`` (a queued job that is cancelled never
runs). ``on_done(job)`` runs exactly once per job, whatever state it ends in: in the worker, or, for a
job cancelled while queued, in the thread that cancelled it. ``progress`` is a fraction from 0 to 1. Every change is passed to ``on_update(job_dict)``
(the WebSocket ``job`` message); progress-only updates are throttled to 5 per second per job.
Finished jobs are kept in memory (the newest 200).

At most ``max_workers`` jobs work at once. While a live scan runs (:meth:`JobRunner.hold` ..
:meth:`JobRunner.release`, from the scan's start to its stop) the heavy kinds (:data:`HELD_KINDS`) yield to it: a
running one waits at its next ``ctx.check()`` or ``ctx.progress(...)``, a queued one does not start, and their message
says :data:`HOLD_MESSAGE`; they keep their progress and go on when the scan stops. A waiting job gives its place to
the others (a mesh edit asked for during the scan runs), can be cancelled at once and does not hold up
:meth:`JobRunner.shutdown`. A job past its point of no return (:meth:`JobContext.commit`) does not wait.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from ohs.server.protocol import ApiError, jsonable, now_iso

__all__ = ["Job", "JobContext", "JobCancelled", "JobRunner", "ACTIVE_STATES", "FAILURE_TEXT", "failure_text",
           "failure_notice", "HELD_KINDS", "HOLD_MESSAGE"]

log = logging.getLogger(__name__)

ACTIVE_STATES = ("queued", "running")
KEEP_FINISHED = 200
UPDATE_PERIOD_S = 0.2
#: threads beyond ``max_workers``: a job waiting for a live scan to stop keeps its thread, but not its place
SPARE_THREADS = 16

#: the kinds that yield to a live scan (JobRunner.hold): those that run the frame pass, the alignment, a refine, a fuse
#: or the stress solver. A mesh edit, the calibration, the simulator's preparation, the self-test and the printables
#: are not held.
HELD_KINDS = frozenset({"process_scan", "process_recipe", "process_track", "process_straighten", "process_refine",
                        "process_spacetime", "process_fuse", "align", "align_all", "merge", "reference_align",
                        "stress_check", "stress_lighten"})
#: what a held job says while it waits
HOLD_MESSAGE = "Waiting: a scan is running"


#: what a job of each kind says when it fails for a reason that is not an ApiError (a program error:
#: the exception goes to the log): what failed, that the recording is safe where it is, what to try
_RETRY = "Try again; if it fails again, please report it, saying what you were doing."
FAILURE_TEXT = {
    "process_scan": "Making the mesh failed. Your recording is safe: try Make mesh again, or at Preview quality.",
    "process_recipe": "The recipe stopped partway. Your recording is safe: try the recipe again, or Make mesh "
                      "at Standard quality.",
    "process_track": "Following the camera path failed. Your recording is safe: try Follow the camera again, or "
                     "Make mesh at Preview quality.",
    "process_straighten": "Straightening the scan failed. Your recording is safe: try it again, or go on without "
                          "it.",
    "process_refine": "Refining with the laser lines failed. Your recording is safe: try it again, or go on "
                      "without it.",
    "process_spacetime": "Refining from the images failed. Your recording is safe: try it again, or go on without "
                         "it.",
    "process_fuse": "Building the surface failed. Try again, or Make mesh at Standard quality. Your recording "
                    "is safe.",
    "mesh_edit": "The mesh edit failed, and the mesh is unchanged. " + _RETRY,
    "align": "Aligning the scans failed. The scans are unchanged. " + _RETRY,
    "align_all": "Aligning the scans failed. The scans are unchanged. " + _RETRY,
    "merge": "Merging the scans failed. The scans it was made from are unchanged. " + _RETRY,
    "reference_align": "Aligning the scan with the CAD model failed. The scan is unchanged. " + _RETRY,
    "calibrate": "The calibration could not be worked out. Your views are kept: try again, or add a few views "
                 "first.",
    "generate_demo": "The simulator could not be prepared. Nothing else is affected. " + _RETRY,
    "selftest": "The self-test could not finish. Nothing was changed. Check the connection, then run it again.",
    "printables": "The printables could not be made. Check the free disk space, then try again.",
}


def failure_text(kind: str) -> str:
    """The fixed plain words of a job of ``kind`` that failed for a program error."""
    return FAILURE_TEXT.get(kind, "The task failed. Your recordings are safe. " + _RETRY)


def failure_notice(job: "Job", what: str, safe: str = "") -> str:
    """The words of a notice about the failed ``job``: ``what`` failed (a sentence), why (the job's
    ``error``, its detail and hint) and ``safe`` (what is unchanged). The fixed words of a program
    error (:func:`failure_text`) say all of that already, and stand alone."""
    err = job.error or ""
    if err and err == failure_text(job.kind):
        return err
    return " ".join(x for x in (what, err, safe) if x)


class JobCancelled(Exception):
    """Raised inside a job function by :meth:`JobContext.check` after a cancel request."""


@dataclass
class Job:
    id: str
    kind: str
    state: str = "queued"
    progress: float = 0.0
    message: str = "Queued"
    result: dict | None = None
    error: str | None = None
    created: str = field(default_factory=now_iso)
    meta: dict = field(default_factory=dict)  # extra fields shown to the UI (e.g. project_id, scan_id)
    frames: dict | None = None  # the frame pass running now (JobContext.set_frames); shown only while set
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    future: Future | None = field(default=None, repr=False)
    finished: threading.Event = field(default_factory=threading.Event, repr=False)
    t_last_update: float = 0.0
    on_done: Callable[["Job"], None] | None = field(default=None, repr=False)  # set by submit
    committed: bool = False  # JobContext.commit: past the point of no return, a cancel no longer applies
    waiting_from: str | None = field(default=None, repr=False)  # its message before it waited for a live scan
    pausers: int = field(default=0, repr=False)  # its threads waiting for a live scan to stop (JobRunner._yield)
    placed: bool = field(default=False, repr=False)  # it counts as one of the jobs working now (JobRunner._working)

    @property
    def active(self) -> bool:
        return self.state in ACTIVE_STATES

    def to_dict(self) -> dict:
        # an ended job reads "running" until its on_done has run: whoever sees it ended sees what on_done did too
        state = self.state if self.state in ACTIVE_STATES or self.finished.is_set() else "running"
        d = {"id": self.id, "kind": self.kind, "state": state, "progress": round(float(self.progress), 4),
             "message": self.message, "result": jsonable(self.result), "error": self.error, "created": self.created}
        d.update(jsonable(self.meta))
        if self.frames is not None:
            d["frames"] = jsonable(self.frames)
        return d


class JobContext:
    """What a running job sees: progress reporting and the cancel flag."""

    def __init__(self, runner: "JobRunner", job: Job) -> None:
        self._runner = runner
        self.job = job

    @property
    def cancelled(self) -> bool:
        return self.job.cancel_event.is_set()

    def check(self) -> None:
        self._runner._yield(self.job)  # waits here while a live scan runs (a heavy kind)
        if self.job.cancel_event.is_set():
            raise JobCancelled()

    def progress(self, fraction: float | None = None, message: str | None = None, force: bool = False) -> None:
        self._runner._yield(self.job)
        self._runner._progress(self.job, fraction, message, force)

    def commit(self) -> None:
        """The job's point of no return (a Make mesh about to put its new result in the old one's place): raises
        :class:`JobCancelled` when a cancel came first; after it a cancel request is ignored and the job ends ``done``
        (or ``failed``), never ``cancelled`` with its work half kept."""
        with self._runner._lock:
            if self.job.cancel_event.is_set():
                raise JobCancelled()
            self.job.committed = True

    def set_frames(self, frames: dict | None) -> None:
        """The frame pass running now, as the job's ``frames`` field (``{stage, done, total, fps,
        elapsed_s}``, APP_API.md), or None once it is over. Goes out with the next update."""
        self.job.frames = None if frames is None else dict(frames)


class JobRunner:
    """Thread pool running :class:`Job` functions; see the module docstring."""

    def __init__(self, on_update: Callable[[dict], None] | None = None, max_workers: int = 2) -> None:
        self._on_update = on_update
        self._workers = max(1, int(max_workers))  # jobs working at once
        self._pool = ThreadPoolExecutor(max_workers=self._workers + SPARE_THREADS, thread_name_prefix="ohs-job")
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)  # a place freed, a job queued or cancelled, the hold changed
        self._jobs: dict[str, Job] = {}
        self._closed = False
        self._queue: list[Job] = []  # the queued jobs, in the order they were submitted
        self._working = 0  # jobs working now (one waiting for a live scan to stop is not)
        self._resuming = 0  # held jobs waiting for a place again after the scan stopped: they go before queued ones
        self._paused: list[Job] = []  # running jobs with a thread waiting in _yield
        self._held: str | None = None  # while a live scan runs: the message of a held job (hold / release)

    # ------------------------------------------------------------------ queries
    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise ApiError(404, "This task is no longer in the list.",
                           "It may have finished a while ago: look at the scan or the page it was for.")
        return job

    def list(self) -> list[Job]:
        """All known jobs, newest first."""
        with self._lock:
            jobs = list(self._jobs.values())
        return jobs[::-1]

    def active(self, kind: str | None = None) -> list[Job]:
        return [j for j in self.list() if j.active and (kind is None or j.kind == kind)]

    # ------------------------------------------------------------------ control
    def submit(self, kind: str, fn: Callable[[JobContext], dict | None], *, message: str = "Queued",
               meta: dict | None = None, on_done: Callable[[Job], None] | None = None) -> Job:
        """Queue ``fn(ctx)``. ``on_done(job)`` runs in the worker after the job finished (any state)."""
        if self._closed:
            raise ApiError(503, "The app is shutting down.", "Start OpenHandScan Studio again.")
        job = Job(id=f"j-{uuid.uuid4().hex[:10]}", kind=kind, message=message, meta=dict(meta or {}),
                  on_done=on_done)
        with self._lock:
            self._jobs[job.id] = job
            self._queue.append(job)
            if self._held_back(job):
                self._mark_waiting(job)
            self._trim()
        job.future = self._pool.submit(self._run, job, fn, on_done)
        self._emit(job)
        log.info("job %s (%s) queued", job.id, kind)
        return job

    def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        if not job.active:
            return job
        was_queued = False
        with self._lock:
            if job.committed:  # past its point of no return (JobContext.commit): it finishes
                return job
            job.cancel_event.set()
            job.waiting_from = None
            if job.state == "queued":
                job.state, job.message = "cancelled", "Cancelled before it started"
                self._queue = [j for j in self._queue if j is not job]
                was_queued = True
            else:
                job.message = "Cancelling..."
            self._cond.notify_all()  # a job waiting for a live scan to stop, or for its turn, ends its wait now
        if was_queued:  # _run will skip it, so settle it here (once), outside the lock
            self._call_done(job, job.on_done)
            job.finished.set()
        self._emit(job)
        log.info("job %s: cancel requested", job.id)
        return job

    def wait(self, job_id: str, timeout: float | None = None) -> Job:
        job = self.get(job_id)
        job.finished.wait(timeout)
        return job

    def shutdown(self, timeout: float = 10.0) -> None:
        """Cancel everything and wait up to ``timeout`` s for running jobs to stop."""
        with self._cond:
            self._closed = True  # no job waits for a live scan any more
            self._cond.notify_all()
        for job in self.list():
            if job.active:
                self.cancel(job.id)
        deadline = time.monotonic() + timeout
        for job in self.list():
            job.finished.wait(max(0.0, deadline - time.monotonic()))
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ a live scan
    @property
    def held(self) -> bool:
        """True while a live scan holds the heavy jobs back (:meth:`hold`)."""
        return self._held is not None

    def hold(self, message: str = HOLD_MESSAGE) -> None:
        """A live scan started: the heavy kinds (:data:`HELD_KINDS`) wait, saying ``message``, until :meth:`release`.
        A running one waits at its next ``ctx.check()`` or ``ctx.progress(...)``; a queued one does not start."""
        with self._cond:
            self._held = str(message)
            marked = [j for j in self._queue if self._held_back(j) and self._mark_waiting(j)]
            # the head of the queue may change (a held job steps aside): a light job behind it looks again
            self._cond.notify_all()
        for job in marked:
            self._emit(job)
        if marked:
            log.info("a scan is running: %d queued job(s) wait", len(marked))

    def release(self) -> None:
        """The live scan stopped: the held jobs go on (the running ones first, then the queued ones in turn)."""
        with self._cond:
            if self._held is None:
                return
            self._held = None
            back = [j for j in self._queue if self._unmark_waiting(j)]
            self._cond.notify_all()
        for job in back:
            self._emit(job)

    # ------------------------------------------------------------------ internals
    def _held_back(self, job: Job) -> bool:
        """(Under the lock) True when ``job`` waits for a live scan to stop."""
        return (self._held is not None and job.kind in HELD_KINDS and not job.committed and not self._closed
                and not job.cancel_event.is_set())

    def _mark_waiting(self, job: Job) -> bool:
        """(Under the lock) ``job`` says it waits; False when it said so already."""
        if job.waiting_from is not None or self._held is None:
            return False
        job.waiting_from, job.message = job.message, self._held
        return True

    @staticmethod
    def _unmark_waiting(job: Job) -> bool:
        """(Under the lock) ``job`` says again what it said before it waited; False when it did not wait."""
        if job.waiting_from is None:
            return False
        if not job.cancel_event.is_set():
            job.message = job.waiting_from
        job.waiting_from = None
        return True

    def _may_start(self, job: Job) -> bool:
        """(Under the lock) True when the queued ``job`` may start now: a place is free, no held job waits to go on,
        and it is the first queued job that the live scan does not hold back."""
        if self._working >= self._workers or self._resuming:
            return False
        # a paused job that the scan no longer holds back goes on first, whether or not its thread has woken yet
        if any(self._wants_back(p) for p in self._paused):
            return False
        for j in self._queue:
            if not self._held_back(j):
                return j is job
        return False

    def _yield(self, job: Job) -> None:
        """A running job's cooperative point: while a live scan holds its kind back it waits here, without its place,
        until the scan stops, it is cancelled or the runner shuts down."""
        with self._cond:
            if job.state != "running" or not self._held_back(job):
                return
            job.pausers += 1
            first = job.pausers == 1
            if first:
                self._give_place(job)
                self._paused.append(job)
                self._mark_waiting(job)
                self._cond.notify_all()  # its place is free for another job
        if first:
            self._emit(job)
            log.info("job %s (%s) waits: a scan is running", job.id, job.kind)
        with self._cond:
            while True:
                while self._held_back(job) and not job.finished.is_set():
                    self._cond.wait()
                if (job.cancel_event.is_set() or self._closed or job.finished.is_set()
                        or self._working < self._workers):
                    break
                self._resuming += 1  # the scan stopped: back before any queued job, once a place is free
                try:
                    self._cond.wait()
                finally:
                    self._resuming -= 1
            job.pausers -= 1
            last = job.pausers == 0
            if last:
                self._paused = [p for p in self._paused if p is not job]
                # its place again while it still runs (a cancelled job takes it to end: _run gives it back); a job
                # that ended while one of its threads waited here (_run's end) takes none
                if job.state == "running" and not job.finished.is_set() and not job.placed:
                    job.placed = True
                    self._working += 1
                if job.state == "running":
                    self._unmark_waiting(job)
                self._cond.notify_all()
        if last and job.state == "running":
            self._emit(job)
            log.info("job %s (%s) goes on", job.id, job.kind)

    def _wants_back(self, job: Job) -> bool:
        """(Under the lock) True when the paused ``job`` is no longer held back and will go on (not cancelled, not
        ended, the runner not shutting down): state that is true as soon as release() returns."""
        return (not self._held_back(job) and not job.cancel_event.is_set() and not job.finished.is_set()
                and not self._closed)

    def _give_place(self, job: Job) -> None:
        """(Under the lock) ``job`` no longer counts as working, once: whatever order its threads pause and its end
        come in, each place is taken once (``_run``, ``_yield``) and given back once."""
        if job.placed:
            job.placed = False
            self._working -= 1

    def _trim(self) -> None:
        done = [j for j in self._jobs.values() if not j.active]
        for j in done[: max(0, len(done) - KEEP_FINISHED)]:
            self._jobs.pop(j.id, None)

    def _emit(self, job: Job) -> None:
        job.t_last_update = time.monotonic()
        if self._on_update is not None:
            try:
                self._on_update(job.to_dict())
            except Exception:
                log.exception("job update callback failed")

    def _progress(self, job: Job, fraction: float | None, message: str | None, force: bool) -> None:
        if fraction is not None:
            job.progress = float(min(1.0, max(0.0, fraction)))
        if message is not None and not job.cancel_event.is_set():
            job.message = str(message)
        if force or time.monotonic() - job.t_last_update >= UPDATE_PERIOD_S:
            self._emit(job)

    def _run(self, job: Job, fn: Callable[[JobContext], dict | None], on_done: Callable[[Job], None] | None) -> None:
        with self._cond:
            while True:  # its turn: a free place, and no live scan that holds its kind back
                if job.state != "queued":  # cancelled while queued
                    return
                if self._may_start(job):
                    break
                self._cond.wait()
            self._queue = [j for j in self._queue if j is not job]
            self._working += 1
            job.placed = True
            job.waiting_from = None
            job.state, job.message = "running", "Starting..."
            self._cond.notify_all()  # the next queued job may be the first one now
        self._emit(job)
        t0 = time.perf_counter()
        ctx = JobContext(self, job)
        try:
            ctx.check()
            result = fn(ctx)
            if not job.committed and job.cancel_event.is_set():  # a cancel still counts; its work done, it never waits
                raise JobCancelled()
            job.result = jsonable(result) if result is not None else {}
            job.state, job.progress = "done", 1.0
            job.message = (job.result or {}).get("message", "Done") if isinstance(job.result, dict) else "Done"
            log.info("job %s (%s) done in %.1f s", job.id, job.kind, time.perf_counter() - t0)
        except (JobCancelled, InterruptedError):
            job.state, job.message = "cancelled", "Cancelled"
            log.info("job %s (%s) cancelled", job.id, job.kind)
        except ApiError as e:  # its detail and its hint, two sentences
            job.state, job.error, job.message = "failed", str(e), "Failed"
            log.warning("job %s (%s) failed: %s", job.id, job.kind, e)
        except Exception:  # report every failure to the UI, in plain words; the cause goes to the log
            job.state, job.message = "failed", "Failed"
            job.error = failure_text(job.kind)
            log.exception("job %s (%s) failed", job.id, job.kind)
        finally:
            job.frames = None  # no frame pass runs any more
            self._call_done(job, on_done)
            job.finished.set()
            self._emit(job)
            with self._cond:  # its place is free (none when it ended while one of its threads waits in _yield)
                self._give_place(job)
                self._cond.notify_all()  # a thread of it still waiting in _yield ends its wait too

    @staticmethod
    def _call_done(job: Job, on_done: Callable[[Job], None] | None) -> None:
        if on_done is not None:
            try:
                on_done(job)
            except Exception:
                log.exception("job %s: completion handler failed", job.id)
