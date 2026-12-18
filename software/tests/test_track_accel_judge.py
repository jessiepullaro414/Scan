"""The accelerometer's vote on a re-lock (ohs.track.accel_judge; PipelineParams.imu_judge).

A synthetic hand motion with the simulator's IMU (noise, bias, quantisation, the lever arm): after 4 s of accepted
poses and half a second lost, a re-lock at the true place is taken and one 60 mm off is refused ("imu_disagrees",
nothing fused). No vote (the tracker as without the judge) without an accelerometer, past 1 s, over a break (a pause,
a cut, a rewind), before the gravity is known, and over a knock (a 5 ms, 8 g spike; a saturated one; a smaller spike).
A scan that never loses tracking is the same with the judge and without it.
"""
from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from ohs.sim.imu import ImuSimParams, synthesize_imu_arrays
from ohs.sim.nominal import nominal_imu_calibration
from ohs.track.accel_judge import DEFAULT_IMU_POSITION_MM, AccelJudge, AccelJudgeParams

CAL = nominal_imu_calibration()
SIM = ImuSimParams()
LEVER = tuple(float(x) for x in SIM.lever_arm_mm)
T_RELOCK = 4.6
T_LAST = 4.1  # the last accepted pose before the loss: 0.5 s


def _pose_at(t: float) -> np.ndarray:
    """A hand moving along a table and turning a little (scene frame, Z up, mm)."""
    from test_track_markerless import look_at

    x = 25.0 * np.sin(2 * np.pi * 0.5 * t) + 20.0 * t
    y = 15.0 * np.sin(2 * np.pi * 0.3 * t + 0.4)
    eye = np.array([-50.0 + x, -170.0 + y, 200.0 + 8.0 * np.sin(2 * np.pi * 0.7 * t)])
    target = np.array([-50.0 + x, 0.0 + 0.5 * y, 30.0])
    return look_at(eye, target, roll=0.05 * np.sin(2 * np.pi * 0.4 * t))


class _Traj:
    def poses(self, t: np.ndarray) -> np.ndarray:
        return np.stack([_pose_at(float(x)) for x in np.atleast_1d(t)])

    def pose(self, t: float) -> np.ndarray:
        return _pose_at(float(t))


def _imu(t_end: float = 7.0, seed: int = 3) -> dict:
    return synthesize_imu_arrays(_Traj(), -0.2 - CAL.time_offset, t_end - CAL.time_offset, CAL.R_ci, CAL.time_offset,
                                 SIM, seed=seed)


def _judge(imu: dict | None = None, **kw) -> AccelJudge:
    j = AccelJudge(CAL, AccelJudgeParams(imu_position_mm=LEVER, **kw))
    a = _imu() if imu is None else imu
    j.add_arrays(a["t_host"], a["gyro"], a["accel"])
    return j


def _history(j: AccelJudge, t_last: float = T_LAST, fps: float = 30.0, t_from: float = 0.0, lost_fps: float = 10.0,
             t_lost_to: float = T_RELOCK) -> None:
    """Accepted true poses from t_from to t_last, then frames seen (lost) up to the re-lock."""
    for t in np.arange(t_from, t_last + 1e-9, 1.0 / fps):
        j.saw(t)
        j.confirm(t, _pose_at(t))
    for t in np.arange(t_last + 1.0 / lost_fps, t_lost_to + 1e-9, 1.0 / lost_fps):
        j.saw(t)


def _off(T: np.ndarray, mm: float) -> np.ndarray:
    T = T.copy()
    T[:3, 3] += np.array([mm, 0.0, 0.0])
    return T


@pytest.mark.parametrize("fps", [30.0, 7.5], ids=["make-mesh-rate", "live-rate"])
def test_a_relock_60_mm_off_is_refused_and_the_right_one_taken(fps):
    j = _judge()
    _history(j, fps=fps)
    right = j.judge(_pose_at(T_RELOCK), T_RELOCK)
    wrong = j.judge(_off(_pose_at(T_RELOCK), 60.0), T_RELOCK)
    assert right["vote"] == "agrees", right
    assert right["mismatch_mm"] < 10.0, right
    assert wrong["vote"] == "refuses", wrong
    assert 0.45 <= wrong["gap_s"] <= 0.65
    assert wrong["limit_mm"] == pytest.approx(15.0 + 50.0 * (wrong["gap_s"] - 0.2), abs=0.01)


def test_no_vote_without_an_accelerometer():
    j = AccelJudge(CAL, AccelJudgeParams(imu_position_mm=LEVER))
    a = _imu()
    j.add_arrays(a["t_host"], a["gyro"], None)
    _history(j)
    v = j.judge(_off(_pose_at(T_RELOCK), 60.0), T_RELOCK)
    assert v["vote"] is None and v["why"] == "no accelerometer"


def test_no_vote_past_one_second():
    j = _judge()
    _history(j, t_last=3.5, t_lost_to=4.6)
    v = j.judge(_off(_pose_at(4.6), 60.0), 4.6)
    assert v["vote"] is None and "past what the IMU knows" in v["why"], v


@pytest.mark.parametrize("gap", [0.6, 0.8])
def test_a_right_relock_agrees_although_the_accelerometer_drifts_in_the_gap(gap):
    """0.08 m/s2 that comes up after the last accepted pose: 14 mm after 0.6 s and 26 mm after 0.8 s. The limit grows
    with the gap for this; a fixed one of 15 mm refuses the right place at 0.8 s."""
    a = _imu()
    a = {**a, "accel": np.where((np.asarray(a["t_host"]) > T_LAST)[:, None],
                                np.asarray(a["accel"]) + np.array([0.08, 0.0, 0.0]), a["accel"])}
    j = _judge(a)
    _history(j, t_lost_to=T_LAST + gap)
    right = j.judge(_pose_at(T_LAST + gap), T_LAST + gap)
    assert right["vote"] == "agrees", right
    if gap == 0.8:
        assert right["mismatch_mm"] > 15.0, right  # so this does guard the limit's growth
    assert j.judge(_off(_pose_at(T_LAST + gap), 110.0), T_LAST + gap)["vote"] == "refuses"


def test_the_row_shows_the_numbers_that_decided_and_one_reason_for_every_gap():
    from ohs.app.process import _judge_row

    v = {"vote": "agrees", "mismatch_mm": 180.79, "limit_mm": 20.0, "gap_s": 0.3,
         "early_mismatch_mm": 8.1, "early_limit_mm": 25.0, "early_gap_s": 0.5}
    assert _judge_row(v) == {"vote": "agrees", "reason": None, "miss_mm": 8.1, "limit_mm": 25.0, "gap_s": 0.5,
                             "base": "before_loss", "last_poses_miss_mm": 180.79}
    assert _judge_row({"vote": "agrees", "mismatch_mm": 3.0, "limit_mm": 15.0, "gap_s": 0.2}) == {
        "vote": "agrees", "reason": None, "miss_mm": 3.0, "limit_mm": 15.0, "gap_s": 0.2}
    whys = set()
    for t_last in (3.4, 3.5):
        j = _judge()
        _history(j, t_last=t_last, t_lost_to=4.6)
        whys.add(j.judge(_pose_at(4.6), 4.6)["why"].split(":")[0])  # the report counts by what stands before ":"
    assert whys == {"past what the IMU knows"}


@pytest.mark.parametrize("how", ["pause", "cut", "time-back"])
def test_no_vote_over_a_break(how):
    """A pause (no frame seen for 0.5 s), an explicit cut (rewind, live processing off) or time going back."""
    j = _judge()
    if how == "pause":
        _history(j, t_last=3.75, lost_fps=1e-3)  # no frame seen for 0.85 s (over break_s, under max_gap_s)
    else:
        _history(j)
        if how == "cut":
            j.cut()
        else:
            j.saw(1.0)  # a new scan's clock
    v = j.judge(_off(_pose_at(T_RELOCK), 60.0), T_RELOCK)
    assert v["vote"] is None, v


def test_no_vote_before_the_gravity_is_known():
    j = _judge()
    _history(j, t_from=0.0, t_last=1.5, t_lost_to=2.0)
    v = j.judge(_off(_pose_at(2.0), 60.0), 2.0)
    assert v["vote"] is None and v["why"] == "gravity not yet known", v


@pytest.mark.parametrize("peak_g, n, saturate", [(8.0, 2, False), (8.0, 4, True), (1.5, 2, False)],
                         ids=["8g-5ms", "saturated", "1.5g-5ms"])
def test_a_knock_does_not_refuse_a_right_relock(peak_g, n, saturate):
    a = _imu()
    t_cam = a["t_host"] + CAL.time_offset
    k = int(np.searchsorted(t_cam, 4.35))
    acc = a["accel"].copy()
    acc[k:k + n, 2] += peak_g * 9.80665  # a knock along the IMU's z
    if saturate:
        acc[k:k + n, 2] = 8.0 * 9.80665  # held at the full scale
    a = {**a, "accel": acc}
    j = _judge(a)
    _history(j)
    v = j.judge(_pose_at(T_RELOCK), T_RELOCK)
    assert v["vote"] != "refuses", v
    assert v["vote"] is None and ("knock" in v["why"] or "saturated" in v["why"]), v


def test_a_hole_in_the_imu_gives_no_vote():
    a = _imu()
    t_cam = a["t_host"] + CAL.time_offset
    keep = (t_cam < 4.3) | (t_cam > 4.36)
    j = _judge({k: v[keep] for k, v in a.items()})
    _history(j)
    v = j.judge(_off(_pose_at(T_RELOCK), 60.0), T_RELOCK)
    assert v["vote"] is None and v["why"] == "a hole in the IMU", v


def test_the_lever_arm_defaults_to_the_housing():
    j = AccelJudge(CAL)
    assert j.lever_source == "housing default"
    assert tuple(j.imu_position_mm) == DEFAULT_IMU_POSITION_MM


@pytest.mark.parametrize("bad", [dict(limit_mm=0.0), dict(max_gap_s=-1.0), dict(base_min_s=0.3)])
def test_bad_settings_are_refused(bad):
    with pytest.raises(ValueError):
        AccelJudgeParams(**bad)


# ---------------------------------------------------------------- in the tracker (Open3D on the CPU)
def _tracker():
    pytest.importorskip("open3d")
    from ohs.track.markerless import FusionParams, MarkerlessTracker
    from test_track_markerless import H, K, W

    return MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, model_backend="open3d", device="cpu"))


def _track_run(tr, judge: AccelJudge | None, t_end: float, fps: float = 10.0):
    from test_track_markerless import render_depth

    from ohs import geometry as G

    rng = np.random.default_rng(5)
    tr.imu_judge = judge
    T0 = _pose_at(0.0)
    out = []
    for k, t in enumerate(np.arange(0.0, t_end + 1e-9, 1.0 / fps)):
        Rp = None if k == 0 else (G.invert_se3(_pose_at(t - 1.0 / fps)) @ _pose_at(t))[:3, :3]
        r = tr.track(render_depth(_pose_at(t), rng, box=True), None, float(t), Rp)
        out.append(r)
    return out, T0


@pytest.mark.parametrize("off_mm, refused", [(0.0, False), (60.0, True)], ids=["right", "60mm-off"])
def test_the_tracker_refuses_a_relock_the_imu_disagrees_with(off_mm, refused):
    from test_track_markerless import H, W
    from test_track_markerless_relock import _fake_icp_to

    from ohs import geometry as G

    tr = _tracker()
    try:
        res, T0 = _track_run(tr, _judge(), 4.1)
        assert all(r.ok for r in res), [r.info.get("reason") for r in res if not r.ok]
        assert not any("imu_judge" in r.info for r in res)  # ordinary frames are not judged
        for t in (4.2, 4.3, 4.4, 4.5):
            r = tr.track(np.zeros((H, W), np.float32), None, t, np.eye(3))
            assert not r.ok
        n0 = tr.n_integrated
        T_true = G.invert_se3(T0) @ _pose_at(T_RELOCK)  # the tracker's world is the first frame's camera
        _fake_icp_to(tr, _off(T_true, off_mm), 0.7)
        from test_track_markerless import render_depth

        r = tr.track(render_depth(_pose_at(T_RELOCK), np.random.default_rng(1), box=True), None, T_RELOCK, np.eye(3))
        v = r.info.get("imu_judge")
        assert v is not None and v["vote"] == ("refuses" if refused else "agrees"), (r.info.get("reason"), v)
        if refused:
            assert not r.ok and r.info["reason"] == "imu_disagrees" and tr.n_integrated == n0
        else:
            assert r.ok and tr.n_integrated == n0 + 1
    finally:
        tr.close()


def test_a_scan_that_never_loses_tracking_is_the_same_with_the_judge():
    trs = [_tracker(), _tracker()]
    try:
        a, _ = _track_run(trs[0], None, 4.0)
        b, _ = _track_run(trs[1], _judge(), 4.0)
        assert all(r.ok for r in a) and all(r.ok for r in b)
        for ra, rb in zip(a, b):
            assert np.array_equal(ra.T_wc, rb.T_wc)
        assert trs[0].n_integrated == trs[1].n_integrated
    finally:
        for t in trs:
            t.close()


def test_the_pipeline_setting():
    from ohs.app.pipeline import PipelineParams

    assert PipelineParams().imu_judge == "relocks"
    assert PipelineParams(imu_judge="off").imu_judge == "off"
    with pytest.raises(ValueError):
        PipelineParams(imu_judge="frames-and-more")


# ---------------------------------------------------------------- found on the stored scans (replay_module.py)
def test_the_imu_buffer_follows_the_newest_sample_and_holds_what_the_frames_need():
    """Samples added as process.py hands them (up to 0.25 s ahead of each frame) are there for the vote; while no
    frame comes (a pause, an idle preview) the buffer stays buffer_s long (review: it grew to 600 s)."""
    a = _imu(t_end=60.0)
    t_cam = a["t_host"] + CAL.time_offset
    j = AccelJudge(CAL, AccelJudgeParams(imu_position_mm=LEVER))
    done = 0

    def upto(t):
        nonlocal done
        n = int(np.searchsorted(t_cam, t + 0.25, side="right"))
        j.add_arrays(a["t_host"][done:n], a["gyro"][done:n], a["accel"][done:n])
        done = max(done, n)

    for t in np.arange(0.0, T_LAST + 1e-9, 1 / 30):
        upto(t)
        j.saw(t)
        j.confirm(t, _pose_at(t))
    for t in (4.2, 4.3, 4.4, 4.5, T_RELOCK):
        upto(t)
        j.saw(t)
    assert j.judge(_pose_at(T_RELOCK), T_RELOCK)["vote"] == "agrees"
    assert j.judge(_off(_pose_at(T_RELOCK), 60.0), T_RELOCK)["vote"] == "refuses"
    upto(59.0)  # a pause: the IMU goes on, no frame
    assert j._t[-1] - j._t[0] <= j.params.buffer_s + 0.01


def _slid_history(j: AccelJudge, slide_mm: float, slide_s: float = 0.1) -> None:
    """_history whose last accepted poses slid ``slide_mm`` (along x, growing linearly over the last slide_s)."""
    for t in np.arange(0.0, T_LAST + 1e-9, 1 / 30):
        j.saw(t)
        j.confirm(t, _off(_pose_at(t), slide_mm * float(np.clip((t - (T_LAST - slide_s)) / slide_s, 0.0, 1.0))))


@pytest.mark.parametrize("slide_mm", [3.0, 5.0, 10.0])
@pytest.mark.parametrize("gap_s", [0.2, 0.4, 0.6, 0.8])
def test_a_right_relock_after_a_slide_into_the_loss_is_not_refused(slide_mm, gap_s):
    """A loss often begins with a slide (review: a 5 mm slide in the last 0.1 s refused the right place at every gap
    0.2-0.8 s). The base 0.2 s before the loss decides; a re-lock 60 mm off is still refused."""
    j = _judge()
    _slid_history(j, slide_mm)
    t = T_LAST + gap_s
    for x in np.arange(T_LAST + 0.1, t - 1e-9, 0.1):
        j.saw(x)
    right = j.judge(_pose_at(t), t)
    wrong = _pose_at(t)  # 60 mm off across the slide (one along it is where the slide goes on: see the module)
    wrong[:3, 3] += np.array([0.0, 60.0, 0.0])
    wrong = j.judge(wrong, t)
    assert right["vote"] != "refuses", right
    assert wrong["vote"] == "refuses", wrong


def _turning_pose_at(t: float) -> np.ndarray:
    """_pose_at with a quick turn about the view axis and a swing (gyro up to ~3 rad/s, as scan 10 at 159 s)."""
    T = _pose_at(t)
    from ohs import geometry as G

    return T @ G.make_se3(G.so3_exp(np.array([0.25 * np.sin(2 * np.pi * 1.3 * t), 0.0, 0.3 * np.sin(2 * np.pi * t)])),
                          np.zeros(3))


def test_a_right_relock_in_a_quick_turn_with_uneven_imu_samples_agrees():
    """The lever arm's angular acceleration is taken on the samples' own times: a frame time just beside a sample
    made it spike (scan 10's right re-lock at 159.6 s came out 50 mm off; 4.6 mm after)."""
    class Turning(_Traj):
        def poses(self, t):
            return np.stack([_turning_pose_at(float(x)) for x in np.atleast_1d(t)])

        def pose(self, t):
            return _turning_pose_at(float(t))

    a = synthesize_imu_arrays(Turning(), -0.2 - CAL.time_offset, 7.0 - CAL.time_offset, CAL.R_ci, CAL.time_offset,
                              SIM, seed=5)
    rng = np.random.default_rng(2)
    keep = rng.random(a["t_host"].size) > 0.3  # uneven: about a third of the samples missing (no hole over 30 ms)
    keep[::8] = True
    j = AccelJudge(CAL, AccelJudgeParams(imu_position_mm=LEVER))
    j.add_arrays(a["t_host"][keep], a["gyro"][keep], a["accel"][keep])
    t_cam = a["t_host"][keep] + CAL.time_offset
    for t in np.arange(0.0, T_LAST + 1e-9, 1 / 30):
        t = float(t_cam[np.searchsorted(t_cam, t)] + 2e-6)  # each frame 2 us after a sample
        j.saw(t)
        j.confirm(t, _turning_pose_at(t))
    for t in (4.2, 4.3, 4.4, 4.5):
        j.saw(t)
    v = j.judge(_turning_pose_at(T_RELOCK), T_RELOCK)
    assert v["vote"] == "agrees" and v["mismatch_mm"] < 10.0, v


# ---------------------------------------------------------------- the whole chain, as Make mesh drives it
@pytest.fixture(scope="module")
def sim_rec(tmp_path_factory):
    from recordings import scan_recording

    return scan_recording(tmp_path_factory.mktemp("judge") / "rec", n_frames=150, image_size=(640, 400),
                          realistic=True, seed=4, depth_every=0)


def _make_mesh_with_a_loss(rec, out, monkeypatch, off_mm: float, handover: bool, mode: str = "relocks") -> dict:
    """process_recording (10 a second) with the frames from 3.65 to 4.0 s after the first lost (no depth) and the
    re-lock after them placed ``off_mm`` off (x of the view) by its ICP; ``handover``: the raw-depth tracker takes
    over at the second frame (a detailed part), as on the owner's bare metal."""
    import ohs.app.pipeline as pl
    import ohs.track.markerless as M
    from ohs.app.pipeline import PipelineParams
    from ohs.app.process import ProcessParams, process_recording
    from ohs.io.recording import RecordingReader

    t_first = float(RecordingReader(rec).frame(0).t_host)
    lo, hi = t_first + 3.65, t_first + 4.0
    now = {"t": None}
    track, icp = M.MarkerlessTracker.track, M.MarkerlessTracker._icp

    def track_with_a_loss(self, depth, *a, **kw):
        t = a[1] if len(a) > 1 else kw.get("t")
        now["t"] = t
        if t is not None and lo <= t < hi:
            depth = np.zeros_like(depth)
            kw.pop("alt_depth", None)
        return track(self, depth, *a, **kw)

    def icp_off(self, *a, **kw):
        out_ = icp(self, *a, **kw)
        t = now["t"]
        if off_mm and t is not None and hi <= t < hi + 0.1:
            T = np.array(out_.T_delta, dtype=np.float64)
            T[0, 3] += off_mm
            out_ = dataclasses.replace(out_, T_delta=T)
        return out_

    monkeypatch.setattr(M.MarkerlessTracker, "track", track_with_a_loss)
    monkeypatch.setattr(M.MarkerlessTracker, "_icp", icp_off)
    if handover:
        monkeypatch.setattr(pl, "DETAIL_PROBE_STRENGTH", 1e9)
    p = ProcessParams(pipeline=PipelineParams(imu_judge=mode), max_frame_rate=10.0, export=(), health=False)
    return process_recording(rec, out, params=p)


@pytest.mark.parametrize("handover", [False, True], ids=["one-tracker", "hand-over-to-raw-depth"])
def test_make_mesh_refuses_a_wrong_relock_and_takes_the_right_one(sim_rec, tmp_path, monkeypatch, handover):
    """The guard that was missing (the engine on the owner's scans never voted: the raw-depth tracker that took over
    had no judge). The verdict is in the report's per_frame rows and counted in report["imu"]["judge"]."""
    wrong = _make_mesh_with_a_loss(sim_rec, tmp_path / "wrong", monkeypatch, 60.0, handover)
    rows = [r for r in wrong["per_frame"] if "imu_judge" in r]
    assert rows, "no re-lock was judged"
    assert rows[0]["imu_judge"]["vote"] == "refuses" and rows[0]["reason"] == "imu_disagrees", rows[0]
    assert {"vote", "reason", "miss_mm", "limit_mm", "gap_s"} <= set(rows[0]["imu_judge"])
    assert wrong["imu"]["judge"]["on"] and wrong["imu"]["judge"]["votes"].get("refuses", 0) >= 1
    monkeypatch.undo()
    right = _make_mesh_with_a_loss(sim_rec, tmp_path / "right", monkeypatch, 0.0, handover)
    rows = [r for r in right["per_frame"] if "imu_judge" in r]
    assert rows and rows[0]["imu_judge"]["vote"] == "agrees" and rows[0]["ok"], rows[:1]


def test_the_judge_goes_with_the_tracker_that_takes_over(sim_rec):
    """The hand-over to the raw depth swaps in another tracker: the judge goes with it, the old poses do not."""
    import ohs.app.pipeline as pl
    from ohs.io.recording import RecordingReader

    reader = RecordingReader(sim_rec)
    old = pl.DETAIL_PROBE_STRENGTH
    pl.DETAIL_PROBE_STRENGTH = 1e9
    try:
        with pl.FramePipeline(reader.calibration(), pl.PipelineParams()) as pipe:
            a = reader.imu_arrays()
            pipe.add_imu_arrays(a["t_host"], a["gyro"], a["accel"])
            first = pipe.tracker
            for i in range(3):
                pipe.process(reader.frame(i))
            assert pipe.tracker is not first and pipe.tracker.detail_mode  # it took over
            assert pipe.tracker.imu_judge is pipe.imu_judge is not None
            assert len(pipe.imu_judge._pt) <= 2  # only the new tracker's poses
    finally:
        pl.DETAIL_PROBE_STRENGTH = old
