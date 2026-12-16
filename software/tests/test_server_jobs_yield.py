"""Background jobs yield to a live scan (seen on the owner's scanner, 2026-12-14: two Make mesh jobs ran while the next
scan recorded, the camera skipped 2,862 of about 14,000 frames, and the live tracking lost itself).

While a scan runs (``JobRunner.hold`` .. ``JobRunner.release``, from the scan's start to its stop; a paused scan counts)
a running heavy job waits at its next ``ctx.check()`` / ``ctx.progress(...)`` and keeps its progress, a queued one does
not start, and both say "Waiting: a scan is running"; on release they go on. A mesh edit is not held, and runs even
when both places are taken by waiting jobs. A cancel ends the wait at once, and the shutdown does not hang on it.

The words are written out here (not imported), so that on the code before the change the module still imports and each
test fails at what it guards.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from ohs.server.jobs import JobRunner

HOLD_WORDS = "Waiting: a scan is running"
STEP_WORDS = "Following the camera: frame 10 of 40"


def _until(cond, timeout: float = 5.0, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


class _Loop:
    """A heavy job's body: steps until ``finish``, reaching a cooperative point at each step."""

    def __init__(self, progress: float = 0.25) -> None:
        self.started = threading.Event()
        self.finish = threading.Event()
        self.steps = 0
        self.at = progress

    def __call__(self, ctx) -> dict:
        self.started.set()
        while not self.finish.is_set():
            ctx.progress(self.at, STEP_WORDS)
            ctx.check()
            self.steps += 1
            time.sleep(0.005)
        return {"message": "Mesh made"}


def _paused(job) -> bool:
    return job.message == HOLD_WORDS


def test_held_kinds_are_the_heavy_ones():
    from ohs.server.jobs import HELD_KINDS

    for kind in ("process_scan", "process_recipe", "process_track", "process_refine", "process_spacetime",
                 "process_straighten", "process_fuse", "align", "align_all", "merge", "reference_align"):
        assert kind in HELD_KINDS, kind
    for kind in ("mesh_edit", "calibrate", "selftest", "generate_demo", "printables"):
        assert kind not in HELD_KINDS, kind


def test_a_running_heavy_job_waits_at_its_next_check_and_goes_on_after_release():
    updates: list[dict] = []
    jr = JobRunner(on_update=updates.append, max_workers=2)
    body = _Loop()
    try:
        job = jr.submit("process_scan", body, message="Queued for processing")
        assert body.started.wait(5)
        _until(lambda: body.steps > 3, what="the job to step")
        jr.hold()
        _until(lambda: _paused(job), what="the job to wait")
        n = body.steps
        time.sleep(0.3)
        assert body.steps == n, "the job went on working while the scan ran"
        assert job.state == "running" and job.progress == pytest.approx(0.25)  # its progress is kept
        assert any(u["id"] == job.id and u["message"] == HOLD_WORDS for u in updates)  # the UI is told
        jr.release()
        _until(lambda: body.steps > n + 3, what="the job to go on")
        assert job.message == STEP_WORDS
        body.finish.set()
        assert jr.wait(job.id, 5).state == "done" and job.message == "Mesh made"
    finally:
        body.finish.set()
        jr.shutdown(timeout=5)


def test_a_queued_heavy_job_does_not_start_while_held():
    updates: list[dict] = []
    jr = JobRunner(on_update=updates.append, max_workers=2)
    ran = threading.Event()
    try:
        jr.hold()
        job = jr.submit("align", lambda ctx: ran.set() or {"message": "Aligned"}, message="Queued: align and merge")
        time.sleep(0.3)
        assert not ran.is_set() and job.state == "queued"
        assert job.message == HOLD_WORDS
        assert any(u["id"] == job.id and u["message"] == HOLD_WORDS for u in updates)
        jr.release()
        assert jr.wait(job.id, 5).state == "done" and ran.is_set() and job.message == "Aligned"
    finally:
        jr.shutdown(timeout=5)


def test_a_mesh_edit_runs_while_held_even_with_every_place_taken_by_waiting_jobs():
    jr = JobRunner(max_workers=2)
    a, b = _Loop(), _Loop()
    try:
        ja = jr.submit("process_scan", a)
        jb = jr.submit("process_scan", b)
        assert a.started.wait(5) and b.started.wait(5)  # both places are taken
        jr.hold()
        _until(lambda: _paused(ja) and _paused(jb), what="both jobs to wait")
        edit = jr.submit("mesh_edit", lambda ctx: (ctx.progress(0.5, "Cutting"), ctx.check(), {"message": "Cut"})[-1])
        assert jr.wait(edit.id, 5).state == "done" and edit.message == "Cut"
        assert ja.state == jb.state == "running" and _paused(ja) and _paused(jb)  # they still wait
        jr.release()
        a.finish.set()
        b.finish.set()
        assert jr.wait(ja.id, 5).state == "done" and jr.wait(jb.id, 5).state == "done"
    finally:
        a.finish.set()
        b.finish.set()
        jr.shutdown(timeout=5)


def test_a_cancel_ends_the_wait_at_once():
    jr = JobRunner(max_workers=1)
    body = _Loop()
    queued_ran = threading.Event()
    try:
        job = jr.submit("process_scan", body)
        assert body.started.wait(5)
        jr.hold()
        _until(lambda: _paused(job), what="the job to wait")
        queued = jr.submit("process_fuse", lambda ctx: queued_ran.set() or {})
        t0 = time.monotonic()
        jr.cancel(job.id)
        assert jr.wait(job.id, 2).state == "cancelled" and time.monotonic() - t0 < 1.0
        assert job.message == "Cancelled"
        assert jr.cancel(queued.id).state == "cancelled"
        assert jr.wait(queued.id, 2).finished.is_set() and not queued_ran.is_set()
    finally:
        body.finish.set()
        jr.shutdown(timeout=5)


def test_the_shutdown_does_not_hang_on_a_waiting_job():
    jr = JobRunner(max_workers=2)
    body = _Loop()
    queued_ran = threading.Event()
    try:
        job = jr.submit("process_scan", body)
        assert body.started.wait(5)
        jr.hold()
        _until(lambda: _paused(job), what="the job to wait")
        queued = jr.submit("merge", lambda ctx: queued_ran.set() or {})
        t0 = time.monotonic()
        jr.shutdown(timeout=10)
        assert time.monotonic() - t0 < 3.0, "the shutdown waited for the scan to stop"
        assert job.finished.is_set() and job.state == "cancelled"
        assert queued.state == "cancelled" and not queued_ran.is_set()
    finally:
        body.finish.set()
        jr.shutdown(timeout=5)


def test_a_job_past_its_point_of_no_return_does_not_wait():
    jr = JobRunner(max_workers=1)
    committed = threading.Event()
    go = threading.Event()

    def fn(ctx):
        ctx.commit()
        committed.set()
        go.wait(5)
        for _ in range(5):
            ctx.progress(0.9, "Saving the mesh")
            ctx.check()
        return {"message": "Saved"}

    try:
        job = jr.submit("process_scan", fn)
        assert committed.wait(5)
        jr.hold()
        go.set()
        assert jr.wait(job.id, 3).state == "done" and job.message == "Saved"
    finally:
        go.set()
        jr.release()
        jr.shutdown(timeout=5)


def test_a_job_that_has_done_its_work_ends_and_never_shows_the_waiting_words():
    jr = JobRunner(max_workers=1)

    def fn(ctx):
        jr.hold()  # a scan starts the moment its work is done
        return {"message": "Mesh made"}

    try:
        job = jr.submit("process_scan", fn)
        assert jr.wait(job.id, 3).state == "done" and job.message == "Mesh made"
    finally:
        jr.release()
        jr.shutdown(timeout=5)


def test_a_cancel_that_comes_as_the_work_ends_still_counts():
    jr = JobRunner(max_workers=1)

    def fn(ctx):
        jr.cancel(ctx.job.id)
        return {"message": "Mesh made"}

    try:
        job = jr.submit("process_scan", fn)
        assert jr.wait(job.id, 3).state == "cancelled" and job.message == "Cancelled"
    finally:
        jr.shutdown(timeout=5)


def _blockers(jr: JobRunner, n: int, gate: threading.Event, kind: str = "mesh_edit"):
    """``n`` jobs that each say when they started, then wait for ``gate``."""
    started = [threading.Event() for _ in range(n)]

    def make(i):
        def fn(ctx):
            started[i].set()
            gate.wait(10)
            return {}
        return fn

    return [jr.submit(kind, make(i)) for i in range(n)], started


def test_after_a_cancel_while_waiting_exactly_max_workers_jobs_run_at_once():
    jr = JobRunner(max_workers=2)
    body = _Loop()
    gate = threading.Event()
    try:
        job = jr.submit("process_scan", body)
        assert body.started.wait(5)
        jr.hold()
        _until(lambda: _paused(job), what="the job to wait")
        jr.cancel(job.id)
        assert jr.wait(job.id, 2).state == "cancelled"
        jr.release()
        jobs, started = _blockers(jr, 3, gate)
        assert started[0].wait(5) and started[1].wait(5)  # two at once, not one
        assert not started[2].wait(0.3), "a third job ran beside two (a place was counted twice)"
        gate.set()
        assert started[2].wait(5) and all(jr.wait(j.id, 5).state == "done" for j in jobs)
    finally:
        gate.set()
        body.finish.set()
        jr.shutdown(timeout=5)


def test_a_job_that_ends_while_its_helper_thread_waits_frees_exactly_one_place():
    jr = JobRunner(max_workers=2)
    started = threading.Event()
    stop = threading.Event()
    gate = threading.Event()
    helpers: list[threading.Thread] = []

    def fn(ctx):
        def helper():  # a second thread of the job that reports progress
            while not stop.is_set():
                ctx.progress(0.5, STEP_WORDS)
                time.sleep(0.005)

        th = threading.Thread(target=helper, daemon=True)
        helpers.append(th)
        th.start()
        started.set()
        _until(lambda: _paused(ctx.job), what="the helper thread to wait")
        return {"message": "Done here"}  # the job's own thread never waits: it ends

    try:
        job = jr.submit("process_scan", fn)
        assert started.wait(5)
        jr.hold()
        assert jr.wait(job.id, 5).state == "done"
        jobs, ran = _blockers(jr, 3, gate)  # light jobs run while held
        assert ran[0].wait(5) and ran[1].wait(5)
        assert not ran[2].wait(0.3), "a third job ran beside two (the ended job gave its place back twice)"
        gate.set()
        assert ran[2].wait(5) and all(jr.wait(j.id, 5).state == "done" for j in jobs)
    finally:
        stop.set()
        gate.set()
        jr.release()
        for th in helpers:
            th.join(5)
        jr.shutdown(timeout=5)


def test_without_a_hold_queued_jobs_start_in_the_order_they_came():
    jr = JobRunner(max_workers=1)
    order: list[int] = []
    gate = threading.Event()

    def make(i):
        def fn(ctx):
            order.append(i)
            gate.wait(10)
            return {}
        return fn

    try:
        jobs = [jr.submit("process_scan" if i % 2 else "mesh_edit", make(i)) for i in range(5)]
        _until(lambda: order == [0], what="the first job to start")
        gate.set()
        assert all(jr.wait(j.id, 5).state == "done" for j in jobs)
        assert order == [0, 1, 2, 3, 4]
    finally:
        gate.set()
        jr.shutdown(timeout=5)
    jr = JobRunner(max_workers=2)  # two at once, never three, the first two first
    gate2 = threading.Event()
    try:
        jobs, started = _blockers(jr, 4, gate2, kind="process_scan")
        assert started[0].wait(5) and started[1].wait(5)
        assert not started[2].wait(0.3) and not started[3].is_set()
        gate2.set()
        assert all(jr.wait(j.id, 5).state == "done" for j in jobs)
    finally:
        gate2.set()
        jr.shutdown(timeout=5)


class _SlowWake:
    """The runner's condition, but the thread ``slow`` wakes 0.3 s late (the lock let go meanwhile) once ``armed``:
    the paused job's thread is the last to wake after release(), the worst case for its turn."""

    def __init__(self, cond: threading.Condition) -> None:
        self._cond = cond
        self.slow: int | None = None
        self.armed = threading.Event()
        self.delayed = threading.Event()

    def __enter__(self):
        return self._cond.__enter__()

    def __exit__(self, *exc):
        return self._cond.__exit__(*exc)

    def notify_all(self) -> None:
        self._cond.notify_all()

    def wait(self, timeout: float | None = None) -> bool:
        woke = self._cond.wait(timeout)
        if self.armed.is_set() and threading.get_ident() == self.slow and not self.delayed.is_set():
            self.delayed.set()
            self._cond.release()
            try:
                time.sleep(0.3)  # the other threads have the lock all this time
            finally:
                self._cond.acquire()
        return woke


def test_a_resumed_job_goes_before_the_queued_ones():
    jr = JobRunner(max_workers=1)
    slow = _SlowWake(jr._cond)
    jr._cond = slow
    body = _Loop()
    gate = threading.Event()
    q_ran = threading.Event()

    def job_fn(ctx):
        slow.slow = threading.get_ident()
        return body(ctx)

    try:
        job = jr.submit("process_scan", job_fn)
        assert body.started.wait(5)
        jr.hold()
        _until(lambda: _paused(job), what="the job to wait")
        (edit,), (edit_started,) = _blockers(jr, 1, gate)  # takes the one place while the job waits
        assert edit_started.wait(5)
        queued = jr.submit("merge", lambda ctx: q_ran.set() or {})
        gate.set()  # the place is free again, while still held
        assert jr.wait(edit.id, 5).state == "done"
        n = body.steps
        slow.armed.set()
        jr.release()  # the job goes on first, even though its thread wakes last; the queued merge comes after it
        _until(lambda: body.steps > n + 3, what="the resumed job to go on")
        assert slow.delayed.is_set()
        assert not q_ran.is_set() and queued.state == "queued"
        body.finish.set()
        assert jr.wait(job.id, 5).state == "done" and jr.wait(queued.id, 5).state == "done"
    finally:
        gate.set()
        body.finish.set()
        jr.shutdown(timeout=5)


def test_the_hold_is_let_go_even_when_the_scan_stop_fails():
    from types import SimpleNamespace

    from ohs.server.studio import Studio

    jr = JobRunner(max_workers=1)

    class _Session:
        def mark_stopping(self):
            pass

        def stop(self):
            raise RuntimeError("the recording could not be closed")

    fake = SimpleNamespace(session=_Session(), publish_session=lambda: None,
                           devices=SimpleNamespace(detach=lambda: None, imu_link_counts=lambda: None), jobs=jr,
                           compactor=SimpleNamespace(kick=lambda: None))
    try:
        jr.hold()
        with pytest.raises(RuntimeError):
            Studio._stop_scan_locked(fake, None)
        assert not jr.held
    finally:
        jr.shutdown(timeout=5)


def _rig(tmp_path: Path):
    pytest.importorskip("open3d")
    from recordings import scan_recording
    from test_server_trigger_aim import _Rig

    rec = scan_recording(tmp_path / "rec", n_frames=3, image_size=(640, 400), seed=5, depth_every=0)
    return _Rig(tmp_path / "rig", rec)


def test_a_scan_start_holds_from_before_the_start_and_a_failed_start_lets_go(tmp_path: Path, monkeypatch):
    r = _rig(tmp_path)
    st = r.st
    from ohs.server.session import ScanSession

    held_in_start: list[bool] = []

    def failing_start(self):
        held_in_start.append(st.jobs.held)
        raise RuntimeError("the camera stopped")

    try:
        pid = st.projects.create("Bracket")["id"]
        monkeypatch.setattr(ScanSession, "start", failing_start)
        with pytest.raises(RuntimeError):
            st.start_scan(pid)
        assert held_in_start == [True], "the jobs ran on while the scan started"
        assert not st.jobs.held and st.session is None
    finally:
        r.close()


def test_a_live_scan_holds_the_heavy_jobs_from_start_to_stop(tmp_path: Path):
    from ohs.server.protocol import ApiError

    r = _rig(tmp_path)
    st = r.st
    ran = threading.Event()
    try:
        pid = st.projects.create("Bracket")["id"]
        st.start_scan(pid)
        with pytest.raises(ApiError):  # a second start is refused, and leaves the running scan's hold alone
            st.start_scan(pid)
        assert st.jobs.held
        job = st.jobs.submit("process_scan", lambda ctx: ran.set() or {"message": "Mesh made"},
                             message="Queued for processing")
        edit = st.jobs.submit("mesh_edit", lambda ctx: {"message": "Cut"})
        time.sleep(0.3)
        assert not ran.is_set(), "a Make mesh ran while the scan recorded"
        assert job.state == "queued" and job.message == HOLD_WORDS
        assert st.jobs.wait(edit.id, 5).state == "done"  # a mesh edit is not held
        st.pause_scan()  # a paused scan still holds them
        time.sleep(0.2)
        assert not ran.is_set() and st.jobs.held
        st.stop_scan()
        assert not st.jobs.held
        assert st.jobs.wait(job.id, 5).state == "done" and ran.is_set() and job.message == "Mesh made"
    finally:
        r.close()
