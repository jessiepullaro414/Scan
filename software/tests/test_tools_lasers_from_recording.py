"""``tools/lasers_from_recording.py`` (X4f'): the laser planes from a recording of the board, every usable
frame on its own. Checked on the simulator's rendered board views with four lasers (the views of
``test_calib_laser_sets``, from the render cache, and the realistic rig's): the planes come back within
those tests' bounds, blurred / boardless / dots-only frames and frames next to a jump are refused and
counted, a long pause counts once (its steadiest frame), the held-out check catches a wrong plane through
the real fit, and a laser missing from the margin, a laser seen in one half only, a failing held-out check
or views that are all alike make the result insufficient and unusable."""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

SOFTWARE = Path(__file__).resolve().parents[1]
if str(SOFTWARE) not in sys.path:
    sys.path.insert(0, str(SOFTWARE))

from tools import lasers_from_recording as T  # noqa: E402

from ohs import geometry as G  # noqa: E402
from ohs.calib.board import CharucoSpec  # noqa: E402
from ohs.io.recording import RecordingWriter  # noqa: E402
from ohs.types import LaserPlane, ScannerCalibration, StereoFrame  # noqa: E402

FOUR = T.FOUR
FPS = 10.0
HOLD = 4  # frames per view: the first comes right after a jump, the last right before one (moving too fast)


@pytest.fixture(scope="module")
def views():
    from recordings import cached_result

    from ohs.sim.datasets import make_laser_calib_set

    # the four_set views of test_calib_laser_sets (layout "4"), 16 of them: a held-out half of 8 views can tell the
    # two sheets of a family apart (4 cannot)
    pairs, calib, poses, spec = cached_result(make_laser_calib_set, n_views=16, realistic=False, seed=1, layout="4")
    return pairs, calib, CharucoSpec(**spec)


def _blur(img: np.ndarray, length: int = 41) -> np.ndarray:
    k = np.zeros((length, length), np.float32)
    k[length // 2, :] = 1.0 / length  # a sideways move during the exposure
    return cv2.filter2D(img, -1, k)


def _write(path: Path, frames: list[tuple[np.ndarray, np.ndarray, str]]) -> Path:
    with RecordingWriter(path, source="sim", kinds=True, purpose="scan") as w:
        for i, (left, right, kind) in enumerate(frames):
            w.write_frame(StereoFrame(i, 10.0 + i / FPS, left, right), kind=kind)
    return path


@pytest.fixture(scope="module")
def recorded(views, tmp_path_factory):
    """Every view held for HOLD frames, plus after the first view: a dots-only frame, a frame without the
    board and a motion-blurred copy of the second view."""
    pairs, calib, spec = views
    frames = []
    special = {}
    for v, (left, right) in enumerate(pairs):
        frames += [(left, right, "both")] * HOLD
        if v == 0:
            blank = np.full_like(left, 90)
            special["dots"] = len(frames)
            frames.append((blank, blank, "dots"))
            special["boardless"] = len(frames)
            frames.append((blank, blank, "both"))
            special["blurred"] = len(frames)
            frames.append((_blur(pairs[1][0]), _blur(pairs[1][1]), "both"))
    rec = _write(tmp_path_factory.mktemp("lrec") / "rec", frames)
    result = T.run(rec, ScannerCalibration(calib.stereo, dict(calib.lasers), None), spec, names=FOUR, step=1)
    return result, special, calib


def test_the_planes_come_back_within_the_laser_tests_bounds(recorded):
    from test_e2e_calibration import plane_errors

    result, _, calib = recorded
    planes = {n: LaserPlane.from_dict(d) for n, d in result["planes"].items()}
    assert set(planes) == set(FOUR), result["report"]["lasers"]
    err = plane_errors(planes, calib.lasers)
    for name in FOUR:  # the bounds of test_calib_laser_sets.test_four_lasers_are_found_and_named
        assert err[name]["angle_deg"] < 0.03 and abs(err[name]["d_err_mm"]) < 0.1, (name, err[name])
    rep = result["report"]
    assert rep["sufficient"], rep["problems"]
    assert all(rep["lasers"][n]["region_used"] == "margin" for n in FOUR)
    # against the calibration's own planes (here the true ones): nearly nothing
    for name in FOUR:
        c = rep["vs_calibration"][name]
        assert c["angle_deg"] < 0.03 and abs(c["offset_at_300mm_mm"]) < 0.1, (name, c)


def test_refused_frames_are_counted_and_a_pause_counts_once(recorded):
    result, special, _ = recorded
    rep = result["report"]
    rows = {r["index"]: r for r in rep["per_frame"]}
    assert rep["refused"]["no_lasers_kind"] == 1 and special["dots"] not in rows  # its kind: not even looked at
    assert rows[special["boardless"]]["refused"] == "board_not_found"
    assert rows[special["blurred"]]["refused"] in ("board_not_found", "too_few_corners", "reproj_rms_high", "blurred",
                                                   "too_few_line_points", "moving_too_fast", "speed_unknown"), rows[special["blurred"]]
    # the frames next to each jump to a new view: the board moved too fast from the frame before or to the one after
    assert rep["refused"]["moving_too_fast"] >= 24, rep["refused"]
    assert rows[0]["refused"] == "speed_unknown"  # the first frame: no speed known
    # each view held still: its frames are one pose, kept once (its repeat is a near duplicate)
    assert 12 <= rep["kept"] <= 16 and rep["refused"]["near_duplicate"] >= rep["kept"], (rep["kept"], rep["refused"])
    assert len(set(rep["kept_indices"]) & {special["boardless"], special["blurred"]}) == 0
    assert sum(rep["refused"].values()) + rep["kept"] == rep["frames_in_recording"]
    text = T.summary(result)
    assert text.splitlines()[0] == "SUFFICIENT" and "vertical_2" in text and "inliers 100 %" in text
    assert recorded[0]["usable"] is True and recorded[0]["reasons"] == []


def test_the_held_out_check_runs_on_alternate_blocks(recorded):
    rep = recorded[0]["report"]
    ho = rep["held_out"]
    assert ho["frames"]["even"] + ho["frames"]["odd"] == rep["kept"]
    assert set(ho["runs"]) == {"fit_even_check_odd", "fit_odd_check_even"}
    assert set(ho["lasers"]) == set(FOUR)


def _frames(views, idx=None):
    pairs, calib, spec = views
    su = T.make_setup(ScannerCalibration(calib.stereo, {}, None), spec, FOUR)
    out = []
    for k, (left, right) in enumerate(pairs if idx is None else [pairs[i] for i in idx]):
        obs, why, info = T.examine(StereoFrame(k, 10.0 + k, left, right), su, check_speed=False)
        if why is None:
            out.append(T.Frame(k, 10.0 + k, obs, info))
    assert len(out) >= 12, len(out)
    return out, su


def test_the_held_out_check_reports_a_wrong_plane(views):
    pairs, calib, spec = views
    frames, su = _frames(views)
    wrong = dict(calib.lasers)
    p = wrong["horizontal_2"]
    wrong["horizontal_2"] = LaserPlane("horizontal_2", G.so3_exp([np.radians(1.0), 0, 0]) @ p.normal, p.d)
    ho = T.held_out(frames, su.K, FOUR, fit_fn=lambda obs, K, names, region: (wrong, {}, {}))
    assert ho["lasers"]["horizontal_2"]["ok"] is False, ho["lasers"]["horizontal_2"]
    assert ho["lasers"]["horizontal"]["ok"] is True and ho["lasers"]["vertical"]["ok"] is True, ho["lasers"]
    # the true planes pass
    ho = T.held_out(frames, su.K, FOUR, fit_fn=lambda obs, K, names, region: (dict(calib.lasers), {}, {}))
    assert all(ho["lasers"][n]["ok"] for n in FOUR), ho["lasers"]


def test_views_all_alike_are_called_insufficient(views, tmp_path):
    pairs, calib, spec = views
    left, right = pairs[3]
    rec = _write(tmp_path / "rec", [(left, right, "both")] * 6)
    result = T.run(rec, ScannerCalibration(calib.stereo, dict(calib.lasers), None), spec, names=FOUR, step=1)
    rep = result["report"]
    assert rep["kept"] == 1 and rep["sufficient"] is False, rep
    assert any("too alike" in p for p in rep["problems"]), rep["problems"]
    assert "NOT SUFFICIENT" in T.summary(result)


# --------------------------------------------------------------------------- small parts, no rendering
def _obs(T_cb):
    from ohs.calib.laser_planes import LaserBoardObservation

    return LaserBoardObservation(np.asarray(T_cb, np.float64), np.zeros((4, 2)))


def test_distinct_keeps_the_steadiest_of_each_pose():
    def pose(deg, x):
        return G.make_se3(G.so3_exp([0.0, np.radians(deg), 0.0]), np.array([x, 0.0, 300.0]))

    seq = [pose(0, 0), pose(0.5, 2), pose(1.0, 4), pose(5, 0), pose(5.5, 1), pose(0, 30)]
    speed = [40.0, 5.0, 12.0, 30.0, 31.0, 8.0]
    frames = [T.Frame(i, float(i), _obs(P), {"speed_px_s": sp}) for i, (P, sp) in enumerate(zip(seq, speed))]
    assert [f.index for f in T.distinct(frames)] == [1, 3, 5]


def test_compare_angle_and_offset_at_300_mm():
    old = {"vertical": LaserPlane("vertical", np.array([1.0, 0.0, 0.1]), -20.0)}
    same_n = old["vertical"].normal
    new = {"vertical": LaserPlane("vertical", same_n, old["vertical"].d - 0.5)}
    c = T.compare(new, old)["vertical"]
    assert c["angle_deg"] < 1e-6 and abs(abs(c["offset_at_300mm_mm"]) - 0.5) < 1e-6, c
    turned = {"vertical": LaserPlane("vertical", G.so3_exp([0.0, np.radians(0.2), 0.0]) @ same_n, old["vertical"].d)}
    assert abs(T.compare(turned, old)["vertical"]["angle_deg"] - 0.2) < 1e-3


def test_the_output_is_never_a_calibration_file(tmp_path):
    cal = tmp_path / "calibration.json"
    assert T._is_calibration_path(cal, cal)
    assert T._is_calibration_path(tmp_path / "other" / "calibration.json", cal)
    assert not T._is_calibration_path(tmp_path / "planes.json", cal)
    assert T._is_calibration_path(tmp_path / "CALIBRATION.JSON", cal)
    with pytest.raises(SystemExit):
        T.main([str(tmp_path / "rec"), "--out", str(cal), "--calibration", str(cal)])


# --------------------------------------------------------------------------- the realistic rig, through the real fit
@pytest.fixture(scope="module")
def real_frames():
    from recordings import cached_result

    from ohs.sim.datasets import make_laser_calib_set

    pairs, calib, poses, spec = cached_result(make_laser_calib_set, n_views=16, realistic=True, seed=1, layout="4")
    spec = CharucoSpec(**spec)
    su = T.make_setup(ScannerCalibration(calib.stereo, {}, None), spec, FOUR)
    frames = []
    for k, (left, right) in enumerate(pairs):
        obs, why, info = T.examine(StereoFrame(k, 10.0 + k, left, right), su, check_speed=False)
        if why is None:
            frames.append(T.Frame(k, 10.0 + k, obs, info))
    assert len(frames) >= 14, len(frames)
    return frames, su, calib


def _edit(frames, su, true, name, how, which=None):
    """The frames with laser ``name``'s margin pixels dropped (``how="drop"``) or moved ``how`` px across the
    line, in the frames ``which`` (default all); the pixels told apart by the true planes."""
    from ohs.calib import laser_planes as lpn
    from ohs.vision.laser import line_family

    fam = line_family(name)
    out = []
    for i, f in enumerate(sorted(frames, key=lambda f: f.t)):
        obs = f.obs
        if which is not None and i not in which:
            out.append(f)
            continue
        uv = np.asarray(obs.line_uv[fam], np.float64).reshape(-1, 2)
        n, d = lpn._board_plane(np.asarray(obs.T_cb))
        P = G.ray_plane_intersect(G.pixels_to_rays(uv, su.K), n, d)
        Tm = np.asarray(obs.T_cb)
        margin = obs.page.margin_mask(((P - Tm[:3, 3]) @ Tm[:3, :3])[:, :2], obs.margin_mm)
        dist = {m: np.abs(P @ true[m].normal + true[m].d) for m in true if line_family(m) == fam}
        mine = margin & np.all([dist[name] < dist[m] for m in dist if m != name], axis=0)
        if how == "drop":
            new = uv[~mine]
        else:
            new = uv.copy()
            new[mine, 1 if fam == "horizontal" else 0] += float(how)
        out.append(T.Frame(f.index, f.t, dataclasses.replace(obs, line_uv={**obs.line_uv, fam: new}), f.info))
    return out


def test_the_realistic_rig_gives_usable_planes(real_frames):
    from test_e2e_calibration import plane_errors

    frames, su, calib = real_frames
    ev = T.evaluate(frames, su, calib.lasers)
    assert ev["sufficient"], ev["problems"]
    err = plane_errors(ev["planes"], calib.lasers)
    for name in FOUR:  # the bounds of test_e2e_calibration's realistic laser planes
        assert err[name]["angle_deg"] < 0.05 and abs(err[name]["d_err_mm"]) < 0.15, (name, err[name])
        assert ev["lasers"][name]["region_used"] == "margin" and ev["lasers"][name]["inlier_fraction"] >= T.MIN_INLIER_FRACTION
        assert ev["held_out"]["lasers"][name]["ok"], ev["held_out"]["lasers"][name]


def test_a_laser_missing_from_the_margin_is_not_fitted_and_not_usable(real_frames):
    frames, su, calib = real_frames
    ev = T.evaluate(_edit(frames, su, calib.lasers, "vertical", "drop"), su, calib.lasers)
    assert ev["sufficient"] is False, ev
    # the other family keeps its margin planes (a family's sheets are told apart together, so "vertical_2" falls
    # with "vertical"); each vertical laser is not fitted, or fitted on board + margin and said so loudly
    for name in ("horizontal", "horizontal_2"):
        assert ev["lasers"][name]["region_used"] == "margin", ev["lasers"][name]
    for name in ("vertical", "vertical_2"):
        if name in ev["planes"]:
            assert ev["fallback"] and name in ev["fallback"] and ev["lasers"][name]["region_used"] == "both"
        else:
            assert any(p.startswith(f"{name} NOT fitted: needs more views where its line crosses the white edge")
                       or p.startswith(f"{name} fails the gates") for p in ev["problems"]), ev["problems"]
    assert "vertical" not in ev["planes"] or any("board + margin" in p for p in ev["problems"]), ev["problems"]


def test_a_laser_seen_in_one_half_only_fails_the_held_out_check(real_frames):
    frames, su, calib = real_frames
    halves, _, _ = T._halves(frames, T.HELD_OUT_BLOCKS)
    odd = {i for i, f in enumerate(sorted(frames, key=lambda f: f.t)) if f in halves["odd"]}
    ev = T.evaluate(_edit(frames, su, calib.lasers, "vertical", "drop", which=odd), su, calib.lasers)
    h = ev["held_out"]["lasers"]["vertical"]
    assert h["ok"] is False and ("one half only" in h["verdict"] or "either half" in h["verdict"]), h
    assert ev["sufficient"] is False


def test_a_wrong_plane_fails_the_held_out_check_through_the_real_fit(real_frames):
    frames, su, calib = real_frames
    halves, _, _ = T._halves(frames, T.HELD_OUT_BLOCKS)
    odd = {i for i, f in enumerate(sorted(frames, key=lambda f: f.t)) if f in halves["odd"]}
    bent = _edit(frames, su, calib.lasers, "horizontal_2", 3.0, which=odd)  # the line read 3 px off in half the views
    ho = T.held_out(bent, su.K, FOUR)  # the real fit on each half
    assert ho["lasers"]["horizontal_2"]["ok"] is False, ho["lasers"]["horizontal_2"]
    assert all(ho["lasers"][n]["ok"] for n in ("vertical", "horizontal", "vertical_2")), ho["lasers"]
    ev = T.evaluate(bent, su, calib.lasers)
    assert ev["sufficient"] is False and any("horizontal_2" in p for p in ev["problems"]), ev["problems"]


def test_the_held_out_training_side_leaves_out_poses_next_to_the_checked_ones():
    def pose(deg, x):
        return G.make_se3(G.so3_exp([0.0, np.radians(deg), 0.0]), np.array([x, 0.0, 300.0]))

    # 16 frames, poses far apart except frame 4, nearly the pose of frame 3 (another block)
    seq = [pose(10 * k, 0.0) for k in range(16)]
    seq[4] = pose(30.5, 1.0)
    frames = [T.Frame(i, float(i), _obs(P)) for i, P in enumerate(seq)]
    halves, train, nb = T._halves(frames, 4)
    assert nb == 4 and len(halves["even"]) == len(halves["odd"]) == 8
    tr = {h: [f.index for f in v] for h, v in train.items()}
    # blocks of 4: the frames at a border to the other half are left out of the training side ...
    assert 3 not in tr["even"] and 4 not in tr["odd"] and 0 in tr["even"]
    # ... and so is a frame nearly at the pose of a checked one, wherever it is
    frames[5] = T.Frame(5, 5.0, _obs(pose(0.5, 1.0)))  # block 1 (odd), nearly frame 0's pose (even)
    _, train, _ = T._halves(frames, 4)
    assert 5 not in [f.index for f in train["odd"]] and 0 not in [f.index for f in train["even"]]


def test_the_output_says_unusable_and_the_speed_rule_is_the_steps():
    a = T._track(0.0, np.array([[100.0, 100.0], [200, 100], [100, 200], [200, 200]]), np.arange(4), (1280, 800))
    b = T._track(0.1, a.corners_l + 5.0, np.arange(4), (1280, 800))  # 5 px in 0.1 s: within 9.6 px
    assert T.motion(a, b)[0] is True
    c = T._track(0.1, a.corners_l + 20.0, np.arange(4), (1280, 800))
    assert T.motion(a, c)[0] is False
    d = T._track(0.1, a.corners_l, np.arange(10, 14), (1280, 800))  # no corner in common: unknown
    assert T.motion(a, d) == (None, None) and T.motion(None, a) == (None, None)


# --------------------------------------------------------------------------- round 2 of the review
def test_the_position_gate_is_where_the_points_are_not_at_the_camera():
    entry = {"inlier_fraction": 1.0, "rms_mm": 0.3, "n_inliers": 2000, "n_distinct_poses": 10,
             "normal_std_deg": 0.01, "d_std_mm": 0.5}  # the offset at the origin: a 300 mm lever, not gated
    assert T._gate(entry) == [], T._gate(entry)
    assert T.centroid_std_mm(entry) == pytest.approx(0.3 / np.sqrt(2000))
    bad = T._gate(dict(entry, rms_mm=0.45, n_inliers=16))
    assert any("position uncertain" in b for b in bad), bad


def test_points_and_views_per_half_and_a_fallback_is_not_called_a_disagreement(real_frames, recorded):
    frames, su, calib = real_frames
    halves, _, _ = T._halves(frames, T.HELD_OUT_BLOCKS)
    odd = {i for i, f in enumerate(sorted(frames, key=lambda f: f.t)) if f in halves["odd"]}
    ho = T.held_out(_edit(frames, su, calib.lasers, "vertical", "drop", which=odd), su.K, FOUR)
    h = ho["lasers"]["vertical"]["halves"]
    assert set(h) == {"fit_even_check_odd", "fit_odd_check_even"}
    assert all({"points", "views_with_points", "training_views"} <= set(v) for v in h.values()), h
    assert (h["fit_odd_check_even"]["points"] or 0) < (h["fit_even_check_odd"]["points"] or 0), h
    text = T.summary(recorded[0])
    assert all(any(line.strip().startswith("halves:") for line in text.splitlines()[i:i + 2])
               for i, line in enumerate(text.splitlines()) if line.startswith(tuple(f"  {n}:" for n in FOUR))), text
    # a laser that fell back to board + margin: not checked as a pair, never "the halves disagree"
    ho = T.held_out(frames, su.K, FOUR, region={**{n: "margin" for n in FOUR}, "vertical": "both"})
    v = ho["lasers"]["vertical"]["verdict"]
    assert ho["lasers"]["vertical"]["ok"] is False and "not checked as a pair" in v and "disagree" not in v, v


def test_the_board_is_found_only_in_the_frames_used(views, tmp_path, monkeypatch):
    pairs, calib, spec = views
    rec = _write(tmp_path / "rec", [(pairs[k // 4][0], pairs[k // 4][1], "both") for k in range(16)])
    calls = []
    real = T.detect_charuco
    monkeypatch.setattr(T, "detect_charuco", lambda img, sp: calls.append(1) or real(img, sp))
    result = T.run(rec, ScannerCalibration(calib.stereo, dict(calib.lasers), None), spec, names=FOUR, step=5)
    rep = result["report"]
    assert rep["frames_looked_at"] == 4 and len(calls) == rep["frames_read"] == 10, (len(calls), rep.get("frames_read"))
    assert rep["accepted"] + sum(v for k, v in rep["refused"].items() if k not in ("near_duplicate", "no_lasers_kind")) == 4


def test_the_gates_are_said_to_be_from_the_simulator(recorded, capsys):
    assert "simulator" in T.summary(recorded[0])
    with pytest.raises(SystemExit):
        T.main(["--help"])
    assert "simulator" in capsys.readouterr().out
