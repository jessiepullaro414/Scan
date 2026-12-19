"""A relocalisation the tracker can stand behind (ENGINE_PLAN X4q; ``FusionParams.relock_*``, :data:`LIVE_RELOCK`).

On the owner's live scan (7.5 frames a second) a frame after one or two lost frames came half a second after the last
good one, the hand had moved 43 to 86 mm, and the relocalisation started from the last good pose with no translation:
it re-locked 58 and 94 mm from the true place at fitness 0.29 and 0.30, and the wrong pose was fused into every model
at once. Fitness did not tell those from the right re-locks; the share of the frame's points the re-lock puts in space
the model saw empty did (``info["empty_frac"]``, looked up in the model: 25-28 % wrong, 0.1-2.3 % right). The live
settings (:data:`ohs.track.markerless.LIVE_RELOCK`):

* a re-lock whose ``empty_frac`` is above ``relock_empty_max`` is refused ("relock_contradicts"; "relock_unjudged"
  when it cannot be measured), the frame stays lost and nothing of it is fused;
* the frame is also registered from the last pose moved by the last good velocity (decayed with the time lost), every
  result gated from its start and from the prediction; among the clear results within ``relock_equal_empty`` of the
  lowest share the highest fitness is kept; two different poses the model cannot tell apart leave the frame lost
  ("relock_unsure").

Scene and renderer of test_track_markerless (sphere on a plane with a box), Open3D model on the CPU (its look-up: the
block hash map). The defaults (every ``relock_*`` field off) keep the tracker as it was: the existing tracker tests run
with them.
"""
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs import geometry as G  # noqa: E402
from ohs.track import markerless as M  # noqa: E402
from ohs.track.markerless import FusionParams, MarkerlessTracker  # noqa: E402
from test_track_markerless import FX, H, K, PLANE_HALF, W, look_at, render_depth  # noqa: E402

# the live scan's settings; {} where the tracker does not have them (the guard tests then show today's behaviour)
LIVE = dict(getattr(M, "LIVE_RELOCK", {}))
SLOW = 7.5  # frames a second the live scan processes (REPORT X4q)
FAST = 30.0
STEP = 7.5  # mm a frame at 30 frames a second: 225 mm/s
DIR = np.array([1.0, 0.0, 0.0])  # the hand moves along the table, the camera keeps its orientation
TAU = 0.35  # LIVE_RELOCK's relock_velocity_tau_s


def _pose(x: float) -> np.ndarray:
    """The camera at ``x`` mm along DIR from its start, looking down at the sphere and box."""
    eye = np.array([-50.0, -170.0, 200.0]) + x * DIR
    target = np.array([-50.0, 0.0, 30.0]) + x * DIR
    return look_at(eye, target)


def _plane_depth(T_sc: np.ndarray) -> np.ndarray:
    """Depth of the table alone (no sphere, no box) from ``T_sc``: a frame that cannot place itself along the table."""
    vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
    d = np.stack([(us - K[0, 2]) / FX, (vs - K[1, 2]) / FX, np.ones_like(us)], -1).reshape(-1, 3) @ T_sc[:3, :3].T
    o = T_sc[:3, 3]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = -o[2] / d[:, 2]
        hit = o + t[:, None] * d
        t[~(t > 0) | (np.abs(hit[:, 0]) > PLANE_HALF) | (np.abs(hit[:, 1]) > PLANE_HALF)] = 0.0
    z = t.reshape(H, W)
    z[(z < 150.0) | (z > 450.0)] = 0.0
    return z.astype(np.float32)


def _tracker(**kw) -> MarkerlessTracker:
    return MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, model_backend="open3d", device="cpu", **kw))


def _seed(tr: MarkerlessTracker, rng, n: int = 6, step: float = STEP, depth=None) -> tuple[list, float, float]:
    """``n`` frames at 30 frames a second moving ``step`` mm a frame (0: still). Returns (results, last x, last t)."""
    res, x, t = [], 0.0, 0.0
    for k in range(n):
        x, t = k * step, k / FAST
        d = render_depth(_pose(x), rng, box=True) if depth is None else depth(k)
        res.append(tr.track(d, None, t, np.eye(3) if k else None))
    assert all(r.ok for r in res), [r.info.get("reason") for r in res]
    return res, x, t


def _lose(tr: MarkerlessTracker, t: float):
    r = tr.track(np.zeros((H, W), np.float32), None, t, np.eye(3))
    assert not r.ok and r.info["reason"] == "no_depth"
    return r


def _world(T_sc: np.ndarray, T0: np.ndarray) -> np.ndarray:
    return G.invert_se3(T0) @ T_sc  # the tracker's world is the first frame's camera


def _out(T_delta: np.ndarray, fitness: float) -> M._IcpOutput:
    n = 4000
    return M._IcpOutput(T_delta, fitness=fitness, rmse=1.0, n_inliers=int(fitness * n), n_points=n, iterations=5,
                        min_eig_ratio=1.0, trans_strength=1.0, trans_axis=np.array([1.0, 0.0, 0.0]))


def _fake_icp(tr: MarkerlessTracker, delta_mm, fitness: float):
    """Replace the tracker's ICP by one that 'registers' every frame ``delta_mm`` (camera frame) from where it starts,
    with this fit: a result that passes every gate of today's tracker."""
    tr._icp = lambda src, view, *a, **kw: _out(G.make_se3(np.eye(3), np.asarray(delta_mm, dtype=np.float64)), fitness)


def _fake_icp_world(tr: MarkerlessTracker, step_w, fitness: float):
    """... one that moves every start by ``step_w`` (mm, in the tracker's world)."""

    def fake(src, view, *a, **kw):
        return _out(G.make_se3(np.eye(3), view.T_wc[:3, :3].T @ np.asarray(step_w, dtype=np.float64)), fitness)

    tr._icp = fake


def _fake_icp_to(tr: MarkerlessTracker, T_w: np.ndarray, fitness: float):
    """... one that puts every frame at the world pose ``T_w``, whatever its start."""
    tr._icp = lambda src, view, *a, **kw: _out(G.invert_se3(view.T_wc) @ T_w, fitness)


def _carried(n_lost: int = 1) -> float:
    """How far LIVE_RELOCK's start carries the seed's velocity over the time lost (mm)."""
    dt = (n_lost + 1) / SLOW
    return STEP * FAST * TAU * (1.0 - np.exp(-dt / TAU))


def test_live_settings_exist_and_defaults_are_off():
    """The guard tests' premise: the live settings name the free-space test, and the defaults leave it off."""
    assert LIVE, "ohs.track.markerless.LIVE_RELOCK is missing"
    p = FusionParams()
    assert p.relock_velocity_starts == () and p.relock_empty_max is None
    q = FusionParams(**LIVE)
    assert q.relock_velocity_starts and q.relock_empty_max == pytest.approx(0.03)
    assert q.relock_velocity_tau_s == pytest.approx(TAU)


@pytest.mark.parametrize("bad", [dict(relock_velocity_starts=(0.0,)), dict(relock_empty_max=1.0),
                                 dict(relock_empty_max=-0.1), dict(relock_equal_empty=-0.1),
                                 dict(relock_unsure_fitness=-0.1), dict(relock_velocity_tau_s=-1.0),
                                 dict(relock_agree_mm=0.0)])
def test_bad_relock_settings_are_refused(bad):
    if not hasattr(FusionParams(), "relock_equal_empty"):
        pytest.fail("FusionParams has no relock_equal_empty")
    with pytest.raises(ValueError):
        FusionParams(**bad)


@pytest.mark.parametrize("n_lost, jump", [(1, 60.0), (2, 90.0)], ids=["1-lost-60mm", "2-lost-90mm"])
def test_a_relock_along_the_last_velocity_lands_there(n_lost, jump):
    """Seeded moving at 225 mm/s, frames lost, then a frame 1/7.5 s after the last of them: 60 mm along the velocity
    after one lost frame, 90 mm after two. From the last good pose with no translation (the only start before) ICP gets
    the 60 mm on this clean synthetic scene but not the 90 (low_fitness: lost); with the start the carried velocity
    gives, both land within a few mm (inside the prediction's own jump gate: 80 and 120 mm), the right place is clear
    of the free-space test, and the next frames track on."""
    rng = np.random.default_rng(3)
    tr = _tracker(**LIVE)
    try:
        seed, x, t = _seed(tr, rng)
        T0 = _pose(0.0)
        for k in range(n_lost):
            _lose(tr, t + (k + 1) / SLOW)
        t1 = t + (n_lost + 1) / SLOW
        x1 = x + STEP * FAST * (t1 - t)
        assert x1 - x == pytest.approx(jump)
        r = tr.track(render_depth(_pose(x1), rng, box=True), None, t1, np.eye(3))
        err = G.pose_error(r.T_wc, _world(_pose(x1), T0))
        assert r.ok and err[1] < 3.0 and err[0] < 1.0, (err, r.ok, r.info.get("reason"), r.info.get("relock"))
        assert r.info.get("lost_frames") == n_lost
        assert r.info["empty_frac"] < 0.03, r.info["relock"]
        for k in range(1, 4):
            tk = t1 + k / SLOW
            o = tr.track(render_depth(_pose(x1 + STEP * FAST * (tk - t1)), rng, box=True), None, tk, np.eye(3))
            assert o.ok, (k, o.info.get("reason"))
            assert o.info["empty_frac"] is not None and o.info["empty_frac"] < 0.03  # measured on every frame
            assert G.pose_error(o.T_wc, _world(_pose(x1 + STEP * FAST * (k / SLOW)), T0))[1] < 3.0
    finally:
        tr.close()


@pytest.mark.parametrize("delta, refused", [
    ((0.0, 0.0, -25.0), True),   # every surface 25 mm nearer than the model's: into space it saw empty
    ((0.0, 0.0, 25.0), False),   # 25 mm farther: behind the model's surfaces, no contradiction: taken as today (T2)
    ((0.0, 0.0, 0.0), False),    # where the model's surfaces are: taken
], ids=["into-seen-space", "behind", "on-the-model"])
def test_a_relock_into_space_the_model_saw_empty_is_refused(delta, refused):
    """Seeded still, one frame lost, then ICP returns a strong fit (0.65, the owner's right re-locks' fitness) that
    passes every gate of today's tracker. Put 25 mm towards the camera, the frame's surfaces lie in space the model saw
    empty: refused, lost, nothing fused. 25 mm away from the camera, or at its true place: taken."""
    rng = np.random.default_rng(4)
    tr = _tracker(**LIVE)
    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0)
        _lose(tr, t + 1 / SLOW)
        n0 = tr.n_integrated
        _fake_icp(tr, delta, 0.65)
        r = tr.track(render_depth(_pose(0.0), rng, box=True), None, t + 2 / SLOW, np.eye(3))
        if refused:
            assert not r.ok and r.info.get("reason") == "relock_contradicts", (r.ok, r.info.get("reason"))
            assert r.info["empty_frac"] > 0.3, r.info.get("relock")
            n = r.info["empty_counts"]  # the share's sample: a share of a few points shows as one
            assert n["n_empty"] / (n["n_near"] + n["n_empty"] + n["n_band"]) == pytest.approx(r.info["empty_frac"],
                                                                                              abs=1e-5)
            assert all(set(c) >= {"n_near", "n_empty", "n_band"} for c in r.info["relock"]["candidates"]
                       if c["reason"] != "model_not_visible")
            assert tr.is_lost and tr.n_integrated == n0 and r.info["lost_frames"] == 2
        else:
            assert r.ok and r.info.get("empty_frac") is not None and r.info["empty_frac"] < 0.01, r.info.get("relock")
            assert tr.n_integrated == n0 + 1
    finally:
        tr.close()


def test_a_relock_that_cannot_be_judged_is_refused():
    """T1: a correction that puts every point off the model's view gives no share (None); a re-lock whose share
    cannot be taken at any start is refused as "relock_unjudged" (not "relock_contradicts": nothing contradicted it)."""
    rng = np.random.default_rng(10)
    tr = _tracker(**LIVE)
    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0)
        P = tr._source_points(tr._clean_depth(render_depth(_pose(0.0), rng, box=True)))[-1][0]
        view = tr._raycast(tr._T_last)
        assert tr._empty_frac(P, view, np.eye(4)) is not None
        assert tr._empty_frac(P, view, G.make_se3(np.eye(3), np.array([5000.0, 0.0, 0.0]))) is None
        assert tr._empty_frac(P[:0], view, np.eye(4)) is None
        _lose(tr, t + 1 / SLOW)
        n0 = tr.n_integrated
        tr._empty_frac = lambda *a, **kw: None
        r = tr.track(render_depth(_pose(0.0), rng, box=True), None, t + 2 / SLOW, np.eye(3))
        assert not r.ok and r.info.get("reason") == "relock_unjudged", (r.ok, r.info.get("reason"), r.info["relock"])
        assert tr.n_integrated == n0
    finally:
        tr.close()


def _into_seen_space(tr, rng, t):
    """One frame lost, then a strong fit 25 mm into the space the model saw empty (refused by the rule when on)."""
    _lose(tr, t + 1 / SLOW)
    _fake_icp(tr, (0.0, 0.0, -25.0), 0.65)
    return tr.track(render_depth(_pose(0.0), rng, box=True), None, t + 2 / SLOW, np.eye(3))


def test_a_look_up_that_raises_is_logged_once_and_the_rule_is_off_until_a_reset(caplog):
    """The model's look-up raising (an OpenCL error mid-scan) never raises out of track(): one warning; that frame's
    share is unjudged (None; a tracked frame is never refused for it); from then on the look-up is not tried again and
    the free-space rule is off for the tracker (one log line, info["relock_rule"] False): a re-lock is judged as before
    the rule, so the fit 25 mm into seen space is taken. A reset brings the look-up back."""
    rng = np.random.default_rng(4)
    tr = _tracker(**LIVE)
    calls = []

    def boom(Xw):
        calls.append(len(Xw))
        raise RuntimeError("clEnqueueNDRangeKernel: CL_OUT_OF_RESOURCES")

    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0)
        tr._look_up = boom
        with caplog.at_level("INFO", logger="ohs.track.markerless"):
            _fake_icp(tr, (0.0, 0.0, -8.0), 0.65)  # 8 mm toward the camera: points in front of the model, looked up
            r = tr.track(render_depth(_pose(0.0), rng, box=True), None, t + 0.5 / SLOW, np.eye(3))
            assert r.ok and r.info["empty_frac"] is None and r.info["relock_rule"] is True and len(calls) == 1
            assert r.info["empty_counts"]["n_empty"] is None and r.info["empty_counts"]["n_near"] >= 0
            q = _into_seen_space(tr, rng, t)
        assert q.ok and "relock" not in q.info and q.info["relock_rule"] is False, (q.info.get("reason"),
                                                                                   q.info.get("relock"))
        assert len(calls) == 1
        failed = [m for m in caplog.messages if "look-up failed" in m]
        assert len(failed) == 1 and "CL_OUT_OF_RESOURCES" in failed[0], caplog.messages
        assert len([m for m in caplog.messages if "relocalisation rule is off" in m]) == 1, caplog.messages
        tr.reset()
        assert tr._can_sample()
    finally:
        tr.close()


def test_a_model_without_a_look_up_has_the_rule_off_rather_than_every_relock_refused(caplog):
    """A model that can never be looked up (the Open3D model on a GPU device, standing in here for the processor's
    one): the free-space rule is off for the tracker as a whole, one log line, info["relock_rule"] False on every
    registered frame, and a re-lock is judged as before the rule (the fit 25 mm into seen space taken), not refused
    "relock_unjudged" for good. A single frame that cannot be judged on a model that has the look-up is still refused
    (test_a_relock_that_cannot_be_judged_is_refused)."""
    rng = np.random.default_rng(4)
    tr = _tracker(**LIVE)
    try:
        assert tr._can_sample()
        dev = tr.device
        tr.device = "CUDA:0"
        assert not tr._can_sample()  # the device rule
        tr.device = dev
        tr._can_sample = lambda: False
        with caplog.at_level("INFO", logger="ohs.track.markerless"):
            seed, _, t = _seed(tr, rng, n=4, step=0.0)
            q = _into_seen_space(tr, rng, t)
        assert q.ok and "relock" not in q.info and q.info["relock_rule"] is False, (q.info.get("reason"),
                                                                                   q.info.get("relock"))
        assert all(s.info["relock_rule"] is False and "empty_frac" not in s.info for s in seed[1:])
        off = [m for m in caplog.messages if "relocalisation rule is off" in m]
        assert len(off) == 1 and "open3d" in off[0], caplog.messages
    finally:
        tr.close()


def test_the_share_is_taken_at_the_registered_pose():
    """T3: the share follows the correction ICP returns (rotation and translation): the frame's points moved by it
    from a view cast elsewhere are classified where they are in the world. The same points without the correction lie
    in space the model saw empty."""
    rng = np.random.default_rng(11)
    tr = _tracker()
    try:
        _seed(tr, rng, n=4, step=0.0)
        P = tr._source_points(tr._clean_depth(render_depth(_pose(0.0), rng, box=True)))[-1][0]
        D = G.make_se3(G.so3_exp(np.radians([2.0, 6.0, -3.0])), np.array([15.0, -10.0, -20.0]))
        T_true = tr._T_last.copy()  # the frame's place (the seed's last pose; the tracker's world)
        view = tr._raycast(T_true @ G.invert_se3(D))  # cast where the start was: T_true = view.T_wc @ D
        right = tr._empty_frac(P, view, D)
        wrong = tr._empty_frac(P, view, np.eye(4))
        # (the Open3D model holds free space only near its surfaces: 3.8 % here, about 0 at the right pose)
        assert right is not None and right < 0.002, right
        assert wrong is not None and wrong > 0.02, wrong
    finally:
        tr.close()


def _hole(r: float = 130.0):
    """Pixels of a disc in the middle of the seed's image: depth there is missing in every seed frame."""
    vs, us = np.mgrid[0:H, 0:W]
    return (us - 0.6 * W) ** 2 + (vs - 0.55 * H) ** 2 < r ** 2


def test_a_first_view_of_new_surface_in_front_of_an_old_hit_is_taken():
    """T4: the seed frames miss their depth in a disc, so the space along those rays was never observed. After a lost
    frame a view from 60 mm along sees, through that unseen space, a new surface in front of the table it saw before (a
    card 40 mm above the table where its rays cross the unseen cone). The ray cast puts those points in front of an old
    hit; the look-up says the space was never seen: no contradiction, and the re-lock is taken."""
    rng = np.random.default_rng(12)
    hole = _hole()

    def seed_depth(k):
        d = render_depth(_pose(0.0), rng, box=True)
        d[hole] = 0.0
        return d

    tr = _tracker(**LIVE)
    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0, depth=seed_depth)
        _lose(tr, t + 1 / SLOW)
        T0, TB = _pose(0.0), _pose(60.0)
        d = render_depth(TB, None, box=True)
        # B's rays: where the point 40 mm above the table (along the ray) lies inside the seed's unseen cone
        vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
        rays = np.stack([(us - K[0, 2]) / FX, (vs - K[1, 2]) / FX, np.ones_like(us)], -1)
        Rb, ob = TB[:3, :3], TB[:3, 3]
        dw = rays @ Rb.T  # world direction per unit depth
        with np.errstate(divide="ignore", invalid="ignore"):
            t_card = (40.0 - ob[2]) / dw[..., 2]  # depth where the ray is 40 mm above the table
        Xw = ob + t_card[..., None] * dw
        Xa = (Xw - T0[:3, 3]) @ T0[:3, :3]  # in the seed camera
        ua = np.rint(FX * Xa[..., 0] / Xa[..., 2] + K[0, 2]).astype(int)
        va = np.rint(FX * Xa[..., 1] / Xa[..., 2] + K[1, 2]).astype(int)
        inside = (ua >= 0) & (ua < W) & (va >= 0) & (va < H) & (Xa[..., 2] > 0)
        in_hole = np.zeros_like(inside)
        in_hole[inside] = _hole(r=120.0)[va[inside], ua[inside]]  # a margin inside the disc
        card = in_hole & (d > 0) & (t_card > 150.0) & (t_card < d - 20.0)
        assert card.sum() > 0.12 * (d > 0).sum(), card.sum()  # the ray cast alone would refuse it
        d[card] = t_card[card]
        n0 = tr.n_integrated
        _fake_icp_to(tr, _world(TB, T0), 0.65)
        r = tr.track(d.astype(np.float32), None, t + 2 / SLOW, np.eye(3))
        assert r.ok, (r.info.get("reason"), r.info.get("relock"))
        assert r.info["empty_frac"] < 0.12 and tr.n_integrated == n0 + 1
    finally:
        tr.close()


def test_the_start_whose_result_contradicts_the_model_least_is_kept():
    """Seeded moving, one frame lost, the frame where the carried velocity puts it (42 mm along). ICP 'registers'
    each start where it is: both pass every gate at the same fit. The first start ("rest", 42 mm behind) puts the
    sphere and box into space the model saw empty; the velocity start's result agrees with the model: it is kept, not
    the first, and named the frame's candidate."""
    rng = np.random.default_rng(5)
    tr = _tracker(**LIVE)
    try:
        _, x, t = _seed(tr, rng)
        T0 = _pose(0.0)
        _lose(tr, t + 1 / SLOW)
        x1 = x + _carried(1)
        _fake_icp(tr, (0.0, 0.0, 0.0), 0.6)
        r = tr.track(render_depth(_pose(x1), rng, box=True), None, t + 2 / SLOW, np.eye(3))
        rel = r.info.get("relock")
        assert r.ok and rel is not None and rel.get("kept", "").startswith("velocity"), (r.ok, r.info.get("reason"),
                                                                                        rel)
        assert r.info["candidate"] == rel["kept"]
        c = {k["start"]: k for k in rel["candidates"]}
        assert c["rest"]["empty_frac"] > c[rel["kept"]]["empty_frac"] + FusionParams().relock_equal_empty, rel
        assert G.pose_error(r.T_wc, _world(_pose(x1), T0))[1] < 1.0
    finally:
        tr.close()


def test_two_different_relocks_the_model_cannot_tell_apart_are_not_sure():
    """T6: seeded moving over the sphere and box, one frame lost, then a frame of the table alone: at the rest start
    and at the velocity start (42 mm apart) it lies on the table and behind the sphere and box, nothing in space the
    model saw empty (real measures, both near 0), at the same fit. The model cannot tell which is right: lost
    ("relock_unsure"), nothing fused."""
    rng = np.random.default_rng(6)
    tr = _tracker(**LIVE)
    try:
        _, x, t = _seed(tr, rng)
        _lose(tr, t + 1 / SLOW)
        n0 = tr.n_integrated
        _fake_icp(tr, (0.0, 0.0, 0.0), 0.6)
        r = tr.track(_plane_depth(_pose(x + _carried(1))), None, t + 2 / SLOW, np.eye(3))
        rel = r.info.get("relock")
        assert not r.ok and r.info.get("reason") == "relock_unsure", (r.ok, r.info.get("reason"), rel)
        starts = [c["start"] for c in rel["candidates"]]
        assert starts[0] == "rest" and len(starts) >= 2
        assert all(c["empty_frac"] is not None and c["empty_frac"] < 0.02 for c in rel["candidates"]), rel
        assert tr.is_lost and tr.n_integrated == n0
    finally:
        tr.close()


def test_a_velocity_start_cannot_carry_a_result_past_the_predictions_gate():
    """T7 (review M2): seeded moving, one frame lost (jump gate 80 mm), ICP moves every start 50 mm along the table.
    From the velocity start (42 mm along) that is 92 mm from the prediction: refused as "jump" though it is only 50 mm
    from its own start; the rest start's result (50 mm) is kept."""
    rng = np.random.default_rng(7)
    tr = _tracker(**LIVE)
    try:
        _, x, t = _seed(tr, rng)
        T0 = _pose(0.0)
        _lose(tr, t + 1 / SLOW)
        step_w = 50.0 * (T0[:3, :3].T @ DIR)  # along the table, in the tracker's world
        _fake_icp_world(tr, step_w, 0.6)
        r = tr.track(render_depth(_pose(x + 50.0), rng, box=True), None, t + 2 / SLOW, np.eye(3))
        c = {k["start"]: k for k in r.info["relock"]["candidates"]}
        vel = [k for k in c if k.startswith("velocity")]
        assert vel and c[vel[0]]["reason"] == "jump", c
        assert r.ok and r.info["relock"]["kept"] == "rest" and r.info["jump_mm"] <= 80.0, (r.info.get("reason"), c)
    finally:
        tr.close()


def test_defaults_relocalise_as_before():
    """Every relock field off: a relocalised frame is tracked and fused at once, from the one start, as before, and
    nothing of the free-space measure runs (no info key of it)."""
    rng = np.random.default_rng(9)
    tr = _tracker()
    try:
        seed, _, t = _seed(tr, rng, n=4, step=0.0)
        assert not any("empty_frac" in s.info or "empty_frac" in s.info["timings_ms"] for s in seed)
        off = ("weak_gate", "weak_jump_mm", "empty_counts", "relock_rule")  # nor of the weak-view gate
        assert not any(k in s.info for s in seed for k in off)
        _lose(tr, t + 1 / SLOW)
        n0 = tr.n_integrated
        r = tr.track(render_depth(_pose(0.0), rng, box=True), None, t + 2 / SLOW, np.eye(3))
        assert r.ok and r.info["candidate"] == "gyro_reloc" and "relock" not in r.info and "empty_frac" not in r.info
        assert not any(k in r.info for k in off), r.info
        assert tr.n_integrated == n0 + 1
        # a strong fit 25 mm into the space the model saw empty: taken, as before
        _lose(tr, t + 3 / SLOW)
        _fake_icp(tr, (0.0, 0.0, -25.0), 0.65)
        r = tr.track(render_depth(_pose(0.0), rng, box=True), None, t + 4 / SLOW, np.eye(3))
        assert r.ok and "relock" not in r.info
    finally:
        tr.close()


# The free-space rule judges a re-lock only while the loss is short (FusionParams.relock_rule_max_lost_s, in seconds of
# loss; relock_rule_max_lost, in lost frames, when the frames have no times). On the owner's scan 10 the wrong re-locks
# it refused came after 2 to 11 lost frames (under 1 s); after 63 to 87 lost frames (5 to 7 s) it refused right
# re-locks (share up to 0.171, the true poses up to 0.232) and never caught a wrong one (the 90 mm twin scores 0.000):
# past the limit it stands aside and the re-lock is taken from the one start, as without the rule. Until 2026-12-19 the
# live settings held 4 s, 50 frames and the bar 0.12 (that study's "right re-locks after 5 to 7 s" were judged against a
# path itself about 95 mm off there: not safe); the live scan now judges every loss (LIVE_RELOCK None, None, 0.03), so
# the tests of the stand-aside set those limits and the bar they were written for by hand (RULE_SET).
SHARE = 0.15  # a right re-lock's share after a long loss (scan 10: up to 0.171), above relock_empty_max (0.12)
RULE_SET = {**LIVE, "relock_empty_max": 0.12, "relock_rule_max_lost_s": 4.0, "relock_rule_max_lost": 50}


def _right_relock(tr, rng, lost_times, t1, share: float = SHARE):
    """Lose a frame at each of ``lost_times`` (None: no times), then the right place (the seed's, the camera still)
    with a share of ``share``; returns the result and the number of frames fused by it."""
    for tk in lost_times:
        r = tr.track(np.zeros((H, W), np.float32), None, tk, np.eye(3))
        assert not r.ok and r.info["reason"] == "no_depth"
    n0 = tr.n_integrated
    tr._empty_frac = lambda *a, **kw: share
    r = tr.track(render_depth(_pose(0.0), rng, box=True), None, t1, np.eye(3))
    return r, tr.n_integrated - n0


def test_live_settings_limit_the_rule_to_short_losses_and_defaults_do_not():
    """The stand-aside tests' premise: the limits they set by hand stop the rule after 4 s of loss (50 lost frames
    when there are no times: about 12.3 frames a second); the defaults have no limit, and since 2026-12-19 neither have
    the live settings (the rule judges a re-lock after a loss of any length)."""
    p = FusionParams()
    assert p.relock_rule_max_lost_s is None and p.relock_rule_max_lost is None
    q = FusionParams(**RULE_SET)
    assert q.relock_rule_max_lost_s == pytest.approx(4.0) and q.relock_rule_max_lost == 50
    assert LIVE.get("relock_rule_max_lost_s", 0) is None and LIVE.get("relock_rule_max_lost", 0) is None, LIVE


@pytest.mark.parametrize("bad", [dict(relock_rule_max_lost_s=-1.0), dict(relock_rule_max_lost=-1),
                                 dict(relock_rule_max_lost=2.5), dict(relock_rule_max_lost=True)])
def test_bad_rule_limits_are_refused(bad):
    if not hasattr(FusionParams(), "relock_rule_max_lost_s"):
        pytest.fail("FusionParams has no relock_rule_max_lost_s")
    with pytest.raises(ValueError):
        FusionParams(**bad)


@pytest.mark.parametrize("n_lost, lost_s, judged", [
    (2, 0.4, True),     # the scan's 95 s: refused, as with the rule everywhere
    (30, 3.95, True),   # just inside the limit
    (31, 4.05, False),  # just past it
    (45, 6.0, False),   # the scan's 147 s: 5 to 7 s lost
    (60, 3.0, True),    # many frames in a short time: the seconds decide when there are times
    (2, 6.0, False),    # few frames over a long time (a slow rate): the seconds decide
], ids=["short", "inside", "past", "long", "many-frames-short-time", "few-frames-long-time"])
def test_the_rule_judges_a_relock_only_while_the_loss_is_short(n_lost, lost_s, judged):
    """Seeded still, ``n_lost`` frames lost over ``lost_s`` seconds, then the frame at its right place with a share of
    0.15: refused as contradicting the model while the loss is short; past 4 s the rule stands aside
    (``info["relock_rule"]`` says so, the share is still measured and reported) and the re-lock is taken and fused
    from the one start, as without the rule. (The limits and the bar set by hand: RULE_SET.)"""
    rng = np.random.default_rng(11)
    tr = _tracker(**RULE_SET)
    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0)
        lost_times = [t + lost_s * (k + 1) / (n_lost + 1) for k in range(n_lost)]
        r, fused = _right_relock(tr, rng, lost_times, t + lost_s)
        if judged:
            assert not r.ok and r.info.get("reason") == "relock_contradicts", (r.ok, r.info.get("reason"))
            assert r.info["relock_rule"] is True and fused == 0
        else:
            assert r.ok, (r.info.get("reason"), r.info.get("relock_rule"), r.info.get("relock"))
            assert r.info["relock_rule"] == f"not judged: lost {lost_s:.2f} s", r.info["relock_rule"]
            assert "relock" not in r.info and r.info["candidate"] == "gyro_reloc"
            assert r.info["empty_frac"] == pytest.approx(SHARE) and fused == 1
            assert G.pose_error(r.T_wc, np.eye(4))[1] < 2.0
        assert r.info["lost_frames"] == n_lost + judged  # a refused frame is one more lost frame
    finally:
        tr.close()


@pytest.mark.parametrize("n_lost, judged", [(2, True), (50, True), (51, False)])
def test_without_times_the_lost_frames_count(n_lost, judged):
    """Frames without times (t None): the limit is the number of lost frames, 50 judged, 51 not (RULE_SET)."""
    rng = np.random.default_rng(12)
    tr = _tracker(**RULE_SET)
    try:
        for k in range(4):
            assert tr.track(render_depth(_pose(0.0), rng, box=True), None, None, np.eye(3) if k else None).ok
        r, fused = _right_relock(tr, rng, [None] * n_lost, None)
        if judged:
            assert not r.ok and r.info.get("reason") == "relock_contradicts", (r.ok, r.info.get("reason"))
            assert r.info["relock_rule"] is True and fused == 0
        else:
            assert r.ok and r.info["relock_rule"] == f"not judged: lost {n_lost} frames", r.info.get("relock_rule")
            assert "relock" not in r.info and fused == 1
        assert r.info["lost_frames"] == n_lost + judged  # a refused frame is one more lost frame
    finally:
        tr.close()


def test_without_a_limit_a_long_loss_is_judged_as_before():
    """The live settings without the limits (None, the defaults): after 6 s of loss the rule still judges the re-lock
    and refuses the share of 0.15, as the tracker did before the limit."""
    rng = np.random.default_rng(13)
    tr = _tracker(**{**LIVE, "relock_rule_max_lost_s": None, "relock_rule_max_lost": None})
    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0)
        r, fused = _right_relock(tr, rng, [t + 6.0 * (k + 1) / 46 for k in range(45)], t + 6.0)
        assert not r.ok and r.info.get("reason") == "relock_contradicts" and r.info["relock_rule"] is True
        assert fused == 0
    finally:
        tr.close()


# The live bar at 3 %, judged after a loss of any length (2026-12-19): 1,146 simulated losses of 0.5 to 8 s over the
# whole of scan 10 (GPU model, truth from Make mesh's path): right re-locks' share at most 0.026 (0.036 with the model
# drifting), wrong ones' median 0.07 to 0.10; 0.03 refuses 38 of 53 wrong and 0 of 246 right; the old 0.12 with the
# 4 s limit refused none of them.
BETWEEN = 0.06  # a share over the live bar (0.03) and under the old one (0.12): the wrong re-locks' range


def test_live_settings_hold_the_bar_and_no_loss_limit():
    """LIVE_RELOCK holds exactly the bar 0.03 and no limit on the loss (None, None)."""
    assert M.LIVE_RELOCK["relock_empty_max"] == 0.03, M.LIVE_RELOCK
    assert M.LIVE_RELOCK["relock_rule_max_lost_s"] is None, M.LIVE_RELOCK
    assert M.LIVE_RELOCK["relock_rule_max_lost"] is None, M.LIVE_RELOCK


def test_live_settings_refuse_a_share_between_the_bars_after_a_long_loss():
    """Seeded still, 45 frames lost over 6 s, then the frame with a share of 0.06: with the live settings the rule
    judges it and refuses it ("relock_contradicts", nothing fused); it does not stand aside."""
    rng = np.random.default_rng(14)
    tr = _tracker(**M.LIVE_RELOCK)
    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0)
        r, fused = _right_relock(tr, rng, [t + 6.0 * (k + 1) / 46 for k in range(45)], t + 6.0, share=BETWEEN)
        assert not r.ok and r.info.get("reason") == "relock_contradicts", (r.ok, r.info.get("reason"),
                                                                           r.info.get("relock_rule"))
        assert r.info["relock_rule"] is True and fused == 0 and tr.is_lost
    finally:
        tr.close()


def test_live_settings_refuse_a_share_between_the_bars_after_a_short_loss():
    """Seeded still, 2 frames lost over 0.4 s, then the frame with a share of 0.06: refused with the live settings."""
    rng = np.random.default_rng(15)
    tr = _tracker(**M.LIVE_RELOCK)
    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0)
        r, fused = _right_relock(tr, rng, [t + 0.4 * (k + 1) / 3 for k in range(2)], t + 0.4, share=BETWEEN)
        assert not r.ok and r.info.get("reason") == "relock_contradicts", (r.ok, r.info.get("reason"))
        assert r.info["relock_rule"] is True and fused == 0
    finally:
        tr.close()


def test_live_settings_take_a_share_under_the_bar_after_short_and_long_losses():
    """Seeded moving at 225 mm/s, then the camera stops at the seed's last place; after 1 lost frame (0.27 s) and,
    on a second tracker, after 45 lost frames (6 s), the frame there with a share of 0.01: taken and fused with the
    live settings, judged by the rule (``info["relock_rule"]`` True), and after the long loss too the starts are
    compared: the velocity start is among the candidates."""
    for n_lost, lost_s in ((1, 2 / SLOW), (45, 6.0)):
        rng = np.random.default_rng(16)
        tr = _tracker(**M.LIVE_RELOCK)
        try:
            _, x, t = _seed(tr, rng)
            T0 = _pose(0.0)
            for k in range(n_lost):
                _lose(tr, t + lost_s * (k + 1) / (n_lost + 1))
            n0 = tr.n_integrated
            _fake_icp_to(tr, _world(_pose(x), T0), 0.65)
            tr._empty_frac = lambda *a, **kw: 0.01
            r = tr.track(render_depth(_pose(x), rng, box=True), None, t + lost_s, np.eye(3))
            rel = r.info.get("relock")
            assert r.ok, (n_lost, r.info.get("reason"), r.info.get("relock_rule"), rel)
            assert r.info["relock_rule"] is True and tr.n_integrated == n0 + 1, (n_lost, r.info.get("relock_rule"))
            assert rel is not None, (n_lost, r.info.get("relock_rule"))
            starts = [c["start"] for c in rel["candidates"]]
            assert starts[0] == "rest" and any(s.startswith("velocity") for s in starts), (n_lost, starts)
            assert G.pose_error(r.T_wc, _world(_pose(x), T0))[1] < 1.0
        finally:
            tr.close()
