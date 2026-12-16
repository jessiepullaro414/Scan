"""The live scan session, second review (2026-12-15): a rewind that timed out, the live processing switched off after
repeated errors (and tried again), what live_stats says of it and of the mesh worker, and the IMU link's counts in the
recording's meta.json. Without the server, a device or a real pipeline."""
from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from ohs.types import TrackResult

_OK = {"fitness": 0.8, "rmse_mm": 0.3}


class _Hub:
    def publish_json(self, *a, **k):
        pass

    def publish_binary(self, *a, **k):
        pass

    def wants(self, kind):
        return False

    def preview_hz(self):
        return 0.0


class _Worker:
    def __init__(self):
        self.items: list = []

    def submit(self, item):
        self.items.append(item)

    def close(self, timeout=None):
        pass


class _Slot:
    """Hands the given frames to the loop one by one, then stops it."""

    dropped = 0

    def __init__(self, session, items):
        self.s, self.items = session, list(items)

    def take(self, timeout=None):
        if self.items:
            return self.items.pop(0)
        self.s._stop_evt.set()
        return None


class _Pipe:
    """Stands in for ``FramePipeline``: the frames in ``failing`` raise, the others are tracked."""

    def __init__(self, failing=()):
        self.failing = set(failing)
        self.calls: list[int] = []
        self.gpu_fallbacks: dict = {}
        self.K = np.eye(3)
        self.lasers_enabled = False

    def add_imu(self, samples):
        pass

    def process(self, frame, **kw):
        frame = frame.index
        self.calls.append(frame)
        if frame in self.failing:
            raise RuntimeError(f"frame {frame} is broken")
        return SimpleNamespace(track=TrackResult(np.eye(4), True, dict(_OK)), depth=None, t=float(frame),
                               laser_points={}, timings_ms={"total": 10.0}, left_r=None, lines=None)

    def mesh(self, ordered=True):
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), np.zeros((0, 3))


def _session(tmp_path, notify=None, cfg=None):
    from ohs.app.config import Config
    from ohs.server.session import ScanSession
    from ohs.sim.nominal import nominal_calibration

    s = ScanSession(calib=nominal_calibration((640, 400)), mode="markerless", rec_dir=tmp_path / "rec", project_id="p",
                    scan_id="s", cfg=cfg or Config(), hub=_Hub(), use_imu=False, use_lasers=False, notify=notify)
    s._preview_worker = _Worker()
    s._mesh_worker = _Worker()
    return s


def _run(s, pipe, frames):
    s._state = "scanning"
    s._stop_evt.clear()
    s._slot = _Slot(s, [(SimpleNamespace(index=i), 0.0, True) for i in frames])
    s._loop(pipe, tools=SimpleNamespace(view=lambda frame: SimpleNamespace(left=None, lines=None, depth=None)))


# ---------------------------------------------------------------------------------------------- 3. a rewind's timeout
def _scanning_with_a_thread(tmp_path):
    s = _session(tmp_path)
    s._state = "scanning"
    hold = threading.Event()
    s._thread = threading.Thread(target=hold.wait, daemon=True)  # the processing thread, busy elsewhere
    s._thread.start()
    return s, hold


def test_a_rewind_that_timed_out_before_it_started_never_runs_later(tmp_path):
    """Debt finding 12: the person is told the rewind did not happen; it must not run when the thread gets to it."""
    from ohs.server.protocol import ApiError

    s, hold = _scanning_with_a_thread(tmp_path)
    ran: list = []
    s._do_rewind = lambda pipe, seconds: ran.append(seconds) or {"seconds": seconds}
    try:
        with pytest.raises(ApiError) as e:
            s.rewind(2.0, timeout=0.2)
        assert e.value.status == 503
        s._handle_commands(pipe=None)  # the processing thread comes to the queued command
        assert ran == [], "a rewind the person was told did not happen ran later"
        assert "nothing was rewound" in str(e.value).lower()
    finally:
        hold.set()


def test_a_rewind_that_already_runs_when_the_wait_ends_is_waited_for_and_reported(tmp_path):
    """Started but slow: it will happen, so the answer waits for it and gives its result (not "did not finish")."""
    s, hold = _scanning_with_a_thread(tmp_path)
    started, go_on = threading.Event(), threading.Event()

    def slow(pipe, seconds):
        started.set()
        go_on.wait(10.0)  # still running when the caller's first wait ends
        return {"seconds": seconds, "rebuilt_keyframes": 3}

    s._do_rewind = slow

    def thread_comes_to_it():
        while s._cmds.empty():  # the command is queued (the rewind's caller puts it)
            time.sleep(0.005)
        s._handle_commands(pipe=None)

    worker = threading.Thread(target=thread_comes_to_it, daemon=True)
    worker.start()
    ended = threading.Timer(0.0, lambda: (started.wait(10.0), time.sleep(1.2), go_on.set()))
    ended.start()  # lets the rewind end only after the caller's first wait (1 s) is over
    try:
        out = s.rewind(2.0, timeout=1.0)
        assert started.is_set() and out == {"seconds": 2.0, "rebuilt_keyframes": 3}
    finally:
        go_on.set()
        worker.join(5)
        ended.join(5)
        hold.set()


def test_a_stop_during_a_rewind_is_not_held_and_the_rewind_is_answered_truly(tmp_path):
    """Mend 1: Studio waits for the rewind outside its lock, so a Stop is not held behind it; the scan thread ends
    and fails the queued rewind, whose caller is told so at once."""
    from ohs.server.protocol import ApiError
    from ohs.server.studio import Studio

    s, hold = _scanning_with_a_thread(tmp_path)  # the scan thread never gets to the command
    notes: list = []
    studio = SimpleNamespace(_lock=threading.RLock(), _session_or_409=lambda: s, publish_session=lambda: None,
                             notify=lambda level, msg: notes.append(msg))
    answer: dict = {}

    def caller():
        try:
            answer["out"] = Studio.rewind_scan(studio, 2.0)
        except ApiError as e:
            answer["err"] = e

    th = threading.Thread(target=caller, daemon=True)
    th.start()
    try:
        assert _wait_for(lambda: not s._cmds.empty())
        t0 = time.perf_counter()
        got = studio._lock.acquire(timeout=2.0)  # Stop takes Studio's lock
        assert got, "Stop waited behind the rewind for Studio's lock"
        try:
            s._state = "stopped"
            hold.set()
            s._thread.join(2.0)
            s._fail_commands("the scan stopped")  # what the scan thread does when it ends
        finally:
            studio._lock.release()
        th.join(5.0)
        assert not th.is_alive() and time.perf_counter() - t0 < 3.0
        err = answer.get("err")
        assert err is not None and err.status == 409 and "stopped" in str(err), answer
        assert notes == []  # no "Rewound ..." notice for a rewind that did not happen
    finally:
        hold.set()


def test_a_rewind_after_the_scan_thread_ended_is_answered_at_once(tmp_path):
    """The scan thread ended between the checks and the queueing: the command is failed at once, not left to wait
    out the timeout."""
    from ohs.server.protocol import ApiError

    s, hold = _scanning_with_a_thread(tmp_path)
    alive = iter([True])
    s._thread = SimpleNamespace(is_alive=lambda: next(alive, False))  # alive at the check, gone right after
    t0 = time.perf_counter()
    with pytest.raises(ApiError) as e:
        s.rewind(2.0, timeout=20.0)
    hold.set()
    assert time.perf_counter() - t0 < 2.0 and e.value.status == 409


def test_a_rewind_while_the_processing_is_switched_off_says_when_it_tries_again(tmp_path):
    """Mend 5: switched off is no longer for good: the refusal says what is true."""
    from ohs.server.protocol import ApiError

    s, hold = _scanning_with_a_thread(tmp_path)
    try:
        s.disabled = True
        s._retry_at = time.monotonic() + 12.0
        with pytest.raises(ApiError) as e:
            s.rewind(2.0, timeout=1.0)
        text = f"{e.value.detail} {e.value.hint}"
        assert e.value.status == 409 and "tries again in 12 s" in text and "Stop the scan" not in text, text
        s._retry_at = None  # for good (the processing thread ended on an error)
        with pytest.raises(ApiError) as e:
            s.rewind(2.0, timeout=1.0)
        assert "Stop the scan" in f"{e.value.detail} {e.value.hint}"
    finally:
        hold.set()


def _wait_for(cond, within: float = 5.0) -> bool:
    t_end = time.monotonic() + within
    while not cond() and time.monotonic() < t_end:
        time.sleep(0.005)
    return bool(cond())


def test_the_rewind_also_catches_the_futures_timeout():
    """On Python 3.10 ``concurrent.futures.TimeoutError`` is not the builtin one: both are caught."""
    import concurrent.futures

    import ohs.server.session as session_mod

    assert concurrent.futures.TimeoutError in session_mod.WAIT_TIMEOUTS and TimeoutError in session_mod.WAIT_TIMEOUTS


# ---------------------------------------------------------------------------------------------- 4. errors in a row
def test_repeated_errors_switch_the_live_processing_off_and_live_stats_says_so(tmp_path):
    import ohs.server.session as session_mod

    said: list = []
    s = _session(tmp_path, notify=lambda level, msg: said.append((level, msg)))
    n = session_mod.MAX_CONSECUTIVE_ERRORS
    pipe = _Pipe(failing=range(1000))
    _run(s, pipe, range(n + 5))
    assert len(pipe.calls) == n, "frames were processed after the switch-off"
    st = s.live_stats()["live_processing"]
    assert st["state"] == "off" and st["times_off"] == 1 and st["why"]
    assert 0 < st["retry_in_s"] <= session_mod.PREVIEW_RETRY_S
    assert [lvl for lvl, _ in said] == ["warn", "error"]
    assert "tries again" in said[-1][1]


def test_the_live_processing_tries_again_and_stays_on_when_frames_work(tmp_path):
    import ohs.server.session as session_mod

    said: list = []
    s = _session(tmp_path, notify=lambda level, msg: said.append((level, msg)))
    n = session_mod.MAX_CONSECUTIVE_ERRORS
    pipe = _Pipe(failing=range(n))
    _run(s, pipe, range(n))
    assert s.disabled
    _run(s, pipe, range(n, n + 3))  # not due yet: these frames are only shown
    assert len(pipe.calls) == n
    s._retry_at = time.monotonic() - 1.0  # the wait is over
    _run(s, pipe, range(n + 3, n + 6))
    assert pipe.calls[n:] == [n + 3, n + 4, n + 5] and not s.disabled
    st = s.live_stats()["live_processing"]
    assert st["state"] == "on" and st["times_off"] == 1 and st["retry_in_s"] is None
    assert said[-1][0] == "info" and "back" in said[-1][1]
    assert s.n_tracked == 3


def test_a_retry_whose_first_frame_fails_switches_off_again_at_once_and_waits_longer(tmp_path):
    import ohs.server.session as session_mod

    said: list = []
    s = _session(tmp_path, notify=lambda level, msg: said.append((level, msg)))
    n = session_mod.MAX_CONSECUTIVE_ERRORS
    pipe = _Pipe(failing=range(10_000))
    _run(s, pipe, range(n))
    first = s._retry_at - time.monotonic()
    s._retry_at = time.monotonic() - 1.0
    _run(s, pipe, range(n, n + 4))
    assert pipe.calls[n:] == [n], "one failing frame is enough to switch off again"
    st = s.live_stats()["live_processing"]
    assert st["state"] == "off" and st["times_off"] == 2
    assert st["retry_in_s"] > first + 1.0  # waits longer each time
    assert len(said) == 2, "the person was not told it came back, so not told again it stopped"


def test_the_retry_wait_never_overflows_and_its_reason_reads_right(tmp_path):
    """Mend 2: however often it was switched off, the wait stays at most PREVIEW_RETRY_MAX_S (an overflow would have
    left the processing off for good); a retry's first failed frame is said as such."""
    import ohs.server.session as session_mod

    s = _session(tmp_path)
    s.n_switched_off = 5000
    s._errors = 1
    s._switch_off(RuntimeError("x"))
    st = s.live_stats()["live_processing"]
    assert st["state"] == "off" and 0 < st["retry_in_s"] <= session_mod.PREVIEW_RETRY_MAX_S
    s._retry_at = time.monotonic() - 1.0
    pipe = _Pipe(failing=range(10_000))
    _run(s, pipe, [7])
    why = s.live_stats()["live_processing"]["why"]
    assert why.startswith("the first frame after trying again could not be used"), why


def test_a_retry_shows_no_snapshot_from_its_first_frames_and_a_failing_notice_is_no_frame_error(tmp_path):
    """Mend 4: the first frames after a retry hold the mesh snapshot back (as after a lost frame), with no motion
    or last good pose from before the switch-off; and a notice that cannot be sent is not a frame that failed."""
    import ohs.server.session as session_mod

    def notify(level, msg):
        if level == "info":
            raise OSError("the notice could not be sent")

    s = _session(tmp_path, notify=notify)
    n = session_mod.MAX_CONSECUTIVE_ERRORS
    pipe = _Pipe(failing=range(n))
    s._last_good = np.eye(4)
    s._motion = (5.0, 1.0)
    _run(s, pipe, range(n))
    s._retry_at = time.monotonic() - 1.0
    s._try_again()
    assert s._mesh_hold == session_mod.MESH_SETTLE_FRAMES and s._last_good is None and s._motion is None
    _run(s, pipe, [n + 1])  # works; telling "back" fails
    assert not s.disabled and s._errors == 0 and s.n_switched_off == 1, (s.disabled, s._errors)
    assert s._mesh_hold == session_mod.MESH_SETTLE_FRAMES - 1


class _LosablePipe(_Pipe):
    """A pipe with ``mark_lost`` (FramePipeline's): the call is noted in ``calls`` between the frames."""

    def __init__(self, failing=(), raise_on_mark=False):
        super().__init__(failing)
        self.raise_on_mark = raise_on_mark

    def mark_lost(self, reason):
        self.calls.append(("mark_lost", reason))
        if self.raise_on_mark:
            raise RuntimeError("cannot mark it lost")


def test_a_retry_puts_the_tracker_in_its_lost_state_before_its_first_frame(tmp_path):
    """Item 6: after the gap the first retried frame must re-lock, not be taken as the next one: the pipeline's
    mark_lost is called once, before that frame reaches process(); again at the next retry."""
    import ohs.server.session as session_mod

    n = session_mod.MAX_CONSECUTIVE_ERRORS
    s = _session(tmp_path)
    pipe = _LosablePipe(failing=set(range(n)) | {100})
    _run(s, pipe, range(n))
    assert not any(isinstance(c, tuple) for c in pipe.calls), "marked lost before any retry"
    s._retry_at = time.monotonic() - 1.0
    _run(s, pipe, [100])  # the first retried frame fails: switched off again
    marks = [i for i, c in enumerate(pipe.calls) if isinstance(c, tuple)]
    assert len(marks) == 1 and pipe.calls[marks[0] + 1] == 100, pipe.calls[n:]
    assert s.disabled and s.n_switched_off == 2
    s._retry_at = time.monotonic() - 1.0
    _run(s, pipe, [101, 102])
    marks = [i for i, c in enumerate(pipe.calls) if isinstance(c, tuple)]
    assert len(marks) == 2 and pipe.calls[marks[1] + 1:] == [101, 102], pipe.calls[n:]
    assert not s.disabled


def test_a_raising_mark_lost_neither_stops_the_retry_nor_counts_as_a_frame_error(tmp_path):
    import ohs.server.session as session_mod

    n = session_mod.MAX_CONSECUTIVE_ERRORS
    s = _session(tmp_path)
    pipe = _LosablePipe(failing=range(n), raise_on_mark=True)
    _run(s, pipe, range(n))
    s._retry_at = time.monotonic() - 1.0
    _run(s, pipe, [200, 201])
    assert pipe.calls[n:] == [("mark_lost", pipe.calls[n][1]), 200, 201]
    assert not s.disabled and s._errors == 0 and s.n_switched_off == 1 and s.n_tracked == 2


def test_an_error_while_counting_errors_never_reaches_the_scan_loop(tmp_path):
    import ohs.server.session as session_mod

    def broken(level, msg):
        raise OSError("the notice could not be sent")

    s = _session(tmp_path, notify=broken)
    pipe = _Pipe(failing=range(1000))
    _run(s, pipe, range(session_mod.MAX_CONSECUTIVE_ERRORS + 2))  # must not raise
    assert s.disabled


def test_live_stats_says_the_mesh_workers_state(tmp_path):
    from ohs.app.config import Config

    s = _session(tmp_path)
    assert s.live_stats()["mesh_worker"]["state"] == "off"
    cfg = Config()
    cfg.live.mesh_worker = False
    off = _session(tmp_path, cfg=cfg).live_stats()["mesh_worker"]
    assert off["state"] == "off" and "settings" in off["why"]
    s._mesh_copyable = True
    s._mesh_remote = SimpleNamespace(ready=False, failed="it did not answer within 20 s", skipped=None)
    st = s.live_stats()["mesh_worker"]
    assert st == {"state": "off", "why": "it did not answer within 20 s"}
    s._mesh_remote = SimpleNamespace(ready=True, failed=None, skipped=None)
    assert s.live_stats()["mesh_worker"] == {"state": "on", "why": None}
    s._mesh_remote = SimpleNamespace(ready=False, failed=None, skipped=None)
    assert s.live_stats()["mesh_worker"]["state"] == "starting"


# ---------------------------------------------------------------------------------------------- 5. the IMU link's counts
@pytest.mark.parametrize("start,end,want", [
    ({"imu_dropped": 2, "imu_gaps": 1}, {"imu_dropped": 7, "imu_gaps": 1}, {"imu_dropped": 5, "imu_gaps": 0}),
    (None, None, None),
])
def test_the_recordings_meta_keeps_the_imu_links_counts(tmp_path, start, end, want):
    from test_app_live import make_stub_pipeline, stub_modules

    with stub_modules(pipeline=make_stub_pipeline()):
        s = _session(tmp_path)
        assert s.imu_link_start is None and s.imu_link_end is None
        s._start_recording()
        s.imu_link_start = start  # as Studio sets them around the scan
        s.imu_link_end = end
        s.stop()
    meta = json.loads((tmp_path / "rec" / "meta.json").read_text(encoding="utf-8"))
    assert meta.get("imu_link") == want
    if want is None:
        assert "imu_link" not in meta
