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
