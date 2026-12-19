"""The picture start (ohs.track.picture_start): the live tracker's start pose found from the pictures beside the depth.

Pictures and their true depth come from the simulator (ohs.sim.render, rectified at the live 640 x 400, the nominal
calibration), made once and kept by tests/recordings.cached_result. The step is checked against the known motion
between two pictures; the tracker (ohs.track.markerless, Open3D model on the processor, true depth as its input) is
checked with and without the start on a frame its own prediction places badly; the carry while lost and its two
give-up rules on the runner with a stand-in tracker (it predicts what the tracker predicts while lost). With the
projected dots lit (they move with the scanner, so the step may propose "no motion") the step must refuse or follow the
surface, and the tracker with the start must do no worse than without it, also on a flat table (weak geometry). In
the tracked state a start far from the tracker's prediction is not used; at most one step is in flight.
"""
from __future__ import annotations

import numpy as np
import pytest

from ohs.geometry import invert_se3, make_se3, rotation_angle_deg, so3_exp
from ohs.sim.nominal import nominal_calibration
from ohs.types import TrackResult
from recordings import cached_result

SIZE = (640, 400)
K = nominal_calibration(SIZE).stereo.K_rect
AMBIENT = 120.0  # a lit room; the simulator's default (40) is darker than the owner's scans


def _render(scene: str, poses: list, dots: bool = False, lines: bool = True, ambient: float = AMBIENT) -> list:
    """``[(left picture, true depth)]`` rectified at 640 x 400 for each pose (16 numbers, T_wc row by row)."""
    from ohs.sim.render import Renderer, RenderParams
    from ohs.sim.scene import make_scene

    calib = nominal_calibration(SIZE)
    rp = RenderParams(dots_on=bool(dots), lines_on=bool(lines), seed=0, ambient=float(ambient))
    if scene == "textured_table":  # a wide table with a print on it (the presets' textures are faint against noise)
        from ohs.sim.scene import NoiseAlbedo, Scene, _table

        sc = Scene([_table(0.0, 900.0, NoiseAlbedo(mean=0.5, contrast=0.25, scale_mm=4.0, seed=7))], name=scene)
    else:
        sc = make_scene(scene, 0)
    out = []
    with Renderer(calib, scene=sc, params=rp) as r:
        for T in poses:
            L, _, D = r.render(np.asarray(T, dtype=np.float64).reshape(4, 4), rectified=True)
            out.append((L, D))
    return out


def pictures(scene: str, poses: list[np.ndarray], **kw) -> list:
    return cached_result(_render, scene=scene, poses=[[float(v) for v in np.asarray(T).ravel()] for T in poses], **kw)


def look_at(eye, target) -> np.ndarray:
    from ohs.sim.trajectory import look_at as la

    return la(np.asarray(eye, dtype=np.float64), np.asarray(target, dtype=np.float64))


def gap(A: np.ndarray, B: np.ndarray) -> tuple[float, float]:
    D = invert_se3(A) @ B
    return float(np.linalg.norm(D[:3, 3])), float(rotation_angle_deg(D[:3, :3]))


TARGET = np.array([0.0, 0.0, 30.0])
T0 = look_at(TARGET + np.array([-60.0, -180.0, 200.0]), TARGET)
#: about 250 ms of hand motion between two followed pictures
MOTIONS = {
    "29mm_4deg": make_se3(so3_exp(np.radians([2.0, -3.0, 1.5])), np.array([22.0, -12.0, 15.0])),
    "38mm_6deg": make_se3(so3_exp(np.radians([-3.0, 4.5, 2.0])), np.array([-30.0, 18.0, -14.0])),
}


# --------------------------------------------------------------------------- the step
@pytest.mark.parametrize("motion", sorted(MOTIONS))
@pytest.mark.parametrize("mode", ["gyro", "pnp"])
@pytest.mark.parametrize("scene", ["sphere_on_plane", "bracket"])
def test_the_step_finds_the_motion_between_two_pictures(scene, mode, motion):
    from ohs.track.picture_start import PictureStart, PictureStartParams, Reference

    X = MOTIONS[motion]
    (L0, D0), (L1, _) = pictures(scene, [T0, T0 @ X])
    step = PictureStart(K, SIZE, PictureStartParams(mode=mode))
    # the tracker's own guess: the gyro's rotation and no translation; without a gyro, no motion at all
    X_pred = make_se3(X[:3, :3]) if mode == "gyro" else np.eye(4)
    r = step.run(Reference(L0, D0, T0.copy()), L1, X_pred, have_gyro=mode == "gyro")
    assert r.ok, (r.why, r.info)
    assert r.mode == mode
    mm, deg = gap(X, r.X_rel)
    assert mm < 2.0 and deg < 0.3, (mm, deg, r.info)
    assert r.info["n_inliers"] >= 30 and r.info["rms_px"] < 2.0


def test_the_step_says_why_it_gives_no_start():
    from ohs.track.picture_start import PictureStart, Reference

    X = MOTIONS["29mm_4deg"]
    far = look_at(np.array([500.0, 420.0, 150.0]), np.array([520.0, 500.0, 0.0]))  # the table's far corner
    (L0, D0), (L1, _), (L2, _) = pictures("sphere_on_plane", [T0, T0 @ X, far])
    step = PictureStart(K, SIZE)
    Xp = make_se3(X[:3, :3])
    assert step.run(None, L1, Xp, True).why == "no_reference"
    assert step.run(Reference(L0, None, T0), L1, Xp, True).why == "no_depth"
    assert step.run(Reference(L0, np.zeros_like(D0), T0), L1, Xp, True).why == "no_depth"
    flat = np.full_like(L0, 90)
    assert step.run(Reference(flat, D0, T0), L1, Xp, True).why == "few_corners"  # no texture
    assert step.run(Reference(L0, D0, T0), L1[:200], Xp, True).why == "size_mismatch"
    assert step.run(Reference(L0, D0, T0), None, Xp, True).why == "no_picture"
    r = step.run(Reference(L0, D0, T0), L2, invert_se3(T0) @ far, True)  # nothing in common
    assert not r.ok and r.why in ("few_tracks", "few_inliers", "rms", "pose_failed"), (r.why, r.info)


def test_the_settings_are_checked():
    from ohs.track.picture_start import PictureStartParams

    p = PictureStartParams()
    assert (p.n_corners, p.lk_win, p.lk_levels, p.fb_max_px, p.min_inliers, p.max_rms_px, p.wait_ms) == (
        200, 15, 4, 1.0, 30, 2.0, 40.0)
    assert (p.carry_max_fails, p.carry_max_s) == (5, 4.0)  # 4 s: until 2026-12-19 the free-space rule's time
    assert (p.static_px, p.static_pred_px, p.static_max_share) == (0.5, 3.0, 0.10)
    assert (p.far_mm, p.far_mm_s, p.far_deg_gyro, p.far_deg_pnp) == (30.0, 300.0, 3.0, 20.0)
    with pytest.raises(Exception):
        p.min_inliers = 10  # frozen
    for bad in (dict(mode="both"), dict(min_inliers=3), dict(max_rms_px=0.0), dict(wait_ms=-1.0),
                dict(carry_max_fails=0), dict(static_max_share=1.5), dict(far_mm=0.0), dict(far_deg_pnp=0.0)):
        with pytest.raises(ValueError):
            PictureStartParams(**bad)


# --------------------------------------------------------------------------- the tracker
def _tracker(live: bool = False):
    """The tracker (Open3D model, processor). ``live``: with the live scan's re-lock rules and weak-view gate
    (ohs.app.live.PipelineProcessor.params; the gate is in force on the GPU model only, so here it is off as on a
    live scan without a GPU model)."""
    import dataclasses

    from ohs.track.markerless import LIVE_RELOCK, LIVE_WEAK_VIEW, FusionParams, MarkerlessTracker

    fp = FusionParams(voxel_mm=2.0, model_backend="open3d", device="cpu")
    if live:
        fp = dataclasses.replace(fp, **LIVE_RELOCK, **LIVE_WEAK_VIEW)
    return MarkerlessTracker(K, SIZE, fp)


def _slide(x: float) -> np.ndarray:
    """The camera ``x`` mm along the table from its start, looking at the sphere (orientation kept)."""
    d = np.array([x, 0.0, 0.0])
    return look_at(np.array([-50.0, -170.0, 200.0]) + d, np.array([-50.0, 0.0, 30.0]) + d)


def test_the_trackers_prediction_is_what_predict_motion_says():
    """predict_motion (what the step starts from) is the tracker's own start pose in all three states: tracked,
    lost with a gyro (gyro_reloc) and lost without one (last_good)."""
    xs = [0.0, 7.5, 15.0, 22.5]
    pics = pictures("sphere_on_plane", [_slide(x) for x in xs])
    tr = _tracker()
    R_turn = so3_exp(np.radians([0.0, 0.5, 0.0]))
    for k, (_, D) in enumerate(pics):
        t = k / 30.0
        R = R_turn if k else None
        want = tr.predict_motion(t, R)
        res = tr.track(D, None, t, R)
        assert res.ok
        if k:
            assert want["lost"] == 0 and want["have_gyro"]
            assert np.array_equal(res.info["T_pred"], want["T_last"] @ want["X_pred"])
            assert "start" not in res.info  # no start offered: the report is as before
        else:
            assert want is None  # the first frame: nothing to predict
    tr.track(np.zeros_like(pics[0][1]), None, 4 / 30.0, R_turn)  # lost (no depth)
    for t, R, name in ((5 / 30.0, R_turn, "gyro_reloc"), (6 / 30.0, None, "last_good")):
        want = tr.predict_motion(t, R)
        res = tr.track(pics[-1][1], None, t, R)
        assert res.info["candidate"] in (name, "rest") or res.info.get("relock") is not None
        assert np.array_equal(res.info["T_pred"], want["T_last"] @ want["X_pred"])
        assert want["lost"] >= 1 and want["have_gyro"] == (R is not None)
        if res.ok:
            break


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("gyro", [True, False])
def test_a_badly_predicted_frame_is_not_tracked_without_the_start_and_tracked_with_it(gyro, live):
    """Six frames at 30 a second moving 7.5 mm a frame along the table, then a picture 250 ms later after the hand went
    back 30 mm: the constant-velocity prediction is 52 mm off. Without the start the frame is not tracked: on this
    simulated scene (true depth) the tracker accepts it about where its prediction put it, 50-80 mm from the truth (on
    the owner's scans such frames were lost). With the picture start (from the previous accepted picture) it is tracked
    where it is: within 3 mm / 1 degree of the truth, the tracker's own error on the frames before (the brief's limit
    was 2 mm / 0.3 deg; ICP itself drifts 1-2 mm here without a gyro)."""
    from ohs.track.picture_start import PictureStart, Reference

    xs = [7.5 * k for k in range(6)] + [7.5]
    ts = [k / 30.0 for k in range(6)] + [5 / 30.0 + 0.25]
    poses = [_slide(x) for x in xs]
    pics = pictures("bracket", poses)
    truth = [invert_se3(poses[0]) @ T for T in poses]  # the tracker's world is the first frame's camera
    R_prior = np.eye(3) if gyro else None
    step = PictureStart(K, SIZE)
    out = {}
    for with_start in (False, True):
        tr = _tracker(live)
        ref = None
        for k, ((L, D), t) in enumerate(zip(pics, ts)):
            R = R_prior if k else None
            kw = {}
            if with_start and ref is not None:
                want = tr.predict_motion(t, R)
                s = step.run(ref, L, want["X_pred"], want["have_gyro"])
                assert s.ok, (k, s.why, s.info)
                kw["T_start"] = ref.T_wc @ s.X_rel
            res = tr.track(D, None, t, R, **kw)
            if k < 6:
                assert res.ok, (with_start, k, res.info.get("reason"))
            if with_start and k:
                assert res.info.get("start") == "picture"
            if res.ok:
                ref = Reference(L, D, np.asarray(res.T_wc).copy(), t)
        out[with_start] = res
    off = gap(truth[-1], out[False].T_wc)
    assert not out[False].ok or off[0] > 20.0, ("the frame's own prediction should not track it", off)
    assert out[True].ok, out[True].info.get("reason")
    mm, deg = gap(truth[-1], out[True].T_wc)
    assert mm < 3.0 and deg < 1.0, (mm, deg)


# --------------------------------------------------------------------------- the runner (carry while lost)
class _Stand:
    """Stands in for the tracker: says what MarkerlessTracker.predict_motion / picture_start_state would."""

    def __init__(self):
        self.frame, self.lost = 0, 0
        self.T_last = np.eye(4)
        self.X_pred = np.eye(4)
        self.have = True
        self.last_result = None
        self.initialized = True

    def predict_motion(self, t, R_prior):
        return {"X_pred": self.X_pred.copy(), "have_gyro": self.have, "lost": self.lost, "frame": self.frame,
                "T_last": self.T_last.copy()}

    def picture_start_state(self):
        return {"initialized": self.initialized, "frame": self.frame, "lost": self.lost, "T_last": self.T_last.copy()}

    def frame_done(self, T_start, accept: np.ndarray | None):
        """One track() call: accepted at ``accept`` or lost."""
        self.frame += 1
        info = {"start": "picture"} if T_start is not None else {}
        if accept is not None:
            self.lost, self.T_last = 0, np.asarray(accept, dtype=np.float64).copy()
            res = TrackResult(self.T_last.copy(), True, info)
        else:
            self.lost += 1
            res = TrackResult(self.T_last.copy(), False, dict(info, reason="few_inliers"))
        self.last_result = res
        return res


def _frame(run, trk, L, D, t, accept=None):
    run.begin(trk, L, t, None)
    T = run.collect(trk)
    res = trk.frame_done(T, accept)
    run.after_frame(trk, res, D, t)
    return T


def _down(x: float) -> np.ndarray:
    """Looking down at the printed table from 230 mm, ``x`` mm along it (the view is about 400 mm wide)."""
    return look_at(np.array([x, 190.0, 230.0]), np.array([x, 250.0, 0.0]))


def _roll(T: np.ndarray, deg: float) -> np.ndarray:
    """``T`` turned by ``deg`` about its own viewing axis."""
    return T @ make_se3(so3_exp(np.radians([0.0, 0.0, deg])))


def _invariant(s: dict) -> bool:
    return s["attempts"] == s["used"] + sum(s["not_used"].values()) + s["late"] + s["errors"]


@pytest.mark.parametrize("carry", [True, False])
def test_while_lost_carried_pictures_reach_a_view_the_last_accepted_one_never_saw(carry):
    """Lost after the first picture, the hand moves on 30 mm and turns 1 degree a picture, 4 pictures a second. The
    stand-in tracker predicts what MarkerlessTracker.predict_motion gives while lost: the last accepted pose turned by
    the gyro (the true rotation since then), no translation. Each carried step must start from its own carried picture
    (no translation, the gyro's rotation between the two pictures), or its flow starts where the scan was lost and it
    fails after a few pictures (the review's probe: starts for pictures 1-2, then few_tracks)."""
    from ohs.track.picture_start import PictureStartParams, PictureStartRunner

    n = 14
    poses = [_roll(_down(30.0 * k), 1.0 * k) for k in range(n)]  # 390 mm: the last view shares little with the first
    pics = pictures("textured_table", poses)
    truth = [invert_se3(poses[0]) @ T for T in poses]
    run = PictureStartRunner(K, SIZE, PictureStartParams(carry=carry, wait_ms=60000.0))
    try:
        trk = _Stand()
        _frame(run, trk, *pics[0], 0.0, accept=truth[0])  # the accepted reference
        assert run.ref is not None
        trk.lost = 1  # lost since (a frame without depth): every step below is a lost-state one
        starts = []
        for k in range(1, n):
            trk.X_pred = make_se3(truth[k][:3, :3])  # the gyro's rotation since the last accepted pose, no translation
            starts.append(_frame(run, trk, *pics[k], 0.25 * k))  # lost: ICP refuses every one
        c = run.stats()
        if carry:
            assert all(T is not None for T in starts), (c, [T is not None for T in starts])
            for k, T in zip(range(1, n), starts):
                mm, deg = gap(truth[k], T)
                assert mm < 5.0 and deg < 0.5, (k, mm, deg)
            assert c["chains"]["started"] == 1 and c["carried"] == {"ok": n - 2, "failed": 0}, c
            assert run.carry is not None and run.carry.carried
            # the next accepted picture ends the chain and becomes the reference at its accepted pose
            trk.X_pred = make_se3(truth[n - 1][:3, :3])
            _frame(run, trk, *pics[n - 1], 0.25 * n, accept=truth[n - 1])
            assert run.carry is None and np.array_equal(run.ref.T_wc, truth[n - 1])
            s = run.stats()
            assert s["chains"]["ended_accepted"] == 1 and s["relocks_from_carried"] == 1
        else:
            assert starts[-1] is None and c["not_used"].get("few_tracks", 0) >= 1, c
            assert c["chains"]["started"] == 0 and run.carry is None
        s = run.stats()
        assert s["lost_state"]["attempts"] >= n - 1
        assert _invariant(s), s
    finally:
        run.close()


def _fake_step(results, mode: str = "gyro"):
    """A step that gives the next of ``results`` (True: passed, no motion; False: failed; a 4x4: that X_rel)."""
    from ohs.track.picture_start import StepResult

    it = iter(results)

    def step(ref, L, X_pred, have):
        r = next(it)
        if r is False:
            return StepResult(None, "few_tracks", mode)
        return StepResult(np.eye(4) if r is True else np.asarray(r, dtype=np.float64), "", mode)

    return step


def test_a_chain_goes_back_to_the_accepted_picture_after_five_failed_steps():
    from ohs.track.picture_start import PictureStartParams, PictureStartRunner

    L, D = np.zeros((400, 640), np.uint8), np.full((400, 640), 250.0, np.float32)
    run = PictureStartRunner(K, SIZE, PictureStartParams(wait_ms=60000.0),
                             step=_fake_step([True] + [False] * 5 + [False]))
    try:
        trk = _Stand()
        _frame(run, trk, L, D, 0.0, accept=np.eye(4))
        trk.lost = 1
        assert _frame(run, trk, L, D, 0.1) is not None  # lost: passed, becomes the carried reference
        assert run.carry is not None
        for k in range(5):
            assert run.carry is not None, k
            assert _frame(run, trk, L, D, 0.2 + 0.1 * k) is None
        assert run.carry is None  # back to the accepted picture
        c = run.stats()
        assert c["chains"]["gave_up_fails"] == 1 and c["carried"] == {"ok": 0, "failed": 5}
        _frame(run, trk, L, D, 0.8)  # from the accepted picture again: not a carried step
        assert run.stats()["carried"]["failed"] == 5
    finally:
        run.close()


def test_a_chain_goes_back_to_the_accepted_picture_after_four_seconds():
    """4 s by default: until 2026-12-19 the free-space rule judged a re-lock only in the first 4 s of a loss
    (LIVE_RELOCK), so no re-lock from a carried start went unjudged by it; it now judges every one."""
    from ohs.track.picture_start import PictureStartParams, PictureStartRunner

    L, D = np.zeros((400, 640), np.uint8), np.full((400, 640), 250.0, np.float32)
    run = PictureStartRunner(K, SIZE, PictureStartParams(wait_ms=60000.0), step=_fake_step([True] * 10))
    try:
        trk = _Stand()
        _frame(run, trk, L, D, 0.0, accept=np.eye(4))
        trk.lost = 1
        _frame(run, trk, L, D, 1.0)
        _frame(run, trk, L, D, 3.9)
        assert run.carry is not None and run.carry.t == 3.9
        before = run.stats()["carried"]["ok"]
        _frame(run, trk, L, D, 4.5)  # 4.5 s after the last accepted picture: from it again
        c = run.stats()
        assert c["chains"]["gave_up_time"] == 1
        assert c["carried"]["ok"] == before  # that step was not a carried one ...
        assert run.carry is not None and run.carry.t == 4.5  # ... and it starts a new chain
        assert c["chains"]["started"] == 2
    finally:
        run.close()


def test_never_more_than_one_step_in_flight_and_a_hung_step_does_not_hold_up_the_end():
    import threading
    import time

    from ohs.track.picture_start import PictureStartParams, PictureStartRunner, StepResult

    gate = threading.Event()
    calls = []

    def hung(ref, L, X_pred, have):
        calls.append(1)
        gate.wait(10.0)
        return StepResult(np.eye(4), "", "gyro")

    L, D = np.zeros((400, 640), np.uint8), np.full((400, 640), 250.0, np.float32)
    run = PictureStartRunner(K, SIZE, PictureStartParams(wait_ms=20.0), step=hung)
    try:
        trk = _Stand()
        _frame(run, trk, L, D, 0.0, accept=np.eye(4))
        assert _frame(run, trk, L, D, 0.1, accept=np.eye(4)) is None  # late
        t0 = time.perf_counter()
        for k in range(3):
            assert _frame(run, trk, L, D, 0.2 + 0.1 * k, accept=np.eye(4)) is None  # busy: no wait at all
        busy_ms = 1e3 * (time.perf_counter() - t0)
        s = run.stats()
        assert s["late"] == 1 and s["not_used"].get("busy") == 3, s
        assert len(calls) == 1, calls  # one step submitted, none queued behind it
        assert busy_ms < 3 * 20.0, busy_ms
        assert _invariant(s), s
        t0 = time.perf_counter()
        run.close()
        assert time.perf_counter() - t0 < 0.5  # the hung step is not waited for
    finally:
        gate.set()
        run.close()


def test_a_frame_whose_gyro_failed_counts_as_an_attempt_with_an_error():
    from ohs.track.picture_start import PictureStartRunner

    run = PictureStartRunner(K, SIZE, step=_fake_step([]))
    try:
        trk = _Stand()
        run.begin_failed(trk, RuntimeError("no gyro"))
        s = run.stats()
        assert s["attempts"] == 1 and s["errors"] == 1 and _invariant(s), s
        trk.initialized = False  # the tracker's first frame: no attempt
        run.begin_failed(trk, RuntimeError("no gyro"))
        s = run.stats()
        assert s["attempts"] == 1 and s["errors"] == 1 and _invariant(s), s
    finally:
        run.close()


def test_an_accepted_picture_is_prepared_as_the_reference_from_its_own_step_between_frames():
    import time

    from ohs.track.picture_start import PictureStartParams, PictureStartRunner

    X = MOTIONS["29mm_4deg"]
    (L0, D0), (L1, D1) = pictures("sphere_on_plane", [T0, T0 @ X])
    run = PictureStartRunner(K, SIZE, PictureStartParams(wait_ms=60000.0))
    try:
        trk = _Stand()
        _frame(run, trk, L0, D0, 0.0, accept=np.eye(4))
        trk.X_pred = make_se3(X[:3, :3])
        run.begin(trk, L1, 0.25, None)
        assert run.collect(trk) is not None
        step = run._job.step
        assert step.ok and step.seen is not None
        res = trk.frame_done(np.eye(4), X)
        run.after_frame(trk, res, D1, 0.25)
        assert run.ref.L is not None and run.ref._seen is step.seen  # its CLAHE picture and mask, not made again
        t0 = time.perf_counter()
        while run.ref._prep is None and time.perf_counter() - t0 < 5.0:
            time.sleep(0.005)
        assert run.ref._prep is not None and run.ref._prep[0] == ""  # its corners, made on the worker
        assert run.stats()["prepare_ms"]["samples"] >= 2
    finally:
        run.close()


def test_in_the_tracked_state_a_start_far_from_the_prediction_is_not_used():
    """The review's flat table: a "no motion" start (what a step following light fixed to the scanner gives) was
    accepted by the tracker 25 mm off in the tracked state. Here the hand moves 40 mm in 0.1 s (faster than the
    limit's 300 mm/s), so that start is beyond max(30 mm, 300 mm/s x 0.1 s) from the tracker's prediction: it is not
    used, and the frame is tracked exactly as without the picture start. A true start is used."""
    from ohs.track.picture_start import PictureStartParams, PictureStartRunner, Reference

    xs = [40.0 * k for k in range(6)]
    ts = [0.1 * k for k in range(6)]
    poses = [_down(x) for x in xs]
    pics = pictures("textured_table", poses)
    truth = [invert_se3(poses[0]) @ T for T in poses]

    def primed():
        tr = _tracker(live=True)
        for k in range(5):  # every frame placed at its true pose (the velocity is then exact)
            r = tr.track(pics[k][1], None, ts[k], np.eye(3) if k else None, **({"T_start": truth[k]} if k else {}))
            assert r.ok
        return tr

    today = primed().track(pics[5][1], None, ts[5], np.eye(3))
    for X_rel, want_used in ((np.eye(4), False), (invert_se3(truth[4]) @ truth[5], True)):
        tr = primed()
        run = PictureStartRunner(K, SIZE, PictureStartParams(wait_ms=60000.0), step=_fake_step([X_rel]))
        try:
            run.ref = Reference(*pics[4], np.asarray(tr._T_last).copy(), ts[4], R_acc=np.eye(3))
            run.begin(tr, pics[5][0], ts[5], np.eye(3))
            T = run.collect(tr)
            res = tr.track(pics[5][1], None, ts[5], np.eye(3), **({"T_start": T} if T is not None else {}))
            why = run.after_frame(tr, res, pics[5][1], ts[5])
            s = run.stats()
        finally:
            run.close()
        if want_used:
            assert T is not None and s["used"] == 1 and res.info.get("start") == "picture", s
            # a flat table holds no position along it: ICP slides from either start (about 6 mm here)
            assert gap(truth[5], res.T_wc)[0] <= gap(truth[5], today.T_wc)[0] + 0.5
        else:
            assert T is None and why == "far_from_prediction" and s["not_used"] == {"far_from_prediction": 1}, s
            assert res.ok == today.ok and np.array_equal(res.T_wc, today.T_wc)
            assert gap(truth[5], today.T_wc)[0] < 10.0  # today's prediction about holds it (6 mm here)


@pytest.mark.parametrize("mode,deg,used", [("gyro", 2.0, True), ("gyro", 4.0, False), ("pnp", 15.0, True),
                                           ("pnp", 25.0, False)])
def test_in_the_tracked_state_the_turn_limit_of_each_mode_is_applied(mode, deg, used):
    """The limit's arithmetic, with a stand-in step whose start is turned from the prediction (the real step in gyro
    mode holds the prediction's rotation, so there only a carried or forced start could be turned)."""
    from ohs.track.picture_start import PictureStartRunner

    L, D = np.zeros((400, 640), np.uint8), np.full((400, 640), 250.0, np.float32)
    X = make_se3(so3_exp(np.radians([0.0, deg, 0.0])))
    run = PictureStartRunner(K, SIZE, step=_fake_step([X], mode))
    try:
        trk = _Stand()
        _frame(run, trk, L, D, 0.0, accept=np.eye(4))  # the reference; the prediction: no motion
        T = _frame(run, trk, L, D, 0.25)
        assert (T is not None) == used, run.stats()
        trk.lost, trk.X_pred = 1, np.eye(4)  # lost: not checked (the lost state is where the start helps)
        run2 = PictureStartRunner(K, SIZE, step=_fake_step([X], mode))
        run2.ref = run.ref
        try:
            trk.T_last = run.ref.T_wc.copy()
            assert _frame(run2, trk, L, D, 0.5) is not None
        finally:
            run2.close()
    finally:
        run.close()


# --------------------------------------------------------------------------- light fixed to the scanner
def test_light_fixed_to_the_scanner_is_refused_or_followed_right():
    """The review's case: the sphere with the projected dots lit, a dim room (ambient 40), 25 mm along the table in
    0.25 s, the prediction (nearly) exact. Without the guard the step passed with 48 inliers and a start 25.2 mm off
    (the dots stay put in the picture: "no motion"); 48 % of its tracks did not move although the prediction moves
    them by about 14 px. Now it is refused (static_light) or follows the surface."""
    from ohs.track.picture_start import PictureStart, Reference

    P0, P1 = _slide(100.0), _slide(125.0)
    (L0, D0), (L1, _) = pictures("sphere_on_plane", [P0, P1], dots=True, ambient=40.0)
    X = invert_se3(P0) @ P1
    r = PictureStart(K, SIZE).run(Reference(L0, D0, np.eye(4)), L1, X, True)
    if r.ok:
        mm, deg = gap(X, r.X_rel)
        assert mm < 2.0 and deg < 0.3, (mm, deg, r.info)
    else:
        assert r.why in ("static_light", "few_tracks", "few_inliers", "rms", "pose_failed"), (r.why, r.info)
    assert r.info["static_share"] > 0.10, r.info  # the dots seen for what they are


@pytest.mark.parametrize("ambient", [40.0, 120.0])
@pytest.mark.parametrize("scene,dots", [("textured_table", False), ("textured_table", True),
                                        ("sphere_on_plane", False)])
def test_honest_pictures_have_no_light_fixed_to_the_scanner(scene, dots, ambient):
    from ohs.track.picture_start import PictureStart, Reference

    pose = _down if scene == "textured_table" else _slide
    P0, P1 = pose(100.0), pose(125.0)
    (L0, D0), (L1, _) = pictures(scene, [P0, P1], dots=dots, ambient=ambient)
    X = invert_se3(P0) @ P1
    r = PictureStart(K, SIZE).run(Reference(L0, D0, np.eye(4)), L1, X, True)
    assert r.info["static_share"] == 0.0 and r.why != "static_light", (r.why, r.info)
    if r.ok:
        mm, deg = gap(X, r.X_rel)
        assert mm < 2.0 and deg < 0.3, (mm, deg, r.info)


def test_on_weak_geometry_the_start_places_the_frame_no_worse_than_without():
    """Weak geometry (a flat table holds no position along it: ICP accepts whatever start it is given): the tracker
    with the live settings, primed at the true poses, on the frame after them with and without the picture start.
    With it the frame is placed no worse. (The dots are lit in a dim room, but on this printed table they do not
    disturb the step: its static share is 0, so the static-light guard is not what this tests.)"""
    from ohs.track.picture_start import PictureStart, Reference

    xs = [25.0 * k for k in range(6)]
    ts = [0.25 * k for k in range(6)]
    poses = [_down(x) for x in xs]
    pics = pictures("textured_table", poses, dots=True, ambient=40.0)
    truth = [invert_se3(poses[0]) @ T for T in poses]
    out = {}
    for with_start in (False, True):
        tr = _tracker(live=True)
        for k in range(5):
            r = tr.track(pics[k][1], None, ts[k], np.eye(3) if k else None, **({"T_start": truth[k]} if k else {}))
            assert r.ok
        kw = {}
        if with_start:
            want = tr.predict_motion(ts[5], np.eye(3))
            s = PictureStart(K, SIZE).run(Reference(*pics[4], np.asarray(tr._T_last).copy(), ts[4]), pics[5][0],
                                          want["X_pred"], want["have_gyro"])
            if s.ok:
                kw["T_start"] = np.asarray(tr._T_last) @ s.X_rel
        res = tr.track(pics[5][1], None, ts[5], np.eye(3), **kw)
        out[with_start] = (bool(res.ok), gap(truth[5], res.T_wc)[0], res.info.get("start"))
    print("flat table, dots lit, ambient 40: without", out[False], "with", out[True])
    assert out[True][0] or not out[False][0], out
    assert out[True][1] <= out[False][1] + 0.1, out


# --------------------------------------------------------------------------- the tracker's lost state with a start
def test_a_relock_from_the_picture_start_adds_no_velocity_start_on_top():
    """While lost, a re-lock is registered from the prediction and from velocity starts (the prediction moved by the
    last velocity, LIVE_RELOCK). The picture start holds that motion already: from it no velocity start is added (the
    review: it counted the motion twice); the other start is today's own lost-state start ("today")."""
    xs = [7.5 * k for k in range(5)] + [7.5 * 6]
    ts = [k / 30.0 for k in range(5)] + [6 / 30.0]
    poses = [_slide(x) for x in xs]
    pics = pictures("sphere_on_plane", poses)
    truth = [invert_se3(poses[0]) @ T for T in poses]
    out = {}
    for with_start in (False, True):
        tr = _tracker(live=True)
        for k in range(5):
            assert tr.track(pics[k][1], None, ts[k], np.eye(3) if k else None).ok
        assert not tr.track(np.zeros_like(pics[0][1]), None, 5 / 30.0, np.eye(3)).ok  # lost (no depth)
        kw = {"T_start": truth[5]} if with_start else {}
        res = tr.track(pics[5][1], None, ts[5], np.eye(3), **kw)
        assert res.info.get("relock") is not None, res.info  # the re-lock's comparison ran
        out[with_start] = [c["start"] for c in res.info["relock"]["candidates"]]
        if with_start:
            assert res.info.get("start") == "picture"
    assert any(s.startswith("velocity") for s in out[False]), out  # today: the velocity start is made
    assert out[True] == ["rest", "today"], out  # the picture start and today's own start


def test_a_reseeded_frame_still_says_it_had_the_picture_start():
    import time

    tr = _tracker()
    (_, D), = pictures("sphere_on_plane", [_slide(0.0)])
    assert tr.track(D, None, 0.0, None).ok
    res = tr._reseed("few_inliers", 0.1, {"start": "picture", "n_valid_px": 1}, time.perf_counter(), {}, D, False)
    assert res.ok and res.info.get("reseeded") and res.info.get("start") == "picture"


# --------------------------------------------------------------------------- projected dots
def _dots_run(dots: bool, with_start: bool, ambient: float) -> dict:
    """A hand-held path followed at 4 pictures a second (true depth), the step's pictures with or without the
    projected dots: tracked share, pose error, how often the start was used."""
    from ohs.sim.trajectory import HandheldTrajectory
    from ohs.track.picture_start import PictureStart, Reference

    traj = HandheldTrajectory(target=np.array([0.0, 0.0, 30.0]), t0=0.0, duration=4.0, seed=3,
                              distance=(220.0, 300.0), elevation_deg=(45.0, 70.0), sweep_deg_s=20.0)
    ts = np.arange(12) * 0.25
    poses = list(traj.poses(ts))
    pics = pictures("sphere_on_plane", poses, dots=dots, ambient=ambient)
    truth = [invert_se3(poses[0]) @ T for T in poses]
    step = PictureStart(K, SIZE)
    tr = _tracker()
    ref, ok, err, used, offered, start_err, pred_err = None, 0, [], 0, 0, [], []
    for k, ((L, D), t) in enumerate(zip(pics, ts)):
        R = (poses[k - 1][:3, :3].T @ poses[k][:3, :3]) if k else None  # a perfect gyro
        kw = {}
        if with_start and ref is not None and tr.predict_motion(t, R) is not None:
            want = tr.predict_motion(t, R)
            s = step.run(ref, L, want["X_pred"], want["have_gyro"])
            if s.ok:
                kw["T_start"] = ref.T_wc @ s.X_rel
                offered += 1
                start_err.append(gap(truth[k], kw["T_start"])[0])
                pred_err.append(gap(truth[k], want["T_last"] @ want["X_pred"])[0])
        res = tr.track(D, None, float(t), R, **kw)
        used += int(res.info.get("start") == "picture")
        if res.ok:
            ok += 1
            err.append(gap(truth[k], res.T_wc)[0])
            ref = Reference(L, D, np.asarray(res.T_wc).copy(), float(t))
    return {"tracked": ok / len(pics), "err_mm": float(np.mean(err)), "used": used, "offered": offered,
            "start_err_mm": [round(v, 1) for v in start_err], "prediction_err_mm": [round(v, 1) for v in pred_err]}


@pytest.mark.parametrize("ambient", [40.0, AMBIENT])
def test_with_the_dots_lit_the_start_does_no_harm(ambient):
    off = _dots_run(True, False, ambient)
    on = _dots_run(True, True, ambient)
    print(f"dots lit, ambient {ambient}: without the start {off}, with it {on}")
    assert on["tracked"] >= off["tracked"], (off, on)
    assert on["err_mm"] <= off["err_mm"] + 0.1, (off, on)  # 0.1 mm: within the run-to-run spread of ICP here


# --------------------------------------------------------------------------- the plate (weak views, two fits alike)
def _plate_moving(step_mm: float, settings: dict):
    """test_track_markerless_weak_view's plate: a tracker seeded over the table alone at 7.5 frames a second moving
    ``step_mm`` a frame along it (registered by its stand-in for ICP at the true poses), then ``settings``.
    Returns (module, tracker, icp stand-in, last x, last t)."""
    import dataclasses

    import test_track_markerless_weak_view as WV

    tr = WV._tracker()
    icp = WV._PlateIcp(tr)
    x = t = 0.0
    for k in range(5):
        x, t = k * step_mm, k / WV.SLOW
        icp.T = WV._world(WV._pose(x))
        assert tr.track(WV._plane_depth(WV._pose(x)), None, t, np.eye(3) if k else None).ok
    tr.params = dataclasses.replace(tr.params, **settings)
    return WV, tr, icp, x, t


_QUALITY = {"strong": {"n_inliers": 200, "rms_px": 0.4, "spread": 0.6},
            "few_inliers": {"n_inliers": 40, "rms_px": 0.4, "spread": 0.6},
            "rms": {"n_inliers": 200, "rms_px": 1.5, "spread": 0.6},
            "one_corner": {"n_inliers": 200, "rms_px": 0.4, "spread": 0.02}}


def _strong(quality: str) -> bool:
    from ohs.track.picture_start import PictureStartRunner, StepResult

    run = PictureStartRunner(K, SIZE)
    try:
        return run.strong(StepResult(np.eye(4), "", "gyro", dict(_QUALITY[quality])))
    finally:
        run.close()


def test_the_steps_evidence_is_strong_only_with_enough_inliers_a_small_rms_and_a_wide_spread():
    from ohs.track.picture_start import PictureStartParams

    assert _strong("strong") and not any(_strong(q) for q in ("few_inliers", "rms", "one_corner"))
    p = PictureStartParams()
    assert (p.weak_min_inliers, p.weak_max_rms_px, p.weak_min_spread) == (60, 1.0, 0.25)
    for bad in ({"weak_min_inliers": 0}, {"weak_max_rms_px": 0.0}, {"weak_min_spread": 1.5}):
        with pytest.raises(ValueError):
            PictureStartParams(**bad)


@pytest.mark.parametrize("case,quality", [("no_start", None), ("no_motion_start", "few_inliers"),
                                          ("no_motion_start", "rms"), ("no_motion_start", "one_corner"),
                                          ("true_start", "strong")])
def test_on_a_weak_view_a_picture_start_is_trusted_only_on_strong_evidence(case, quality):
    """The review's flat table, in the tracked state: ICP on a plate keeps whatever start it is given (the stand-in
    lands where it starts), the weak-view gate forced onto the processor's model (as in
    test_track_markerless_weak_view). A "no motion" picture start 25 mm off along the table with weak evidence (40
    inliers, RMS 1.5 px, or all inliers in one corner) is not trusted: the gate measures from today's prediction and
    the frame is handled exactly as today's code handles the same 25 mm move along the table (a twin without the
    start, whose ICP lands at the same place: refused, "weak_view", the same tracker state after). A true start with
    strong evidence is trusted and taken. Without a picture start nothing new is reported."""
    import test_track_markerless_weak_view as WV

    WV, tr, icp, x, t = _plate_moving(25.0, WV.FORCED)
    WV, twin, icp_t, _, _ = _plate_moving(25.0, WV.FORCED)
    try:
        x1, t1 = x + 25.0, t + 1 / WV.SLOW
        truth = WV._world(WV._pose(x1))
        want = tr.predict_motion(t1, np.eye(3))
        today = want["T_last"] @ want["X_pred"]
        start = {"no_start": None, "no_motion_start": np.asarray(tr._T_last).copy(), "true_start": truth}[case]
        icp.T = today if start is None else start  # on the plate ICP keeps whatever start it is given
        kw = {} if start is None else {"T_start": start, "start_strong": _strong(quality)}
        r = tr.track(WV._plane_depth(WV._pose(x1)), None, t1, np.eye(3), **kw)
        if case == "no_start":
            assert r.ok and "picture_start_weak" not in r.info and r.info["weak_jump_mm"] < 0.01, r.info
        elif case == "no_motion_start":
            assert r.info["picture_start_weak"] == "not_trusted", r.info
            assert not r.ok and r.info["reason"] == "weak_view", (r.ok, r.info.get("reason"))
            assert r.info["weak_jump_mm"] == pytest.approx(25.0, abs=0.5)
            icp_t.T = start  # today's code, its ICP landing at the same place
            q = twin.track(WV._plane_depth(WV._pose(x1)), None, t1, np.eye(3))
            assert (q.ok, q.info["reason"], q.info["weak_jump_mm"]) == (r.ok, r.info["reason"], r.info["weak_jump_mm"])
            assert WV._same(WV._state(tr), WV._state(twin)) and tr.is_lost
        else:
            assert r.ok and r.info["start"] == "picture" and r.info["picture_start_weak"] == "trusted", r.info
            assert r.info["weak_jump_mm"] < 1.0
    finally:
        tr.close()
        twin.close()


def test_the_runner_hands_the_steps_strength_on_and_counts_what_the_weak_view_gate_did():
    from ohs.track.picture_start import PictureStartParams, PictureStartRunner, StepResult

    infos = iter([_QUALITY["strong"], _QUALITY["strong"], _QUALITY["one_corner"]])

    def step(ref, L, X_pred, have):
        return StepResult(np.eye(4), "", "gyro", dict(next(infos)))

    L, D = np.zeros((400, 640), np.uint8), np.full((400, 640), 250.0, np.float32)
    run = PictureStartRunner(K, SIZE, PictureStartParams(wait_ms=60000.0), step=step)
    try:
        trk = _Stand()
        _frame(run, trk, L, D, 0.0, accept=np.eye(4))  # the reference
        seen = []
        for k, weak in enumerate((None, "trusted", "not_trusted")):
            run.begin(trk, L, 0.1 * (k + 1), None)
            T = run.collect(trk)
            seen.append(run.last_start_strong)
            res = trk.frame_done(T, np.eye(4))
            if weak is not None:
                res.info["picture_start_weak"] = weak
            run.after_frame(trk, res, D, 0.1 * (k + 1))
        assert seen == [True, True, False], seen
        assert run.stats()["weak_view"] == {"trusted": 1, "not_trusted": 1}, run.stats()
    finally:
        run.close()


def test_a_relock_from_the_picture_start_where_two_places_fit_alike_is_refused_as_today():
    """The live re-lock settings, the table alone (it fits anywhere along itself: ICP lands where it starts), lost for
    a frame. Today the re-lock's two starts (the last good pose and the velocity start) fit alike and it is refused
    ("relock_unsure"). From a picture start, compared with today's own start, it is refused the same way."""
    import test_track_markerless_weak_view as WV

    out = {}
    for with_start in (False, True):
        WV, tr, icp, x, t = _plate_moving(25.0, WV.LIVE)
        try:

            class _Lands(WV._PlateIcp):  # every start lands where it starts
                def __call__(self, src, view, *a, **kw):
                    self.T = view.T_wc.copy()
                    return super().__call__(src, view, *a, **kw)

            _Lands(tr)
            WV._lose(tr, t + 1 / WV.SLOW)
            x2, t2 = x + 50.0, t + 2 / WV.SLOW
            kw = {"T_start": WV._world(WV._pose(x2))} if with_start else {}
            r = tr.track(WV._plane_depth(WV._pose(x2)), None, t2, np.eye(3), **kw)
            assert r.info.get("relock") is not None, r.info
            out[with_start] = ([c["start"] for c in r.info["relock"]["candidates"]], r.ok, r.info.get("reason"))
        finally:
            tr.close()
    assert out[False][0][0] == "rest" and out[False][0][1].startswith("velocity"), out
    assert out[False][1:] == (False, "relock_unsure"), out
    assert out[True] == (["rest", "today"], False, "relock_unsure"), out


def test_preparations_do_not_pile_up_behind_a_hung_step():
    import threading

    from ohs.track.picture_start import PictureStartParams, PictureStartRunner, StepResult

    gate = threading.Event()

    def hung(ref, L, X_pred, have):
        gate.wait(10.0)
        return StepResult(None, "few_tracks", "gyro")

    L, D = np.zeros((400, 640), np.uint8), np.full((400, 640), 250.0, np.float32)
    run = PictureStartRunner(K, SIZE, PictureStartParams(wait_ms=5.0), step=hung)
    try:
        trk = _Stand()
        _frame(run, trk, L, D, 0.0, accept=np.eye(4))
        for k in range(20):
            _frame(run, trk, L, D, 0.1 * (k + 1), accept=np.eye(4))
        s = run.stats()
        assert s["late"] == 1 and s["not_used"].get("busy") == 19, s
        assert run._pool.pending() == 0  # nothing queued behind the hung step
    finally:
        gate.set()
        run.close()


def test_the_worker_does_not_hold_up_the_programs_end():
    from ohs.track.picture_start import PictureStartRunner

    L, D = np.zeros((400, 640), np.uint8), np.full((400, 640), 250.0, np.float32)
    run = PictureStartRunner(K, SIZE, step=_fake_step([False]))
    try:
        trk = _Stand()
        _frame(run, trk, L, D, 0.0, accept=np.eye(4))
        _frame(run, trk, L, D, 0.1, accept=np.eye(4))
        assert run._pool is not None and run._pool.thread.daemon and run._pool.thread.name.startswith("ohs-picstart")
    finally:
        run.close()
