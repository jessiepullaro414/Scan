"""Positioning on round reflective targets in the frame pass (``PipelineParams(mode="dots")``, ``ohs.app.dot_pass``;
ENGINE_PLAN X23, task 4).

On a recording whose frames come in turn, with targets on the table round the standing walls and the ring lights on
in the laser frames: the laser frames are positioned on the targets and solved jointly, the dot frames placed between
them, the depth fused there. Pinned here: the poses against the truth, the dot frames placed, the report's block and
the target map, a stretch without targets survived and reported, the refusal of a recording without frame kinds, and
that the mode is off by default (the results of the default mode are pinned byte for byte by
``tests/test_app_process_unchanged.py`` and ``tests/test_app_process_in_turn.py``).
"""
from __future__ import annotations

import csv
import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("open3d")

SOFTWARE = Path(__file__).resolve().parents[1]
if str(SOFTWARE) not in sys.path:
    sys.path.insert(0, str(SOFTWARE))

from ohs.app import dot_pass  # noqa: E402
from ohs.app.pipeline import FramePipeline, PipelineParams  # noqa: E402
from ohs.app.process import ProcessParams, process_recording  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.track.posegraph import read_trajectory  # noqa: E402
from recordings import cached_recording, scan_recording  # noqa: E402

SIZE = (640, 400)
N = 40  # 20 dot frames and 20 laser frames, 0.67 s at 60 frames a second
DOTS = ProcessParams(pipeline=PipelineParams(mode="dots"))
#: bounds at 640 x 400, about twice what this recording measures (the whole path fitted to the truth: median /
#: largest 0.037 / 0.084 mm on the laser frames, 0.040 / 0.072 mm on the dot frames; the first 40 frames of seeds 1
#: and 2 of the same scene measure 0.030 / 0.114 and 0.017 / 0.041 mm, 0.030 / 0.111 and 0.025 / 0.053 mm)
LASER_MEDIAN_MM, LASER_MAX_MM = 0.075, 0.17
DOT_MEDIAN_MM, DOT_MAX_MM = 0.08, 0.15


def _walls_dots(out, seed: int, n_frames: int):
    """The standing walls with targets 50 to 100 mm apart (tools/wall_thickness_study.py fins_dots_scene) in turn."""
    from ohs.sim.datasets import make_scan_recording  # noqa: PLC0415
    from tools.wall_thickness_study import fins_dots_scene  # noqa: PLC0415

    make_scan_recording(out, scene=fins_dots_scene(seed), n_frames=n_frames, fps=60.0, image_size=SIZE, realistic=True,
                        depth_every=0, seed=seed, overwrite=True, light="in_turn")


@pytest.fixture(scope="module")
def rec(tmp_path_factory) -> Path:
    return cached_recording(tmp_path_factory.mktemp("dots") / "rec", _walls_dots, seed=0, n_frames=N)


@pytest.fixture(scope="module")
def run(rec, tmp_path_factory):
    out = tmp_path_factory.mktemp("dots_out") / "out"
    return out, process_recording(rec, out, params=DOTS)


def _blank_laser_frames(src: Path, dst: Path, which: list[int]) -> list[int]:
    """A copy of the recording with the laser frames at positions ``which`` (of the laser frames) black: no target, no
    laser line in them. Returns their frame indices."""
    import cv2  # noqa: PLC0415

    shutil.copytree(src, dst)
    with open(dst / "frames.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    las = [r for r in rows if r["kind"] == "lasers"]
    out = []
    for k in which:
        f = dst / "frames" / las[k]["file"]
        img = cv2.imread(str(f), cv2.IMREAD_GRAYSCALE)
        cv2.imwrite(str(f), np.zeros_like(img))
        out.append(int(las[k]["index"]))
    return out


def test_the_mode_is_off_by_default():
    assert PipelineParams().mode == "markerless" and ProcessParams().pipeline.mode == "markerless"
    assert ProcessParams().dot_params is None and ProcessParams().dot_detector is None


def test_the_frame_pipeline_refuses_the_mode():
    from ohs.sim.nominal import nominal_calibration  # noqa: PLC0415

    with pytest.raises(ValueError, match="process_recording"):
        FramePipeline(nominal_calibration(SIZE), PipelineParams(mode="dots"))


def test_poses_on_targets(rec, run):
    out, rep = run
    d = rep["dot_targets"]
    assert rep["mode"] == "dots" and rep["poses"] == "dot_targets"
    # every laser frame positioned, none refused, the joint solve ran and fits the detector's noise
    lf = d["laser_frames"]
    assert lf["tracked"] == N // 2 and lf["positioned"] == N // 2 and lf["refused"] == {}, lf
    assert lf["stretches_without_pose"] == []
    js = d["joint_solve"]
    assert js["ran"] and js["rms_px"] < 0.15 and js["outliers"] == 0, js
    assert d["targets"]["in_map"] >= 8 and d["targets"]["moved"] == 0
    assert d["targets"]["in_view_per_positioned_frame"]["min"] >= 6
    assert abs(d["camera_spacing_mm"]["used"] - d["camera_spacing_mm"]["calibration"]) < 1e-9
    # the poses against the truth (the estimated world fitted to the true one over the laser frames)
    g = d["ground_truth"]
    assert g["laser_frames"]["n"] == N // 2
    assert g["laser_frames"]["trans_mm"]["median"] < LASER_MEDIAN_MM, g
    assert g["laser_frames"]["trans_mm"]["max"] < LASER_MAX_MM, g
    assert g["laser_frames"]["rot_deg"]["max"] < 0.05, g
    # the dot frames: all placed but the first (no laser frame before it), the placed ones within the bound
    df = d["dot_frames"]
    assert df["candidates"] == N // 2 and df["placed"] == N // 2 - 1 and df["left_out"] == {"at_the_ends": 1}, df
    assert df["left_out_index"] == [0]
    assert df["placing"]["cubic"] + df["placing"]["straight"] == df["placed"]
    assert g["dot_frames"]["n"] == df["placed"]
    assert g["dot_frames"]["trans_mm"]["median"] < DOT_MEDIAN_MM, g
    assert g["dot_frames"]["trans_mm"]["max"] < DOT_MAX_MM, g
    assert rep["warnings"] == []  # one dot frame before the first laser frame: no warning for that alone
    # the pass fused the placed dot frames at those poses, and the laser frames at their own
    assert rep["frames"]["processed"] == df["placed"] and rep["frames"]["without_pose"] == 1
    traj = list(read_trajectory(out / "trajectory.csv"))
    assert [int(r[0]) for r in traj] == list(range(2, N, 2)) and all(bool(r[2]) for r in traj)
    las = list(read_trajectory(out / "laser_trajectory.csv"))
    assert [int(r[0]) for r in las] == list(range(1, N, 2))
    it = rep["frames_in_turn"]
    assert it["laser_frames"]["used"] == N // 2 and it["laser_frames"]["left_out"] == {}
    assert it["placing"]["dot_targets"] == N // 2
    assert rep["lasers"]["frames_with_points"] == N // 2 and rep["lasers"]["n_points_exported"] > 1000
    assert rep["mesh"]["n_faces"] > 10000
    assert rep["params"]["tracking"]["model"].startswith("dot targets")
    # the solved target map
    m = json.loads((out / "dot_targets.json").read_text(encoding="utf-8"))
    assert m["solved"] and len(m["targets"]) == d["targets"]["in_map"] and m["moved"] == []
    assert all(max(t["sigma_mm"]) < 0.3 and t["views"] >= 2 for t in m["targets"].values())
    assert rep["files"]["dot_targets"].endswith("dot_targets.json")


def test_the_target_map_against_the_truth(rec, run):
    """The map's distances between targets as the truth's (the map is in its own world: distances do not move)."""
    out, _ = run
    m = json.loads((out / "dot_targets.json").read_text(encoding="utf-8"))
    truth = json.loads((rec / "ground_truth" / "targets.json").read_text(encoding="utf-8"))
    C = np.array([t["center"] for t in truth["targets"]], dtype=np.float64)
    X = np.array([t["X_mm"] for t in m["targets"].values()])
    # each map target to its true one: the nearest after a rigid fit of the closest pairs
    from tools.wall_thickness_study import rigid_fit  # noqa: PLC0415

    D = np.linalg.norm(X[:, None] - X[None], axis=2)
    gt = RecordingReader(rec).ground_truth_poses()
    las = {int(r[0]): np.asarray(r[3]) for r in read_trajectory(out / "laser_trajectory.csv")}
    idx = sorted(i for i in las if i in gt)
    P = np.array([las[i][:3, 3] + z * las[i][:3, 2] for i in idx for z in (0.0, 250.0)])
    Q = np.array([gt[i][:3, 3] + z * gt[i][:3, 2] for i in idx for z in (0.0, 250.0)])
    A = rigid_fit(P, Q)
    Xw = X @ A[:3, :3].T + A[:3, 3]
    near = np.linalg.norm(Xw[:, None] - C[None], axis=2)
    j = near.argmin(axis=1)
    assert np.all(near[np.arange(len(X)), j] < 1.0)
    Dt = np.linalg.norm(C[j][:, None] - C[j][None], axis=2)
    assert np.abs(D - Dt).max() < 0.1, np.abs(D - Dt).max()


def test_a_stretch_without_targets_is_reported_and_survived(rec, tmp_path):
    blank = _blank_laser_frames(rec, tmp_path / "rec", [8, 9, 10])
    rep = process_recording(tmp_path / "rec", tmp_path / "out", params=DOTS)
    d = rep["dot_targets"]
    lf = d["laser_frames"]
    assert lf["positioned"] == N // 2 - 3 and lf["refused"] == {"no_targets": 3}, lf
    (run,) = lf["stretches_without_pose"]
    assert (run["from_index"], run["to_index"], run["frames"]) == (blank[0], blank[-1], 3), run
    assert run["reasons"] == {"no_targets": 3}
    # the dot frames between the laser frames on either side of the stretch: left out, counted, said
    df = d["dot_frames"]
    assert df["left_out"].get("gap") == 4 and run["dot_frames_left_out"] == 4, df
    assert sorted(df["left_out_index"]) == [0] + [blank[0] - 1 + 2 * k for k in range(4)]
    assert rep["frames"]["processed"] == df["placed"] == N // 2 - 5
    assert any(f"frames {blank[0]} to {blank[-1]}" in w for w in rep["warnings"]), rep["warnings"]
    # the black laser frames carry no pose and add no point; the others do
    it = rep["frames_in_turn"]["laser_frames"]
    assert it["used"] == N // 2 - 3 and it["left_out"] == {"no_targets": 3}
    las = [int(r[0]) for r in read_trajectory(tmp_path / "out" / "laser_trajectory.csv")]
    assert not set(blank) & set(las)
    # the scan is still whole elsewhere, and its poses as good
    assert rep["mesh"]["n_faces"] > 10000
    assert d["ground_truth"]["dot_frames"]["trans_mm"]["max"] < DOT_MAX_MM


def test_one_refused_laser_frame_is_bridged():
    """The placing's gap rule with the roles swapped: one laser frame without a pose between two that have one is
    bridged (twice the usual gap), two are not (three times; ``GAP_FACTOR`` 2.5)."""
    pos = dot_pass.DotPositions()
    for k in range(10):
        pos.index.append(2 * k + 1)
        pos.t.append((2 * k + 1) / 60.0)
        T = np.eye(4)
        T[0, 3] = float(k)
        pos.T_wc.append(None if k in (3, 6, 7) else T)
        pos.reason.append("no_targets" if k in (3, 6, 7) else None)
    dots = [(2 * k, 2 * k / 60.0) for k in range(11)]
    placed = dot_pass.place_dot_frames(dots, pos, max_gap_s=2.5 / 30.0)
    why = {p.index: p.reason for p in placed if p.T_wc is None}
    assert why == {0: "at_the_ends", 12: "gap", 14: "gap", 16: "gap", 20: "at_the_ends"}, why
    # bridged across the one refused frame (laser frame 7): dot frames 6 and 8 placed on the line through it
    by = {p.index: p for p in placed}
    assert by[6].T_wc is not None and by[8].T_wc is not None
    assert abs(by[8].T_wc[0, 3] - 3.5) < 1e-9
    # cuts: a dot frame with a cut between its two laser frames is left out
    placed = dot_pass.place_dot_frames(dots, pos, cuts=[(9.5 / 60.0, 9.6 / 60.0)], max_gap_s=2.5 / 30.0)
    assert {p.index: p.reason for p in placed if p.T_wc is None}[10] == "cut"


def test_a_recording_without_kinds_is_refused(tmp_path):
    rec = scan_recording(tmp_path / "plain", n_frames=2, image_size=SIZE, realistic=True, seed=1, depth_every=0)
    assert not RecordingReader(rec).has_kinds
    with pytest.raises(ValueError, match="frames come in turn"):
        process_recording(rec, tmp_path / "out", params=DOTS)
    assert not (tmp_path / "out").exists()  # refused before anything is written


def test_given_poses_in_the_mode_are_fused_as_given(rec, tmp_path):
    """With poses given (Straighten's or a fuse's second pass) the mode fuses them as any mode does."""
    gt = RecordingReader(rec).ground_truth_poses()
    rep = process_recording(rec, tmp_path / "out", params=DOTS, poses=gt)
    assert rep["poses"] == "given" and "dot_targets" not in rep and rep["mode"] == "dots"
    assert not (tmp_path / "out" / "dot_targets.json").exists()


# --------------------------------------------------------------------------- the review's cases (2026-11-29)
def _counts_add_up(rep: dict, rec: Path) -> None:
    """Every frame read is in exactly one count: the dot frames placed or left out (by reason and by cause), the laser
    frames positioned or refused, the kinds of the recording, the pass's frames and those without a pose."""
    d, it = rep["dot_targets"], rep["frames_in_turn"]
    df, lf = d["dot_frames"], d["laser_frames"]
    assert df["candidates"] == df["placed"] + sum(df["left_out"].values()) == df["placed"] + sum(
        df["left_out_by_cause"].values())
    assert len(df["left_out_index"]) == sum(df["left_out"].values())
    assert rep["frames"]["processed"] == df["placed"] and rep["frames"]["without_pose"] == sum(df["left_out"].values())
    assert lf["tracked"] == lf["positioned"] + sum(lf["refused"].values())
    il = it["laser_frames"]
    assert il["candidates"] == il["used"] + sum(il["left_out"].values()) and il["used"] == lf["positioned"]
    assert il["candidates"] == lf["tracked"] + il["left_out"].get("cut", 0)
    assert sum(it["kinds"].values()) == len(RecordingReader(rec))
    assert sum(r["frames"] for r in lf["stretches_without_pose"]) == sum(lf["refused"].values())


def _set_kinds(src: Path, dst: Path, kinds: dict[int, str]) -> Path:
    """A copy of the recording with the frames of indices ``kinds`` given another kind (mixed, dark)."""
    shutil.copytree(src, dst)
    with open(dst / "frames.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
        names = list(rows[0].keys())
    for r in rows:
        if int(r["index"]) in kinds:
            r["kind"] = kinds[int(r["index"])]
    with open(dst / "frames.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=names)
        w.writeheader()
        w.writerows(rows)
    return dst


def test_the_counts_add_up_on_the_whole_recording(rec, run):
    _counts_add_up(run[1], rec)
    df = run[1]["dot_targets"]["dot_frames"]
    assert df["left_out_by_cause"] == {"scan_end": 1}


def test_an_ambiguous_resolved_pose_carries_no_pose_and_stays_out_of_the_solve(rec, tmp_path, monkeypatch):
    from ohs.track import dot_targets as dt  # noqa: PLC0415

    real_td, real_solve = dt.DotTracker.track_detections, dt.DotTracker.solve
    calls, seen = {"n": 0}, {}

    def flagged(self, *a, **k):
        res = real_td(self, *a, **k)
        calls["n"] += 1
        if calls["n"] == 6 and res.ok:
            res.info["ambiguous_resolved"] = True
            seen["t"] = res.info.get("keyframe"), len(self.frames) - 1
        return res

    def solve(self, *a, **k):
        seen["ok_at_solve"] = [bool(f["ok"]) for f in self.frames]
        return real_solve(self, *a, **k)

    monkeypatch.setattr(dt.DotTracker, "track_detections", flagged)
    monkeypatch.setattr(dt.DotTracker, "solve", solve)
    rep = process_recording(rec, tmp_path / "out", params=DOTS)
    lf = rep["dot_targets"]["laser_frames"]
    assert lf["refused"] == {"ambiguous_resolved": 1} and lf["ambiguous_resolved"] == 1
    assert seen["ok_at_solve"][seen["t"][1]] is False  # taken out of the joint solve
    assert sum(seen["ok_at_solve"]) == N // 2 - 1
    las = [int(r[0]) for r in read_trajectory(tmp_path / "out" / "laser_trajectory.csv")]
    assert 11 not in las and len(las) == N // 2 - 1  # the 6th laser frame (index 11) carries no pose
    # one refused laser frame between two positioned ones is bridged: no dot frame lost, nothing to warn of
    assert rep["dot_targets"]["dot_frames"]["left_out"] == {"at_the_ends": 1} and rep["warnings"] == []
    _counts_add_up(rep, rec)


def test_a_moved_target_is_reported_and_warned(rec, tmp_path, monkeypatch):
    """One target's detections shifted 2.5 px sideways in both eyes from the 8th laser frame on (moved about 1.7 mm):
    marked moved, counted, warned; the poses stay within the bounds."""
    from ohs.track import dot_targets as dt  # noqa: PLC0415

    real = dt.DotTracker.detect
    state = {"n": 0, "X": None}

    def detect(self, left_r, right_r, T_pred=None):
        dl, dr, how = real(self, left_r, right_r, T_pred)
        state["n"] += 1
        if state["n"] < 8 or T_pred is None:
            return dl, dr, how
        if state["X"] is None:  # the map target nearest the middle of the view
            ids = list(self.map)
            X = np.array([self.map[i] for i in ids])
            Pc = (X - T_pred[:3, 3]) @ T_pred[:3, :3]
            state["X"] = X[int(np.argmin(np.hypot(Pc[:, 0] / Pc[:, 2], Pc[:, 1] / Pc[:, 2])))]
        Pc = (state["X"] - T_pred[:3, 3]) @ T_pred[:3, :3]
        for e, det in ((0, dl), (1, dr)):
            Pe = Pc - np.array([e * self.baseline, 0.0, 0.0])
            uv = self.K[:2, :2] @ (Pe[:2] / Pe[2]) + self.K[:2, 2]
            m = np.linalg.norm(det.uv - uv, axis=1) < 4.0 if len(det) else np.zeros(0, bool)
            det.uv = det.uv.copy()
            det.uv[m] += [2.5, 0.0]
        return dl, dr, how

    monkeypatch.setattr(dt.DotTracker, "detect", detect)
    rep = process_recording(rec, tmp_path / "out", params=DOTS)
    d = rep["dot_targets"]
    assert d["targets"]["moved"] >= 1 and len(d["targets"]["moved_ids"]) == d["targets"]["moved"]
    assert any("moved during the scan" in w for w in rep["warnings"]), rep["warnings"]
    m = json.loads((tmp_path / "out" / "dot_targets.json").read_text(encoding="utf-8"))
    assert m["moved"] == d["targets"]["moved_ids"]
    g = d["ground_truth"]
    assert g["laser_frames"]["trans_mm"]["max"] < LASER_MAX_MM and g["dot_frames"]["trans_mm"]["max"] < DOT_MAX_MM
    _counts_add_up(rep, rec)


def test_a_cut_end_to_end(rec, tmp_path):
    """A cut over frames 18 to 22: the dot and laser frames in it are left out and counted as cut; the others are
    placed, none across the cut; nothing is warned (the user cut it)."""
    t = RecordingReader(rec).times()
    a, b = 0.5 * (t[17] + t[18]), 0.5 * (t[22] + t[23])
    cut = tmp_path / "rec"
    shutil.copytree(rec, cut)
    with open(cut / "events.csv", "a", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerow([f"{b:.6f}", "cut", f"{a:.6f},{b:.6f}"])
    rep = process_recording(cut, tmp_path / "out", params=DOTS)
    assert rep["frames"]["cut"] == 3  # dot frames 18, 20, 22
    assert rep["frames_in_turn"]["laser_frames"]["left_out"] == {"cut": 2}  # laser frames 19, 21
    traj = [int(r[0]) for r in read_trajectory(tmp_path / "out" / "trajectory.csv")]
    assert not {18, 20, 22} & set(traj) and len(traj) == N // 2 - 3 - 1
    assert rep["warnings"] == []
    _counts_add_up(rep, cut)


@pytest.mark.parametrize("case", ["step2", "rate_cap", "start_stop"])
def test_frame_step_rate_cap_and_a_start_on_a_laser_frame(rec, tmp_path, case):
    pp = {"step2": ProcessParams(pipeline=DOTS.pipeline, frame_step=2),
          "rate_cap": ProcessParams(pipeline=DOTS.pipeline, max_frame_rate=15.0),
          "start_stop": ProcessParams(pipeline=DOTS.pipeline, start=1, stop=N - 1)}[case]
    rep = process_recording(rec, tmp_path / "out", params=pp)
    d = rep["dot_targets"]
    traj = [int(r[0]) for r in read_trajectory(tmp_path / "out" / "trajectory.csv")]
    las = [int(r[0]) for r in read_trajectory(tmp_path / "out" / "laser_trajectory.csv")]
    if case == "start_stop":  # the first frame read is a laser frame (index 1): dot frame 2 is placed, the last (38) not
        assert las == list(range(1, N - 1, 2)) and traj == list(range(2, N - 2, 2))
        assert d["dot_frames"]["left_out_index"] == [N - 2]
        assert d["dot_frames"]["left_out_by_cause"] == {"scan_end": 1} and rep["warnings"] == []
    else:  # every 2nd dot frame (0, 4, ...) and every 2nd laser frame (1, 5, ...)
        assert rep["frames"]["step"] == 2
        assert las == list(range(1, N, 4)) and traj == list(range(4, N, 4))
        assert d["dot_frames"]["left_out"] == {"at_the_ends": 1} and d["dot_frames"]["left_out_by_cause"] == {
            "scan_end": 1}
        assert rep["warnings"] == []
    assert d["ground_truth"]["dot_frames"]["trans_mm"]["max"] < DOT_MAX_MM
    _counts_add_up(rep, rec)


def test_mixed_and_dark_frames(rec, tmp_path):
    """A mixed dot frame and a dark laser frame are left out of everything and counted; across one dark laser frame
    the dot frames are bridged; across two in a row they are left out as a gap of the recording, not warned of as
    refused laser frames."""
    one = _set_kinds(rec, tmp_path / "one", {10: "mixed", 21: "dark"})
    rep = process_recording(one, tmp_path / "out1", params=DOTS)
    it = rep["frames_in_turn"]
    assert it["left_out_kinds"] == {"mixed": 1, "dark": 1}
    assert rep["dot_targets"]["dot_frames"]["left_out"] == {"at_the_ends": 1} and rep["warnings"] == []
    _counts_add_up(rep, one)
    two = _set_kinds(rec, tmp_path / "two", {21: "dark", 23: "dark"})
    rep = process_recording(two, tmp_path / "out2", params=DOTS)
    df = rep["dot_targets"]["dot_frames"]
    assert df["left_out"] == {"at_the_ends": 1, "gap": 3} and df["left_out_by_cause"] == {"scan_end": 1,
                                                                                          "recording_gap": 3}
    assert sorted(df["left_out_index"]) == [0, 20, 22, 24]
    assert rep["warnings"] == []
    _counts_add_up(rep, two)


def test_a_refused_first_laser_frame_is_warned_of(rec, tmp_path):
    """The first laser frame refused: dot frame 0 is lost anyway (the scan's end), dot frame 2 because of it."""
    blank = _blank_laser_frames(rec, tmp_path / "rec", [0])
    rep = process_recording(tmp_path / "rec", tmp_path / "out", params=DOTS)
    df = rep["dot_targets"]["dot_frames"]
    assert blank == [1] and sorted(df["left_out_index"]) == [0, 2]
    assert df["left_out_by_cause"] == {"scan_end": 1, "laser_frame_refused": 1}
    (w,) = [w for w in rep["warnings"] if "dot frames were left out" in w]
    assert w.startswith("Positioning on targets: 1 of 20 dot frames") and "frames 1 to 1" in w
    _counts_add_up(rep, tmp_path / "rec")


@pytest.mark.parametrize("how", ["raises", "none"])
def test_a_failed_or_skipped_joint_solve_is_said(rec, tmp_path, monkeypatch, how):
    from ohs.track import dot_targets as dt  # noqa: PLC0415

    def solve(self, *a, **k):
        if how == "raises":
            raise RuntimeError("the solve broke")
        return None

    monkeypatch.setattr(dt.DotTracker, "solve", solve)
    rep = process_recording(rec, tmp_path / "out", params=DOTS)
    js = rep["dot_targets"]["joint_solve"]
    assert js["ran"] is False and js["failed"] is (how == "raises")
    (w,) = [w for w in rep["warnings"] if "joint solve" in w]
    assert "the positions are the tracker's own" in w
    assert ("failed (RuntimeError: the solve broke)" in w) if how == "raises" else ("did not run" in w)
    # the frames keep the tracker's own poses: all positioned, the scan made
    assert rep["dot_targets"]["laser_frames"]["positioned"] == N // 2 and rep["mesh"]["n_faces"] > 10000
    m = json.loads((tmp_path / "out" / "dot_targets.json").read_text(encoding="utf-8"))
    assert m["solved"] is False


def test_a_frame_the_solve_did_not_place_again_carries_no_pose(rec, tmp_path, monkeypatch):
    from ohs.track import dot_targets as dt  # noqa: PLC0415

    real = dt.DotTracker.solve
    hit = {}

    def solve(self, *a, **k):
        res = real(self, *a, **k)
        k_ = next(k for k, f in enumerate(self.frames) if f.get("placed_by_solve") == "refit")
        self.frames[k_]["placed_by_solve"] = None  # as if its refit had failed
        hit["k"] = k_
        return res

    monkeypatch.setattr(dt.DotTracker, "solve", solve)
    rep = process_recording(rec, tmp_path / "out", params=DOTS)
    lf = rep["dot_targets"]["laser_frames"]
    assert lf["refused"] == {"not_re_placed": 1} and lf["positioned"] == N // 2 - 1
    assert any("could not be placed again on the solved map" in w for w in rep["warnings"])
    _counts_add_up(rep, rec)


def test_no_targets_at_all_is_refused_and_leaves_no_folder(rec, tmp_path):
    _blank_laser_frames(rec, tmp_path / "rec", list(range(N // 2)))
    with pytest.raises(ValueError, match="no dot frame .* could be placed"):
        process_recording(tmp_path / "rec", tmp_path / "out", params=DOTS)
    assert not (tmp_path / "out").exists()
    # a folder that was there before is never removed
    (tmp_path / "mine").mkdir()
    with pytest.raises(ValueError, match="could be placed"):
        process_recording(tmp_path / "rec", tmp_path / "mine", params=DOTS)
    assert (tmp_path / "mine").is_dir()


# --------------------------------------------------------------------------- the second pass (x23e), synthetic
def _sim_pass(monkeypatch, C, Nn, poses, edit=None, recover=True, seed=0, params=None, **kw):
    """The laser frames' positioning (the real ``position_laser_frames``) on simulated detections of targets ``C``
    (normals ``Nn``) seen from ``poses`` (``simulate_detections``: 1280 x 800, 0.015 px); ``edit(k, dl, dr, il, ir)``
    may change frame ``k``'s detections. Returns the positions and the report's block (truth: ``poses``)."""
    from types import SimpleNamespace  # noqa: PLC0415

    from test_track_dot_targets import SIG, B as BS, K as KS  # noqa: PLC0415

    from ohs.track import dot_targets as dt  # noqa: PLC0415

    rng = np.random.default_rng(seed)
    dets = {}
    for k, T in enumerate(poses):
        dl, dr, il, ir = dt.simulate_detections(C, Nn, 6.0, T, KS, BS, sigma_px=SIG, rng=rng)
        if edit is not None:
            dl, dr = edit(k, dl, dr, il, ir)
        dets[2 * k + 1] = (dl, dr)
    monkeypatch.setattr(dt.DotTracker, "detect", lambda self, left, right, T_pred=None: (*dets[int(left)], "full"))

    def laser_frame(f, keep_images=False):
        return SimpleNamespace(index=f.index, t=f.t_host, laser_points=None, left_r=f.index, right_r=f.index,
                               lines=None, lines_right=None)

    pipe = SimpleNamespace(K=KS, baseline=BS, image_size=(1280, 800), laser_frame=laser_frame)
    frames = [SimpleNamespace(index=2 * k + 1, t_host=(2 * k + 1) / 60.0) for k in range(len(poses))]
    pos = dot_pass.position_laser_frames(frames, pipe, params, recover=recover, **kw)
    gt = {2 * k + 1: T for k, T in enumerate(poses)}
    block, warns = dot_pass.dot_report(pos, [], [], float("inf"), params, None, gt)
    lf = block["laser_frames"]
    assert lf["tracked"] == lf["positioned"] + sum(lf["refused"].values())  # every frame counted once
    assert sum(r["frames"] for r in lf["stretches_without_pose"]) == sum(lf["refused"].values())
    return pos, block, warns


def _only(det, ids, keep):
    """The detections of the targets in ``keep`` (``ids``: each detection's target)."""
    from ohs.vision.targets import TargetDetections  # noqa: PLC0415

    m = np.isin(ids, list(keep))
    return TargetDetections(det.uv[m], det.axes[m], det.angle[m], det.sigma_px[m], det.peak[m], det.saturated[m],
                            det.ring[m], det.fit_rms_px[m])


def _errors(pos, poses):
    """Per positioned laser frame (row): the pose error (deg, mm) against the truth, the estimated world fitted to the
    true one as ``dot_report`` does."""
    from ohs.geometry import invert_se3, pose_error  # noqa: PLC0415

    las = [(k, T) for k, T in enumerate(pos.T_wc) if T is not None]
    A = dot_pass._rigid(np.array([T[:3, 3] + z * T[:3, 2] for _, T in las for z in (0.0, 250.0)]),
                        np.array([poses[k][:3, 3] + z * poses[k][:3, 2] for k, _ in las for z in (0.0, 250.0)]))
    return {k: pose_error(invert_se3(A) @ poses[k], T) for k, T in las}


def _seen_in_both(C, Nn, poses):
    from test_track_dot_targets import B as BS, K as KS  # noqa: PLC0415

    from ohs.track.dot_targets import simulate_detections  # noqa: PLC0415

    out = []
    for T in poses:
        _, _, il, ir = simulate_detections(C, Nn, 6.0, T, KS, BS, sigma_px=0.0)
        out.append(set(np.intersect1d(il, ir).tolist()))
    return out


def _three_spread(C, ids):
    """Three of ``ids`` far apart (the largest triangle)."""
    import itertools  # noqa: PLC0415

    ids = sorted(ids)
    best = max(itertools.combinations(ids, 3),
               key=lambda t: np.linalg.norm(np.cross(C[t[1]] - C[t[0]], C[t[2]] - C[t[0]])))
    return set(best)


def test_views_the_detector_did_not_take_are_counted(monkeypatch):
    """x23h: views of targets the detector does not take (partly hidden by something nearer, or a line brighter than the
    film on the dot) are not lost in silence: the report counts them over the laser frames, both eyes, by gate
    (``targets.views_not_taken``); the detector's other refusals (no fit, too faint: mostly no target) are not."""
    from test_track_dot_targets import sweep, table  # noqa: PLC0415

    C, Nn = table(3)
    poses = sweep(12, -60.0, 60.0)

    def edit(k, dl, dr, il, ir):
        dl.rejected.update({"hidden": k % 3, "bright_line": 1 if k == 4 else 0, "fit": 7})
        dr.rejected.update({"hidden": 1 if k == 0 else 0, "bright_line": 2 if k >= 6 else 0, "flat": 3})
        if k in (4, 9):  # the tracker's own: a view lit with no laser line near (lit_unexplained)
            dl.lit_px = np.zeros(len(dl))
            dl.lit_px[0] = 100.0
        return dl, dr

    _, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit)
    assert b["laser_frames"]["positioned"] == 12
    assert b["targets"]["views_not_taken"] == {"hidden": sum(k % 3 for k in range(12)) + 1, "bright_line": 1 + 2 * 6,
                                               "lit_no_laser": 2}


def test_frames_before_the_map_began_are_positioned_afterwards(monkeypatch):
    """The first 8 laser frames see 3 targets (the map begins at 4): refused as ``not_initialized`` in time order;
    the second pass walks back from the first positioned frame and positions all 8 against the map (measured: 0.056 mm,
    0.012 degree at most; the frames with 10 or more targets 0.016 mm: three targets fix a pose less well, task 3)."""
    from test_track_dot_targets import sweep, table  # noqa: PLC0415

    C, Nn = table(3)
    poses = sweep(30, -150.0, 150.0)
    seen = _seen_in_both(C, Nn, poses)
    three = _three_spread(C, set.intersection(*seen[:9]))

    def edit(k, dl, dr, il, ir):
        return (_only(dl, il, three), _only(dr, ir, three)) if k < 8 else (dl, dr)

    from ohs.track.dot_targets import DotParams  # noqa: PLC0415

    pos0, b0, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, recover=False)
    assert b0["laser_frames"]["refused"] == {"not_initialized": 8}
    # by default a pose on exactly three targets is refused (x23e review, M1): the 8 frames walked are, and counted
    _, bd, _ = _sim_pass(monkeypatch, C, Nn, poses, edit)
    assert bd["laser_frames"]["refused"] == {"on_three_targets": 8}, bd["laser_frames"]["refused"]
    # the walk itself, with such poses allowed
    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, params=DotParams(refuse_three_targets=False))
    lf = b["laser_frames"]
    assert lf["positioned"] == 30 and lf["refused"] == {}, lf
    assert lf["on_three_targets"] == 8
    assert lf["second_pass"]["positioned"] == {"walk": 8, "segment": 0}
    assert lf["second_pass"]["positioned_index"] == [2 * k + 1 for k in range(8)]
    e = _errors(pos, poses)
    assert max(e[k][1] for k in range(8)) < 0.1 and max(e[k][0] for k in range(8)) < 0.02, e
    assert max(e[k][1] for k in range(8, 30)) < 0.03 and max(e[k][0] for k in range(8, 30)) < 0.01, e
    g = b["ground_truth"]
    assert g["laser_frames_second_pass"]["n"] == 8 and g["laser_frames_first_pass"]["n"] == 22


@pytest.mark.parametrize("case", ["regular_grid", "nearly_in_a_line", "moved_target"])
def test_the_second_pass_never_places_a_frame_badly(monkeypatch, case):
    """The nasty cases of the second pass: the first 8 laser frames see 3 targets (refused in time order) that are
    corners of a regular grid (a shift by one pitch fits as well), or nearly in a line (a triangle 4 mm high), or one
    of which was moved 1.5 mm after them (its map place is where later frames see it). Whatever the second pass
    positions is within 0.1 mm and 0.02 degree of the truth (three targets: 0.057 mm is the pose's own spread, task 3);
    what it cannot tell is refused and counted. (A regular grid over the whole table is not used: there the first
    pass itself, unchanged, gives frames of two worlds a pose, x23e NOTES.)"""
    from test_track_dot_targets import sweep, table  # noqa: PLC0415

    poses = sweep(30, -150.0, 150.0)
    C, Nn = table(3)
    if case == "regular_grid":  # a regular grid where the scan begins, the scattered targets beyond it
        gx, gy = np.meshgrid(np.arange(-400.0, -99.0, 50.0), np.arange(-300.0, 301.0, 50.0))
        C = np.vstack([np.c_[gx.ravel(), gy.ravel(), np.zeros(gx.size)], C[C[:, 0] > -60.0]])
        Nn = np.tile([0.0, 0.0, 1.0], (len(C), 1))
    seen = _seen_in_both(C, Nn, poses)
    common = set.intersection(*seen[:9])
    if case == "regular_grid":  # an L of three grid neighbours
        a = min(common, key=lambda i: np.linalg.norm(C[i, :2] - C[sorted(common)].mean(0)[:2]))
        three = {a} | {j for j in common if np.isclose(np.linalg.norm(C[j] - C[a]), 50.0)
                       and (np.isclose(C[j, 0], C[a, 0]) or np.isclose(C[j, 1], C[a, 1]))}
        three = set(sorted(three)[:3])
    elif case == "nearly_in_a_line":
        a, b = sorted(common, key=lambda i: C[i, 0])[0], sorted(common, key=lambda i: C[i, 0])[-1]
        mid = 0.5 * (C[a] + C[b]) + np.array([0.0, 4.0, 0.0])
        C = np.vstack([C, mid])
        Nn = np.vstack([Nn, [0.0, 0.0, 1.0]])
        three = {a, b, len(C) - 1}
        seen = _seen_in_both(C, Nn, poses)
    else:
        three = _three_spread(C, common)
    assert len(three) == 3
    C_early = C.copy()
    if case == "moved_target":  # where the first frames saw it: 1.5 mm off the place every later frame sees
        C_early[sorted(three)[0]] += [1.5, 0.0, 0.0]
    from test_track_dot_targets import B as BS, K as KS  # noqa: PLC0415

    from ohs.track.dot_targets import simulate_detections  # noqa: PLC0415

    rng = np.random.default_rng(5)

    def edit(k, dl, dr, il, ir):
        if k >= 8:
            return dl, dr
        dl, dr, il, ir = simulate_detections(C_early, Nn, 6.0, poses[k], KS, BS, sigma_px=0.015, rng=rng)
        return _only(dl, il, three), _only(dr, ir, three)

    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit)
    lf = b["laser_frames"]
    e = _errors(pos, poses)
    assert all(err[1] < 0.1 and err[0] < 0.02 for err in e.values()), (case, e, lf)
    assert lf["positioned"] >= 22, lf
    if case == "nearly_in_a_line":
        assert lf["second_pass"]["positioned"]["walk"] == 0 and set(lf["refused"]) <= {"targets_in_a_line",
                                                                                        "not_initialized"}, lf
    if case == "moved_target":  # two good targets left: never a pose
        assert lf["second_pass"]["positioned"]["walk"] == 0, lf
    if case == "regular_grid":
        # the corners of a grid patch: the prediction chooses (low trust) or the search refuses. This covers the second
        # pass beside a small grid patch whose first pass is right; it does NOT cover a scan over a grid accurate to
        # under 0.1 mm, where the first pass itself gives frames of several worlds a pose (the coordinator plans
        # that as its own task; x23e NOTES)
        assert lf["second_pass"]["positioned"]["walk"] == 0, lf
        assert set(lf["refused"]) <= {"ambiguous_resolved", "ambiguous", "not_initialized"}, lf


def test_a_segment_that_shares_no_targets_is_refused_and_counted(monkeypatch):
    """The scan leaves the targets' map for another part of the table and comes back: the frames in between see only
    targets not in the map (``no_match`` in time order). The second pass builds them a map segment of their own, which
    shares no target with the scan's map: the join is refused, its frames carry no pose (``segment_not_joined``,
    counted, warned), every other frame keeps its pose."""
    from test_track_dot_targets import look_at, table  # noqa: PLC0415

    C, Nn = table(3, half=(900.0, 300.0))
    poses = []
    for k in range(30):
        x = (-500.0 + 8.0 * k) if (k < 10 or k >= 20) else (400.0 + 8.0 * (k - 10))
        poses.append(look_at([x, -60.0, 240.0], [0.8 * x, 0.0, 0.0]))
    pos0, b0, _ = _sim_pass(monkeypatch, C, Nn, poses, recover=False)
    r0 = b0["laser_frames"]["refused"]
    assert sum(r0.values()) == 10 and set(r0) <= {"no_match", "not_enough_evidence"}, r0
    pos_off, b_off, _ = _sim_pass(monkeypatch, C, Nn, poses)  # segments are off by default: first-pass reasons
    ro = b_off["laser_frames"]["refused"]
    assert sum(ro.values()) == 10 and dot_pass.SEGMENT_NOT_JOINED not in ro, ro
    assert b_off["laser_frames"]["second_pass"]["segments"] == []
    pos, b, warns = _sim_pass(monkeypatch, C, Nn, poses, segments=True)
    lf = b["laser_frames"]
    assert lf["refused"].get(dot_pass.SEGMENT_NOT_JOINED, 0) >= 3 and lf["positioned"] == 20, lf
    (seg,) = [s for s in lf["second_pass"]["segments"] if s["positioned_in_segment"] >= 3]
    assert seg["joined"] is False and seg["why_not"].startswith("no_join"), seg
    assert any("could not be joined to the rest of the scan" in w and seg["why_not"] in w for w in warns), warns
    e = _errors(pos, poses)
    assert all(err[1] < 0.05 for err in e.values())


def test_a_segment_is_joined_when_the_scan_comes_by_its_targets_later(monkeypatch):
    """Frames 12 to 19 see a part of the table the map does not hold yet, with two frames on either side that see
    two targets only. The scan comes by that part later (frames 22 to 29), so the map holds their targets in the end.
    With the walks switched off (here they find these frames by the search, as the tracker would), the second pass
    tracks them as a map segment of their own and joins it (the search's evidence, verified by a joint solve): all 8
    positioned, within 0.05 mm and 0.01 degree."""
    from test_track_dot_targets import look_at, table  # noqa: PLC0415

    C, Nn = table(3, half=(800.0, 300.0))
    xs = ([-300.0 + 8.0 * k for k in range(10)] + [-200.0, -100.0] + [300.0 + 8.0 * k for k in range(8)]
          + [200.0, 100.0] + [-300.0 + 85.0 * k for k in range(8)])
    poses = [look_at([x, -60.0, 240.0], [0.8 * x, 0.0, 0.0]) for x in xs]

    def edit(k, dl, dr, il, ir):
        if k in (10, 11, 20, 21):
            two = set(np.intersect1d(il, ir)[:2].tolist())
            return _only(dl, il, two), _only(dr, ir, two)
        return dl, dr

    pos0, b0, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, recover=False)
    assert b0["laser_frames"]["positioned"] == 18, b0["laser_frames"]["refused"]
    monkeypatch.setattr(dot_pass, "_walk_all", lambda *a: 0)
    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, segments=True)
    lf = b["laser_frames"]
    assert lf["positioned"] == 26 and lf["refused"] == {"not_enough_targets": 4}, lf
    assert lf["second_pass"]["positioned"] == {"walk": 0, "segment": 8}, lf["second_pass"]
    (seg,) = [s for s in lf["second_pass"]["segments"] if s["joined"]]
    assert seg["positioned_in_segment"] == 8 and seg["shared_targets"] >= 4, seg
    e = _errors(pos, poses)
    assert all(err[1] < 0.05 and err[0] < 0.01 for err in e.values()), e


# --------------------------------------------------------------------------- the review's mends (x23e, M1 to M5)
def _three_ok():
    from ohs.track.dot_targets import DotParams  # noqa: PLC0415

    return DotParams(refuse_three_targets=False)


#: the walk's own tests run on frames of three targets: with such poses allowed (by default they are refused)
_THREE_OK = _three_ok()


def _three_early(case, n_early=8, nf=30):
    """The review's cases: the first ``n_early`` frames see 3 targets: nearly in a line (``line<h>``: the third ``h``
    mm off the line between two 330 mm apart), or spread with one seen ``m`` mm off the place later frames see it
    (``moved<m>``), or spread (``spread``). Returns (C, Nn, poses, edit)."""
    from test_track_dot_targets import B as BS, K as KS, sweep, table  # noqa: PLC0415

    from ohs.track.dot_targets import simulate_detections  # noqa: PLC0415

    poses = sweep(nf, -150.0, 150.0)
    C, Nn = table(3)
    common = set.intersection(*_seen_in_both(C, Nn, poses)[:n_early + 1])
    if case.startswith("line"):
        a, b = sorted(common, key=lambda i: C[i, 0])[0], sorted(common, key=lambda i: C[i, 0])[-1]
        C = np.vstack([C, 0.5 * (C[a] + C[b]) + [0.0, float(case[4:]), 0.0]])
        Nn = np.vstack([Nn, [0.0, 0.0, 1.0]])
        three = {a, b, len(C) - 1}
    else:
        three = _three_spread(C, common)
    C_early = C.copy()
    if case.startswith("movedz"):  # out of the targets' plane: the three stay congruent, nothing in the frame shows it
        C_early[sorted(three)[0]] += [0.0, 0.0, float(case[6:])]
    elif case.startswith("moved"):
        C_early[sorted(three)[0]] += [float(case[5:]), 0.0, 0.0]
    rng = np.random.default_rng(5)

    def edit(k, dl, dr, il, ir):
        if k >= n_early:
            return dl, dr
        dl, dr, il, ir = simulate_detections(C_early, Nn, 6.0, poses[k], KS, BS, sigma_px=0.015, rng=rng)
        return _only(dl, il, three), _only(dr, ir, three)

    return C, Nn, poses, edit


@pytest.mark.parametrize("case", ["line9", "line12", "line20", "moved0.3"])
def test_no_pose_too_uncertain_for_the_work_is_given(monkeypatch, case):
    """The review's M1: frames on 3 targets nearly in a line (a triangle 9, 12 or 20 mm high, over the 8 mm gate) or
    with one of them 0.3 mm off its place (inside the match's tolerance) were given poses 0.4 to 1.6 mm wrong. A frame
    whose pose, mapped to points 250 mm in front of the camera across the view, is less sure than
    ``DotParams.max_view_sigma_mm`` carries no pose (``pose_too_uncertain``, counted): no frame kept is more than 0.2 mm
    or 0.05 degree off, and the frames on exactly three targets are counted."""
    C, Nn, poses, edit = _three_early(case)
    pos, b, warns = _sim_pass(monkeypatch, C, Nn, poses, edit)
    lf = b["laser_frames"]
    e = _errors(pos, poses)
    assert all(err[1] < 0.2 and err[0] < 0.05 for err in e.values()), (case, {k: v for k, v in e.items() if k < 8})
    assert lf["positioned"] >= 22 and lf["refused"].get("pose_too_uncertain", 0) >= 1, lf
    assert "on_three_targets" in lf


def test_the_gate_takes_the_trackers_covariance_too(monkeypatch):
    """With poses on three targets allowed, one of them 0.3 mm off its place along their plane: after the joint solve
    the frames' covariance is small (0.02 to 0.03 mm) though they are 0.5 to 0.7 mm off; the tracker's covariance
    (0.12 to 7 mm) is what refuses them (x23e cov_honest.py). No frame kept more than 0.2 mm off."""
    C, Nn, poses, edit = _three_early("moved0.3")
    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, params=_THREE_OK)
    e = _errors(pos, poses)
    assert all(err[1] < 0.2 for err in e.values()), {k: v for k, v in e.items() if k < 8}
    assert b["laser_frames"]["refused"].get("pose_too_uncertain", 0) >= 6, b["laser_frames"]


def test_a_target_moved_out_of_the_plane_of_three_is_not_seen_by_the_gate(monkeypatch):
    """What the gate cannot do (the review's M1, measured): one of the 3 targets 0.3 mm off its place across their plane
    leaves them congruent, so the frame's pose tilts unseen and passes the gate (here 0.2 to 0.27 mm off; the bound
    on such a frame is about the move itself). Such frames are counted (``on_three_targets``) when allowed
    (``DotParams(refuse_three_targets=False)``); by default they carry no pose and no frame kept is more than 0.05 mm
    off."""
    C, Nn, poses, edit = _three_early("movedz0.3")
    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, params=_THREE_OK)
    lf = b["laser_frames"]
    assert lf["on_three_targets"] >= 6, lf
    e = _errors(pos, poses)
    assert max(e[k][1] for k in range(8) if k in e) < 0.4  # the bound on a move of 0.3 mm, about the move itself
    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit)
    lf = b["laser_frames"]
    assert lf["refused"].get("on_three_targets", 0) >= 6 and lf["on_three_targets"] == 0, lf
    e = _errors(pos, poses)
    assert all(err[1] < 0.05 for err in e.values()), e


def test_a_failing_second_pass_leaves_the_first_pass_as_it_was(monkeypatch):
    """The review's M2: anything raised in the second pass (here a singular matrix in a walk) leaves the first pass's
    result exactly (poses, reasons, map, solve), with a warning and the report saying why."""
    from ohs.track import dot_targets as dt  # noqa: PLC0415

    C, Nn, poses, edit = _three_early("spread")
    pos0, b0, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, recover=False)

    def boom(self, *a, **k):
        raise np.linalg.LinAlgError("singular matrix (injected)")

    monkeypatch.setattr(dt.DotTracker, "track_detections_from", boom)
    pos, b, warns = _sim_pass(monkeypatch, C, Nn, poses, edit)
    assert pos.reason == pos0.reason
    assert all((T is None and T0 is None) or np.array_equal(T, T0) for T, T0 in zip(pos.T_wc, pos0.T_wc))
    js, js0 = dict(b["joint_solve"]), dict(b0["joint_solve"])
    js.pop("seconds"), js0.pop("seconds")
    assert b["targets"]["in_map"] == b0["targets"]["in_map"] and js == js0
    sp = b["laser_frames"]["second_pass"]
    assert "LinAlgError" in sp["failed"] and sp["positioned"] == {"walk": 0, "segment": 0}, sp
    assert any("second pass" in w and "failed" in w for w in warns), warns


def test_the_walk_predicts_one_step_on_as_the_first_pass_does(monkeypatch):
    """The review's M3: the camera moves 19 mm between laser frames (more than the prediction's 15 mm reach): the first 6
    frames on 3 targets are walked back to only with the prediction moved one step on at the rate of the two positioned
    frames beside them (as the first pass predicts); every one of them positioned."""
    from test_track_dot_targets import sweep  # noqa: PLC0415

    C, Nn, _, edit = _three_early("spread", n_early=6, nf=17)
    poses = sweep(17, -150.0, 150.0)
    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, params=_THREE_OK)
    lf = b["laser_frames"]
    assert lf["second_pass"]["positioned"]["walk"] == 6, lf
    e = _errors(pos, poses)
    assert all(err[1] < 0.2 for err in e.values()), e


def test_the_walk_goes_past_a_frame_it_cannot_position(monkeypatch):
    """The review's M3: frame 4 of the first 8 (on 3 targets) sees 2 only. Walking back from frame 8, the walk goes on
    past it (``WALK_MAX_MISSES``) with the prediction one step past the last frame it positioned, and positions 0 to 3."""
    C, Nn, poses, edit3 = _three_early("spread")

    def edit(k, dl, dr, il, ir):
        dl, dr = edit3(k, dl, dr, il, ir)
        if k == 4:
            dl, dr = _only(dl, np.arange(len(dl)), {0, 1}), _only(dr, np.arange(len(dr)), {0, 1})
        return dl, dr

    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, params=_THREE_OK)
    rec = b["laser_frames"]["second_pass"]["positioned_index"]
    assert {1, 3, 5, 7} <= set(rec) and 9 not in rec, rec  # rows 0 to 3 (indices 1 to 7), not row 4 (index 9)


def test_the_walk_starts_only_from_frames_the_solve_placed(monkeypatch):
    """The review's M3: the frame next to the refused ones was not placed again by the joint solve (its pose is not in
    the solved map to the same trust): no walk starts from it, so the frames before it stay refused."""
    from ohs.track import dot_targets as dt  # noqa: PLC0415

    C, Nn, poses, edit = _three_early("spread")
    real = dt.DotTracker.solve
    calls = {"n": 0}

    def solve(self, *a, **k):
        res = real(self, *a, **k)
        calls["n"] += 1
        if calls["n"] == 1:  # the first solve: frame 8 (the map's first, stored first) as if its refit had failed
            j = next(j for j, f in enumerate(self.frames) if abs(f["t"] - 17 / 60.0) < 1e-9)
            self.frames[j]["placed_by_solve"] = None
        return res

    monkeypatch.setattr(dt.DotTracker, "solve", solve)
    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, edit, params=_THREE_OK)
    assert b["laser_frames"]["second_pass"]["positioned"]["walk"] == 0, b["laser_frames"]
    assert all(pos.T_wc[k] is None for k in range(8))


def test_segments_need_five_shared_targets(monkeypatch):
    """The review's M4: a join needs at least five shared targets (else refused, the cause named)."""
    assert dot_pass.SEGMENT_MIN_SHARED == 5


@pytest.mark.parametrize("where", ["before_store", "after_store"])
def test_a_tracker_exception_on_one_frame_is_survived(rec, tmp_path, monkeypatch, where):
    """The tracker raises on the 5th laser frame (before it stored the frame, or after): that frame is left out
    (tracker_error), the tracker is not trusted after it (after_tracker_error), the frames before are solved and
    kept, the scan is made and warned of."""
    from ohs.track import dot_targets as dt  # noqa: PLC0415

    name = "track" if where == "before_store" else "_finish"
    real = getattr(dt.DotTracker, name)
    calls = {"n": 0}

    def bad(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 5:
            if where == "after_store":
                assert len(self.frames) == 5  # stored, then the call fails
            raise RuntimeError("boom")
        return real(self, *a, **k)

    monkeypatch.setattr(dt.DotTracker, name, bad)
    rep = process_recording(rec, tmp_path / "out", params=DOTS)
    lf = rep["dot_targets"]["laser_frames"]
    assert lf["refused"] == {"tracker_error": 1, "after_tracker_error": N // 2 - 5}, lf
    assert lf["positioned"] == 4
    assert any("failed on laser frame 9 (RuntimeError: boom)" in w for w in rep["warnings"]), rep["warnings"]
    las = [int(r[0]) for r in read_trajectory(tmp_path / "out" / "laser_trajectory.csv")]
    assert las == [1, 3, 5, 7]
    df = rep["dot_targets"]["dot_frames"]
    assert df["placed"] == 3 and df["left_out_by_cause"].get("laser_frame_refused") == N // 2 - 4
    assert rep["dot_targets"]["ground_truth"]["dot_frames"]["trans_mm"]["max"] < DOT_MAX_MM
    _counts_add_up(rep, rec)


# --------------------------------------------------------------------------- a layout that repeats exactly (x23g)
def _repeat_layout(kind: str, seed: int, nf: int = 30):
    """Targets on the table (z = 0, facing up) and the sweep over them (``sweep(nf, -150, 150)``). ``grid``: an exact
    50 mm grid over 800 x 600 mm; ``grid<s>``: each target ``s`` mm off it (1 sigma per axis); ``ring``: three rings
    of 12 at 150 mm radius, 300 mm apart, exact (``ring<s>``: ``s`` mm off); ``sparse<s>``: a 100 mm grid ``s`` mm
    off, the camera low (140 mm) so that 4 to 6 are in view; ``gridoff``: the exact grid and 6 targets well off it (15
    mm or more from a node); ``sheet2``: a printed sheet, 12 x 8 targets 25 mm apart, with targets stuck by hand round
    it (the review's layout); ``mixed``: an exact grid where the scan begins (x < -50) and targets stuck by hand beyond
    (x > 0), the sweep from one to the other; ``hand<s>``: the grid with ``s`` mm of scatter (a careful hand);
    ``table``: dart-thrown, 50 to 100 mm apart (stickers put on by hand). The scatter and the rings as the review's
    ``pr.py`` makes them (x23g_review). Returns (C, Nn, poses)."""
    from test_track_dot_targets import look_at, sweep, table  # noqa: PLC0415

    rng = np.random.default_rng(100 + seed)

    def grid(pitch=50.0, hx=400.0, hy=300.0):
        gx, gy = np.meshgrid(np.arange(-hx, hx + 1e-6, pitch), np.arange(-hy, hy + 1e-6, pitch))
        return np.c_[gx.ravel(), gy.ravel()]

    def scat(xy, s):
        return xy + rng.normal(0.0, s, xy.shape) if s > 0 else xy

    poses = sweep(nf, -150.0, 150.0)
    if kind == "grid":
        xy = grid()
    elif kind.startswith("grid") and kind[4:].replace(".", "").isdigit():
        xy = scat(grid(), float(kind[4:]))
    elif kind.startswith("hand"):
        xy = scat(grid(), float(kind[4:]))
    elif kind.startswith("ring"):
        th = np.arange(12) * 2 * np.pi / 12
        xy = np.vstack([np.c_[150 * np.cos(th) + x0, 150 * np.sin(th)] for x0 in (-300.0, 0.0, 300.0)])
        xy = scat(xy, float(kind[4:]) if len(kind) > 4 else 0.0)
    elif kind.startswith("sparse"):
        xy = scat(grid(100.0), float(kind[6:]))
        poses = []
        for k in range(nf):
            u = k / max(nf - 1, 1)
            x = -200.0 + 400.0 * u
            poses.append(look_at([x, -30.0 + 20 * math.sin(6 * u), 140.0 + 10 * math.cos(5 * u)],
                                 [0.8 * x, 5 * math.sin(3 * u), 0.0]))
    elif kind == "gridoff":
        off = []
        r2 = np.random.default_rng(900 + seed)
        while len(off) < 6:
            q = np.array([r2.uniform(-380, 380), r2.uniform(-280, 280)])
            f = q / 50.0 - np.round(q / 50.0)
            if np.min(np.abs(f)) * 50.0 >= 15.0 and all(np.linalg.norm(q - o) > 30 for o in off):
                off.append(q)
        xy = np.vstack([grid(), off])
    elif kind == "sheet2":
        Ct, _ = table(3 + seed)
        hand = Ct[:, :2][(np.abs(Ct[:, 0]) > 160.0) | (np.abs(Ct[:, 1]) > 110.0)]
        xy = np.vstack([grid(25.0, 137.5, 87.5), hand])
    elif kind == "mixed":
        mx, my = np.meshgrid(np.arange(-600.0, -49.0, 50.0), np.arange(-300.0, 301.0, 50.0))
        Ct, _ = table(3 + seed, half=(500.0, 300.0))
        xy = np.vstack([np.c_[mx.ravel(), my.ravel()], Ct[Ct[:, 0] > 0.0, :2]])
        poses = sweep(40, -350.0, 250.0)
    elif kind == "table":
        Ct, _ = table(3 + seed)
        xy = Ct[:, :2]
    else:
        raise ValueError(kind)
    C = np.c_[xy, np.zeros(len(xy))]
    return C, np.tile([0.0, 0.0, 1.0], (len(C), 1)), poses


def _lost_stretch(n: int, lo: int = 10, hi: int = 15):
    """Laser frames ``lo`` to ``hi - 1`` see no target (an arm in the way): the frames after them are predicted from a
    pose several frames old."""
    def edit(k, dl, dr, il, ir):
        if lo <= k < hi:
            return _only(dl, il, set()), _only(dr, ir, set())
        return dl, dr
    return edit


def _dropped(share: float = 0.1):
    """The detector misses about ``share`` of the targets, in each eye on its own."""
    rng = np.random.default_rng(77)

    def edit(k, dl, dr, il, ir):
        return (_only(dl, il, set(il[rng.random(len(il)) > share].tolist())),
                _only(dr, ir, set(ir[rng.random(len(ir)) > share].tolist())))
    return edit


def _edit_for(how: str, n: int):
    return {"": None, "lost": _lost_stretch(n), "drop": _dropped()}[how]


def _worst(pos, poses, lf):
    """The worst pose error (mm, degree) of the frames given as good, all of them fitted to the truth together; one
    frame alone is in one world (and the fit to the truth of one camera turns freely about its line of sight)."""
    e = _errors(pos, poses) if lf["positioned"] >= 2 else {}
    return max((v[1] for v in e.values()), default=0.0), max((v[0] for v in e.values()), default=0.0)


#: frames given as good on a repeating layout: no more off than this after the whole path is fitted to the truth
#: (measured, x23g: see REPEAT_MEASURED in the test's docstring)
REPEAT_MAX_MM, REPEAT_MAX_DEG = 0.08, 0.02
#: the review's sheet2: laser frames positioned at least (seed, second pass) -> n of 30 (measured, x23g: 30 of 30 on every seed, both passes)
SHEET2_MIN = {(0, False): 30, (0, True): 30, (1, False): 30, (1, True): 30, (2, False): 30, (2, True): 30}
_REPEAT_CASES = [f"{k}:{s}:30" for k in ("grid", "grid0.05", "ring", "ring0.05", "gridoff", "grid_lost", "mixed_lost",
                                          "grid_drop") for s in (0, 1)]
# the review's cases that were still wrong after the first mend (x23g_review: ring exact seed 2 nf 60, 9 nf 45, 12 nf
# 60, 15 nf 45; ring 0.05 mm seed 5 nf 60; the sparse 100 mm grid 0.05 mm seed 6 nf 45)
_REPEAT_CASES += ["ring:2:60", "ring:9:45", "ring:12:60", "ring:15:45", "ring0.05:5:60", "sparse0.05:6:45"]


@pytest.mark.parametrize("recover", [False, True], ids=["first_pass", "second_pass"])
@pytest.mark.parametrize("case", _REPEAT_CASES)
def test_a_layout_that_repeats_exactly_never_gives_a_pose_in_another_world(monkeypatch, case, recover):
    """Targets on a pattern that repeats to better than 0.1 mm (a printed or ruled grid, a ring, a sparse grid seen 4 to
    6 at a time, a grid with a few targets off it, a grid next to targets stuck by hand; with a stretch of frames that
    see no target, after which the prediction is several frames old; with one detection in ten missed): a view fits the
    map as well a pitch further on, and before x23g the first pass gave frames of up to twelve such worlds as good, 46 to
    490 mm apart. Now no frame given as good is more than REPEAT_MAX_MM / REPEAT_MAX_DEG off the truth (all of them
    fitted to it together: frames of two worlds cannot both fit), with the second pass off and on; the frames refused
    for it are counted (``repeating_layout``, exactly the frames with that reason) and the scan says in plain words
    what is the matter and what helps."""
    kind, seed, nf = case.split(":")
    base, _, how = kind.partition("_")
    C, Nn, poses = _repeat_layout(base, int(seed), int(nf))
    pos, b, warns = _sim_pass(monkeypatch, C, Nn, poses, _edit_for(how, len(poses)), recover=recover, seed=int(seed))
    lf = b["laser_frames"]
    worst = _worst(pos, poses, lf)
    assert worst[0] < REPEAT_MAX_MM and worst[1] < REPEAT_MAX_DEG, (case, recover, worst, lf["refused"])
    assert lf["repeating_layout"] == lf["refused"].get("repeating_layout", 0) >= 1, lf
    assert any("exact pattern" in w and "off the pattern" in w for w in warns), warns


@pytest.mark.parametrize("recover", [False, True], ids=["first_pass", "second_pass"])
@pytest.mark.parametrize("case", [f"grid{s}:{k}:45" for s in ("0.1", "0.15", "0.2") for k in (0, 1)])
def test_a_grid_nearly_exact_never_gives_a_pose_in_another_world(monkeypatch, case, recover):
    """A 50 mm grid with 0.1, 0.15 or 0.2 mm of scatter: the map's repeat is measured at about 0.2, 0.27 and 0.27 to
    0.3 mm RMS against the 0.3 mm that makes it a pattern, so at 0.15 and 0.2 mm it may count as one or not. Either
    way no frame given as good is more than REPEAT_MAX_MM / REPEAT_MAX_DEG off."""
    kind, seed, nf = case.split(":")
    C, Nn, poses = _repeat_layout(kind, int(seed), int(nf))
    pos, b, _ = _sim_pass(monkeypatch, C, Nn, poses, None, recover=recover, seed=int(seed))
    lf = b["laser_frames"]
    worst = _worst(pos, poses, lf)
    assert worst[0] < REPEAT_MAX_MM and worst[1] < REPEAT_MAX_DEG, (case, recover, worst, lf["refused"])
    assert lf["repeating_layout"] == lf["refused"].get("repeating_layout", 0)


@pytest.mark.parametrize("recover", [False, True], ids=["first_pass", "second_pass"])
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_a_printed_sheet_with_stickers_round_it_is_positioned_where_they_are_in_view(monkeypatch, seed, recover):
    """The review's ``sheet2``: a printed sheet of 12 x 8 targets 25 mm apart, exact, and targets stuck by hand round
    it. The old rules positioned all 30 frames right; the first mend refused 2, 14 and 6 of them in the first pass.
    Now a frame that sees stickers off the sheet is placed by them and given (measured: all 30 on seeds 0 to 2, both passes, at most 0.008 mm off), and none is
    more than REPEAT_MAX_MM off."""
    C, Nn, poses = _repeat_layout("sheet2", seed)
    pos, b, warns = _sim_pass(monkeypatch, C, Nn, poses, None, recover=recover, seed=seed)
    lf = b["laser_frames"]
    worst = _worst(pos, poses, lf)
    assert worst[0] < REPEAT_MAX_MM and worst[1] < REPEAT_MAX_DEG, (seed, recover, worst, lf["refused"])
    assert lf["positioned"] >= SHEET2_MIN[(seed, recover)], lf


def test_the_repeat_count_holds_only_the_frames_the_repeat_rule_refused():
    """``laser_frames["repeating_layout"]`` and its warning count the frames refused with "repeating_layout" and no
    other (not "ambiguous", not "ambiguous_resolved"); "search_limit" has its own count and warning."""
    pos = dot_pass.DotPositions()
    why = ["repeating_layout", "repeating_layout", "ambiguous", "ambiguous_resolved", "search_limit", None]
    for k, r in enumerate(why):
        pos.index.append(2 * k + 1)
        pos.t.append((2 * k + 1) / 60.0)
        pos.T_wc.append(np.eye(4) if r is None else None)
        pos.reason.append(r)
        pos.n_targets.append(10)
    block, warns = dot_pass.dot_report(pos, [], [], float("inf"), None, None, None)
    lf = block["laser_frames"]
    assert lf["repeating_layout"] == 2 and lf["refused"]["ambiguous_resolved"] == 1, lf
    assert sum("2 laser frame(s) carry no pose because most of the targets they saw lie on an exact pattern" in w
               for w in warns) == 1, warns
    assert sum("for 1 laser frame(s) the search for their place" in w for w in warns) == 1, warns


@pytest.mark.parametrize("recover", [False, True], ids=["first_pass", "second_pass"])
@pytest.mark.parametrize("seed", [0, 1])
@pytest.mark.parametrize("kind", ["hand0.5", "hand1", "hand3", "table", "table_lost", "hand1_drop"])
def test_targets_stuck_by_hand_lose_nothing_to_the_repeat_rules(monkeypatch, kind, seed, recover):
    """Stickers put on by hand (a grid with 0.5, 1 or 3 mm of scatter; dart-thrown 50 to 100 mm apart; also with a
    stretch of frames without targets, or one detection in ten missed): the rules for a layout that repeats exactly
    change nothing. The poses and the reasons are those of the rules before x23g (``repeat_guard`` off, the prediction
    breaking ties) to the last digit; every frame that sees targets is positioned, none more than 0.03 mm or 0.01
    degree off (measured 0.011 mm, 0.002 degree at most), and no repeat is warned of."""
    from ohs.track.dot_targets import DotParams  # noqa: PLC0415

    base, _, how = kind.partition("_")
    C, Nn, poses = _repeat_layout(base, seed)
    lost = how == "lost"
    pos, b, warns = _sim_pass(monkeypatch, C, Nn, poses, _edit_for(how, len(poses)), recover=recover, seed=seed)
    old = DotParams(repeat_guard=False, prediction_breaks_ties=True)
    pos0, b0, _ = _sim_pass(monkeypatch, C, Nn, poses, _edit_for(how, len(poses)), recover=recover, seed=seed,
                            params=old)
    assert pos.reason == pos0.reason
    assert all((T is None and T0 is None) or np.array_equal(T, T0) for T, T0 in zip(pos.T_wc, pos0.T_wc))
    lf = b["laser_frames"]
    assert lf["positioned"] == len(poses) - (5 if lost else 0), lf
    assert set(lf["refused"]) <= {"no_targets"}, lf
    e = _errors(pos, poses)
    assert max(v[1] for v in e.values()) < 0.03 and max(v[0] for v in e.values()) < 0.01, e
    assert lf["repeating_layout"] == 0 and not any("exact pattern" in w for w in warns), warns