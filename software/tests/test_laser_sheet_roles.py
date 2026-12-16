"""A laser sheet's role from its calibrated plane, not from its name (X4r-1).

On the owner's scanner the laser leads are on other channels than the build guide says. After a lens is turned a
quarter turn, the channel called "horizontal" throws an upright sheet. Whatever needs "does this line run up and down or
across the picture", "which camera measures it" or "can it measure at all" must come from the plane. A sheet that
passes (almost) through the camera centres cannot measure depth: the laser step says so in plain words, and a scan
leaves it out with a log line and a field in its report.

The planes of the owner's calibration file (2026-12-15) are used as they are: ``OWNER``.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import numpy as np
import pytest

from ohs.types import LaserPlane
from ohs.vision.laser import LaserLines, laser_points, lines_per_family

W, H = 1280, 800
F, B = 720.0, 60.0
K_FULL = np.array([[F, 0, 639.5], [0, F, 399.5], [0, 0, 1.0]])
Z_WALL = 300.0
#: an upright sheet right of the cameras and a level one above them (tests/test_vision_laser.py)
V_SHEET = (np.array([0.9473, 0.0, 0.3205]), -109.8)
H_SHEET = (np.array([0.0, -0.9594, 0.2822]), -71.67)
#: the owner's calibration (C:/Users/Garage/.ohs/calibration.json): f 1080.3 px, baseline 59.66 mm
OWNER_F, OWNER_B = 1080.297, 59.663
OWNER = {
    "vertical": (np.array([0.9326312616322369, 0.1710656038463494, 0.3177034608041687]), -106.87114574593383),
    "horizontal": (np.array([-0.07261985148238025, -0.9972361035896932, 0.015700664569500367]), -4.765902990792756),
    "vertical_2": (np.array([-0.9965230279726477, 0.08320969808978929, 0.004242742513023546]), -22.12750236126604),
    "horizontal_2": (np.array([0.16419629026683832, 0.9510232176668586, 0.26190536023759275]), -73.56530237991858),
}


def _plane(name: str, sheet: tuple[np.ndarray, float]) -> LaserPlane:
    return LaserPlane(name, sheet[0], sheet[1])


def _wall_line(sheet: tuple[np.ndarray, float], upright: bool, K: np.ndarray, cam_x: float = 0.0) -> np.ndarray:
    """Pixels (N, 2) of a sheet's line on a wall square to the cameras at ``Z_WALL``, seen by the camera at
    ``(cam_x, 0, 0)``: one per image row (``upright``) or per column, inside the picture."""
    n, d = sheet
    f, cx, cy = K[0, 0], K[0, 2], K[1, 2]
    if upright:
        v = np.arange(60.0, H - 60.0)
        Y = (v - cy) * Z_WALL / f
        X = -(d + n[1] * Y + n[2] * Z_WALL) / n[0]
        u = f * (X - cam_x) / Z_WALL + cx
    else:
        u = np.arange(60.0, W - 60.0)
        X = (u - cx) * Z_WALL / f + cam_x
        Y = -(d + n[0] * X + n[2] * Z_WALL) / n[1]
        v = f * Y / Z_WALL + cy
    uv = np.stack([u, v], 1)
    return uv[(uv[:, 0] > 5) & (uv[:, 0] < W - 5) & (uv[:, 1] > 5) & (uv[:, 1] < H - 5)]


def _lines(vertical: list[np.ndarray], horizontal: list[np.ndarray]) -> LaserLines:
    """LaserLines of the given lines per picture direction (each line its own segment)."""
    def pack(ls: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        if not ls:
            return np.zeros((0, 2)), np.zeros(0, np.int32)
        return np.vstack(ls), np.concatenate([np.full(len(x), k, np.int32) for k, x in enumerate(ls)])
    v, sv = pack(vertical)
    h, sh = pack(horizontal)
    return LaserLines(v, h, np.full(len(v), 100.0), np.full(len(h), 100.0), sv, sh)


# --------------------------------------------------------------------------- the family is the plane's
def test_laser_points_take_a_sheets_line_by_its_plane_not_its_name():
    """Both lenses turned: the laser called "vertical" throws a level sheet, the one called "horizontal" an upright
    one. Each plane must be triangulated from the picture's line that runs its way: every point on the wall."""
    planes = {"vertical": _plane("vertical", H_SHEET), "horizontal": _plane("horizontal", V_SHEET)}
    up_l, lv_l = _wall_line(V_SHEET, True, K_FULL), _wall_line(H_SHEET, False, K_FULL)
    up_r, lv_r = _wall_line(V_SHEET, True, K_FULL, B), _wall_line(H_SHEET, False, K_FULL, B)
    out = laser_points(None, None, K_FULL, B, planes, lines_left=_lines([up_l], [lv_l]),
                       lines_right=_lines([up_r], [lv_r]))
    for name, n_line in (("horizontal", len(up_l)), ("vertical", len(lv_l))):
        P = out[name]
        # the level line's first 144 columns (f B / z) have no right-image partner in this picture: 1016 of 1160
        assert len(P) >= 0.85 * n_line, f"{name}: {len(P)} of {n_line} points"
        assert np.all(np.abs(P[:, 2] - Z_WALL) < 0.05), f"{name}: points off the wall by up to " \
                                                        f"{np.max(np.abs(P[:, 2] - Z_WALL)):.1f} mm"


def test_lines_per_family_counts_the_planes_way():
    """Two level sheets, one of them on the channel called "vertical": two lines run across the picture, so the
    extraction must look for two per column (one would lose a line wherever both cross a column)."""
    low = (np.array([0.0, 0.96, 0.28]), -60.0)
    planes = {"vertical": _plane("vertical", H_SHEET), "horizontal": _plane("horizontal", low)}
    assert lines_per_family(planes) == 2
    assert lines_per_family(["vertical", "horizontal"]) == 1  # names alone (no plane yet): as before
    assert lines_per_family({"vertical": _plane("vertical", V_SHEET), "horizontal": _plane("horizontal", H_SHEET)}) == 1


# --------------------------------------------------------------------------- can the sheet measure
def test_the_owners_sheets_measure_as_the_numbers_say():
    from ohs.vision.laser import depth_per_px, measuring_camera, plane_family, sheet_lever_mm, sheet_quality

    K = np.array([[OWNER_F, 0, 664.5], [0, OWNER_F, 376.4], [0, 0, 1.0]])
    planes = {n: _plane(n, s) for n, s in OWNER.items()}
    lever = {n: sheet_lever_mm(p, OWNER_B) for n, p in planes.items()}
    assert lever["horizontal"] == pytest.approx(9.1, abs=0.05)  # 4.8 mm from the left camera, 9.1 from the right
    assert lever["vertical_2"] == pytest.approx(81.6, abs=0.2)  # 22 mm from the left camera: the right one measures
    assert lever["vertical"] == pytest.approx(106.9, abs=0.2) and lever["horizontal_2"] == pytest.approx(73.6, abs=0.2)
    assert measuring_camera(planes["vertical_2"], OWNER_B) == "right"
    assert {n: plane_family(p) for n, p in planes.items()} == {
        "vertical": "vertical", "horizontal": "horizontal", "vertical_2": "vertical", "horizontal_2": "horizontal"}
    dpp = {n: depth_per_px(p, K, OWNER_B) for n, p in planes.items()}
    assert 8.0 < dpp["horizontal"] < 10.5  # the brief: 9.2 mm of depth per pixel at 300 mm
    assert all(0.6 < dpp[n] < 1.3 for n in ("vertical", "vertical_2", "horizontal_2")), dpp
    assert {n: sheet_quality(p, OWNER_B) for n, p in planes.items()} == {
        "vertical": "ok", "horizontal": "cannot", "vertical_2": "ok", "horizontal_2": "ok"}
    # a level sheet 30 mm above the cameras is weak; an upright one is never under half the baseline
    assert sheet_quality(_plane("horizontal", (np.array([0.0, -1.0, 0.0]), -30.0)), OWNER_B) == "weak"
    assert sheet_lever_mm(_plane("vertical", (np.array([1.0, 0.0, 0.0]), -30.0)), 60.0) == pytest.approx(30.0)


def test_pipeline_leaves_out_a_sheet_that_cannot_measure(caplog):
    from ohs.app.pipeline import FramePipeline, PipelineParams
    from ohs.sim.nominal import nominal_calibration
    from ohs.types import ScannerCalibration

    cal = nominal_calibration(lasers=4)
    with FramePipeline(cal, PipelineParams(mode="markers", integrate_depth=False)) as pipe:
        assert sorted(pipe.planes) == ["horizontal", "horizontal_2", "vertical", "vertical_2"]
        assert pipe.planes_left_out == {} and pipe.laser_params.lines_per_family == 2
    lasers = dict(cal.lasers)
    lasers["horizontal"] = _plane("horizontal", OWNER["horizontal"])
    bad = ScannerCalibration(cal.stereo, lasers, cal.imu)
    with caplog.at_level(logging.WARNING, logger="ohs.app.pipeline"):
        with FramePipeline(bad, PipelineParams(mode="markers", integrate_depth=False)) as pipe:
            assert sorted(pipe.planes) == ["horizontal_2", "vertical", "vertical_2"]
            assert sorted(pipe.planes_left_out) == ["horizontal"]
            assert pipe.planes_left_out["horizontal"]["lever_mm"] < 20.0
            # the line is still in the picture: the extraction still looks for two level lines (else, where both
            # cross a column, the second level laser's line could be lost)
            assert pipe.laser_params.lines_per_family == 2
    said = [r.getMessage() for r in caplog.records if "horizontal" in r.getMessage() and "cannot measure" in r.getMessage()]
    assert len(said) == 1, said


# --------------------------------------------------------------------------- the crossings
class _Reader:
    indices = [0]

    def frame(self, pos):
        z = np.zeros((H, W), np.uint8)
        return SimpleNamespace(left=z, right=z)


def _curves(monkeypatch, planes: dict, left: LaserLines, right: LaserLines):
    import ohs.vision.laser as laser
    from ohs.sim.nominal import nominal_calibration
    from ohs.track.curve_ba import frame_curves
    from ohs.types import ScannerCalibration

    cal = nominal_calibration()
    calls = iter([left, right])
    monkeypatch.setattr(laser, "extract_laser_lines", lambda img, p=None: next(calls))
    return frame_curves(_Reader(), ScannerCalibration(cal.stereo, planes, cal.imu), [0])[0]


def test_curves_take_a_sheets_line_by_its_plane(monkeypatch):
    from ohs.sim.nominal import nominal_calibration
    from ohs.vision.rectify import Rectifier

    K = Rectifier(nominal_calibration().stereo, 1.0).K
    planes = {"vertical": _plane("vertical", H_SHEET), "horizontal": _plane("horizontal", V_SHEET)}
    left = _lines([_wall_line(V_SHEET, True, K)], [_wall_line(H_SHEET, False, K)])
    right = _lines([_wall_line(V_SHEET, True, K, B)], [_wall_line(H_SHEET, False, K, B)])
    curves = {name: P for name, P, _ in _curves(monkeypatch, planes, left, right)}
    assert sorted(curves) == ["horizontal", "vertical"]
    for name, P in curves.items():
        assert len(P) > 300 and np.all(np.abs(P[:, 2] - Z_WALL) < 0.05), name


def test_curves_leave_out_a_sheet_that_cannot_measure(monkeypatch):
    from ohs.sim.nominal import nominal_calibration
    from ohs.vision.rectify import Rectifier

    K = Rectifier(nominal_calibration().stereo, 1.0).K
    through = OWNER["horizontal"]
    planes = {"vertical": _plane("vertical", V_SHEET), "horizontal": _plane("horizontal", through)}
    left = _lines([_wall_line(V_SHEET, True, K)], [_wall_line(through, False, K)])
    right = _lines([_wall_line(V_SHEET, True, K, B)], [_wall_line(through, False, K, B)])
    names = [name for name, _, _ in _curves(monkeypatch, planes, left, right)]
    assert names == ["vertical"]


def test_curve_adjustment_reports_a_sheet_left_out(monkeypatch, caplog):
    import ohs.io.recording as recording
    from ohs.sim.nominal import nominal_calibration
    from ohs.track.curve_ba import CurveParams, laser_curve_adjustment
    from ohs.types import ScannerCalibration

    class Reader:
        def __init__(self, path):
            pass

        def ground_truth_poses(self):
            return {}

    import ohs.align.merge  # noqa: F401  (modules that take the reader at import: not with the stand-in below)
    import ohs.app.process  # noqa: F401

    monkeypatch.setattr(recording, "RecordingReader", Reader)
    cal = nominal_calibration()
    traj = [(i, 0.1 * i, True, np.eye(4)) for i in range(3)]
    _, rep = laser_curve_adjustment("unused", cal, traj, params=CurveParams(enabled=False))
    assert "planes_left_out" not in rep  # a sound scanner's report is as before
    bad = ScannerCalibration(cal.stereo, dict(cal.lasers, horizontal=_plane("horizontal", OWNER["horizontal"])), cal.imu)
    with caplog.at_level(logging.WARNING, logger="ohs.track.curve_ba"):
        _, rep = laser_curve_adjustment("unused", bad, traj, params=CurveParams(enabled=False))
    assert sorted(rep["planes_left_out"]) == ["horizontal"]
    assert sum("cannot measure depth" in r.getMessage() for r in caplog.records) == 1

    # X4r-1b item 4: the report's list of sheets left out never stops an adjustment that used to run
    import ohs.track.curve_ba as cba

    def broken(calib):
        raise RuntimeError("no rectifier for this calibration")

    monkeypatch.setattr(cba, "_curve_lasers", broken)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="ohs.track.curve_ba"):
        _, rep = laser_curve_adjustment("unused", bad, traj, params=CurveParams(enabled=False))
    assert rep["reason"] == "off" and "planes_left_out" not in rep
    assert any("sheets left out" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- the laser step says it
def _laser_report(sheets: dict | None) -> tuple[dict, dict]:
    names = list(OWNER)
    planes = {n: _plane(n, s) for n, s in OWNER.items()}
    lasers = {}
    for n in names:
        e = {"ok": True, "n_observations": 8, "n_inliers": 900, "normal_std_deg": 0.01, "d_std_mm": 0.01}
        if sheets is not None:
            e["sheet"] = sheets[n]
        lasers[n] = e
    report = {"names": names, "lasers": lasers, "residuals": {n: {"median_abs_mm": 0.03, "p95_abs_mm": 0.08} for n in names},
              "region_used": dict.fromkeys(names, "margin"), "frames": 8, "frames_with_board": 8, "per_frame": []}
    return planes, report


def _sheet(lever: float, measures: str, line: str = "horizontal") -> dict:
    return {"line": line, "measured_from": "right", "lever_mm": lever, "depth_per_px_mm": 9.07 if lever < 20 else 1.0,
            "measures": measures}


def test_laser_step_fails_a_sheet_that_cannot_measure():
    from ohs.server.calib_results import build_result

    good = {n: _sheet(80.0, "ok", "vertical" if n.startswith("vertical") else "horizontal") for n in OWNER}
    planes, report = _laser_report(good)
    before = build_result("lasers", planes, report)
    assert before["grade"] == "excellent"
    planes, plain = _laser_report(None)  # a report without the new entries reads as before
    assert build_result("lasers", planes, plain)["grade"] == "excellent"
    bad = dict(good, horizontal=_sheet(9.2, "cannot"))
    planes, report = _laser_report(bad)
    r = build_result("lasers", planes, report)
    assert r["grade"] == "poor" and not r["ok"]
    words = " ".join([r["verdict"]] + [a["text"] for a in r["advice"]])
    assert "The horizontal laser's line runs level with the cameras, so it cannot measure depth." in words
    # the lens is the focus: the whole laser turns in its holder (X4r-1b)
    assert ("Loosen its clamp screw, rotate the whole laser (not its lens) a quarter turn in its holder so its line "
            "is upright, tighten the screw, then calibrate the lasers again.") in words
    assert "Turn its lens" not in words
    assert any(m["ok"] is False and "depth" in m["label"] for m in r["metrics"])


def test_laser_step_warns_about_a_weak_sheet():
    from ohs.server.calib_results import build_result

    good = {n: _sheet(80.0, "ok", "vertical" if n.startswith("vertical") else "horizontal") for n in OWNER}
    planes, report = _laser_report(dict(good, horizontal_2=_sheet(31.0, "weak")))
    r = build_result("lasers", planes, report)
    assert r["grade"] == "excellent"  # a warning, not a failure
    assert any("second horizontal laser's line passes only 31 mm from the cameras" in a["text"] for a in r["advice"])


def test_setup_says_a_saved_laser_cannot_measure():
    """The owner's saved calibration showed "All 4 laser lines calibrated": the Setup step says which cannot measure."""
    from ohs.server.setup import lasers_that_cannot_measure
    from ohs.sim.nominal import nominal_calibration
    from ohs.types import ScannerCalibration

    cal = nominal_calibration(lasers=4)
    assert lasers_that_cannot_measure(cal) is None
    bad = ScannerCalibration(cal.stereo, dict(cal.lasers, horizontal=_plane("horizontal", OWNER["horizontal"])), cal.imu)
    assert lasers_that_cannot_measure(bad) == (
        "The horizontal laser cannot measure depth: its line runs level with the cameras. Loosen its clamp screw, "
        "rotate the whole laser (not its lens) a quarter turn in its holder so its line is upright, tighten the screw, "
        "then calibrate the lasers again")
    both = ScannerCalibration(cal.stereo, dict(bad.lasers, horizontal_2=_plane("horizontal_2", OWNER["horizontal"])),
                              cal.imu)
    assert lasers_that_cannot_measure(both) == (
        "The horizontal and the second horizontal lasers cannot measure depth: their lines run level with the cameras. "
        "Loosen their clamp screws, rotate each whole laser (not its lens) a quarter turn in its holder so its line is "
        "upright, tighten the screws, then calibrate the lasers again")


def test_laser_calibration_reports_each_sheets_lever(monkeypatch):
    import ohs.app.calib_flow as flow

    planes = {n: _plane(n, s) for n, s in OWNER.items()}
    K = np.array([[OWNER_F, 0, 664.5], [0, OWNER_F, 376.4], [0, 0, 1.0]])
    rep = {"lasers": {n: {"ok": True} for n in OWNER}, "families": {}, "ok": True}
    monkeypatch.setattr(flow, "laser_observations_from_recording", lambda *a, **k: ([], [], K))
    monkeypatch.setattr(flow, "fit_laser_planes", lambda *a, **k: (dict(planes), rep))
    calib = SimpleNamespace(stereo=SimpleNamespace(baseline=OWNER_B, image_size=(1280, 800)), lasers=None)
    spec = SimpleNamespace(describe=lambda: "board")
    out, report = flow.lasers_from_recording("unused", calib, spec, names=list(OWNER))
    assert sorted(out) == sorted(OWNER)  # the plane is kept: it is what the laser does (the scan leaves it out)
    sheet = {n: report["lasers"][n]["sheet"] for n in OWNER}
    assert sheet["horizontal"]["measures"] == "cannot" and sheet["horizontal"]["lever_mm"] == pytest.approx(9.1, abs=0.05)
    assert sheet["horizontal"]["measured_from"] == "right" and 8.0 < sheet["horizontal"]["depth_per_px_mm"] < 10.5
    assert all(sheet[n]["measures"] == "ok" for n in ("vertical", "vertical_2", "horizontal_2"))


# --------------------------------------------------------------------------- X4r-1 review: M1 and the rest
def _level_line(sheet, K: np.ndarray, size: tuple[int, int], z: float, cam_x: float = 0.0) -> np.ndarray:
    """Pixels (N, 2) of a level sheet's line on a wall square to the cameras at depth ``z``, one per column, seen by
    the camera at ``(cam_x, 0, 0)`` in a picture of ``size`` (w, h)."""
    n, d = sheet
    w, h = size
    f, cx, cy = K[0, 0], K[0, 2], K[1, 2]
    u = np.arange(60.0, w - 60.0)
    X = (u - cx) * z / f + cam_x
    Y = -(d + n[0] * X + n[2] * z) / n[1]
    uv = np.stack([u, f * Y / z + cy], 1)
    return uv[(uv[:, 1] > 5) & (uv[:, 1] < h - 5)]


Z_FAR = 400.0  # the owner's two level lines are 60 px apart there (at about 300 mm they run into each other)


def _owner_four(cal):
    from ohs.types import ScannerCalibration

    return ScannerCalibration(cal.stereo, {n: _plane(n, s) for n, s in OWNER.items()}, cal.imu)


def test_pipeline_puts_no_point_of_a_left_out_line_on_its_partner(monkeypatch):
    """M1. The owner's scanner: "horizontal" (cannot measure) and "horizontal_2" are both level. Each level line's pixels
    must go to its own plane as before; no point of the left-out line may come out on horizontal_2 (there it lands
    at about 280 mm, a ghost), and horizontal_2's own points are those of a run that leaves nothing out."""
    import ohs.app.pipeline as pl
    from ohs.app.pipeline import FramePipeline, PipelineParams
    from ohs.sim.nominal import nominal_calibration

    cal = _owner_four(nominal_calibration(lasers=4))
    with FramePipeline(cal, PipelineParams(mode="markers", integrate_depth=False)) as pipe:
        assert sorted(pipe.planes_left_out) == ["horizontal"]
        K, Bp = pipe.K, pipe.baseline
        size = (int(round(2 * K[0, 2] + 1)), int(round(2 * K[1, 2] + 1)))
        L, R = np.zeros(size[::-1], np.uint8), np.zeros(size[::-1], np.uint8)
        own = {n: _level_line(OWNER[n], K, size, Z_FAR) for n in ("horizontal", "horizontal_2")}
        left = _lines([], [own["horizontal"], own["horizontal_2"]])
        right = _lines([], [_level_line(OWNER[n], K, size, Z_FAR, Bp) for n in ("horizontal", "horizontal_2")])
        monkeypatch.setattr(pipe.rectifier, "rectify", lambda a, b: (L, R))
        monkeypatch.setattr(pl, "extract_laser_lines", lambda img, p=None: left if img is L else right)
        res = pipe.laser_frame(SimpleNamespace(left=None, right=None, index=0, t_host=0.0))
        planes = {n: _plane(n, s) for n, s in OWNER.items()}
        alone = laser_points(None, None, K, Bp, planes, pipe.laser_params, lines_left=left, lines_right=right)
    assert "horizontal" not in res.laser_points
    P = res.laser_points["horizontal_2"]
    assert len(P) > 0.5 * len(own["horizontal_2"]), len(P)
    off = np.abs(P[:, 2] - Z_FAR)
    assert np.all(off < 0.1), f"{int((off >= 0.1).sum())} of {len(P)} points off the wall (ghosts at " \
                              f"{np.round(np.median(P[off >= 0.1, 2]))} mm)"
    np.testing.assert_array_equal(P, alone["horizontal_2"])


def test_curves_take_no_curve_from_a_left_out_line(monkeypatch):
    """M1 for the crossings (no dense depth there): no curve made of the left-out line's pixels."""
    from ohs.sim.nominal import nominal_calibration
    from ohs.vision.rectify import Rectifier

    cal = nominal_calibration()
    K = Rectifier(cal.stereo, 1.0).K
    size = (W, H)
    planes = {n: _plane(n, s) for n, s in OWNER.items()}
    lv = [_level_line(OWNER[n], K, size, Z_FAR) for n in ("horizontal", "horizontal_2")]
    lv_r = [_level_line(OWNER[n], K, size, Z_FAR, B) for n in ("horizontal", "horizontal_2")]
    curves = {name: P for name, P, _ in _curves(monkeypatch, planes, _lines([], lv), _lines([], lv_r))}
    assert "horizontal" not in curves
    P = curves["horizontal_2"]
    assert len(P) > 300 and np.all(np.abs(P[:, 2] - Z_FAR) < 0.1), np.round(np.percentile(P[:, 2], [0, 50, 100]))


@pytest.mark.parametrize("z", [200.0, 250.0, 350.0, 400.0, 500.0])
def test_a_left_out_lines_pixel_is_not_assigned_to_its_partner(z):
    """The question to M1: with every plane in the labelling, can a pixel of the left-out line be put on its partner?
    With the rule as it was, yes, near where the two sheets meet (here at about 250 and 350 mm: 11 and 9 of 1160, no
    dense depth as in the crossings): both planes pass and their 3D points "agree", because the left-out plane's point
    moves centimetres per pixel (0.2 px of noise: 6 mm), so the agreement rule gives the pixel to the plane with the
    better stereo residual, horizontal_2, 6 mm off the wall; and at the start of the line, where the right picture
    does not show the left-out line (its prediction just left of the right line), horizontal_2's prediction still lands
    on it. So a plane left out agrees with nothing, and an unseen pixel whose partner match is the left-out line's own
    right ridge counts as possibly its: such pixels are dropped. The left-out line alone, its pixels with 0.2 px of
    noise."""
    from ohs.vision.laser import LaserParams, assign_planes

    rng = np.random.default_rng(1)
    pls = [_plane("horizontal", OWNER["horizontal"]), _plane("horizontal_2", OWNER["horizontal_2"])]
    uv = _level_line(OWNER["horizontal"], K_FULL, (W, H), z)
    uv = uv + np.stack([np.zeros(len(uv)), rng.normal(0.0, 0.2, len(uv))], 1)
    right = _level_line(OWNER["horizontal"], K_FULL, (W, H), z, B)
    _, label = assign_planes(uv, pls, K_FULL, B, LaserParams(), right)
    assert int((label == 1).sum()) <= 0.015 * len(uv)  # the old rule's bound: the unseen end of the line only
    P, label = assign_planes(uv, pls, K_FULL, B, LaserParams(), right, skip=[0])
    # with the noise a pixel can still pass horizontal_2's check and fail its own (its depth 14 mm off moves its right
    # position 10 px along a line 4 deg off level): at most one in a thousand, within 3 mm of the wall
    bad = label == 1
    assert int(bad.sum()) <= 0.001 * len(uv), f"{int(bad.sum())} of {len(uv)} on horizontal_2"
    assert np.all(np.abs(P[1][bad, 2] - z) < 3.0), P[1][bad, 2]


def test_the_lever_is_the_camera_that_really_measures():
    """Without the right image (or with the stereo check off, or triangulate_from="left") the left camera measures
    every sheet: the owner's vertical_2 is then 22 mm from it, weak, instead of 82 mm from the right camera."""
    from ohs.vision.laser import LaserParams, measuring_planes, sheet_lever_mm, sheet_quality

    v2 = _plane("vertical_2", OWNER["vertical_2"])
    assert sheet_lever_mm(v2, OWNER_B) == pytest.approx(81.6, abs=0.2)
    assert sheet_lever_mm(v2, OWNER_B, LaserParams()) == pytest.approx(81.6, abs=0.2)
    for p, right in ((LaserParams(stereo_check=False), True), (LaserParams(triangulate_from="left"), True),
                     (LaserParams(), False)):
        assert sheet_lever_mm(v2, OWNER_B, p, right) == pytest.approx(22.1, abs=0.2)
        assert sheet_quality(v2, OWNER_B, p, right) == "weak"
    planes = {n: _plane(n, s) for n, s in OWNER.items()}
    assert sorted(measuring_planes(planes, OWNER_B, LaserParams(stereo_check=False))[1]) == ["horizontal"]


def test_setup_says_a_laser_cannot_measure_while_another_is_missing():
    from ohs.server.setup import SetupManager
    from ohs.sim.nominal import nominal_calibration
    from ohs.types import ScannerCalibration

    cal = nominal_calibration(lasers=4)
    lasers = {n: p for n, p in cal.lasers.items() if n != "vertical_2"}
    lasers["horizontal"] = _plane("horizontal", OWNER["horizontal"])
    bad = ScannerCalibration(cal.stereo, lasers, cal.imu)
    four = ["vertical", "horizontal", "vertical_2", "horizontal_2"]
    info = {"parts": {}, "modified": None, "lasers": sorted(lasers), "lasers_configured": four,
            "lasers_missing": ["vertical_2"]}
    step = {s["id"]: s for s in SetupManager._steps(None, "sim", {}, bad, info)}["lasers"]
    assert step["state"] == "warn"
    assert "3 of 4 lasers calibrated" in step["summary"] and "second vertical" in step["summary"]
    assert "The horizontal laser cannot measure depth" in step["summary"], step["summary"]


@pytest.fixture(scope="module")
def small_rec(tmp_path_factory):
    pytest.importorskip("open3d")
    from recordings import scan_recording

    return scan_recording(tmp_path_factory.mktemp("leftout") / "rec", n_frames=4, image_size=(640, 400),
                          realistic=True, seed=4, depth_every=0)


def _with_cannot_sheet(rec, dst):
    import shutil

    from ohs.types import ScannerCalibration

    shutil.copytree(rec, dst)
    cal = ScannerCalibration.load(dst / "calibration.json")
    lasers = dict(cal.lasers, horizontal=_plane("horizontal", OWNER["horizontal"]))
    ScannerCalibration(cal.stereo, lasers, cal.imu).save(dst / "calibration.json")
    return dst


def test_processing_reports_the_sheet_it_left_out(small_rec, tmp_path):
    from ohs.app.process import ProcessParams, process_recording

    sound = process_recording(small_rec, tmp_path / "sound", params=ProcessParams(export=("ply",)))
    assert "left_out" not in sound["lasers"]
    bad = _with_cannot_sheet(small_rec, tmp_path / "bad_rec")
    rep = process_recording(bad, tmp_path / "bad", params=ProcessParams(export=("ply",)))
    assert sorted(rep["lasers"]["left_out"]) == ["horizontal"] and rep["lasers"]["planes"] == ["vertical"]
    assert rep["lasers"]["left_out"]["horizontal"]["lever_mm"] < 20.0
    assert "horizontal" not in rep["lasers"].get("n_points_raw", {})


def test_a_merge_reports_the_sheet_it_left_out(small_rec, tmp_path):
    from ohs.align.merge import ScanInput, merge_scans
    from ohs.app.process import ProcessParams
    from ohs.io.recording import RecordingReader

    bad = _with_cannot_sheet(small_rec, tmp_path / "bad_rec")
    rows = [(int(i), 0.0, True, T) for i, T in sorted(RecordingReader(bad).ground_truth_poses().items())]
    rep = merge_scans([ScanInput(bad, rows, name="Front"), ScanInput(bad, rows, name="Back")], tmp_path / "m",
                      ProcessParams(export=("ply",)))
    assert rep["lasers"]["planes"] == ["vertical"] and sorted(rep["lasers"]["left_out"]) == ["horizontal"]

# --------------------------------------------------------------------------- X4r-1 second review: R1-R3
def test_a_left_out_line_beyond_the_depth_range_goes_to_no_partner(monkeypatch):
    """R1. The left-out line on a room wall at 900 mm (beyond max_depth_mm) or on something at 60 mm (nearer than
    min_depth_mm): its own plane's depth is out of the range, yet horizontal_2 meets those pixel rays inside it (about
    280 mm) and its stereo check passes on a level line. Neither assign_planes nor the curves may give them to it."""
    from ohs.sim.nominal import nominal_calibration
    from ohs.vision.laser import LaserParams, assign_planes

    # the owner's sheet runs 4 deg off level: its line tilts, and horizontal_2's prediction (shifted along the row by
    # f B (1/281 - 1/z)) misses it by rows. A truly level one (the same sheet turned level) keeps the ghost's row.
    n0, d0 = OWNER["horizontal"]
    level = (np.array([0.0, n0[1], n0[2]]) / np.linalg.norm([0.0, n0[1], n0[2]]), d0)
    for sheet in (OWNER["horizontal"], level):
        pls = [_plane("horizontal", sheet), _plane("horizontal_2", OWNER["horizontal_2"])]
        for z in (900.0, 60.0):
            uv = _level_line(sheet, K_FULL, (W, H), z)
            right = _level_line(sheet, K_FULL, (W, H), z, B)
            _, label = assign_planes(uv, pls, K_FULL, B, LaserParams(), right, skip=[0])
            # at 60 mm the right camera sees the line only from column 60 + f B / z of the left picture on: left of
            # it, without the dense depth, nothing tells the line from horizontal_2's (it would be horizontal_2's
            # line at 280 mm), so only the seen part is asserted (nearer than min_depth_mm: see _plane_labels)
            seen = uv[:, 0] >= 60.0 + K_FULL[0, 0] * B / z + 1.5
            bad = int(((label == 1) & seen).sum())
            assert bad == 0, f"{z} mm: {bad} of {int(seen.sum())} on horizontal_2"
    from ohs.vision.rectify import Rectifier

    K = Rectifier(nominal_calibration().stereo, 1.0).K
    planes = {n: _plane(n, s) for n, s in OWNER.items()}
    planes["horizontal"] = _plane("horizontal", level)
    far = _lines([], [_level_line(level, K, (W, H), 900.0)])
    far_r = _lines([], [_level_line(level, K, (W, H), 900.0, B)])
    names = [name for name, _, _ in _curves(monkeypatch, planes, far, far_r)]
    assert "horizontal_2" not in names and "horizontal" not in names, names


def test_what_leaving_a_sheet_out_drops_is_counted():
    """R2. At the depth where the two level sheets meet (about 282 mm near the middle) with both lines in the
    picture: the partner's points lost to the left-out rules are few, counted, and exactly the difference against a
    run that leaves nothing out."""
    from ohs.vision.laser import LEFT_OUT_COUNTS, LaserParams

    z = 282.0
    planes = {n: _plane(n, s) for n, s in OWNER.items() if n.startswith("horizontal")}
    left = _lines([], [_level_line(OWNER[n], K_FULL, (W, H), z) for n in ("horizontal", "horizontal_2")])
    right = _lines([], [_level_line(OWNER[n], K_FULL, (W, H), z, B) for n in ("horizontal", "horizontal_2")])
    p = LaserParams(lines_per_family=2)
    every = laser_points(None, None, K_FULL, B, planes, p, lines_left=left, lines_right=right)
    counts: dict = {}
    kept = laser_points(None, None, K_FULL, B, planes, p, lines_left=left, lines_right=right, exclude={"horizontal"},
                        left_out_counts=counts)
    assert sorted(counts) == ["horizontal"] and sorted(counts["horizontal"]) == sorted(LEFT_OUT_COUNTS)
    lost = len(every["horizontal_2"]) - len(kept["horizontal_2"])
    assert counts["horizontal"]["n_partner_points_dropped"] == lost
    assert 0 < lost <= 0.05 * len(left.get("horizontal")), (lost, counts)
    print("X4r-1 R2:", lost, "partner points dropped of", len(every["horizontal_2"]), counts)


def test_the_left_out_stereo_tolerance_has_a_cap():
    """R3. 1.5 px x (1 + B / distance) grows without end as a sheet nears the left camera: at most a tenth of the
    image width. X4r-1b: the distance is the LEFT camera's (the right position is predicted from the depth on the left
    ray); a sheet that is not level is at different distances from the two cameras: the owner's, 4.77 mm from the left
    camera and 9.1 mm from the right, gets 1.5 x (1 + 59.66 / 4.77) = 20.3 px, under the cap."""
    from ohs.vision.laser import left_out_stereo_tol as lot

    n, d = OWNER["horizontal"]
    left = abs(d) / np.linalg.norm(n)
    assert lot(_plane("horizontal", OWNER["horizontal"]), OWNER_B, 1.5, 1280.0) == pytest.approx(
        1.5 * (1 + OWNER_B / left))

    def tol(dist):
        return lot(_plane("horizontal", (np.array([0.0, -1.0, 0.0]), -dist)), 60.0, 1.5, 1280.0)

    assert tol(0.0) == pytest.approx(128.0) and tol(0.5) == pytest.approx(128.0)
    assert tol(4.77) == pytest.approx(1.5 * (1 + 60.0 / 4.77))
    assert tol(1000.0) == pytest.approx(1.5 * 1.06)


@pytest.mark.parametrize("z", [60.0, 600.0, 900.0])
def test_without_a_right_picture_a_left_out_line_still_goes_to_no_partner(z):
    """X4r-1b S3. Without a right picture (and without dense depth) nothing tells the left-out line from horizontal_2's
    where its depth is out of range: taken only from the depth range, its line on a wall at 60, 600 and 900 mm came out
    on horizontal_2 (1160, 560 and 1160 of 1160 pixels, ghosts). The safe side is kept: none goes there, and
    horizontal_2's own line loses its pixels where the left-out plane's depth is out of range (counted)."""
    from ohs.vision.laser import LaserParams, assign_planes

    pls = [_plane("horizontal", OWNER["horizontal"]), _plane("horizontal_2", OWNER["horizontal_2"])]
    uv = _level_line(OWNER["horizontal"], K_FULL, (W, H), z)
    _, label = assign_planes(uv, pls, K_FULL, B, LaserParams(), None, skip=[0])
    assert int((label == 1).sum()) == 0, f"{int((label == 1).sum())} of {len(uv)} on horizontal_2"
    # the cost, counted: horizontal_2's own line on a wall at 450 mm
    own = _level_line(OWNER["horizontal_2"], K_FULL, (W, H), 450.0)
    alone = int((assign_planes(own, pls, K_FULL, B, LaserParams(), None)[1] == 1).sum())
    counts: dict = {}
    kept = int((assign_planes(own, pls, K_FULL, B, LaserParams(), None, skip=[0], counts=counts,
                              names=["horizontal", "horizontal_2"])[1] == 1).sum())
    assert counts["horizontal"]["n_partner_points_dropped"] == alone - kept


def test_the_counts_take_one_labelling():
    """X4r-1b S1. The labels without the rules for a plane left out come from the same checks as those with them (no
    second labelling, no second sampling of the dense depth), and equal those of a labelling with nothing left out:
    with and without a right picture, with and without dense depth (part of it missing, a step in it), at depths from
    before to beyond where the two level sheets meet."""
    from ohs.vision.laser import LaserParams, _plane_labels

    pls = [_plane(n, OWNER[n]) for n in ("horizontal", "horizontal_2")]
    p = LaserParams(lines_per_family=2)
    rng = np.random.default_rng(3)
    for z in (150.0, 250.0, 282.0, 320.0, 400.0, 550.0, 900.0):
        uv = np.concatenate([_level_line(OWNER[n], K_FULL, (W, H), z) for n in ("horizontal", "horizontal_2")])
        uv = uv + np.stack([np.zeros(len(uv)), rng.normal(0, 0.2, len(uv))], 1)
        right = np.concatenate([_level_line(OWNER[n], K_FULL, (W, H), z, B) for n in ("horizontal", "horizontal_2")])
        depth = np.full((H, W), z, np.float32)
        depth[:, : W // 3] = 0
        depth[H // 2:, W // 3: 2 * W // 3] = z + 40
        for r in (right, None):
            for d in (depth, None):
                was = _plane_labels(uv, pls, K_FULL, B, p, r, d, None, [0], True)[4]
                np.testing.assert_array_equal(was, _plane_labels(uv, pls, K_FULL, B, p, r, d, None)[1])


def test_two_left_out_sheets_of_a_family_count_their_own_points():
    """X4r-1b item 6. Two sheets of a family left out: each counts its own points dropped; what another plane loses goes
    to the first. The counting on its own, then a scene with two left-out lines (their pixels go to no other plane)."""
    from ohs.vision.laser import LaserParams, _left_out_counts, assign_planes

    names = ["horizontal", "horizontal_3", "horizontal_2"]
    before = np.array([0, 0, 0, 1, 1, 2, 2, 2])
    after = np.array([-1, -1, 0, -1, 1, -1, 2, 2])
    lost = np.array([0, 0, 0, 0, 0, 0, 0, 1], bool)
    blame = np.array([0, 0, 0, 1, 1, 2, 2, 1])
    c: dict = {}
    _left_out_counts(c, names, [0, 1], after, lost, blame, before)
    assert c == {"horizontal": {"n_partner_points_dropped": 1, "n_own_points_dropped": 2},
                 "horizontal_3": {"n_partner_points_dropped": 0, "n_own_points_dropped": 2}}

    n, d = OWNER["horizontal"]
    m = np.array([n[0], n[1], 0.15])
    other = (m / np.linalg.norm(m), d)  # another sheet nearly through the left camera, its line 160 px lower at 400 mm
    pls = [_plane("horizontal", OWNER["horizontal"]), _plane("horizontal_3", other),
           _plane("horizontal_2", OWNER["horizontal_2"])]
    a = _level_line(OWNER["horizontal"], K_FULL, (W, H), Z_FAR)
    b = _level_line(other, K_FULL, (W, H), Z_FAR)
    uv = np.concatenate([a, b])
    right = np.concatenate([_level_line(OWNER["horizontal"], K_FULL, (W, H), Z_FAR, B),
                            _level_line(other, K_FULL, (W, H), Z_FAR, B)])
    counts: dict = {}
    _, label = assign_planes(uv, pls, K_FULL, B, LaserParams(lines_per_family=3), right, skip=[0, 1], counts=counts,
                             names=["horizontal", "horizontal_3", "horizontal_2"])
    assert int((label == 2).sum()) == 0  # (the labels name the planes left out too: laser_points takes no point of them)
    assert sorted(counts) == ["horizontal", "horizontal_3"]


def _owner_four_recording(dst, n_frames: int = 4):
    """A four-laser simulated recording whose laser "horizontal" throws the owner's sheet (and its calibration says
    so): the case of the owner's scanner end to end."""
    import ohs.sim.datasets as ds
    from ohs.types import ScannerCalibration

    n, d = OWNER["horizontal"]
    n = n / np.linalg.norm(n)
    b = np.array([0.0, 0.0, 1.0]) - n[2] * n  # ahead, in the sheet
    b /= np.linalg.norm(b)
    em = {"type": "line_laser", "fan_deg": 60.0, "origin": -d * n, "direction": b, "fan_axis": np.cross(b, n),
          "normal": n, "d": d}
    real = ds.nominal_emitters

    def emitters(*a, **k):
        return dict(real(*a, **k), horizontal=em)

    ds.nominal_emitters = emitters
    try:
        rec = ds.make_scan_recording(dst, n_frames=n_frames, image_size=(640, 400), realistic=True, seed=4,
                                     depth_every=0, lasers=4)
    finally:
        ds.nominal_emitters = real
    cal = ScannerCalibration.load(rec / "calibration.json")
    lasers = dict(cal.lasers, horizontal=_plane("horizontal", OWNER["horizontal"]))
    ScannerCalibration(cal.stereo, lasers, cal.imu).save(rec / "calibration.json")
    return rec


def test_the_owners_four_laser_scan_end_to_end(tmp_path, caplog):
    """Small 3. The owner's case through process_recording: four lasers, "horizontal" throwing the owner's sheet (9.1 mm
    from the right camera). It is left out with its counts, the three others measure, and horizontal_2's points lie on
    the surface as in the same scan with a sound horizontal laser (abs p95 1.30 mm there, 1.32 here; 4 frames of
    640 x 400, about 4 s)."""
    import logging

    pytest.importorskip("open3d")
    from ohs.app.process import ProcessParams, process_recording
    from ohs.vision.laser import LEFT_OUT_COUNTS

    rec = _owner_four_recording(tmp_path / "rec")
    with caplog.at_level(logging.INFO):
        rep = process_recording(rec, tmp_path / "res", params=ProcessParams(export=("ply",)))
    las = rep["lasers"]
    assert sorted(las["left_out"]) == ["horizontal"]
    out = las["left_out"]["horizontal"]
    assert out["lever_mm"] < 20.0 and all(isinstance(out[k], int) for k in LEFT_OUT_COUNTS), out
    assert out["n_own_points_dropped"] > 0  # its line was in the pictures, and dropped
    assert sorted(las["planes"]) == ["horizontal_2", "vertical", "vertical_2"]
    assert "horizontal" not in las["n_points_raw"] and las["n_points_raw"]["horizontal_2"] > 1000
    said = [r.getMessage() for r in caplog.records if "horizontal laser was left out" in r.getMessage()]
    assert len(said) == 1 and f"{out['n_own_points_dropped']} of its own" in said[0], said
    h2 = rep["health"]["laser_mesh"]["per_line"]["horizontal_2"]
    assert h2["stray"] == 0 and h2["abs_p95_mm"] < 2.0 and h2["used"] >= 0.75 * h2["points"], h2