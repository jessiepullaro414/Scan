"""Laser-plane calibration for any set of line lasers: the 4-laser variant end to end.

Simulated 4-laser board views (``ohs.sim.datasets.make_laser_calib_set`` with a layout of
``ohs.sim.nominal.LASER_LAYOUTS``, and the compact head's ``"4-compact"``) run through ``ohs.app.calib_flow``. The calibration knows only
the laser names; it separates the two lines of a family and names them by where each sheet starts,
so the layouts here are only the truth the results are compared with. Run with ``-s`` to see the
``METRICS`` lines (plane errors per laser).
"""
from __future__ import annotations

import numpy as np
import pytest

from ohs import geometry as G
from ohs.app.calib_flow import check_from_recording, lasers_from_recording
from ohs.app.capture import LINE_MIN_POINTS, BoardProcessor, missing_lines
from ohs.calib.board import CharucoSpec
from ohs.sim.datasets import laser_calib_board_poses, make_laser_calib_set
from ohs.sim.nominal import LASER_HEADS, LASER_SETS, nominal_calibration
from ohs.types import LaserPlane, ScannerCalibration, StereoFrame
from ohs.vision.laser import measuring_camera
from recordings import cached_result
from test_e2e_calibration import metrics, plane_errors, write_pairs

FOUR = LASER_SETS[4]
TWO = LASER_SETS[2]


def stereo_only(calib: ScannerCalibration) -> ScannerCalibration:
    return ScannerCalibration(calib.stereo, {}, None)


def _seen_from_right(planes: dict, baseline: float) -> dict:
    """The planes in the right rectified camera's frame (its centre at ``(baseline, 0, 0)`` in frame C)."""
    return {n: LaserPlane(n, p.normal, float(p.d) + float(p.normal[0]) * baseline) for n, p in planes.items()}


@pytest.fixture(scope="module", params=["4", "4-cross250", "4-cross350", "4-compact"])
def four_set(request, tmp_path_factory):
    layout = request.param
    pairs, calib, poses, spec = cached_result(make_laser_calib_set, n_views=8, realistic=False, seed=1, layout=layout)
    rec = write_pairs(tmp_path_factory.mktemp("la4") / "rec", pairs, purpose="laser_calibration")
    return layout, rec, calib, CharucoSpec(**spec), pairs


def test_four_lasers_are_found_and_named(four_set):
    layout, rec, true, spec, _ = four_set
    assert set(true.lasers) == set(FOUR)
    planes, rep = lasers_from_recording(rec, stereo_only(true), spec, names=FOUR)
    assert rep["ok"] and set(planes) == set(FOUR), {n: e.get("reason") for n, e in rep["lasers"].items()}
    assert rep["frames_with_board"] == 8 and rep["names"] == list(FOUR)
    err = plane_errors(planes, true.lasers)
    B = true.stereo.baseline
    metrics(f"lasers4_{layout}", **{f"{n}_{k}": v for n, e in err.items() for k, v in e.items()},
            **{f"{n}_views": rep["lasers"][n]["n_observations"] for n in FOUR},
            **{f"{n}_points": rep["lasers"][n]["n_points"] for n in FOUR})
    for name in FOUR:
        e = err[name]
        # the tolerance of the two-laser test (test_e2e_calibration.test_lasers_margin_beats_board)
        assert e["angle_deg"] < 0.03 and abs(e["d_err_mm"]) < 0.1, (layout, name, e)
        if layout in LASER_HEADS and measuring_camera(true.lasers[name], B) == "right":
            # the compact head's left laser is 42 mm beside the left camera: rays from that camera meet
            # its sheet at a glancing angle, so its plane error, as small as the others', shows there as
            # about 0.056 mm. Its points are measured from the right camera (measuring_camera), and the
            # point error is taken from there, with the same tolerance.
            e = plane_errors(_seen_from_right(planes, B), _seen_from_right(true.lasers, B))[name]
            metrics(f"lasers4_{layout}_from_right", **{f"{name}_{k}": v for k, v in e.items()})
        pl = true.lasers[name]
        if (layout in LASER_HEADS and measuring_camera(pl, B) == "left"
                and abs(pl.d) / np.linalg.norm(pl.normal) < 50.0):
            # the compact head's second horizontal laser: aimed 21 degrees down from 56 mm above the
            # cameras, its sheet runs 46 mm from the left camera (the low laser of "4": 57 mm) and meets
            # its rays obliquely, so the same small plane error (angle and offset within the tolerance
            # above) shows about 2.4 times larger on the points: measured 0.082 mm median, 0.77 mm max.
            # This is the cost of that aim (it is in the scans too); this one laser has its own bound.
            assert e["point_err_median_mm"] < 0.1 and e["point_err_max_mm"] < 1.0, (layout, name, e)
            continue
        assert e["point_err_median_mm"] < 0.05 and e["point_err_max_mm"] < 0.4, (layout, name, e)
        entry = rep["lasers"][name]
        assert entry["n_observations"] >= 3 and entry["n_points"] > 0 and entry["region_used"] == "margin"
        assert rep["residuals"][name]["median_abs_mm"] < 0.05
    # per-frame counts per configured name, with the region split
    rows = [r for r in rep["per_frame"] if r["board"]]
    assert all(set(r["points"]) == set(FOUR) and set(r["points"]["vertical_2"]) == {"board", "margin"} for r in rows)
    for name in FOUR:
        assert sum(r["points"][name]["margin"] > 0 for r in rows) >= 3, name
    # against the previous calibration: per name
    planes2, rep2 = lasers_from_recording(rec, true, spec, names=FOUR)
    assert set(rep2["change_vs_input"]) == set(FOUR)
    assert all(rep2["change_vs_input"][n]["angle_deg"] < 0.03 for n in FOUR)


def test_four_lasers_health_check(four_set):
    layout, rec, true, spec, _ = four_set
    chk = check_from_recording(rec, true, spec)
    assert chk["ok"], chk["verdict"]
    assert set(chk["lasers"]["lasers"]) == set(FOUR)
    for name in FOUR:
        assert chk["lasers"]["lasers"][name]["median_abs_mm"] < 0.1, (name, chk["lasers"]["lasers"][name])
    moved = ScannerCalibration(true.stereo, dict(true.lasers), true.imu)
    p = moved.lasers["horizontal_2"]
    moved.lasers["horizontal_2"] = LaserPlane("horizontal_2", G.so3_exp([np.radians(1.0), 0, 0]) @ p.normal, p.d)
    bad = check_from_recording(rec, moved, spec)
    assert not bad["ok"] and "horizontal_2" in bad["verdict"] and bad["lasers"]["lasers"]["horizontal"]["ok"]


def test_two_lasers_configured_on_a_four_laser_build_is_reported(four_set):
    """The setting says two lasers but four are drawn: a family's union then holds two sheets.
    The fit takes the best plane, as the two-laser fit always did; the second line's points are
    outliers and the report shows it (inlier fraction about one half)."""
    layout, rec, true, spec, _ = four_set
    if layout != "4":
        pytest.skip("one layout is enough")
    planes, rep = lasers_from_recording(rec, stereo_only(true), spec, names=TWO)
    for name in TWO:
        if name in planes:
            assert rep["lasers"][name]["inlier_fraction"] < 0.8, (name, rep["lasers"][name]["inlier_fraction"])


def test_board_near_where_the_lines_of_a_family_meet(tmp_path):
    """Layout "4-cross250": all four sheets cross the cameras' centre line about 254 mm ahead of the
    left camera, so on a board held there square to the camera the two lines of each family lie on top
    of each other; where the extraction cannot drop the merged stripe, the fit leaves it out (points
    within ``FAMILY_CLEAR_MM`` of the other sheet). Those views simply give fewer points, and the
    planes stay as good as without them. The other views are the 8 of the ``four_set`` fixture."""
    layout = "4-cross250"
    calib = nominal_calibration(layout=layout)
    spec = CharucoSpec()
    W, H = spec.size_mm
    meet = []
    for k, (rx, ry) in enumerate([(0.0, 0.0), (2.0, -1.0), (-1.5, 2.5)]):
        R = G.so3_exp(np.radians([rx, ry, 4.0 * k]))
        meet.append(G.make_se3(R, np.array([30.0, 0.0, 254.0]) - R @ np.array([W / 2, H / 2, 0.0])))
    base = laser_calib_board_poses(8, calib, None, seed=1, layout=layout)
    pairs, true, _, sd = cached_result(make_laser_calib_set, realistic=False, seed=1, layout=layout, poses=base + meet)
    rec = write_pairs(tmp_path / "rec", pairs, purpose="laser_calibration")
    planes, rep = lasers_from_recording(rec, stereo_only(true), CharucoSpec(**sd), names=FOUR)
    assert rep["ok"] and set(planes) == set(FOUR), {n: e.get("reason") for n, e in rep["lasers"].items()}
    err = plane_errors(planes, true.lasers)
    metrics("lasers4_meeting", **{f"{n}_{k}": v for n, e in err.items() for k, v in e.items()},
            **{f"{n}_views": rep["lasers"][n]["n_observations"] for n in FOUR},
            **{f"{f}_points_left_out": rep["families"][f]["n_points_near_other_sheet"] for f in ("vertical", "horizontal")})
    for name in FOUR:
        e = err[name]
        assert e["angle_deg"] < 0.03 and abs(e["d_err_mm"]) < 0.1, (name, e)
        assert e["point_err_median_mm"] < 0.05 and e["point_err_max_mm"] < 0.4, (name, e)
    # the three views at the meeting depth hold far fewer usable points of each line than the
    # others (the most tilted one keeps some: there the lines move apart toward the board edges)
    rows = rep["per_frame"]
    for name in FOUR:
        n = [r["points"][name]["margin"] for r in rows]
        assert sum(n[8:]) < 1.5 * np.median(n[:8]), (name, n)
    assert all(rep["families"][f]["n_points_near_other_sheet"] > 0 for f in ("vertical", "horizontal"))


# --------------------------------------------------------------------------- capture
def test_capture_counts_per_configured_line(four_set):
    layout, rec, true, spec, pairs = four_set
    # with the planes of the calibration in use, every line is named (on the white margin)
    proc = BoardProcessor("lasers", spec, true, lines=FOUR)
    proc.start()
    views = [proc.process(StereoFrame(i, 0.0, *pair)) for i, pair in enumerate(pairs)]
    assert all(bv.T_cb is not None and set(bv.line_counts) == set(FOUR) for bv in views)
    good = [i for i, bv in enumerate(views) if all(bv.line_counts[n] >= LINE_MIN_POINTS for n in FOUR)]
    assert len(good) >= 3, [bv.line_counts for bv in views]
    bv = views[good[0]]
    assert missing_lines(bv, FOUR) == []
    frame = StereoFrame(0, 0.0, *pairs[good[0]])
    # a first laser calibration has no planes yet: the lines of a family are counted, not named
    proc = BoardProcessor("lasers", spec, stereo_only(true), lines=FOUR)
    proc.start()
    bv2 = proc.process(frame)
    assert set(bv2.line_counts) == set() and len(bv2.family_counts["vertical"]) == 2
    assert all(min(c) >= LINE_MIN_POINTS for c in bv2.family_counts.values()), bv2.family_counts
    assert missing_lines(bv2, FOUR) == []
    # two lasers configured: as before
    proc = BoardProcessor("lasers", spec, true, lines=TWO)
    proc.start()
    assert set(proc.process(frame).line_counts) == set(TWO)


def test_capture_warns_about_a_missing_line(tmp_path):
    """Four lasers configured, but the view shows only two (a two-laser rendering)."""
    pairs, true2, _, sd = cached_result(make_laser_calib_set, n_views=6, realistic=False, seed=1)
    true4 = nominal_calibration(layout="4")
    spec = CharucoSpec(**sd)
    frame = StereoFrame(0, 0.0, *pairs[0])
    proc = BoardProcessor("lasers", spec, true4, lines=FOUR)
    proc.start()
    bv = proc.process(frame)
    miss = missing_lines(bv, FOUR)
    assert any("vertical_2" in m for m in miss) and any("horizontal_2" in m for m in miss)
    assert not any(m.startswith("vertical ") or m.startswith("horizontal ") for m in miss), miss
    proc = BoardProcessor("lasers", spec, stereo_only(true4), lines=FOUR)
    proc.start()
    miss = missing_lines(proc.process(frame), FOUR)
    assert any("1 of 2 vertical" in m for m in miss) and any("1 of 2 horizontal" in m for m in miss), miss
    proc = BoardProcessor("lasers", spec, true2, lines=TWO)
    proc.start()
    assert missing_lines(proc.process(frame), TWO) == []


def test_merge_and_run_flow_take_the_laser_set(four_set, tmp_path):
    from ohs.app import capture

    layout, rec, true, spec, _ = four_set
    if layout != "4":
        pytest.skip("one layout is enough")
    value, rep = capture.run_flow("lasers", rec, spec, stereo_only(true), lasers=FOUR)
    assert set(value) == set(FOUR) and rep["names"] == list(FOUR)
    some = {n: value[n] for n in ("vertical", "horizontal", "vertical_2")}
    merged, notes = capture.merge_calibration(stereo_only(true), "lasers", some, lasers=FOUR)
    assert set(merged.lasers) == set(some) and notes == ["the horizontal_2 plane was not fitted: there is no plane for it"]
    merged, notes = capture.merge_calibration(true, "lasers", some, lasers=FOUR)
    assert set(merged.lasers) == set(FOUR) and notes == ["the horizontal_2 plane was not fitted: kept the previous one"]
    assert capture.merge_calibration(true, "lasers", some)[1] == []  # two lasers by default: both were fitted


# --------------------------------------------------------------------------- review guards (fix1)
def _merge_four_then_two():
    from ohs.app import capture

    true = nominal_calibration((640, 400), lasers=4)
    assert set(true.lasers) == set(FOUR)
    new = {n: true.lasers[n] for n in TWO}
    return capture, true, new


def test_merge_drops_planes_the_configured_lasers_no_longer_have():
    """F3: a 4-laser calibration, the configuration switched to the two standard lasers, the laser
    step redone: the second vertical and horizontal planes must not stay in the calibration."""
    capture, true, new = _merge_four_then_two()
    merged, notes = capture.merge_calibration(true, "lasers", new, lasers=TWO)
    assert set(merged.lasers) == set(TWO), sorted(merged.lasers)
    assert any("vertical_2" in n and "horizontal_2" in n for n in notes), notes
    # without a laser set nothing changes (as before)
    merged, notes = capture.merge_calibration(true, "lasers", new)
    assert set(merged.lasers) == set(FOUR) and notes == []


def _sheet_pixels(K: np.ndarray, T_cb: np.ndarray, n: np.ndarray, d: float, spec: CharucoSpec) -> np.ndarray:
    """Pixels (N, 2) of the line where the laser sheet ``n . X + d = 0`` crosses the board ``T_cb``."""
    R, t = T_cb[:3, :3], T_cb[:3, 3]
    W, H = spec.size_mm
    v = np.linspace(0.0, H, 120)
    u = -((R[:, 1] @ n) * v + n @ t + d) / (R[:, 0] @ n)
    keep = (u > 0) & (u < W)
    P = (R[:, :2] @ np.vstack([u[keep], v[keep]])).T + t
    uv = (K @ P.T).T
    return uv[:, :2] / uv[:, 2:3]


def _lit_observations(stale: bool):
    """Board views lit one laser at a time for the vertical family; ``stale``: every frame kept for
    "vertical_2" still shows the "vertical" line (the lasers switched later than the frame)."""
    from ohs.calib.board import board_outline_uv
    from ohs.calib.laser_planes import LaserBoardObservation

    spec = CharucoSpec()
    K = np.array([[700.0, 0, 640.0], [0, 700.0, 400.0], [0, 0, 1]])
    sheets = {}
    for name, x0, slope in (("vertical", 30.0, -0.08), ("vertical_2", -10.0, 0.08)):
        n = np.array([1.0, 0.0, -slope])
        sheets[name] = (n / np.linalg.norm(n), -x0 / np.linalg.norm(n))
    W, H = spec.size_mm
    obs = []
    for k, (z, rx, ry) in enumerate([(250, 15, -15), (300, -15, 10), (350, 20, 20), (400, -20, -10), (450, 10, 15),
                                     (280, 0, -25)]):
        R = G.so3_exp([np.radians(rx), 0, 0]) @ G.so3_exp([0, np.radians(ry), 0])
        T = np.eye(4)
        T[:3, :3] = R
        T[:3, 3] = np.array([10.0, 0.0, float(z)]) - R @ np.array([W / 2, H / 2, 0.0])
        poly = board_outline_uv(T, spec, K, 5.0)
        for name in ("vertical", "vertical_2"):
            shown = "vertical" if stale else name
            uv = _sheet_pixels(K, T, *sheets[shown], spec)
            obs.append(LaserBoardObservation(T, poly, {"vertical": uv}, 40, 0.2, "board", None, 5.0, lit=name))
    return obs, K


def test_one_at_a_time_lasers_with_the_same_plane_are_not_ok():
    """F4: in one-laser-at-a-time capture a family's two planes that nearly coincide mean a frame
    showed the wrong laser: neither is reported ok."""
    from ohs.calib.laser_planes import fit_laser_planes

    names = ("vertical", "vertical_2")
    obs, K = _lit_observations(stale=False)
    planes, rep = fit_laser_planes(obs, K, names=names, region="board")
    assert rep["ok"] and set(planes) == set(names), {n: e.get("reason") for n, e in rep["lasers"].items()}
    obs, K = _lit_observations(stale=True)
    planes, rep = fit_laser_planes(obs, K, names=names, region="board")
    assert rep["lasers"]["vertical_2"]["ok"] is False and not rep["ok"], rep["lasers"]["vertical_2"]
    assert "vertical_2" not in planes
    assert "same" in rep["lasers"]["vertical_2"]["reason"]


def test_check_without_any_laser_point_does_not_pass(tmp_path):
    """F5: the calibration has laser planes but no laser line was seen in the check's views (lasers
    off): the check neither passes (a pass resets the calibration's age) nor fails (nothing is known
    to be wrong): ok is None, and the verdict says the cameras are fine and the lasers were not
    checked. A camera failure is still a failure."""
    pairs, calib, _, spec = cached_result(make_laser_calib_set, n_views=4, realistic=False, seed=1, lines=False)
    spec = CharucoSpec(**spec)
    rec = write_pairs(tmp_path / "rec", pairs, purpose="calibration_check")
    assert calib.lasers
    chk = check_from_recording(rec, calib, spec)
    assert chk["stereo"]["ok"], chk["stereo"]
    assert chk["ok"] is None and chk["lasers"]["ok"] is None and chk["lasers"].get("not_checked"), chk
    assert "lasers were not checked" in chk["verdict"] and "Turn the lasers on" in chk["verdict"], chk["verdict"]
    # planes with names the check cannot look for: not checked either, never a fail
    odd = ScannerCalibration(calib.stereo, {"fan": LaserPlane("fan", calib.lasers["vertical"].normal,
                                                               calib.lasers["vertical"].d)}, None)
    chk = check_from_recording(rec, odd, spec)
    assert chk["ok"] is None and chk["lasers"]["ok"] is None, chk
    # the cameras fail: still a fail
    st = calib.stereo
    from ohs.types import StereoCalibration

    moved = StereoCalibration.build(st.image_size, st.K1, st.D1, st.K2, st.D2,
                                    G.so3_exp([np.radians(0.3), 0.0, 0.0]) @ st.R, st.T)
    chk = check_from_recording(rec, ScannerCalibration(moved, dict(calib.lasers), None), spec)
    assert chk["stereo"]["ok"] is False and chk["ok"] is False, chk
