"""A view too weak to hold the position (ENGINE_PLAN X4q, piece 2; ``FusionParams.weak_strength``, ``weak_jump_mm``;
the settings :data:`ohs.track.markerless.LIVE_WEAK_VIEW`, with the relocalisation's :data:`LIVE_RELOCK`).

On the owner's live scan 10 every step that slid off Make mesh's path by more than 5 mm held its weakest translation
under 0.02 of the problem's strongest direction (``info["trans_strength"]`` 0.011-0.017) and had moved 8.9 to 87 mm
from the prediction; good steps in such views moved at most 4.4 mm. With the gate a registered frame, tracked or
re-locked, whose strength is under ``weak_strength`` and whose move from the prediction within the translations it
holds that weakly exceeds ``weak_jump_mm`` is lost ("weak_view"): the view cannot hold the position and the pose moved.
A move along a direction the view holds (toward a plate) is not counted.

Scene and renderer of test_track_markerless: the table alone (a plate) or with the sphere and box; Open3D model on the
CPU. On the plate the real ICP holds nothing along the table (strength 0: a still camera drifts there by several mm a
frame), so the plate frames are registered by a stand-in for ICP that returns the camera's true pose (plus a slide where
a test wants one) with a plate's information; the plate's weakness itself is the real ICP's.
"""
from __future__ import annotations

import dataclasses

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs import geometry as G  # noqa: E402
from ohs.track import markerless as M  # noqa: E402
from ohs.track.markerless import FusionParams  # noqa: E402
from ohs import compute  # noqa: E402
from test_track_markerless import FX, H, K, W, render_depth  # noqa: E402
from test_track_markerless_relock import DIR, FAST, SLOW, _lose, _plane_depth, _pose, _seed, _tracker  # noqa: E402

LIVE = {**getattr(M, "LIVE_RELOCK", {}), **getattr(M, "LIVE_WEAK_VIEW", {})}
# the gate forced onto the Open3D model, where the rule's tests run (the live settings keep it to the GPU model)
FORCED = {**LIVE, "weak_models": ("gpu", "open3d")}
UP = np.array([0.0, 0.0, 1.0])  # the table's normal
T0 = _pose(0.0)  # the tracker's world is this camera
_HAVE_GPU = compute.get_device() is not None


def _world(T_sc: np.ndarray) -> np.ndarray:
    return G.invert_se3(T0) @ T_sc


class _PlateIcp:
    """Stands in for ICP: every start lands at ``self.T`` (tracker world) moved by ``self.slide_w``, with a plate's
    information (the two translations along the table at ``strength`` and 1.6 times it, the normal held)."""

    def __init__(self, tr, strength: float = 0.005) -> None:
        self.T, self.slide_w, self.strength = None, np.zeros(3), strength
        d_w, n_w = T0[:3, :3].T @ DIR, T0[:3, :3].T @ UP
        self.basis = np.stack([d_w, np.cross(n_w, d_w), n_w], 1)
        tr._icp = self

    def __call__(self, src, view, *a, **kw):
        T = self.T.copy()
        T[:3, 3] += self.slide_w
        R = view.T_wc[:3, :3]
        vecs = R.T @ self.basis
        s = self.strength
        out = M._IcpOutput(G.invert_se3(view.T_wc) @ T, fitness=0.65, rmse=1.0, n_inliers=2600, n_points=4000,
                           iterations=5, min_eig_ratio=s, trans_strength=s, trans_axis=vecs[:, 0].copy())
        out.trans_vecs, out.trans_ratios = vecs, np.array([s, 1.6 * s, 0.9])
        return out


STEP_H = 100.0  # mm: the height of the block on the panel


def _step_depth(T_sc: np.ndarray, edges=()) -> np.ndarray:
    """Depth (mm) from ``T_sc`` of an endless flat panel (the table's plane) with a block ``STEP_H`` high bounded by
    the edges ``(nx, ny, c)``: it covers the panel where ``nx * x + ny * y >= c`` for every edge (scene x along DIR).
    No edge: a plate."""
    vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
    d = np.stack([(us - K[0, 2]) / FX, (vs - K[1, 2]) / FX, np.ones_like(us)], -1).reshape(-1, 3) @ T_sc[:3, :3].T
    o = T_sc[:3, 3]

    def inside(t, eps=0.0, skip=None):
        p = o[None, :] + t[:, None] * d
        cov = np.full(len(d), bool(edges))
        for k, (nx, ny, c) in enumerate(edges):
            if k != skip:
                cov &= nx * p[:, 0] + ny * p[:, 1] - c >= -eps
        return cov

    best = np.full(len(d), np.inf)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = -o[2] / d[:, 2]
        best = np.where((t > 0) & ~inside(t, -1e-9), t, best)  # the panel, where the block does not cover it
        t_top = (STEP_H - o[2]) / d[:, 2]
        best = np.where((t_top > 0) & inside(t_top) & (t_top < best), t_top, best)
        for k, (nx, ny, c) in enumerate(edges):  # the block's sides
            t_s = (c - nx * o[0] - ny * o[1]) / (nx * d[:, 0] + ny * d[:, 1])
            z = o[2] + t_s * d[:, 2]
            ok = (t_s > 0) & (z >= 0) & (z <= STEP_H) & inside(t_s, 1e-9, skip=k)
            best = np.where(ok & (t_s < best), t_s, best)
    best[~np.isfinite(best)] = 0.0
    z = best.reshape(H, W)
    z[(z < 150.0) | (z > 450.0)] = 0.0
    return z.astype(np.float32)


def _prow(x_apex: float, y_apex: float = -40.0, depth: float = 100.0) -> list:
    """A block shaped like a prow pointing at the camera (its two sides face it, holding both directions along the
    panel), apex at ``(x_apex, y_apex)``, ``depth`` mm long."""
    r = np.sqrt(0.5)
    return [(r, r, r * (x_apex + y_apex)), (-r, r, r * (-x_apex + y_apex)), (0.0, -1.0, -(y_apex + depth))]


def _plate_tracker(gate: bool, moving: bool, n: int = 5, settings: dict | None = None, scene=_plane_depth):
    """A tracker seeded over the plate (the gate off while seeding) at 7.5 frames a second, still or moving along the
    table at 225 mm/s (30 mm a frame); then the gate on or not. Returns (tracker, icp, last x, last t)."""
    tr = _tracker()
    icp = _PlateIcp(tr)
    x = t = 0.0
    for k in range(n):
        x, t = (k * 225.0 / SLOW if moving else 0.0), k / SLOW
        icp.T = _world(_pose(x))
        r = tr.track(scene(_pose(x)), None, t, np.eye(3) if k else None)
        assert r.ok, r.info.get("reason")
    if gate:
        tr.params = dataclasses.replace(tr.params, **(FORCED if settings is None else settings))
    return tr, icp, x, t


def test_live_settings_and_defaults():
    assert LIVE.get("weak_strength") == pytest.approx(0.02) and LIVE.get("weak_jump_mm") == pytest.approx(6.0)
    assert FusionParams().weak_strength is None and FusionParams().weak_models == ("gpu",)
    assert FusionParams(**LIVE).weak_models == ("gpu",)  # live: the GPU model only
    assert FusionParams(weak_models="open3d").weak_models == ("open3d",)
    for bad in ({"weak_strength": 0.0}, {"weak_strength": -0.01}, {"weak_jump_mm": 0.0}, {"weak_models": ("auto",)},
                {"weak_models": ("cuda",)}):
        with pytest.raises(ValueError):
            FusionParams(**bad)


def test_a_plate_is_held_weakly_along_both_of_its_directions():
    """The real ICP on the table alone: its weakest translation and the next both lie along the table, under 0.02;
    the normal is held."""
    rng = np.random.default_rng(1)
    tr = _tracker()
    try:
        _seed(tr, rng, n=3, step=0.0, depth=lambda k: _plane_depth(T0))
        out = {}
        real = tr._icp

        def spy(*a, **kw):
            out["r"] = real(*a, **kw)
            return out["r"]

        tr._icp = spy
        r = tr.track(_plane_depth(T0), None, 3 / FAST, np.eye(3))
        res = out["r"]
        assert r.ok and res.trans_strength < 0.02 and res.trans_ratios[1] < 0.02 < res.trans_ratios[2], res.trans_ratios
        n_cam = G.invert_se3(tr._T_last)[:3, :3] @ (T0[:3, :3].T @ UP)  # the normal in the camera
        assert abs(res.trans_vecs[:, 2] @ n_cam) > 0.95
    finally:
        tr.close()


def _state(tr) -> list:
    """What a lost frame may change in the tracker and what it must not: the last good pose and time, the last step
    and velocity (the prediction's), the gyro rotation gathered since, the lost counts, the model's frames."""
    return [tr._T_last, tr._t_last, tr._last_step, getattr(tr, "_v_w", None), tr._R_acc, tr._n_lost, tr._lost_usable,
            tr.n_integrated, tr.is_lost]


def _same(a, b) -> bool:
    if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        return a is not None and b is not None and np.array_equal(a, b)
    return a == b


@pytest.mark.parametrize("lost", [0, 1], ids=["tracked", "re-lock"])
@pytest.mark.parametrize("slide", [(10.0, 0.0), (0.0, 10.0)], ids=["along-weakest", "along-the-second"])
def test_a_slide_along_a_plate_in_a_weak_view_is_refused(lost, slide):
    """Seeded still over the plate, then a frame (after a lost one, or not) that registers 10 mm along the table from
    where it is: refused with the gate ("weak_view", nothing fused), taken with the defaults. Either direction along
    the table counts (both are held weakly). The refusal leaves the tracker as any lost frame does: the same state as
    a twin whose frame failed the jump gate (100 mm), the last pose, step and velocity untouched."""
    slide_w = T0[:3, :3].T @ (slide[0] * DIR + slide[1] * np.cross(UP, DIR))
    for gate in (True, False):
        tr, icp, x, t = _plate_tracker(gate, moving=False)
        twin, icp_j, _, _ = _plate_tracker(gate, moving=False)
        try:
            if lost:
                _lose(tr, t + 1 / SLOW)
                _lose(twin, t + 1 / SLOW)
            n0 = tr.n_integrated
            before = _state(tr)
            icp.slide_w = slide_w
            r = tr.track(_plane_depth(T0), None, t + 2 / SLOW, np.eye(3))
            if gate:
                assert not r.ok and r.info.get("reason") == "weak_view", (r.ok, r.info.get("reason"), r.info.get("relock"))
                assert r.info["weak_jump_mm"] == pytest.approx(10.0, abs=0.01) and tr.n_integrated == n0 and tr.is_lost
                icp_j.slide_w = slide_w * 10.0  # an ordinary lost frame
                q = twin.track(_plane_depth(T0), None, t + 2 / SLOW, np.eye(3))
                assert not q.ok and q.info["reason"] in ("jump", "relock_contradicts", "relock_unjudged"), q.info
                after = _state(tr)
                assert _same(after, _state(twin)), (after, _state(twin))
                assert _same(after[:5], before[:5]) and after[5] == before[5] + 1, (before, after)
            else:
                assert r.ok and "weak_jump_mm" not in r.info and tr.n_integrated == n0 + 1
        finally:
            tr.close()
            twin.close()


def test_a_small_slide_in_a_weak_view_is_taken():
    """Under the limit (4 mm along the table): taken, its move reported."""
    tr, icp, x, t = _plate_tracker(True, moving=False)
    try:
        icp.slide_w = T0[:3, :3].T @ (4.0 * DIR)
        r = tr.track(_plane_depth(T0), None, t + 1 / SLOW, np.eye(3))
        assert r.ok and r.info["weak_jump_mm"] == pytest.approx(4.0, abs=0.01)
    finally:
        tr.close()


def test_a_move_toward_the_plate_is_taken():
    """Seeded still over the plate, then a frame 15 mm nearer to it (along its normal, which the view holds; the
    prediction at rest): taken, nothing counted. The whole jump (15 mm) would have been refused by a rule on it."""
    tr, icp, x, t = _plate_tracker(True, moving=False)
    try:
        T1 = T0.copy()
        T1[:3, 3] -= 15.0 * UP
        icp.T = _world(T1)
        r = tr.track(_plane_depth(T1), None, t + 1 / SLOW, np.eye(3))
        assert r.ok, r.info.get("reason")
        assert r.info["jump_mm"] == pytest.approx(15.0, abs=0.01) and r.info["weak_jump_mm"] < 1e-6
    finally:
        tr.close()


TILT = np.radians(-60.0)  # the camera pitched down by 60 degrees about its x axis (the world's x, DIR): past vertical


def _tilted(phi: float) -> np.ndarray:
    T = T0.copy()
    T[:3, :3] = G.so3_exp(np.array([phi, 0.0, 0.0])) @ T0[:3, :3]
    return T


@pytest.mark.parametrize("move, refused", [("along", True), ("toward", False)])
def test_the_gate_reads_the_weak_directions_in_the_world_when_the_camera_has_turned(move, refused):
    """The gate's frames: the weak directions come in the model view's camera frame, the move from the prediction in
    the world. Seeded still, the camera then pitched down by 60 degrees in six frames (the gyro giving each turn), so
    the view's rotation is far from the first camera's; then a frame 10 mm from the prediction, given in world axes:
    along the plate (across DIR): refused ("weak_view", 10 mm counted); toward the plate: taken, nothing counted. A gate
    that dropped the view's rotation would count 5 mm of the first (taken) and 8.7 mm of the second (refused)."""
    tr, icp, x, t = _plate_tracker(True, moving=False)
    try:
        R_prev = T0[:3, :3]
        for k in range(1, 7):
            Tk = _tilted(TILT * k / 6)
            icp.T = _world(Tk)
            r = tr.track(_plane_depth(Tk), None, t + k / SLOW, R_prev.T @ Tk[:3, :3])
            assert r.ok and r.info["weak_jump_mm"] < 1e-6, (k, r.info.get("reason"), r.info.get("weak_jump_mm"))
            R_prev = Tk[:3, :3]
        assert G.rotation_angle_deg(tr._T_last[:3, :3]) == pytest.approx(60.0, abs=1e-6)
        step = np.cross(UP, DIR) if move == "along" else UP
        icp.slide_w = T0[:3, :3].T @ (10.0 * step)  # the slide in the tracker's world
        r = tr.track(_plane_depth(Tk), None, t + 7 / SLOW, np.eye(3))
        if refused:
            assert not r.ok and r.info.get("reason") == "weak_view", (r.ok, r.info.get("reason"))
            assert r.info["weak_jump_mm"] == pytest.approx(10.0, abs=0.01)
        else:
            assert r.ok and r.info["weak_jump_mm"] < 1e-6, (r.info.get("reason"), r.info.get("weak_jump_mm"))
    finally:
        tr.close()


def test_a_steady_sweep_over_a_plate_is_not_lost():
    """Seeded moving along the plate at 225 mm/s, then the sweep goes on at 7.5 frames a second (30 mm a frame), each
    frame registered at its true place: the prediction carries the velocity, so the move from it stays under the limit
    and every frame is taken."""
    tr, icp, x, t = _plate_tracker(True, moving=True)
    try:
        for k in range(1, 9):
            xk = x + 225.0 * k / SLOW
            icp.T = _world(_pose(xk))
            r = tr.track(_plane_depth(_pose(xk)), None, t + k / SLOW, np.eye(3))
            assert r.ok and r.info["weak_jump_mm"] <= LIVE["weak_jump_mm"], (k, r.info.get("reason"),
                                                                            r.info.get("weak_jump_mm"))
    finally:
        tr.close()


def test_a_sweep_that_starts_from_rest_over_a_plate_stays_lost():
    """What the gate costs (REPORT X4q piece 2): seeded still, then the camera sweeps off at 225 mm/s, 7.5 frames a
    second. The first frame is 30 mm from the prediction (at rest) along the table: refused. The prediction of a lost
    tracker stays at the last pose (no widening along the weak direction), so every later frame of the sweep is
    farther from it and refused too, though each lands at its true place: lost until the view is strong again or
    the camera comes back."""
    tr, icp, x, t = _plate_tracker(True, moving=False)
    try:
        reasons = []
        for k in range(1, 6):
            xk = 225.0 * k / SLOW
            icp.T = _world(_pose(xk))
            r = tr.track(_plane_depth(_pose(xk)), None, t + k / SLOW, np.eye(3))
            reasons.append(r.info.get("reason"))
        assert reasons == ["weak_view"] * 5, reasons
        icp.T = _world(T0)  # the camera back where the tracker lost it
        r = tr.track(_plane_depth(T0), None, t + 6 / SLOW, np.eye(3))
        assert r.ok, r.info.get("reason")
    finally:
        tr.close()


def test_a_strong_view_with_a_large_jump_is_untouched():
    """The sphere and box hold every translation: a 25 mm move from the prediction (inside the 40 mm jump gate) is
    taken with the gate on, and the gate measures nothing."""
    rng = np.random.default_rng(7)
    tr = _tracker(**FORCED)
    try:
        _, _, t = _seed(tr, rng, n=4, step=0.0)

        def fake(src, view, *a, **kw):
            R = view.T_wc[:3, :3]
            out = M._IcpOutput(G.make_se3(np.eye(3), R.T @ (T0[:3, :3].T @ (25.0 * DIR))), fitness=0.65, rmse=1.0,
                               n_inliers=2600, n_points=4000, iterations=5, min_eig_ratio=0.5, trans_strength=0.3,
                               trans_axis=np.array([1.0, 0.0, 0.0]))
            out.trans_vecs, out.trans_ratios = np.eye(3), np.array([0.3, 0.5, 0.9])
            return out

        tr._icp = fake
        r = tr.track(render_depth(_pose(0.0), rng, box=True), None, t + 1 / SLOW, np.eye(3))
        assert r.ok and r.info["jump_mm"] == pytest.approx(25.0, abs=0.01) and "weak_jump_mm" not in r.info
    finally:
        tr.close()


# ------------------------------------------------------------------------------------------- the model it applies to
def test_the_gate_is_off_on_the_open3d_model_with_the_live_settings(caplog):
    """The live settings name the GPU model only: on the Open3D model a 10 mm slide along the plate is taken, as
    without the gate, info["weak_gate"] is False on every registered frame, and one log line says the gate is off."""
    tr, icp, x, t = _plate_tracker(True, moving=False, settings=LIVE)
    try:
        assert tr.model_backend == "open3d"
        icp.slide_w = T0[:3, :3].T @ (10.0 * DIR)
        with caplog.at_level("INFO", logger="ohs.track.markerless"):
            rs = [tr.track(_plane_depth(T0), None, t + k / SLOW, np.eye(3)) for k in (1, 2, 3)]
        assert all(r.ok and r.info["weak_gate"] is False for r in rs), [r.info.get("reason") for r in rs]
        off = [m for m in caplog.messages if "weak-view gate is off" in m]
        assert len(off) == 1 and "open3d" in off[0], caplog.messages
    finally:
        tr.close()


def _as_model(monkeypatch, name):
    """The tracker reports ``name()`` as its model (the gate reads only MarkerlessTracker.model_backend): the rule on
    the GPU model, and a fall-back to the Open3D model mid-scan, tested on the processor's Open3D model."""
    monkeypatch.setattr(M.MarkerlessTracker, "model_backend", property(lambda self: name()))


def test_the_gate_is_in_force_on_the_gpu_model_with_the_live_settings(monkeypatch, caplog):
    """The same frames with the live settings on a model that reports "gpu": the slide is refused ("weak_view",
    info["weak_gate"] True). When the model then becomes the Open3D one (a fall-back mid-scan), the gate is off from
    that frame on and one log line says so."""
    model = ["gpu"]
    tr, icp, x, t = _plate_tracker(True, moving=False, settings=LIVE)
    _as_model(monkeypatch, lambda: model[0])
    try:
        icp.slide_w = T0[:3, :3].T @ (10.0 * DIR)
        with caplog.at_level("INFO", logger="ohs.track.markerless"):
            r = tr.track(_plane_depth(T0), None, t + 1 / SLOW, np.eye(3))
            assert not r.ok and r.info["reason"] == "weak_view" and r.info["weak_gate"] is True
            assert not [m for m in caplog.messages if "weak-view gate is off" in m]
            model[0] = "open3d"
            rs = [tr.track(_plane_depth(T0), None, t + k / SLOW, np.eye(3)) for k in (2, 3)]
        assert rs[0].ok and all(q.info["weak_gate"] is False for q in rs), [q.info.get("reason") for q in rs]
        assert len([m for m in caplog.messages if "weak-view gate is off" in m]) == 1
    finally:
        tr.close()


@pytest.mark.skipif(not _HAVE_GPU, reason="needs the GPU tracking model (ohs.compute finds no GPU)")
def test_the_gate_is_in_force_on_the_real_gpu_model():
    """On the graphics card: a real GPU-model tracker with the live settings refuses the slide; an Open3D tracker with
    the same settings takes it."""
    for backend, refused in (("gpu", True), ("open3d", False)):
        tr = M.MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, model_backend=backend))
        try:
            assert tr.model_backend == backend
            icp = _PlateIcp(tr)
            t = 0.0
            for k in range(5):
                t = k / SLOW
                icp.T = _world(T0)
                assert tr.track(_plane_depth(T0), None, t, np.eye(3) if k else None).ok
            tr.params = dataclasses.replace(tr.params, **LIVE)
            icp.slide_w = T0[:3, :3].T @ (10.0 * DIR)
            r = tr.track(_plane_depth(T0), None, t + 1 / SLOW, np.eye(3))
            assert r.info["weak_gate"] is refused
            assert (not r.ok and r.info["reason"] == "weak_view") if refused else r.ok, (backend, r.info.get("reason"))
        finally:
            tr.close()


# ------------------------------------------------------------------------------------- after a refusal: coming back
@pytest.mark.parametrize("edge_at, back", [(120.0, True), (240.0, False)], ids=["120mm-on", "240mm-on"])
def test_a_lost_sweep_over_a_panel_comes_back_when_an_edge_holds_the_view(edge_at, back):
    """A hand sweeping over a large flat panel (a car door) at 225 mm/s, 7.5 frames a second, from a still start: the
    first frames move 30, 60, 90 mm from the prediction along the panel and are refused ("weak_view"); the prediction
    of a lost tracker stays at the last pose. Then a block's corner comes into view where the camera is and the view
    holds the position (strength 0.05, over weak_strength): the gate no longer applies and the re-lock is judged as
    any other (the jump gate, 40 mm times 1 + lost frames, at most max_widen 4: 160 mm; the free-space test). ICP here
    lands at the true place from any start (a stand-in: the real ICP must also reach it from the starts). 120 mm on
    (3 lost frames): taken, at its true place. 240 mm on: farther than the widest jump gate: lost ("jump") until the
    camera comes nearer the last pose."""
    tr, icp, x, t = _plate_tracker(True, moving=False, scene=_step_depth)
    try:
        n_lost = int(edge_at // 30.0) - 1
        for k in range(1, n_lost + 1):
            icp.T = _world(_pose(30.0 * k))
            r = tr.track(_step_depth(_pose(30.0 * k)), None, t + k / SLOW, np.eye(3))
            # weak_view; past 160 mm from the last pose the jump gate refuses first
            assert not r.ok and r.info["reason"] == ("weak_view" if 30.0 * k <= 160.0 else "jump"), (k, r.info)
        Te = _pose(edge_at)
        icp.T, icp.strength = _world(Te), 0.05
        r = tr.track(_step_depth(Te, _prow(edge_at + 60.0)), None, t + (n_lost + 1) / SLOW, np.eye(3))
        assert r.info.get("weak_jump_mm") is None  # the gate measured nothing: the view holds the position
        if back:
            assert r.ok and r.info["lost_frames"] == n_lost, (r.info.get("reason"), r.info.get("relock"))
            assert G.pose_error(r.T_wc, _world(Te))[1] < 1e-6 and r.info["empty_frac"] < 0.12
        else:
            assert not r.ok and r.info["reason"] == "jump", (r.info.get("reason"), r.info.get("relock"))
    finally:
        tr.close()
