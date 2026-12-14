"""The automatic laser brightness, review 1 (2026-12-13): what it must never do.

* the control board switched the lasers off by itself (its watchdog), or someone set them to other
  levels during the step: the session sends nothing more, ever, and relights as before;
* a level change never lands after the step left capturing (solve, cancel, shutdown): the off comes
  last; a view never records a level its frame was not lit at;
* an unanswered EMIT: levels unsure, no capture and no verdicts from those frames, one re-send after
  a back-off, no notice from this path;
* a fault in the brightness code never stops the live frames; one in the measurement never loses
  the first task's sentences;
* the one-at-a-time burst lights each laser alone at the session's level.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ohs.server import calib_guide as g

FOUR = ("vertical", "horizontal", "vertical_2", "horizontal_2")
CEIL = {"vertical": 100.0, "horizontal": 100.0}


# --------------------------------------------------------------------------- a session without threads
class Board:
    """The control board's own view of its levels (``Devices.emitter_levels``), and the EMITs sent."""

    def __init__(self, v=100.0, h=100.0, answer=True, applies=True) -> None:
        self.lv = (v, h)
        self.sent: list = []
        self.answer, self.applies = answer, applies
        self.session = None
        self.locked: list = []

    def set_levels(self, levels: dict) -> bool:
        if self.session is not None:
            self.locked.append(self.session._emit_lock._is_owned())
        self.sent.append((levels["vertical"], levels["horizontal"]))
        if self.applies:
            self.lv = (float(round(levels["vertical"])), float(round(levels["horizontal"])))
        return self.answer

    def levels(self) -> dict:
        return {"vertical": self.lv[0], "horizontal": self.lv[1], "dots": 0.0}


def _session(tmp_path, board: Board, notes: list | None = None):
    from ohs.calib.board import CharucoSpec
    from ohs.server.calibration import CalibrationSession

    hub = SimpleNamespace(publish_json=lambda m: notes.append(("live", m)) if notes is not None else None,
                          preview_hz=lambda: 0.0, publish_binary=lambda *a: None)
    s = CalibrationSession(kind="lasers", target="device", spec=CharucoSpec(), calib=None, paper="letter", hub=hub,
                           rec_base=tmp_path, source_name="test",
                           notify=lambda lv, m: notes.append((lv, m)) if notes is not None else None,
                           set_levels=board.set_levels, ceiling=dict(CEIL), board_levels=board.levels)
    board.session = s
    return s


def _det(index: int, t: float, kind: str = "bright", board: bool = True) -> g.Detection:
    """A frame the closer look measured: "bright" (saturated wide lines), "dark" (the board, no line),
    "good" (both lines on the margin, no measurement), or the board not found (``board=False``)."""
    d = g.Detection("lasers", index, t, (1280, 800), np.zeros((800, 1280), np.uint8))
    d.names = g.STANDARD_LINES
    if not board:
        d.line_points = dict.fromkeys(g.STANDARD_LINES, 0)
        return d
    d.T_cb = np.eye(4)
    n = 40 if kind == "good" else 0
    d.line_points = dict.fromkeys(g.STANDARD_LINES, n)
    d.margin = {"vertical": n, "horizontal": n}
    d.lines_found = {"vertical": [n], "horizontal": [n]}
    if kind == "bright":
        d.too_wide = {"vertical": (1, 24.0), "horizontal": (1, 24.0)}
        d.exposure = {"index": index, "paper": 150.0, "vertical": {"plateau_px": 20.0, "contrast": 90.0},
                      "horizontal": {"plateau_px": 20.0, "contrast": 90.0}}
    elif kind == "dark":
        d.exposure = {"index": index, "paper": 150.0, "vertical": {"plateau_px": 0.0, "contrast": None},
                      "horizontal": {"plateau_px": 0.0, "contrast": None}}
    return d


def _feed(s, kinds, t0=0.0, i0=0, dt=0.1, board=True):
    """Frames ``kinds`` (one per 0.1 s) through the session's brightness step; the last Detection."""
    d = None
    for k, kind in enumerate(kinds):
        i = i0 + k
        s._seen_index = i
        d = _det(i, t0 + k * dt, kind, board)
        s._auto_level(d, "capturing")
    return d


# --------------------------------------------------------------------------- 1. stopped by the board
def test_after_the_board_switched_off_by_itself_nothing_is_sent_ever(tmp_path):
    b = Board()
    s = _session(tmp_path, b)
    _feed(s, ["bright"] * 3)
    assert b.sent == [(60.0, 60.0)]
    b.lv = (0.0, 0.0)  # "L emitters-off watchdog": the board shows its levels at 0
    d = _feed(s, ["dark"] * 200, t0=1.0, i0=10)
    _feed(s, ["bright"] * 50, t0=30.0, i0=300)
    assert b.sent == [(60.0, 60.0)], b.sent  # no EMIT, ever
    assert s.laser_level is None and s.emitter_levels((100.0, 100.0, 0.0)) == (100.0, 100.0, 0.0)  # as before
    assert d.auto_level is None


def test_lasers_set_by_hand_during_the_step_nothing_is_sent(tmp_path):
    for by_hand in ((0.0, 0.0), (50.0, 50.0)):
        b = Board()
        s = _session(tmp_path, b)
        _feed(s, ["good"] * 3)
        b.lv = by_hand
        _feed(s, ["dark"] * 100 + ["bright"] * 100, t0=1.0, i0=10)
        assert b.sent == [], (by_hand, b.sent)


def test_before_the_first_emit_lands_the_controller_waits(tmp_path):
    b = Board(0.0, 0.0)  # the step's own EMIT is not through yet
    s = _session(tmp_path, b)
    _feed(s, ["bright"] * 3)
    assert b.sent == []
    b.lv = (100.0, 100.0)
    _feed(s, ["bright"] * 3, t0=1.0, i0=10)
    assert b.sent == [(60.0, 60.0)]


def test_a_finished_controller_says_the_first_tasks_sentence(tmp_path):
    b = Board()
    s = _session(tmp_path, b)
    _feed(s, ["bright"])
    b.lv = (0.0, 0.0)
    d = _feed(s, ["bright"], t0=1.0, i0=10)
    assert g.line_problems(d)[0].startswith("the vertical laser line is too wide to measure: too bright or out of focus")


# --------------------------------------------------------------------------- 2. / 3. the lock
def test_a_level_is_sent_under_the_lock_and_never_during_a_burst(tmp_path):
    b = Board()
    s = _session(tmp_path, b)
    s._burst = {"frame": None}
    _feed(s, ["bright"] * 20)
    assert b.sent == []
    s._burst = None
    _feed(s, ["bright"], t0=5.0, i0=50)
    assert b.sent == [(60.0, 60.0)] and b.locked == [True]


def test_a_manual_capture_reads_its_level_under_the_lock(tmp_path):
    b = Board()
    s = _session(tmp_path, b)
    _feed(s, ["bright"])
    seen = []

    def store(frame, d, auto, lit=None, laser_level="unset"):
        seen.append((s._emit_lock._is_owned(), laser_level))
        return "view"

    s._store = store
    s._latest = (SimpleNamespace(index=40, t_host=4.0), _det(40, 4.0, "good"))
    assert s.capture() == "view"
    assert seen == [(True, {"vertical": 60.0, "horizontal": 60.0})]


def test_cancel_and_shutdown_switch_off_under_the_lock(tmp_path):
    """The manager switches the emitters off holding the session's lock, so a level being sent
    finishes first and the off comes last (the solve: the slow test below)."""
    from ohs.server.calibration import CalibrationManager

    b = Board()
    s = _session(tmp_path, b)
    held = []
    dev = SimpleNamespace(emitters_off=lambda: held.append(s._emit_lock._is_owned()), detach=lambda: None,
                          source="camera")
    st = SimpleNamespace(devices=dev, _lock=threading.RLock(), jobs=SimpleNamespace(cancel=lambda j: None))
    mgr = SimpleNamespace(st=st, _job=None, session=s)
    s.stop = lambda: None
    CalibrationManager._end(mgr, s)
    assert held == [True]


class _SlowSession:
    """A session double for the lock order: stopping it takes a while (joining its frame thread)."""

    kind, target, recording, job_id, id, state = "lasers", "device", None, None, "x", "capturing"

    def __init__(self):
        self._emit_lock = threading.RLock()
        self._lock = threading.RLock()
        self.active = True

    def stop(self):
        time.sleep(0.5)

    def begin_solve(self):
        self.state = "solving"
        return {"views": [], "recording": None, "n_frames": 0, "note": None}

    def to_dict(self):
        return {"state": self.state}


@pytest.mark.parametrize("ender", ["cancel", "lost device"])
def test_finish_while_the_step_ends_does_not_deadlock(ender):
    """Review 2: Finish (solve) while a cancel or a lost device is inside ``_end`` (holding the
    Studio's lock, stopping the session): both finish (lock order Studio._lock -> _emit_lock)."""
    from unittest.mock import MagicMock

    from ohs.server import calibration as cal

    st = MagicMock()
    st._lock = threading.RLock()
    m = cal.CalibrationManager(st)
    m.session = _SlowSession()

    def end():
        if ender == "cancel":
            m.cancel()
        else:
            with st._lock:  # the events thread calls it under the Studio's lock
                m.on_device_lost("camera", "The camera stopped.")

    def solve():
        try:
            m.solve()
        except Exception:  # refused once the step has ended: fine, as long as it returns
            pass

    b = threading.Thread(target=end, daemon=True)
    a = threading.Thread(target=solve, daemon=True)
    b.start()
    time.sleep(0.15)  # the ender holds the Studio's lock and is stopping the session
    a.start()
    b.join(5)
    a.join(5)
    assert not b.is_alive() and not a.is_alive(), "deadlock: the threads are still waiting"


def test_the_board_is_read_again_inside_the_lock_before_sending(tmp_path):
    """Review 2: a firmware stop processed while the lock was being waited for: no EMIT."""
    b = Board()
    s = _session(tmp_path, b)
    inner = s._emit_lock

    class Hook:
        def __enter__(self):
            inner.acquire()
            b.lv = (0.0, 0.0)  # the board stopped while we waited for the lock
            return self

        def __exit__(self, *exc):
            inner.release()

        def acquire(self, *a, **k):
            return inner.acquire(*a, **k)

        def release(self):
            inner.release()

        def _is_owned(self):
            return inner._is_owned()

    s._emit_lock = Hook()
    _feed(s, ["bright"] * 3)
    assert b.sent == [], b.sent


# --------------------------------------------------------------------------- 4. an unanswered EMIT
def test_an_unanswered_emit_makes_the_levels_unsure_and_is_sent_again_once_later(tmp_path):
    b = Board(answer=False, applies=False)
    notes: list = []
    s = _session(tmp_path, b, notes)
    _feed(s, ["bright"])
    assert b.sent == [(60.0, 60.0)]
    assert s._level_ctl.levels == {"vertical": 60.0, "horizontal": 60.0}  # not taken back
    _feed(s, ["bright"] * 30, t0=0.1, i0=1)  # 3 s of saturated frames: no verdict, no re-send yet
    assert b.sent == [(60.0, 60.0)] and s._level_ctl.levels["vertical"] == 60.0
    assert s._level_after >= 30 or s._level_unsure is not None  # no capture from those frames
    b.answer = b.applies = True
    _feed(s, ["good"] * 40, t0=3.1, i0=31)  # the back-off ends: sent once more
    assert b.sent == [(60.0, 60.0), (60.0, 60.0)], b.sent
    assert s._level_unsure is None
    assert not [m for lv, m in notes if lv == "warn"]


def test_the_session_sends_quietly_and_devices_can_be_quiet():
    from ohs.server.calibration import CalibrationManager
    from ohs.server.devices import DeviceManager as Devices

    calls = []
    dev = SimpleNamespace(source="camera", has_pico=True,
                          emitters_to=lambda lv, only=None, quiet=False: calls.append(quiet) or True,
                          emitter_levels=lambda: None)
    em = SimpleNamespace(auto_level=True)
    mgr = SimpleNamespace(st=SimpleNamespace(devices=dev, cfg=SimpleNamespace(emitters=em)),
                          _levels=lambda kind: (100.0, 100.0, 0.0))
    set_levels, ceiling, board = CalibrationManager._auto_level(mgr, "lasers", "camera")
    set_levels({"vertical": 60.0, "horizontal": 60.0})
    assert calls == [True] and ceiling == CEIL and board() is None

    told = []

    def fail(*a, **k):
        raise TimeoutError("no reply to EMIT within 0.50 s")

    d = Devices.__new__(Devices)
    d._conn = SimpleNamespace(pico=SimpleNamespace(connected=True, set_emitters=fail))
    d._notify = lambda lv, m: told.append(m)
    d._on_change = lambda: None
    assert d.emitters_to((60.0, 60.0, 0.0), quiet=True) is False and told == []
    assert d.emitters_to((60.0, 60.0, 0.0)) is False and len(told) == 1  # today's behaviour by default


# --------------------------------------------------------------------------- 5. / 6. faults
def test_a_fault_in_the_brightness_code_does_not_stop_the_live_frames(tmp_path):
    b = Board()
    notes: list = []
    s = _session(tmp_path, b, notes)

    def boom(d, state):
        raise RuntimeError("injected")

    s._auto_level = boom
    s._after(SimpleNamespace(index=1, t_host=0.0), _det(1, 0.0, board=False))
    assert [m for k, m in notes if k == "live" and m["type"] == "calib"]


def test_a_fault_in_the_measurement_keeps_the_first_tasks_sentences(monkeypatch):
    import cv2

    from ohs.calib.board import CharucoSpec
    from ohs.sim.nominal import nominal_calibration

    def boom(*a, **k):
        raise RuntimeError("injected")

    monkeypatch.setattr(g.BoardDetector, "_exposure", boom)
    img = cv2.imread(str(Path(__file__).parent / "data" / "laser_lines_bright_real.jpg"), cv2.IMREAD_GRAYSCALE)
    det = g.BoardDetector("lasers", CharucoSpec(), nominal_calibration((640, 400)), "letter", names=FOUR)
    d = det.detect(SimpleNamespace(image_size=(640, 400), left=img, right=img, index=0, t_host=0.0))
    assert d.too_wide, d.too_wide
    assert "too wide to measure: too bright or out of focus" in g.line_problems(d)[0]


# --------------------------------------------------------------------------- 7. words
def test_the_raised_notice_claims_no_cause():
    from ohs.server.calibration import _level_notice

    assert _level_notice({"vertical": 40.0, "horizontal": 40.0}, "up") == "Laser brightness raised to 40 % for this step."


def test_the_guide_says_the_brightness_holds_for_the_step():
    text = (Path(__file__).parents[2] / "docs" / "guide" / "setup.md").read_text(encoding="utf-8")
    assert "back at their usual level afterwards" not in text
    assert "holds for the rest of this step" in text


# --------------------------------------------------------------------------- 8. more
def test_a_lost_board_mid_step_holds_the_levels(tmp_path):
    b = Board()
    s = _session(tmp_path, b)
    _feed(s, ["bright"])
    _feed(s, ["bright"] * 100, t0=1.0, i0=10, board=False)  # the board out of view: no measurement
    assert b.sent == [(60.0, 60.0)] and s.laser_level == {"vertical": 60.0, "horizontal": 60.0}
    _feed(s, ["bright"], t0=20.0, i0=200)  # back in view: on as before
    assert b.sent == [(60.0, 60.0), (36.0, 36.0)]


@pytest.mark.slow
def test_one_at_a_time_lights_each_laser_alone_at_the_sessions_level(tmp_path, monkeypatch):
    from test_calib_auto_level import _run_session

    def until(st):
        s = st["requests"].get(st["url"] + "/api/calibration", timeout=30).json()
        st["views"] = s["views"]
        return len(s["views"]) >= 1

    st = _run_session(tmp_path, monkeypatch, gain=4000.0, lasers=4, until=until, timeout=120.0)
    assert st["views"] and st["views"][0]["lit"] == list(FOUR), st["views"]
    level = first_burst = None
    bursts = 0
    for e in st["sp"].emits():
        v = [float(x) for x in e.split()[1:]]
        if len(v) == 3:
            if level is not None and bursts and v[:2] != [0.0, 0.0]:
                assert tuple(v[:2]) == level, (e, level)  # lit again after the burst: the same levels
            level, bursts = (tuple(v[:2]) if v[:2] != [0.0, 0.0] else level), 0
            continue
        on = [(i, x) for i, x in enumerate(v) if i != 2 and x > 0]
        assert len(on) == 1, e  # one laser alone
        i, x = on[0]
        assert x == level[0 if i in (0, 3) else 1] and level[0] < 100.0, (e, level)  # at the session's level
        first_burst = (first_burst or set()) | {level}
        bursts += 1
    view = st["views"][0]
    assert first_burst and (view["laser_level"]["vertical"], view["laser_level"]["horizontal"]) in first_burst


@pytest.mark.slow
def test_solve_and_shutdown_leave_the_lasers_off_after_a_level_change(tmp_path, monkeypatch):
    from test_calib_auto_level import _run_session

    def until(st):
        s = st["requests"].get(st["url"] + "/api/calibration", timeout=30).json()
        return len(s["views"]) >= 3

    def finish(st):
        sp = st["sp"]
        dev, cal = st["studio"].devices, st["studio"].calibration
        real_off = dev.emitters_off
        st["held"] = held = []
        dev.emitters_off = lambda: (held.append(cal.session._emit_lock._is_owned()), real_off())[1]
        n = len(sp.emits())
        r = st["requests"].post(st["url"] + "/api/calibration/solve", timeout=60)
        assert r.status_code == 200, r.text
        t0 = time.monotonic()
        while time.monotonic() - t0 < 30:
            s = st["requests"].get(st["url"] + "/api/calibration", timeout=30).json()
            if s["state"] != "solving":
                break
            time.sleep(0.2)
        after = sp.emits()[n:]
        st["solve_emits"] = after
        st["solve_state"] = s["state"]

    st = _run_session(tmp_path, monkeypatch, gain=4000.0, until=until, finish=finish, cancel=False, timeout=120.0)
    lowered = [e for e in st["sp"].emits() if e not in ("EMIT 0 0 0", "EMIT 100 100 0")]
    assert lowered, st["sp"].emits()
    after = st["solve_emits"]
    assert after and after[0] == "EMIT 0 0 0", after  # the solve switches off first
    assert st["held"] and st["held"][0] is True  # ... holding the session's lock: a level being sent lands before
    if st["solve_state"] == "result":
        assert all(e == "EMIT 0 0 0" for e in after), after  # nothing lit while solving or after it
    assert st["sp"].emits()[-1] == "EMIT 0 0 0"  # the app shut down with the step running: off last
