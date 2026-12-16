"""The laser step takes views from a hand-held scanner (X4e, 2026-12-13).

The laser solve uses each one-laser frame on its own (its own board pose, its own line), so the
board may drift between the frames of a view; only blur inside one exposure (speed) can hurt.

* each one-laser frame is judged by what it shows: a board pose and the lit laser's line on the
  margin; else the burst waits a few frames for that laser, then refuses naming it;
* the drift against the judged frame may be wide (60 px at 1280 px width); beyond that the view is
  not the one the guide judged, and today's sentence says so;
* the lasers step is steady by speed (4 px in the last 0.25 s); the other steps keep their rule.

The sim tests drive a real :class:`CalibrationSession` without its threads, frame by frame, with
the 4-laser virtual scanner and the real board detector; the burst rules also run on made-up
detections. Blur is not simulated. Review 1 (hh/REVIEW1.md): the speed rule also between burst
frames (F1) and between any two frames of the steadiness window (F2), the switch race and the
burst's own time limit (F4), and the sentence for a frame without a board pose (F5).
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from ohs.server import calib_guide as g

FOUR = ("vertical", "horizontal", "vertical_2", "horizontal_2")
FPS = 10.0
MOVED = "Not captured: the scanner or the board moved while the lasers took turns."  # BRIEF6 7: hand-held
CLOCK = [0.0]  # the session's wall clock in the made-up burst tests


@pytest.fixture(autouse=True)
def _wall_clock(request, monkeypatch):
    """The made-up burst tests: the session's wall clock is the frame time (``_step``); the virtual
    scanner's tests (slow) keep the real clock."""
    if request.node.get_closest_marker("slow") is None:
        from ohs.server import calibration as c

        monkeypatch.setattr(c, "_clock", lambda: CLOCK[0], raising=False)


# --------------------------------------------------------------------------- helpers
def _hub(notes=None):
    return SimpleNamespace(publish_json=lambda m: notes.append(m) if notes is not None else None,
                           preview_hz=lambda: 0.0, publish_binary=lambda *a: None)


def _bare_session(tmp_path, kind="lasers", lights=None, lines=FOUR):
    """A session without threads, camera or detector; ``lights`` records what it lights."""
    from ohs.calib.board import CharucoSpec
    from ohs.server.calibration import CalibrationSession

    light = (lambda names: lights.append(None if names is None else tuple(names))) if lights is not None else None
    return CalibrationSession(kind=kind, target="device", spec=CharucoSpec(), calib=None, paper="letter", hub=_hub(),
                              rec_base=tmp_path, source_name="test", lines=lines if kind == "lasers" else None,
                              light=light, settle_frames=1)


def _det(index: int, t: float, shift: float = 0.0, *, kind: str = "lasers", width: int = 1280, board: bool = True,
         margin: dict | None = None) -> g.Detection:
    """A made-up detection: 20 corners shifted ``shift`` px to the right, a pose, margin points per family."""
    h = width * 5 // 8
    d = g.Detection(kind, index, t, (width, h), np.zeros((8, 8), np.uint8))
    if not board:
        return d
    s = width / 1280.0
    xs, ys = np.meshgrid(np.arange(5) * 60.0 * s + 400 * s, np.arange(4) * 60.0 * s + 250 * s)
    d.corners_l = np.stack([xs.ravel() + shift, ys.ravel()], axis=1).astype(np.float32)
    d.ids_l = np.arange(20, dtype=np.int32)
    if kind == "stereo":
        d.corners_r, d.ids_r = d.corners_l - np.float32([80.0, 0.0]), d.ids_l.copy()
    d.T_cb = np.eye(4)
    d.margin = dict(margin) if margin is not None else {"vertical": 40, "horizontal": 40}
    d.names = FOUR
    d.line_points = dict.fromkeys(FOUR, None)
    return d


def _burst(s, lights, d0):
    """Start a burst for the judged frame 0 (made up); returns it."""
    s._seen_index = 0
    CLOCK[0] = 0.0
    return s._begin_burst(SimpleNamespace(index=0, t_host=0.0), d0, auto=False)


def _step(s, burst, k, d):
    s._seen_index = k
    CLOCK[0] = d.t  # the wall clock runs with the frames
    s._burst_step(burst, SimpleNamespace(index=k, t_host=d.t), d)


WIRED = {"vertical": "vertical", "horizontal": "horizontal", "vertical_2": "vertical", "horizontal_2": "horizontal"}


def _lit_margin(lit, missing=(), wiring=None):
    """Margin points of a frame lit by the channels ``lit`` (None: all, (): none): each lit channel
    draws a line of its ``wiring`` family (default: as named) on the margin, unless ``missing``."""
    wiring = wiring or WIRED
    out = {"vertical": 0, "horizontal": 0}
    for ch in (wiring if lit is None else lit):
        if ch not in missing:
            out[wiring[ch]] += 40
    return out


# --------------------------------------------------------------------------- 1. judged by what it shows
def test_a_one_laser_frame_without_its_line_on_the_margin_is_waited_for_then_refused(tmp_path):
    lights: list = []
    s = _bare_session(tmp_path, lights=lights)
    b = _burst(s, lights, _det(0, 0.0))
    judged = {}
    k = 0
    while not b["done"].is_set() and k < 60:
        k += 1
        lit = lights[-1]
        if k > b["after"]:
            judged[lit] = judged.get(lit, 0) + 1
        _step(s, b, k, _det(k, k / FPS, margin=_lit_margin(lit, missing=("horizontal",))))
    err = b["result"]
    assert b["done"].is_set() and err is not None and getattr(err, "status", None) == 409, err
    assert err.detail == ("Not captured: the laser switched on as horizontal showed no line on the white margin while "
                          "it was lit alone.")
    assert err.hint == "Keep every line on the paper around the pattern until the view is captured."
    assert judged[("vertical",)] == 1 and judged[("horizontal",)] == 6, judged  # until 0.6 s after its switch (at 0.3 s)
    assert lights[-1] is None  # every laser lit again


def test_a_frame_without_the_lit_line_or_the_board_is_waited_for_then_the_next_good_one_kept(tmp_path):
    s, b, lights = _settled(tmp_path)
    _step(s, b, 4, _det(4, 0.4, margin=_lit_margin(("vertical",), missing=("vertical",))))
    _step(s, b, 5, _det(5, 0.5, board=False))  # no pose in this frame
    assert b["i"] == 0 and not b["done"].is_set()
    _step(s, b, 6, _det(6, 0.6, margin=_lit_margin(("vertical",))))
    assert b["i"] == 1 and [n for n, _ in b["got"]] == ["vertical"] and lights[-1] == ()  # every laser off next


def test_the_margin_count_of_a_one_laser_frame_is_its_familys():
    """With one laser of a family of two lit, the family's margin points are all that laser's (the
    per-laser counts need the calibrated planes, which the laser step has not got yet)."""
    from ohs.server.calibration import _lit_points

    d = _det(0, 0.0, margin={"vertical": 33, "horizontal": 0})
    assert _lit_points(d, "vertical_2") == 33 and _lit_points(d, "horizontal_2") == 0
    assert _lit_points(_det(0, 0.0, board=False), "vertical") == 0


# --------------------------------------------------------------------------- 2. drift: wide limit
@pytest.mark.parametrize("width, shift, kept", [(1280, 30.0, True), (1280, 59.0, True), (1280, 70.0, False),
                                                (640, 25.0, True), (640, 35.0, False)])
def test_drift_up_to_the_wide_limit_is_kept_beyond_it_refused_with_todays_sentence(tmp_path, width, shift, kept):
    s, b, lights = _settled(tmp_path, width=width)
    # 1 s later (frames dropped): slow enough for the speed rule, so only the drift is judged
    _step(s, b, 4, _det(4, 1.3, shift, width=width, margin=_lit_margin(("vertical",))))
    if kept:
        assert b["i"] == 1 and not b["done"].is_set(), b["result"]
    else:
        assert b["done"].is_set() and b["result"].detail == MOVED, b["result"]
        assert b["result"].hint == "Hold the scanner and the board still until the view is captured."
        assert lights[-1] is None


# --------------------------------------------------------------------------- 3. steady by speed
def _hold(tracker, px_per_s: float, fps: float, seconds: float, kind: str = "lasers") -> list[float]:
    out = []
    for k in range(int(seconds * fps)):
        t = k / fps
        out.append(tracker.update(_det(k, 100.0 + t, px_per_s * t, kind=kind)))
    return out


def test_a_fast_moving_board_is_never_steady_in_the_lasers_step(tmp_path):
    s = _bare_session(tmp_path)
    for fps in (60.0, 30.0, 10.0):  # 150 px a second (BRIEF4: the limit is 96 px a second): 2.5 px a frame at 60 fps
        s._steady.reset()
        assert max(_hold(s._steady, 150.0, fps, 3.0)) < 1.0, fps


def test_a_slow_hand_is_steady_in_the_lasers_step(tmp_path):
    s = _bare_session(tmp_path)
    for fps in (30.0, 10.0):  # 12 px a second: 3 px in 0.25 s (1.2 px a frame at 10 fps)
        s._steady.reset()
        got = _hold(s._steady, 12.0, fps, 1.0)
        assert got[-1] == 1.0 and got.index(1.0) <= int(0.4 * fps), (fps, got)


@pytest.mark.parametrize("kind", ["stereo", "check"])
def test_the_stereo_and_check_steps_keep_their_steadiness(tmp_path, kind):
    s = _bare_session(tmp_path, kind=kind)
    assert type(s._steady) is g.SteadyTracker
    assert (s._steady.hold_s, s._steady.max_px) == (g.STEADY_S, g.STEADY_PX) == (0.5, 1.0)
    for px_per_s, fps in ((5.0, 10.0), (12.0, 10.0), (20.0, 30.0), (40.0, 30.0)):
        s._steady.reset()
        ref = g.SteadyTracker()
        assert _hold(s._steady, px_per_s, fps, 2.0, kind) == _hold(ref, px_per_s, fps, 2.0, kind)
    s._steady.reset()
    assert _hold(s._steady, 5.0, 10.0, 1.0, kind)[-1] == 1.0  # 0.5 px a frame
    s._steady.reset()
    assert max(_hold(s._steady, 12.0, 10.0, 2.0, kind)) == 0.0  # 1.2 px a frame


# --------------------------------------------------------------------------- review 1 (hh/REVIEW1.md)
FAST = "Not captured: the scanner or the board moved too fast while the lasers took turns."
NO_BOARD = "Not captured: the board was not found while the lasers took turns."
SLOW = "Not captured: the pictures came too slowly while the lasers took turns."


def _track(tracker, shifts, fps, *, times=None, boards=None) -> list[float]:
    out = []
    for k, sh in enumerate(shifts):
        t = times[k] if times is not None else k / fps
        out.append(tracker.update(_det(k, 100.0 + t, sh, board=True if boards is None else boards[k])))
    return out


def test_f2_a_board_jumping_30_px_every_frame_is_never_steady():
    """The reviewer's oscillation (hh/review/osc.py) at BRIEF4's limit: 30 px back and forth every frame
    (1800 px a second at 60 fps, 450 at 15 fps) while the window's end points stay close."""
    for fps in (60.0, 30.0, 15.0):
        got = _track(g.SpeedSteadyTracker(), [30.0 * (k % 2) for k in range(int(2 * fps))], fps)
        assert max(got) < 1.0, (fps, max(got))


def test_f2_a_small_tremor_is_steady():
    """A 10 Hz tremor of 0.3 px amplitude (0.6 px from side to side) counts as steady at 30 and 15 fps."""
    for fps in (30.0, 15.0):
        got = _track(g.SpeedSteadyTracker(), [0.3 * np.sin(2 * np.pi * 10.0 * k / fps) for k in range(int(fps))], fps)
        assert got[-1] == 1.0, (fps, got)


def test_f2_dropped_frames_keep_the_speed_rule():
    """30 fps with frames dropped (gaps of 0.1 to 0.3 s): a slow hand stays steady, a fast one never is."""
    times = [0.0]
    for k in range(1, 40):
        times.append(times[-1] + (0.3 if k % 5 == 0 else 0.1 if k % 3 == 0 else 1 / 30))
    slow = _track(g.SpeedSteadyTracker(), [8.0 * t for t in times], 30.0, times=times)
    fast = _track(g.SpeedSteadyTracker(), [150.0 * t for t in times], 30.0, times=times)
    assert slow[-1] == 1.0 and max(fast) < 1.0, (slow, fast)


def test_f2_a_frame_without_the_board_in_the_window_starts_the_hold_again():
    boards = [True] * 15 + [False] + [True] * 15
    got = _track(g.SpeedSteadyTracker(), [0.0] * 31, 30.0, boards=boards)
    assert got[14] == 1.0 and got[15] == 0.0 and got[16] < 0.2 and got[-1] == 1.0, got


def _settled(tmp_path, width=1280):
    """A burst with the vertical channel lit at 0.2 s (frame 2 showed no line with every laser off),
    frame 3 waited for (both families): its frame from frame 4 on."""
    lights: list = []
    s = _bare_session(tmp_path, lights=lights)
    b = _burst(s, lights, _det(0, 0.0, width=width))
    _step(s, b, 1, _det(1, 0.1, width=width))  # every laser still shows: not dark yet
    _step(s, b, 2, _det(2, 0.2, width=width, margin=_lit_margin(())))  # no line on the margin: the vertical one on
    _step(s, b, 3, _det(3, 0.3, width=width))  # both families: from before the switch, waited for
    assert lights == [(), ("vertical",)] and b.get("phase") == "lit", lights
    return s, b, lights


def test_f1_a_jerk_between_two_burst_frames_is_waited_for_then_the_next_steady_frame_kept(tmp_path):
    s, b, lights = _settled(tmp_path)
    good = _lit_margin(("vertical",))
    _step(s, b, 4, _det(4, 0.4, 50.0, margin=good))  # 50 px in 0.1 s: within the drift, far too fast
    assert b["i"] == 0 and not b["done"].is_set()
    _step(s, b, 5, _det(5, 0.5, 50.5, margin=good))  # steady again (0.5 px in 0.1 s)
    assert b["i"] == 1 and [n for n, _ in b["got"]] == ["vertical"]


def test_f1_a_board_moving_too_fast_all_burst_long_is_refused_with_its_sentence(tmp_path):
    s, b, lights = _settled(tmp_path)
    good = _lit_margin(("vertical",))
    for k in range(4, 22):
        if b["done"].is_set():
            break
        _step(s, b, k, _det(k, k / FPS, 20.0 * ((k + 1) % 2), margin=good))  # 20 px back and forth every 0.1 s
    assert b["done"].is_set() and b["result"].detail == FAST, b["result"]
    assert b["result"].hint == "Hold steady for a moment until the view is captured."
    assert k == 9 and lights[-1] is None  # waited 0.6 s after the switch at 0.2 s (frames 4 to 8)


def test_f5_frames_with_corners_but_no_pose_say_the_board_was_not_found(tmp_path):
    s, b, lights = _settled(tmp_path)
    for k in range(4, 10):
        d = _det(k, k / FPS, margin=_lit_margin(("vertical",)))
        d.T_cb = None  # corners, but no pose
        _step(s, b, k, d)
    assert b["done"].is_set() and b["result"].detail == NO_BOARD, b["result"]
    assert b["result"].hint == "Keep the whole board in view until the view is captured."
    s, b, lights = _settled(tmp_path / "2")
    for k in range(4, 10):
        _step(s, b, k, _det(k, k / FPS, board=False))  # no corners at all
    assert b["done"].is_set() and b["result"].detail == NO_BOARD, b["result"]


def test_f4_a_frame_before_the_first_switch_is_not_kept(tmp_path):
    """Between ``self._burst = burst`` and the end of the first switch every laser is still lit: a
    frame processed then is not the first laser's frame."""
    lights: list = []
    s = _bare_session(tmp_path)
    seen = []

    def light(names):
        if s._burst is not None and not seen:  # the frame thread gets a frame while the lasers are switched
            seen.append(1)
            _step(s, s._burst, 5, _det(5, 0.5, margin={"vertical": 40, "horizontal": 40}))
        lights.append(None if names is None else tuple(names))

    s._light = light
    b = _burst(s, lights, _det(0, 0.0))
    assert seen and b["got"] == [] and b["i"] == 0 and b["phase"] == "dark" and lights == [()], (b["got"], lights)


def _drive(s, b, lights, k0=0, t0=0.0, wiring=None, missing=(), n=60, stale_off=False):
    """Frames every 0.1 s from ``k0 + 1`` on, each showing what the lit channels draw (``_lit_margin``),
    until the burst ends; ``stale_off``: with every laser off the frames still show the last channel."""
    k = k0
    last = None
    while not b["done"].is_set() and k < k0 + n:
        k += 1
        lit = lights[-1]
        if lit:
            last = lit
        shown = last if (stale_off and lit == () and last) else lit
        _step(s, b, k, _det(k, t0 + (k - k0) / FPS, margin=_lit_margin(shown, missing, wiring)))
    return k


def test_f4_a_burst_ended_while_a_laser_is_switched_on_leaves_every_laser_lit(tmp_path):
    from ohs.server.protocol import ApiError

    lights: list = []
    s = _bare_session(tmp_path)

    def light(names):
        names = None if names is None else tuple(names)
        b = s._burst
        if names == ("horizontal",) and b is not None and not b["done"].is_set():
            # the manual capture's wait ends the burst between the frame thread's check and this light call
            s._end_burst(b, ApiError(409, "Not captured: the camera sent no pictures while the lasers took turns.",
                                     "Check the camera, then capture again."))
        lights.append(names)

    s._light = light
    b = _burst(s, lights, _det(0, 0.0))
    _drive(s, b, lights)
    assert b["done"].is_set() and ("horizontal",) in lights and lights[-1] is None, lights


def test_f4_a_burst_ends_with_its_reason_before_the_manual_wait_runs_out(tmp_path):
    from ohs.server import calibration as c

    # the worst case at 0.3 s a processed frame would take 4 x (3 + 6) x 0.3 = 10.8 s: the burst's own limit is shorter
    assert c.BURST_DEADLINE_S <= c.BURST_TIMEOUT_S - 1.0
    s, b, lights = _settled(tmp_path)
    _step(s, b, 4, _det(4, 0.4, margin=_lit_margin(("vertical",), missing=("vertical",))))
    b["deadline"] = 0.0  # the time is up
    _step(s, b, 5, _det(5, 0.5, margin=_lit_margin(("vertical",), missing=("vertical",))))
    assert b["done"].is_set() and "switched on as vertical showed no line" in b["result"].detail, b["result"]
    assert lights[-1] is None
    lights = []
    s = _bare_session(tmp_path / "2", lights=lights)
    b = _burst(s, lights, _det(0, 0.0))
    _step(s, b, 1, _det(1, 0.1, margin=_lit_margin(())))  # dark at once: the vertical one on
    b["deadline"] = 0.0  # nothing wrong with the frames, they only came too slowly
    _step(s, b, 2, _det(2, 0.2, margin=_lit_margin(("vertical",))))
    assert b["done"].is_set() and b["result"].detail == SLOW, b["result"]


# --------------------------------------------------------------------------- BRIEF4 (first real-scanner try)
def _auto_burst(s, t0):
    s._seen_index = int(t0 * 100)
    CLOCK[0] = t0
    return s._begin_burst(SimpleNamespace(index=s._seen_index, t_host=t0), _det(s._seen_index, t0), auto=True)


def _refuse_line(s, b, t0):
    """Frames every 0.1 s with the lit line off the margin until the burst ends."""
    k = s._seen_index
    for j in range(1, 30):
        if b["done"].is_set():
            break
        lit = (b["names"][b["i"]],)
        _step(s, b, k + j, _det(k + j, t0 + j / FPS, margin=_lit_margin(lit, missing=lit)))
    assert b["done"].is_set()


LINE_V = "Not captured: the laser switched on as vertical showed no line on the white margin while it was lit alone."


def test_b4_1_a_refused_automatic_burst_is_logged_and_told_at_most_every_few_seconds(tmp_path, caplog):
    import logging

    notes: list = []
    lights: list = []
    s = _bare_session(tmp_path, lights=lights)
    s._notify = lambda level, msg: notes.append((level, msg))
    with caplog.at_level(logging.INFO, logger="ohs.server.calibration"):
        b = _auto_burst(s, 10.0)
        _refuse_line(s, b, 10.0)
        b = _auto_burst(s, 12.0)  # 2 s later: refused again, not told again
        _refuse_line(s, b, 12.0)
        b = _auto_burst(s, 20.0)  # 10 s later: told again
        _refuse_line(s, b, 20.0)
    said = [m for _, m in notes if "showed no line on the white margin" in m]
    assert len(said) == 2 and all(lv == "warn" for lv, _ in notes), notes
    assert said[0] == LINE_V + " Keep every line on the paper around the pattern until the view is captured."
    lines = [r.getMessage() for r in caplog.records if "laser burst refused" in r.getMessage()]
    assert len(lines) == 3, lines
    assert "laser=vertical" in lines[0] and "reason=line" in lines[0] and "frames=" in lines[0] and " ms" in lines[0]
    assert "vertical=0" in lines[0] and "horizontal=0" in lines[0] and "drift=" in lines[0] and "speed=" in lines[0]


def test_b4_1_a_refused_manual_burst_is_logged_but_not_told_twice(tmp_path, caplog):
    import logging

    notes: list = []
    s, b, lights = _settled(tmp_path)
    s._notify = lambda level, msg: notes.append((level, msg))
    with caplog.at_level(logging.INFO, logger="ohs.server.calibration"):
        for k in range(4, 11):
            _step(s, b, k, _det(k, k / FPS, board=False))
    assert b["done"].is_set() and b["result"].detail == NO_BOARD
    assert notes == []  # the manual capture's 409 says it
    assert any("laser burst refused" in r.getMessage() and "reason=board" in r.getMessage() for r in caplog.records)


def test_b4_2_a_hand_at_60_px_a_second_and_corner_noise_at_60_fps_are_steady(tmp_path):
    s = _bare_session(tmp_path)
    got = _hold(s._steady, 60.0, 60.0, 1.0)  # 15 px in 0.25 s, 1 px a frame
    assert got[-1] == 1.0, got
    s._steady.reset()  # still, with 1.2 px of corner noise from frame to frame at 60 fps
    got = _track(s._steady, [0.6 * (-1) ** k for k in range(60)], 60.0)
    assert got[-1] == 1.0, got
    assert (g.LASER_STEADY_PX, g.LASER_STEADY_S, g.SPEED_FLOOR_PX) == (24.0, 0.25, 1.5)


def test_b4_2_the_burst_takes_a_frame_at_60_px_a_second(tmp_path):
    s, b, lights = _settled(tmp_path)
    _step(s, b, 4, _det(4, 0.4, 6.0, margin=_lit_margin(("vertical",))))  # 6 px in 0.1 s
    assert b["i"] == 1, b["result"]


def test_b4_3_the_wait_is_by_time_not_by_frames(tmp_path):
    """At 60 fps the lit line may take 0.3 s to show (18 frames): still within the 0.6 s wait."""
    s, b, lights = _settled(tmp_path)
    missing = _lit_margin(("vertical",), missing=("vertical",))
    k, t = 3, 0.3
    while t < 0.5:
        k, t = k + 1, t + 1 / 60
        _step(s, b, k, _det(k, t, margin=missing))
    assert not b["done"].is_set(), b["result"]
    _step(s, b, k + 1, _det(k + 1, t + 1 / 60, margin=_lit_margin(("vertical",))))
    assert b["i"] == 1, b["result"]


STALE = "Not captured: the pictures still showed the lasers from before each switch while the lasers took turns."


def test_b4_4_a_stale_frame_is_not_kept(tmp_path):
    """A frame showing both families was lit before the switch: waited for, then the next clean frame
    is kept; stale until the time runs out has its own sentence (BRIEF5)."""
    s, b, lights = _settled(tmp_path)
    _step(s, b, 4, _det(4, 0.4, margin={"vertical": 40, "horizontal": 40}))  # every laser still lit
    assert b["i"] == 0 and not b["done"].is_set()
    _step(s, b, 5, _det(5, 0.5, margin={"vertical": 40, "horizontal": 14}))  # a few stray points: clean
    assert b["i"] == 1 and lights[-1] == ()
    s, b, lights = _settled(tmp_path / "2")
    for k in range(4, 11):
        _step(s, b, k, _det(k, k / FPS, margin={"vertical": 40, "horizontal": 40}))
    assert b["done"].is_set() and b["result"].detail == STALE, b["result"]
    assert b["result"].hint == "Capture again. If it keeps happening, please report it."


@pytest.mark.parametrize("lines, order", [
    (("vertical", "vertical_2", "horizontal", "horizontal_2"), ["vertical", "horizontal", "vertical_2", "horizontal_2"]),
    (FOUR, list(FOUR)),
    (("vertical", "vertical_2"), ["vertical", "vertical_2"]),  # one family
    # BRIEF6 5: by the channel each name drives (the first of a family in the settings is on v / h)
    (("vertical_2", "vertical", "horizontal", "horizontal_2"), ["vertical_2", "horizontal", "vertical", "horizontal_2"]),
    (("horizontal_b", "vertical", "horizontal_a"), ["vertical", "horizontal_b", "horizontal_a"]),
])
def test_b4_4_the_burst_walks_the_channels_in_channel_order(tmp_path, lines, order):
    lights: list = []
    s = _bare_session(tmp_path, lights=lights, lines=lines)
    b = _burst(s, lights, _det(0, 0.0))
    assert b["names"] == order and lights == [()]  # every laser off first


# --------------------------------------------------------------------------- BRIEF5 (lasers wired to other channels)
SWAPPED = {"vertical": "horizontal", "horizontal": "vertical", "vertical_2": "vertical", "horizontal_2": "horizontal"}


def _rig(tmp_path, wiring, notes=None):
    """A manual burst on a fake rig whose channels draw the ``wiring`` families; the stored view's
    one-laser frames (name given, frame index) go to ``stored``."""
    lights: list = []
    stored: list = []
    s = _bare_session(tmp_path, lights=lights)
    if notes is not None:
        s._notify = lambda level, msg: notes.append((level, msg))
    s._store = lambda frame, d, auto, lit=None, **kw: (stored.append([(n, f.index) for n, f in lit or []]), "VIEW")[1]
    b = _burst(s, lights, _det(0, 0.0))
    _drive(s, b, lights, wiring=wiring)
    return s, b, lights, stored


def test_b5_a_rig_wired_as_named_keeps_every_name_and_says_nothing(tmp_path, caplog):
    import logging

    notes: list = []
    with caplog.at_level(logging.INFO, logger="ohs.server.calibration"):
        s, b, lights, stored = _rig(tmp_path, WIRED, notes)
    assert b["result"] == "VIEW", b["result"]
    assert [n for n, _ in stored[0]] == list(FOUR)
    assert lights == [(), ("vertical",), (), ("horizontal",), (), ("vertical_2",), (), ("horizontal_2",), None], lights
    assert notes == [] and not any("wiring" in r.getMessage() for r in caplog.records)


def test_b5_a_frame_is_named_by_what_it_shows_and_the_wiring_is_told_once(tmp_path, caplog):
    import logging

    notes: list = []
    with caplog.at_level(logging.INFO, logger="ohs.server.calibration"):
        s, b, lights, stored = _rig(tmp_path, SWAPPED, notes)
        assert b["result"] == "VIEW", b["result"]
        # channel v drew a horizontal line: the first horizontal channel is "horizontal"; channel h is "vertical"
        assert [n for n, _ in stored[0]] == ["horizontal", "vertical", "vertical_2", "horizontal_2"], stored
        b = _burst(s, lights, _det(100, 0.0))  # a second view: the same names, not told again
        _drive(s, b, lights, k0=100, wiring=SWAPPED)
    assert [n for n, _ in stored[1]] == ["horizontal", "vertical", "vertical_2", "horizontal_2"], stored
    told = [m for lv, m in notes if "wired" in m]
    assert told == ["The lasers are wired in another order than the settings say (switched on alone, the vertical "
                    "laser drew a horizontal line and the horizontal laser drew a vertical line). The laser step "
                    "allows for it. To light each laser by its own name, choose its wire under Settings › Line "
                    "lasers › Wiring."], notes
    table = [r.getMessage() for r in caplog.records if "laser wiring" in r.getMessage()]
    assert len(table) == 1 and (  # BRIEF6 6: once a session (it was written at every stored view)"vertical -> horizontal -> horizontal, horizontal -> vertical -> vertical, "
                                "vertical_2 -> vertical -> vertical_2, horizontal_2 -> horizontal -> horizontal_2") in table[0]


def test_b5_lines_that_do_not_fit_the_settings_are_refused_saying_what_each_laser_drew(tmp_path):
    wiring = {"vertical": "vertical", "horizontal": "vertical", "vertical_2": "vertical", "horizontal_2": "horizontal"}
    s, b, lights, stored = _rig(tmp_path, wiring)
    assert stored == [] and b["done"].is_set() and lights[-1] is None
    assert b["result"].detail == ("Not captured: the laser lines do not fit the settings (2 vertical and 2 horizontal): "
                                  "switched on alone, the vertical laser drew a vertical line, the horizontal laser drew "
                                  "a vertical line and the second vertical laser drew a vertical line."), b["result"]
    assert b["result"].hint == "Check Line lasers in Settings and how the lasers are wired, then capture again."


def test_b5_frames_still_showing_the_last_laser_after_every_laser_went_off_are_not_kept(tmp_path):
    """With the alternation gone, a frame lit by the previous channel could show the next channel's
    family; every laser goes off between two channels and the next is lit only after a frame with no
    line: a camera that keeps showing the last laser refuses with the stale sentence."""
    lights: list = []
    stored: list = []
    s = _bare_session(tmp_path, lights=lights)
    s._store = lambda frame, d, auto, lit=None, **kw: (stored.append(lit), "VIEW")[1]
    b = _burst(s, lights, _det(0, 0.0))
    _drive(s, b, lights, stale_off=True)
    assert b["done"].is_set() and b["result"].detail == STALE, b["result"]
    assert stored == [] and ("horizontal",) not in lights and lights[-1] is None, lights


def test_b5_every_burst_sentence_says_not_captured_once():
    """The API's capture refusals carry "Not captured:" once (the app's capture panel puts it in front
    again: the doubled words need the UI, see the report)."""
    from ohs.server import calibration as c

    errs = [c._burst_moved(), c._burst_misfit(FOUR, [("vertical", "vertical")] * 3)]
    errs += [c._burst_refusal(w, "vertical") for w in ("board", "fast", "line", "stale", None)]
    for e in errs:
        assert e.detail.startswith("Not captured: ") and e.detail.count("Not captured") == 1, e.detail


# --------------------------------------------------------------------------- the virtual scanner, hand-held
def _sway_camera(sway):
    """The 4-laser virtual scanner; the board drifts ``sway(seconds into the dwell)`` px to the right."""
    from ohs.sim.board_camera import SimBoardCamera

    class SwayCamera(SimBoardCamera):
        def _script_pose(self, s):
            T, phase = super()._script_pose(s)
            px = float(sway(s % (self.dwell_s + self.move_s)))
            if px:
                T = T.copy()
                T[0, 3] += px * T[2, 3] / float(self.true_calibration.stereo.K1[0, 0])
            return T, phase

    return SwayCamera("lasers", realtime=False, lasers=4, fps=FPS, dwell_s=8.0, move_s=1.0)


def _sim_session(tmp_path, cam):
    from ohs.server.calibration import CalibrationSession
    from ohs.types import ScannerCalibration

    calib = ScannerCalibration(cam.true_calibration.stereo, {}, None)
    lights: list = []

    def light(names):
        lights.append(None if names is None else tuple(names))
        cam.light(names)

    s = CalibrationSession(kind="lasers", target="device", spec=cam.spec, calib=calib, paper="letter", hub=_hub(),
                           rec_base=tmp_path, source_name="test", lines=FOUR, light=light, settle_frames=1)
    s._det = g.BoardDetector("lasers", cam.spec, calib, "letter", names=FOUR)
    ends: list = []
    real_end = s._end_burst
    s._end_burst = lambda b, e: (ends.append(e), real_end(b, e))[1]
    return s, lights, ends


def _capture(s, cam, ends, poses, max_frames=40):
    """Frames of each dwell pose through the session until it took a view of it (or ``max_frames``)."""
    seg = cam.dwell_s + cam.move_s
    k = 0
    for i in poses:
        n0 = len(s.views)
        for j in range(max_frames):
            k += 1
            s._seen_index = k
            frame = cam.frame_at(i * seg + j / FPS, k)
            s._after(frame, s._det.detect(frame))
            if len(s.views) > n0 and s._burst is None:
                break
    return s.views


def _wander(t: float) -> float:
    """Still for 0.4 s, then 8 px a second to the right (a slow wander of the hand)."""
    return max(0.0, t - 0.4) * 8.0


def _sway(t: float) -> float:
    """A hand's slow sway: 8 px from side to side over a second (4 px amplitude, 2 s period)."""
    return 4.0 * np.sin(np.pi * t)


@pytest.mark.slow
def test_a_board_wandering_while_the_lasers_take_turns_is_captured(tmp_path, caplog):
    import logging

    cam = _sway_camera(_wander)
    s, lights, ends = _sim_session(tmp_path, cam)
    with caplog.at_level(logging.INFO, logger="ohs.server.calibration"):
        views = _capture(s, cam, ends, [0])
    assert [getattr(e, "detail", e) for e in ends] == [None], ends  # before: the board moved while ...
    stored = [r.getMessage() for r in caplog.records if "laser burst view" in r.getMessage()]
    assert len(stored) == 1 and "frames=" in stored[0] and " ms" in stored[0], stored  # BRIEF4 1: a line per view
    assert len(views) == 1 and [laser for _, _, _, laser in views[0].lit] == list(FOUR)
    assert lights[-1] is None and [x for x in lights if x][:4] == [(n,) for n in FOUR]
    t_view = views[0].t_host - cam.t0
    t_last = max(t for _, t, _, _ in views[0].lit) - cam.t0
    assert _wander(t_last) - _wander(t_view) >= 3.0, (t_view, t_last)  # it did drift past the old 2 px


@pytest.mark.slow
def test_a_swaying_hand_is_steady_enough_and_captured(tmp_path):
    cam = _sway_camera(_sway)
    s, lights, ends = _sim_session(tmp_path, cam)
    views = _capture(s, cam, ends, [0])
    assert len(views) == 1 and [laser for _, _, _, laser in views[0].lit] == list(FOUR), ends


@pytest.mark.slow
def test_planes_from_swaying_views_are_as_good_as_from_still_views(tmp_path):
    from ohs.app.calib_flow import lasers_from_recording
    from ohs.types import ScannerCalibration
    from test_e2e_calibration import metrics, plane_errors

    out = {}
    for name, sway in (("still", lambda t: 0.0), ("sway", _sway)):
        cam = _sway_camera(sway)
        s, _, ends = _sim_session(tmp_path / name, cam)
        poses = list(range(len(cam.dwell_times())))
        views = _capture(s, cam, ends, poses)
        assert len(views) >= len(poses) - 1, (name, len(views), [getattr(e, "detail", e) for e in ends])
        true = cam.true_calibration
        planes, rep = lasers_from_recording(s.recording, ScannerCalibration(true.stereo, {}, None), cam.spec,
                                            paper="letter", names=FOUR)
        assert rep["ok"] and set(planes) == set(FOUR), {n: e.get("reason") for n, e in rep["lasers"].items()}
        err = plane_errors(planes, true.lasers)
        out[name] = err
        metrics(f"handheld_lasers4_{name}", views=len(views),
                **{f"{n}_{k}": v for n, e in err.items() for k, v in e.items()})
        for laser, e in err.items():
            # the tolerance of test_sim_board_camera's laser tests
            assert e["angle_deg"] < 0.1 and e["point_err_median_mm"] < 0.1 and e["point_err_max_mm"] < 0.5, (name, laser, e)
    print("HANDHELD_ACCURACY", {n: {laser: {k: round(v, 4) for k, v in e.items()} for laser, e in err.items()}
                                for n, err in out.items()})


# --------------------------------------------------------------------------- BRIEF6 (after the first real success)
def test_b6_2_a_burst_whose_frames_stop_ends_by_its_deadline_and_lights_every_laser(tmp_path, monkeypatch):
    """Frames stop while the lasers take turns: the processing thread, waiting for a frame, ends the
    burst at its deadline with its reason and every laser is lit again."""
    import threading

    lights: list = []
    s = _bare_session(tmp_path, lights=lights)
    b = _burst(s, lights, _det(0, 0.0))
    _step(s, b, 1, _det(1, 0.1, margin=_lit_margin(())))  # every laser off seen: the vertical one on alone
    assert lights[-1] == ("vertical",) and not b["done"].is_set()
    monkeypatch.setattr(g, "BoardDetector", lambda *a, **kw: SimpleNamespace(detect=lambda f: None))
    CLOCK[0] = b["deadline"] + 0.1  # no frame comes any more
    t = threading.Thread(target=s._run, daemon=True)
    t.start()
    try:
        assert b["done"].wait(3.0), "the burst waited for a frame that never came"
    finally:
        s._stop.set()
        t.join(3.0)
    assert b["result"].detail == SLOW and lights[-1] is None, (b["result"], lights)


def test_b6_3_the_switch_holds_the_emitters_and_ends_a_burst_whose_step_moved_on(tmp_path):
    """The manager switches the emitters off holding the session's emit lock: the switch lights a
    channel under it, and ends the burst when the step left capturing during its light call."""
    import threading

    lights: list = []
    probes: list = []
    s = _bare_session(tmp_path)

    def light(names):
        names = None if names is None else tuple(names)
        if names:
            got: list = []

            def probe():
                ok = s._emit_lock.acquire(timeout=0.05)
                got.append(ok)
                if ok:
                    s._emit_lock.release()

            th = threading.Thread(target=probe)
            th.start()
            th.join(2.0)
            probes.append(got[0])
        if names == ("horizontal",):
            s.state = "solving"  # the solve began while this channel was switched on
        lights.append(names)

    s._light = light
    b = _burst(s, lights, _det(0, 0.0))
    _drive(s, b, lights, n=3)  # off, vertical, off: the horizontal channel is lit after the third frame
    assert probes and not any(probes), probes  # nobody could switch the emitters during a light call
    assert b["done"].is_set() and "moved on" in b["result"].detail, b["result"]
    assert lights[-1] == ("horizontal",)  # not capturing: the manager's off comes after it, nothing lit again here


def _probing_light(s, lights, probes):
    """A light function that records, per call, whether another thread could take the emit lock."""
    import threading

    def light(names):
        got: list = []

        def probe():
            ok = s._emit_lock.acquire(timeout=0.05)
            got.append(ok)
            if ok:
                s._emit_lock.release()

        th = threading.Thread(target=probe)
        th.start()
        th.join(2.0)
        probes.append((None if names is None else tuple(names), got[0]))
        lights.append(None if names is None else tuple(names))

    return light


def test_b6r_1_every_relight_holds_the_emit_lock(tmp_path):
    """Review: the relight at the end of a burst runs under the emit lock (as the switches do), so a
    solve that holds it, leaves capturing and switches the emitters off cannot be followed by it."""
    for case in ("refused", "manual wait", "stored"):
        lights: list = []
        probes: list = []
        s = _bare_session(tmp_path / case.replace(" ", "_"))
        s._light = _probing_light(s, lights, probes)
        s._store = lambda frame, d, auto, lit=None, **kw: "VIEW"
        b = _burst(s, lights, _det(0, 0.0))
        if case == "refused":
            _refuse_line(s, b, 0.0)
        elif case == "manual wait":
            _step(s, b, 1, _det(1, 0.1, margin=_lit_margin(())))
            s._end_burst(b, c_error())  # the manual capture's wait ran out, on its own thread
        else:
            _drive(s, b, lights)
        assert b["done"].is_set() and lights[-1] is None, (case, lights)
        assert not any(free for _, free in probes), (case, probes)


def test_b6r_1_a_relight_after_the_step_left_capturing_lights_nothing(tmp_path):
    lights: list = []
    s = _bare_session(tmp_path, lights=lights)
    b = _burst(s, lights, _det(0, 0.0))
    _step(s, b, 1, _det(1, 0.1, margin=_lit_margin(())))
    with s._emit_lock:  # the solve: under the lock it leaves capturing (and switches the emitters off)
        s.state = "solving"
    s._end_burst(b, c_error())
    assert lights == [(), ("vertical",)], lights


def c_error():
    from ohs.server.protocol import ApiError

    return ApiError(409, "Not captured: the camera sent no pictures while the lasers took turns.", "Check the camera.")


def test_b6r_2_a_burst_ends_by_its_deadline_while_detection_keeps_failing(tmp_path, monkeypatch):
    """Frames keep coming but the board detection raises on each: the deadline still ends the burst."""
    import threading

    lights: list = []
    s = _bare_session(tmp_path, lights=lights)
    s._notify = lambda level, msg: None
    b = _burst(s, lights, _det(0, 0.0))
    _step(s, b, 1, _det(1, 0.1, margin=_lit_margin(())))

    def detect(frame):
        raise RuntimeError("detection failed")

    monkeypatch.setattr(g, "BoardDetector", lambda *a, **kw: SimpleNamespace(detect=detect))
    CLOCK[0] = b["deadline"] + 0.1
    stop = threading.Event()

    def feed():  # a frame every 10 ms: the processing thread's 50 ms wait never runs out
        k = 10
        while not stop.is_set():
            k += 1
            s._slot.put(SimpleNamespace(index=k, t_host=0.0))
            stop.wait(0.01)

    feeder = threading.Thread(target=feed, daemon=True)
    t = threading.Thread(target=s._run, daemon=True)
    feeder.start()
    t.start()
    try:
        assert b["done"].wait(3.0), "the burst waited while every detection failed"
    finally:
        stop.set()
        s._stop.set()
        t.join(3.0)
        feeder.join(3.0)
    assert b["result"].detail == SLOW and lights[-1] is None, (b["result"], lights)


def _view_rig(tmp_path, notes=None):
    """A rig whose stored views count as the session's views."""
    lights: list = []
    stored: list = []
    s = _bare_session(tmp_path, lights=lights)
    if notes is not None:
        s._notify = lambda level, msg: notes.append((level, msg))

    def store(frame, d, auto, lit=None, **kw):
        stored.append([(n, f.index) for n, f in lit or []])
        s.views.append(SimpleNamespace(index=len(s.views)))
        return "VIEW"

    s._store = store
    return s, lights, stored


def test_b6_4_the_channel_table_is_the_same_in_every_view(tmp_path):
    """The first stored view fixes which family each channel draws; a later view where a channel's
    line reads as the other direction is refused (one misread frame cannot swap two names)."""
    s, lights, stored = _view_rig(tmp_path)
    b = _burst(s, lights, _det(0, 0.0))
    _drive(s, b, lights, wiring=WIRED)
    assert b["result"] == "VIEW" and len(stored) == 1
    turned = {"vertical": "vertical", "horizontal": "vertical", "vertical_2": "horizontal", "horizontal_2": "horizontal"}
    b = _burst(s, lights, _det(100, 0.0))
    _drive(s, b, lights, k0=100, wiring=turned)
    assert len(stored) == 1 and b["done"].is_set() and lights[-1] is None, (stored, lights)
    assert b["result"].detail == ("Not captured: a laser line was read as the other direction this time (the horizontal "
                                  "laser drew a vertical line, a horizontal line in the views before)."), b["result"]
    assert b["result"].hint == "Hold the scanner level and capture again."
    b = _burst(s, lights, _det(200, 0.0))  # as before: taken
    _drive(s, b, lights, k0=200, wiring=WIRED)
    assert b["result"] == "VIEW" and len(stored) == 2
    # every view deleted: the next stored view sets the table again
    s.views.clear()
    b = _burst(s, lights, _det(300, 0.0))
    _drive(s, b, lights, k0=300, wiring=turned)
    assert b["result"] == "VIEW" and [n for n, _ in stored[-1]] == ["vertical", "vertical_2", "horizontal",
                                                                     "horizontal_2"], stored


def test_b6_6_the_wiring_line_is_logged_once_and_again_when_it_changes(tmp_path, caplog):
    import logging

    s = _bare_session(tmp_path)
    s._notify = lambda level, msg: None
    other = [("vertical", "horizontal"), ("horizontal", "vertical"), ("vertical_2", "vertical"),
             ("horizontal_2", "horizontal")]
    again = [("vertical", "vertical"), ("horizontal", "horizontal"), ("vertical_2", "horizontal"),
             ("horizontal_2", "vertical")]
    with caplog.at_level(logging.INFO, logger="ohs.server.calibration"):
        for drew in (other, other, other, again, again):
            s._tell_wiring({"drew": drew})
    table = [r.getMessage() for r in caplog.records if "laser wiring" in r.getMessage()]
    assert len(table) == 2 and "vertical_2 -> horizontal -> horizontal" in table[1], table


def test_b6_7_hand_held_words_say_the_scanner_or_the_board():
    from ohs.server import calibration as c

    e = c._burst_moved()
    assert e.detail == MOVED and e.hint == "Hold the scanner and the board still until the view is captured."
    assert c.ONE_AT_A_TIME_TEXT == (" For each view the lasers light up one at a time: hold the scanner and the board "
                                    "still until the view is captured.")
