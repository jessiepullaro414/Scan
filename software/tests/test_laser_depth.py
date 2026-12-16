"""X4r-11 3b: the depth error a laser's fit leaves (:func:`ohs.calib.laser_planes.depth_error_mm`), shown per laser in
the Lasers step's result and while its views are taken (:class:`ohs.server.calib_depth.LiveDepth`, off the camera
loop), and the views each laser needs at each end of the range (``calib_guide.laser_ends``, the hint)."""
from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np

from ohs.calib import laser_planes as lp
from ohs.server import calib_guide as guide
from ohs.server.calib_results import build_result, depth_grade, depth_text
from test_calib_laser_planes_naming import K
from test_laser_fit_check import _obs

SIZE = (1280, 800)


def _planes(n0, d0, tilt_deg: float, shift_mm: float, m: int = 6) -> list:
    """``m`` leave-one-out planes about (n0, d0), each turned by up to ``tilt_deg`` and moved by up to ``shift_mm``."""
    rng = np.random.default_rng(3)
    out = []
    for _ in range(m):
        ax = rng.normal(size=3)
        ax -= ax @ n0 * n0
        ax /= np.linalg.norm(ax)
        a = np.radians(tilt_deg) * rng.uniform(-1, 1)
        n = n0 * np.cos(a) + np.cross(ax, n0) * np.sin(a)
        out.append([*n, d0 + shift_mm * rng.uniform(-1, 1)])
    return out


def test_the_depth_error_grows_with_the_planes_spread_and_needs_four_views():
    n0, d0 = np.array([0.995, 0.0, -0.0998]), -30.0  # a vertical sheet 30 mm right of the left camera, leaning in
    assert lp.depth_error_mm(n0, d0, _planes(n0, d0, 0.0, 0.0), K, SIZE, 60.0) < 1e-6
    small = lp.depth_error_mm(n0, d0, _planes(n0, d0, 0.02, 0.05), K, SIZE, 60.0)
    big = lp.depth_error_mm(n0, d0, _planes(n0, d0, 0.1, 0.25), K, SIZE, 60.0)
    assert 0.0 < small < big
    assert lp.depth_error_mm(n0, d0, _planes(n0, d0, 0.1, 0.25, m=3), K, SIZE, 60.0) is None
    # farther: worse (the error grows with the depth)
    assert lp.depth_error_mm(n0, d0, _planes(n0, d0, 0.1, 0.25), K, SIZE, 60.0, z_mm=420.0) > big


def test_words_one_decimal_about_and_the_grade():
    assert depth_text(0.43) == "about 0.4 mm at 300 mm"
    assert depth_text(0.97) == "about 1.0 mm at 300 mm"
    assert depth_text(0.02) == "under 0.1 mm at 300 mm"
    assert depth_text(None) is None
    assert [depth_grade(x) for x in (0.3, 0.5, 0.7, 0.8, 0.81, None)] == ["good", "good", "fair", "fair", "weak", None]


def test_the_result_shows_the_depth_error_for_every_laser_and_warns_over_the_limit():
    camera = (K, SIZE, 60.0)
    planes, rep = lp.fit_laser_planes(_obs(), K, names=("vertical",))
    lp.fit_checks(rep, camera=camera)
    rep["names"] = ["vertical"]
    e = rep["lasers"]["vertical"]
    assert e["depth_error_mm"] is not None and e["depth_error_mm"] < 0.5 and not e["check"]["recommended"]
    r = build_result("lasers", planes, rep)
    row = next(m for m in r["metrics"] if m["label"] == "Vertical laser: depth error")
    assert row["value"].startswith(("about ", "under ")) and row["value"].endswith("at 300 mm (good)") and row["ok"]
    assert not any("Check recommended" in a["text"] for a in r["advice"])
    # the views off by 0.3 mm one way and the other in turn: the fit leaves more than 0.8 mm in depth (this sheet's
    # lever is 30 mm), said once
    planes, rep = lp.fit_laser_planes(_obs({k: 0.3 * (1 if k % 2 else -1) for k in range(7)}), K,
                                      names=("vertical",), ransac_thresh_mm=8.0)
    lp.fit_checks(rep, camera=camera)
    rep["names"] = ["vertical"]
    e = rep["lasers"]["vertical"]
    assert e["depth_error_mm"] > lp.CHECK_DEPTH_MM and "depth" in e["check"]["why"], e
    r = build_result("lasers", planes, rep)
    words = [a["text"] for a in r["advice"] if "Check recommended" in a["text"]]
    assert len(words) == 1 and "its depth may be off by about" in words[0], words
    row = next(m for m in r["metrics"] if m["label"] == "Vertical laser: depth error")
    assert row["value"].endswith("(weak)") and row["ok"] is False


def test_a_short_lever_sheet_keeps_only_its_own_message():
    rep = {"lasers": {"vertical": {"ok": True, "rms_mm": 0.05, "inlier_fraction": 1.0, "views_rejected": [],
                                   "normal": [1.0, 0.0, 0.0], "d": -2.0, "view_planes": [[1.0, 0, 0, -2.0]] * 5,
                                   "sheet": {"measures": "weak"}}}}
    assert lp.fit_checks(rep, camera=(K, SIZE, 60.0)) == []
    assert rep["lasers"]["vertical"]["depth_error_mm"] is None


def _view(z: float, tilt: str | None, region: tuple[int, int], pts: dict) -> SimpleNamespace:
    face = {None: (0.0, 0.0, -1.0), "left": (-0.5, 0.0, -0.87), "up": (0.0, -0.5, -0.87)}[tilt]
    w, h = SIZE
    return SimpleNamespace(distance_mm=z, tilt_deg=0.0 if tilt is None else 30.0, face=np.array(face),
                           center_uv=np.array([(region[0] + 0.5) * w / 3, (region[1] + 0.5) * h / 3]),
                           line_points=dict(pts), lines=None)


NAMES = ("vertical", "horizontal")
BOTH = {"vertical": 40, "horizontal": 40}


def test_two_views_at_each_end_that_differ_and_one_between_per_laser():
    views = [_view(300, None, (1, 1), BOTH), _view(185, None, (1, 1), BOTH), _view(190, None, (1, 1), BOTH)]
    ends = guide.laser_ends(views, NAMES, SIZE)
    assert ends["vertical"] == {"near": 1, "mid": 1, "far": 0}  # the same tilt and place counts once
    d = SimpleNamespace(distance_mm=190.0, names=NAMES, T_cb=None)
    h = guide.next_hint("lasers", d, views, SIZE, (6, 10))
    assert h["text"] == ("Hold the board: about 200 mm (8 in) from the scanner, at another tilt or place than the "
                         "view there")
    views.append(_view(200, "left", (1, 1), {"vertical": 40, "horizontal": 3}))
    h = guide.next_hint("lasers", d, views, SIZE, (6, 10))
    assert h["text"].endswith("with the horizontal laser line on the white margin"), h
    views.append(_view(205, "up", (0, 0), BOTH))
    h = guide.next_hint("lasers", d, views, SIZE, (6, 10))
    assert h["text"] == "Move the board farther away: about 420 mm (16 in) from the scanner" and h["distance"] == "farther"
    views += [_view(385, None, (1, 1), BOTH), _view(400, "left", (2, 2), BOTH)]  # 385 counts as far
    ends = guide.laser_ends(views, NAMES, SIZE)
    assert guide.ends_full(ends) and ends["horizontal"] == {"near": 2, "mid": 1, "far": 2}
    rows = guide.laser_rows(views, NAMES, SIZE, {"vertical": {"depth_mm": 0.43}, "horizontal": {"depth_mm": 1.2}})
    assert [(r["name"], r["near"], r["far"], r["depth_text"], r["depth_grade"]) for r in rows] == [
        ("vertical", 2, 2, "about 0.4 mm at 300 mm", "good"), ("horizontal", 2, 2, "about 1.2 mm at 300 mm", "weak")]
    assert guide.weak_hint(["horizontal"])["text"].startswith("The horizontal laser may measure depth only roughly")


def test_the_live_refit_runs_off_the_camera_loop_and_matches_the_step():
    """The simulator's lasers script: views handed over cost the session nothing; the refit's number comes after
    four views, and its time is logged (the measure for the report)."""
    from ohs.server.calib_depth import LiveDepth
    from ohs.sim.board_camera import SimBoardCamera

    cam = SimBoardCamera("lasers", realtime=False)
    calib = cam.true_calibration
    live = LiveDepth(calib, cam.spec, cam.paper, cam.laser_names)
    try:
        times, handed = [], []
        for k, t in enumerate(cam.dwell_times()[:8]):
            f = cam.frame_at(t, k)
            t0 = time.perf_counter()
            live.add(k, f, None)
            handed.append(time.perf_counter() - t0)
            deadline = time.monotonic() + 60.0
            while live._views_fitted != k + 1:
                assert time.monotonic() < deadline, "no refit"
                time.sleep(0.02)
            times.append(live.last_s)
        res = live.result()
        print("refit s per view count:", [round(x, 3) for x in times], "handover ms max:", 1e3 * max(handed), res)
        assert max(handed) < 0.01
        assert set(res) == set(cam.laser_names)
        assert all(r["depth_mm"] is not None and r["depth_mm"] < 0.5 for r in res.values()), res
        live.remove(7)
        deadline = time.monotonic() + 60.0
        while live._views_fitted != 7:
            assert time.monotonic() < deadline
            time.sleep(0.02)
    finally:
        live.close()


def test_near_views_go_to_200_mm_anywhere_in_the_picture_and_the_four_laser_step_says_how():
    four = ("vertical", "vertical_2", "horizontal", "horizontal_2")
    pts = dict.fromkeys(four, 40)
    views = [_view(300, None, (1, 1), pts)]
    d = SimpleNamespace(distance_mm=300.0, names=four, T_cb=None)
    h = guide.next_hint("lasers", d, views, SIZE, (5, 10))
    assert h["text"] == "Move the board closer: about 200 mm (8 in) from the scanner" and h["region"] is None
    # near views anywhere in the picture, up to 220 mm, count the same
    views += [_view(215, None, (0, 0), pts), _view(195, "left", (2, 2), pts)]
    assert guide.laser_ends(views, four, SIZE)["horizontal"]["near"] == 2
    assert guide.distance_bin("lasers", 219.0) == "near" and guide.distance_bin("lasers", 221.0) == "mid"
    from ohs.server.calibration import guidance

    assert guide.NEAR_FOUR_STEP in guidance("lasers", four) and guide.NEAR_FOUR_STEP not in guidance("lasers", NAMES)


def test_every_step_kind_keeps_its_capture_cooldown(tmp_path):
    """A stored view starts the auto-capture pause (guide.COOLDOWN_S) for every kind of step, not only the lasers'."""
    from ohs.calib.board import CharucoSpec
    from ohs.server.calibration import CalibrationSession

    hub = SimpleNamespace(publish_json=lambda m: None, preview_hz=lambda: 0.0, publish_binary=lambda *a: None)
    for k, kind in enumerate(("stereo", "lasers", "check")):
        s = CalibrationSession(kind=kind, target="device", spec=CharucoSpec(), calib=None, paper="letter", hub=hub,
                               rec_base=tmp_path / kind, source_name="test", settle_frames=1)
        img = np.zeros((40, 64), np.uint8)
        frame = SimpleNamespace(index=7, t_host=100.0, image_size=(64, 40), left=img, right=img,
                                to_sbs=lambda: np.zeros((40, 128), np.uint8))
        d = guide.Detection(kind, 7, 12.5 + k, (64, 40), img, None, np.zeros((6, 2), np.float32), np.arange(6))
        s._store(frame, d, auto=True)
        assert s._t_last_capture == 12.5 + k, kind


def test_the_hint_has_no_dead_end():
    d = SimpleNamespace(distance_mm=300.0, names=NAMES, T_cb=None)
    # ten views, none near: at the upper limit the hint says finish, not "closer" for ever
    views = [_view(z, t, r, BOTH) for z, t, r in zip([300, 420, 415, 300, 410, 300, 425, 300, 400, 300],
                                                      [None, "left", "up", None, "left", "up", None, "left", "up", None],
                                                      [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1), (0, 2), (1, 2), (2, 2), (1, 1)])]
    assert guide.next_hint("lasers", d, views, SIZE, (5, 10))["text"].startswith("Enough views: press")
    # a laser no view shows: the others are asked for first, then it is said once with the way out
    off = {"vertical": 40, "horizontal": 0}
    views = [_view(300, None, (1, 1), off), _view(185, None, (1, 1), off), _view(190, "left", (0, 0), off)]
    assert guide.next_hint("lasers", d, views, SIZE, (5, 10))["text"].startswith("Move the board farther away")
    views += [_view(420, None, (1, 1), off), _view(400, "left", (2, 2), off)]
    h = guide.next_hint("lasers", d, views, SIZE, (5, 10))["text"]
    assert h.startswith("No view shows the horizontal laser line on the white margin") and "without it" in h


def test_the_result_says_why_a_laser_has_no_depth_error():
    from ohs.server.calib_results import _no_depth_words

    e = {"view_planes": None, "per_observation": [{"n_inliers": 40}, {"n_inliers": 30}, {"n_inliers": 0}]}
    assert _no_depth_words(e) == "not enough views to say (2 views kept points on its sheet, need 4)"
    assert _no_depth_words({"view_planes": [[1, 0, 0, 0]] * 5}).startswith("could not be worked out")
    rows = guide.laser_rows([], NAMES, SIZE, {"vertical": {"depth_mm": None, "why": "lever"}})
    assert rows[0]["depth_note"] == guide.DEPTH_NOTES["lever"] and rows[1]["depth_note"] == guide.DEPTH_NOTES["views"]


def test_the_live_refit_retries_a_view_once_and_never_keeps_an_old_number(monkeypatch):
    from ohs.server import calib_depth

    live = calib_depth.LiveDepth.__new__(calib_depth.LiveDepth)
    import threading

    live._lock, live._pending, live._obs, live._keep, live._failed = threading.Lock(), {}, {}, set(), set()
    live._result, live._views_fitted, live._on_result, live._names = {}, 0, None, NAMES
    live._worker = SimpleNamespace(submit=lambda _: None)
    calls = []

    def bad(rows):
        calls.append(rows)
        raise RuntimeError("cannot read")

    live._observe = bad
    live._pending[3] = ["rows"]
    live._keep.add(3)
    live._run()
    assert live._pending == {3: ["rows"]} and 3 not in live._obs  # once more
    live._run()
    assert live._pending == {} and 3 not in live._obs and len(calls) == 2  # then not used
    live._obs[4] = ["obs"]
    live._result = {"vertical": {"depth_mm": 0.3, "views": 5, "why": None}}
    monkeypatch.setattr("ohs.calib.laser_planes.fit_laser_planes", lambda *a, **k: 1 / 0)
    live._run()
    assert all(r["depth_mm"] is None for r in live._result.values())
