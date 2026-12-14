"""Tracking on a sparse first model (ENGINE_PLAN X4g): the second ray cast with a small border and the re-seed.

The owner's scanner without its dot projector gives filtered depth in fragments; the GPU model's ray cast keeps only
hits with ``gpu_border_mm`` (8 mm) of observed surface all round, so a one-frame model of fragments shows fewer than
``min_model_px`` pixels and the scan stayed lost after its first frame. On the CPU the rule is emulated with
``FusionParams.raycast_border_mm`` (8), which is how these tests run; the GPU tests skip without a GPU.

Synthetic depth (640x400, fx = 360) of a plane with a sphere and a box on it, seen from above at an angle.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs import compute  # noqa: E402
from ohs import geometry as G  # noqa: E402
from ohs.track.markerless import FusionParams, MarkerlessTracker  # noqa: E402

W, H, FX = 640, 400, 360.0
K = np.array([[FX, 0, W / 2 - 0.5], [0, FX, H / 2 - 0.5], [0, 0, 1.0]])
CENTER, RADIUS = np.array([0.0, 0.0, 40.0]), 40.0  # scene: plane z = 0 (up +z), sphere on it
BOX = (np.array([45.0, -60.0, 0.0]), np.array([85.0, -20.0, 30.0]))
FPS = 30.0

gpu = pytest.mark.skipif(compute.get_device() is None, reason=f"no GPU: {compute.status()}")


def look_at(eye: np.ndarray, target: np.ndarray) -> np.ndarray:
    z = target - eye
    z = z / np.linalg.norm(z)
    x = np.cross(z, [0.0, 0.0, 1.0])
    x /= np.linalg.norm(x)
    return G.make_se3(np.stack([x, np.cross(z, x), z], axis=1), eye)


def path(n: int) -> list[np.ndarray]:
    """Camera-to-scene poses: a slow sweep (about 2 mm and 0.4 deg a frame)."""
    out = []
    for k in range(n):
        az, el = np.radians(-10 + 0.5 * k), np.radians(50.0)
        target = np.array([10.0, -15.0 + 0.3 * k, 25.0])
        out.append(look_at(target + 260.0 * np.array([np.cos(el) * np.sin(az), -np.cos(el) * np.cos(az),
                                                       np.sin(el)]), target))
    return out


def render(T_sc: np.ndarray, rng: np.random.Generator | None = None) -> np.ndarray:
    vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
    d = np.stack([(us - K[0, 2]) / FX, (vs - K[1, 2]) / FX, np.ones_like(us)], -1).reshape(-1, 3) @ T_sc[:3, :3].T
    o = T_sc[:3, 3]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = -o[2] / d[:, 2]
        hit = o + t[:, None] * d
        t[~(t > 0) | (np.abs(hit[:, 0]) > 220) | (np.abs(hit[:, 1]) > 220)] = np.inf
        oc = o - CENTER
        b = d @ oc
        a = np.einsum("ij,ij->i", d, d)
        disc = b * b - a * (oc @ oc - RADIUS ** 2)
        ts = (-b - np.sqrt(np.maximum(disc, 0.0))) / a
        ts[(disc < 0) | (ts <= 0)] = np.inf
        t = np.minimum(t, ts)
        t1, t2 = (BOX[0] - o) / d, (BOX[1] - o) / d
        tn, tf = np.nanmax(np.minimum(t1, t2), axis=1), np.nanmin(np.maximum(t1, t2), axis=1)
        t = np.minimum(t, np.where((tf >= tn) & (tn > 0), tn, np.inf))
    z = t.reshape(H, W)
    z[~np.isfinite(z)] = 0.0
    if rng is not None:
        z = z + (z > 0) * rng.normal(size=z.shape) * 0.2
        z[rng.random(z.shape) < 0.01] = 0.0
    z[(z < 150.0) | (z > 450.0)] = 0.0
    return z.astype(np.float32)


def strips(depth: np.ndarray, width: int = 14, period: int = 22) -> np.ndarray:
    """Only columns in strips ``width`` px wide (about 10 mm here, gaps of 6 mm: narrower than the 16 mm an 8 mm border
    needs), as the fragments of filtered depth without the dots."""
    out = depth.copy()
    out[:, (np.arange(W) % period) >= width] = 0.0
    return out


def patch(depth: np.ndarray, size: int = 30) -> np.ndarray:
    """A nearly empty frame: one ``size`` x ``size`` patch of depth (above min_points, too small a model)."""
    out = np.zeros_like(depth)
    v0, u0 = H // 2, W // 2
    out[v0:v0 + size, u0:u0 + size] = depth[v0:v0 + size, u0:u0 + size]
    return out


def rel_gyro(Ts: list[np.ndarray], k: int) -> np.ndarray:
    return Ts[k - 1][:3, :3].T @ Ts[k][:3, :3]


def params(**kw) -> FusionParams:
    return FusionParams(voxel_mm=2.0, model_backend="open3d", raycast_border_mm=8.0, **kw)


def rel_error(Ts, results, i: int, k: int) -> tuple[float, float]:
    """Pose error of frame ``k`` relative to frame ``i`` (estimated against true)."""
    est = G.invert_se3(results[i].T_wc) @ results[k].T_wc
    return G.pose_error(G.invert_se3(Ts[i]) @ Ts[k], est)


# ---------------------------------------------------------------- the second cast
def _strip_run(p: FusionParams, n: int = 4, width: int = 14, period: int = 22,
               tr: MarkerlessTracker | None = None) -> tuple[list, list]:
    Ts = path(n)
    tr = MarkerlessTracker(K, (W, H), p) if tr is None else tr
    res = [tr.track(strips(render(Ts[0]), width, period), None, 0.0)]
    for k in range(1, n):
        res.append(tr.track(strips(render(Ts[k]), width, period), None, k / FPS, rel_gyro(Ts, k)))
    return Ts, res


def test_a_strip_model_is_not_visible_without_the_second_cast():
    _, res = _strip_run(params(sparse_border_mm=None), 2)
    assert res[0].ok and res[0].info.get("first_frame")
    assert not res[1].ok and res[1].info["reason"] == "model_not_visible", res[1].info.get("reason")
    assert res[1].info["n_model_px"] < 300
    assert "sparse_model" not in res[1].info


def test_a_strip_model_tracks_with_the_second_cast():
    Ts, res = _strip_run(params())  # sparse_border_mm defaults to 2 mm
    assert res[1].ok, res[1].info.get("reason")
    assert res[1].info["sparse_model"] is True and res[1].info["raycast_border_mm"] == 2.0
    # both casts were made: n_full_px is the full border's count, n_small_px the small border's, and n_model_px the
    # pixels of the view the pose was registered on (the small one)
    i = res[1].info
    assert i["n_full_px"] < 300 <= i["n_small_px"] == i["n_model_px"], i
    # every frame after the first was accepted on the small border: the running count is in info
    assert [r.info.get("sparse_frames", 0) for r in res] == list(range(len(Ts)))
    for k in range(1, len(Ts)):
        assert res[k].ok, (k, res[k].info.get("reason"))
        rot, trans = rel_error(Ts, res, 0, k)
        assert rot < 0.5 and trans < 1.5, (k, rot, trans)
    # frame 3: the 8 mm cast of three strip frames shows more than min_model_px (360) but far too few for ICP
    # (31 inliers): it counts as sparse too
    assert res[3].info["sparse_model"] is True


def test_the_plain_cpu_model_has_no_second_cast():
    _, res = _strip_run(FusionParams(voxel_mm=2.0, model_backend="open3d"), 2)
    assert res[1].ok and "sparse_model" not in res[1].info and "raycast_border_mm" not in res[1].info


def test_a_dense_scene_never_takes_the_second_cast():
    Ts = path(8)
    out = []
    for sb in (2.0, None):
        rng = np.random.default_rng(3)
        tr = MarkerlessTracker(K, (W, H), params(sparse_border_mm=sb))
        rs = [tr.track(render(Ts[k], rng), None, k / FPS, rel_gyro(Ts, k) if k else None) for k in range(len(Ts))]
        assert all(r.ok for r in rs), [r.info.get("reason") for r in rs]
        assert not any("sparse_model" in r.info or "sparse_frames" in r.info for r in rs)
        assert tr.sparse_frames == 0
        out.append((rs, tr.n_integrated))
    (a, na), (b, nb) = out
    assert na == nb == len(Ts)
    for ra, rb in zip(a, b):
        assert np.array_equal(ra.T_wc, rb.T_wc)
        assert ra.info.get("n_model_px") == rb.info.get("n_model_px")


def test_sparse_border_settings_are_checked():
    with pytest.raises(ValueError):
        FusionParams(sparse_border_mm=-1.0)
    with pytest.raises(ValueError):
        FusionParams(reseed_max_frames=-1)
    with pytest.raises(ValueError):
        FusionParams(reseed_after_lost=-2)
    with pytest.raises(ValueError):
        FusionParams(sparse_young_frames=-1)


# wider strips (about 12 mm, gaps of 3 mm): the 8 mm cast of the one-frame model shows about 1900 px, above the
# 1200 px of rule (a), and ICP fails low_fitness on it; against the 2 mm cast the frame tracks
WIDE = {"width": 16, "period": 20}


def test_trigger_b_alone_registers_a_young_frame_again():
    _, res = _strip_run(params(sparse_border_mm=None), 2, **WIDE)
    assert not res[1].ok and res[1].info["reason"] in ("low_fitness", "few_inliers"), res[1].info.get("reason")
    assert res[1].info["n_model_px"] >= 1200  # rule (a) does not apply (no small cast: the full border's view)
    Ts, res = _strip_run(params(), 3, **WIDE)
    i = res[1].info
    assert res[1].ok, i.get("reason")
    assert i["sparse_retry"] == "icp" and i["sparse_model"] is True and i["raycast_border_mm"] == 2.0
    assert i["model_frames"] == 1
    for k in (1, 2):
        rot, trans = rel_error(Ts, res, 0, k)
        assert rot < 0.5 and trans < 1.5, (k, rot, trans)


def test_register_has_the_same_retry():
    Ts = path(2)
    T1 = G.invert_se3(Ts[0]) @ Ts[1]
    out = {}
    for sb in (None, 2.0):
        tr = MarkerlessTracker(K, (W, H), params(sparse_border_mm=sb))
        assert tr.track(strips(render(Ts[0]), **WIDE), None, 0.0).ok
        out[sb] = tr.register(strips(render(Ts[1]), **WIDE), T1)
    assert out[None][0] is None and out[None][1]["reason"] in ("low_fitness", "few_inliers")
    T, info = out[2.0]
    assert T is not None and info["sparse_retry"] == "icp" and info["sparse_model"] is True
    rot, trans = G.pose_error(T1, T)
    assert rot < 0.5 and trans < 1.5, (rot, trans)


def _dense_model_lost_frames(young, n_lost: int = 3, **kw) -> list:
    """An established dense model (6 frames), then frames of usable depth that never fit."""
    Ts = path(6)
    rng = np.random.default_rng(5)
    blobs = rng.uniform(150, 450, size=(H // 9 + 1, W // 9 + 1)).astype(np.float32)
    patchy = np.kron(blobs, np.ones((9, 9), np.float32))[:H, :W]
    tr = MarkerlessTracker(K, (W, H), params(sparse_young_frames=young, **kw))
    for k, T in enumerate(Ts):
        assert tr.track(render(T, np.random.default_rng(k)), None, k / FPS, rel_gyro(Ts, k) if k else None).ok
    return [tr.track(patchy, None, (6 + k) / FPS, np.eye(3)) for k in range(n_lost)]


def test_a_dense_old_model_takes_the_extra_cast_and_never_a_small_border_pose():
    """On an established dense model few_inliers / low_fitness are ordinary lost frames: one extra cast shows the
    model is not fragmented (the ratio near 1), and no second registration is made, so no small-border pose."""
    rs = _dense_model_lost_frames(3)
    assert all(not r.ok for r in rs)
    tried = [r.info for r in rs if r.info["reason"] in ("few_inliers", "low_fitness")]
    assert tried
    for i in tried:
        assert i["sparse_retry"] == "icp" and i["sparse_rule"] == "dense" and i["sparse_model"] is False
        assert i["sparse_ratio"] > 0.8 and i["n_small_px"] >= i["n_full_px"] == i["n_model_px"] > 1200, i
        assert i["raycast_border_mm"] == 8.0
    # the same frames on a young model (no limit): registered again (and still lost)
    assert any(r.info.get("sparse_rule") == "young" for r in _dense_model_lost_frames(None))


def test_an_established_strip_model_keeps_tracking():
    """Fragments narrower than the border at any model age: past sparse_young_frames the model is still strips, and
    the frames go on tracking on the small border because the model is fragmented (the ratio 0.04 to 0.53)."""
    for recheck in (0, 3):
        Ts, res = _strip_run(params(sparse_young_frames=2, sparse_recheck_frames=recheck), 9)
        assert all(r.ok for r in res), (recheck, [r.info.get("reason") for r in res])
        for k in range(1, len(Ts)):
            assert res[k].info["sparse_model"] is True and res[k].info["raycast_border_mm"] == 2.0, (recheck, k)
            rot, trans = rel_error(Ts, res, 0, k)
            assert rot < 0.5 and trans < 1.5, (recheck, k, rot, trans)
        if recheck == 0:  # every old frame made both casts: the numbers are in info
            frag = [r.info for r in res[3:]]
            assert all(i["sparse_rule"] in ("pixels", "fragmented") for i in frag), [i.get("sparse_rule") for i in frag]
            for i in frag:
                # fills in as strips shift; registered on the small border's view
                assert i["sparse_ratio"] < 0.6 and i["n_small_px"] > i["n_full_px"], i
                assert i["n_model_px"] == i["n_small_px"], i
            assert not any(r.info.get("sparse_mode") for r in res)
        else:  # the memory: after a small-border frame the next ones cast it first, the full border every 3rd
            mode = [r.info for r in res if r.info.get("sparse_mode")]
            assert len(mode) >= 5
            checked = [i for i in mode if "sparse_ratio" in i]
            assert checked and all(i["sparse_ratio"] < 0.6 for i in checked)
            assert not any(i.get("sparse_mode_exit") for i in mode)


def test_without_the_fragment_rule_an_established_strip_model_is_lost():
    """The GPU's finding emulated: with the young rule alone the scan is lost once the model is older."""
    _, res = _strip_run(params(sparse_young_frames=2, sparse_fragmented_ratio=None, sparse_recheck_frames=0), 6)
    assert not all(r.ok for r in res[3:])


def _memory_run(recheck: int = 50, n: int = 5) -> tuple[MarkerlessTracker, list, list]:
    """A strip model that entered the memory through real frames: ``(tracker, poses of 14 frames, results of the
    first n)``; ``recheck`` large enough that no re-check falls in a test."""
    Ts = path(14)
    tr = MarkerlessTracker(K, (W, H), params(sparse_young_frames=2, sparse_recheck_frames=recheck))
    res = [tr.track(strips(render(Ts[0])), None, 0.0)]
    for k in range(1, n):
        res.append(tr.track(strips(render(Ts[k])), None, k / FPS, rel_gyro(Ts, k)))
    assert all(r.ok for r in res), [r.info.get("reason") for r in res]
    assert res[1].info["sparse_ratio"] < 0.6 and "sparse_mode" not in res[1].info  # entered after frame 1
    assert all(r.info.get("sparse_mode") for r in res[2:])
    return tr, Ts, res


def test_n_model_px_is_the_registered_views():
    """n_model_px: the pixels of the view the pose was registered on; n_full_px / n_small_px: each cast's, when made.
    In the memory a frame without a re-check casts the small border only."""
    _, _, res = _memory_run()
    for r in res[1:]:
        i = r.info
        assert i["sparse_model"] is True and i["n_model_px"] == i["n_small_px"], i
    assert "n_full_px" in res[1].info and not any("n_full_px" in r.info for r in res[2:])


def test_the_memory_is_cleared_by_reset_rebuild_integrate_and_a_lost_frame():
    for op in ("reset", "rebuild", "integrate", "lost"):
        tr, Ts, res = _memory_run()
        k = len(res)
        T_true = [res[0].T_wc @ G.invert_se3(Ts[0]) @ T for T in Ts]
        if op == "reset":
            tr.reset()
            assert tr.sparse_frames == 0
            assert tr.track(strips(render(Ts[k])), None, k / FPS).info.get("first_frame")
        elif op == "rebuild":
            tr.rebuild([(strips(render(Ts[j])), r.T_wc) for j, r in enumerate(res)])
        elif op == "integrate":
            tr.integrate(strips(render(Ts[k])), None, T_true[k], k / FPS)
        else:
            r = tr.track(np.zeros((H, W), np.float32), None, k / FPS, rel_gyro(Ts, k))
            assert not r.ok
        assert op == "reset" or tr.sparse_frames == len(res) - 1, (op, tr.sparse_frames)
        k += 1
        r = tr.track(strips(render(Ts[k])), None, k / FPS, rel_gyro(Ts, k))
        assert r.ok and "sparse_mode" not in r.info, (op, r.info.get("reason"))
        assert r.info["sparse_model"] is True  # the rules apply again: the frame enters the memory afresh
        k += 1
        r = tr.track(strips(render(Ts[k])), None, k / FPS, rel_gyro(Ts, k))
        assert r.ok and r.info.get("sparse_mode"), (op, r.info.get("reason"))


def _check_recheck_exit(Ts: list, res: list, k: int) -> None:
    """Frame ``k`` registered against the full border at the re-check, passed, and left the memory."""
    i = res[k].info
    assert i["sparse_mode"] and i["sparse_recheck"] == "passed" and i["sparse_mode_exit"], i
    assert i["sparse_model"] is False and i["raycast_border_mm"] == 8.0 and i["n_model_px"] == i["n_full_px"], i
    assert "sparse_mode" not in res[k + 1].info
    for j in range(1, len(Ts)):
        rot, trans = rel_error(Ts, res, 0, j)
        assert rot < 0.5 and trans < 1.5, (j, rot, trans)


def test_the_memory_ends_when_the_full_border_registers():
    """Wider strips fill in as the model grows: at a re-check the frame registers against the full border, passes,
    and that is its pose; the memory ends, through real frames only."""
    Ts, res = _strip_run(params(sparse_young_frames=2, sparse_recheck_frames=3), 9, **WIDE)
    assert all(r.ok for r in res), [r.info.get("reason") for r in res]
    assert res[1].info["sparse_ratio"] < 0.6 and res[2].info.get("sparse_mode")  # entered after frame 1
    passed = [k for k, r in enumerate(res) if r.info.get("sparse_recheck") == "passed"]
    assert passed and passed[0] < len(res) - 1, [r.info.get("sparse_recheck") for r in res]
    _check_recheck_exit(Ts, res, passed[0])
    assert not any(r.info.get("sparse_model") for r in res[passed[0] + 1:])
    assert res[-1].info["sparse_frames"] == sum(1 for r in res if r.info.get("sparse_model") is True)


def _patch_run(size: int, n: int = 10) -> tuple[list, list, MarkerlessTracker]:
    Ts = path(n)
    tr = MarkerlessTracker(K, (W, H), params(sparse_recheck_frames=2))
    res = [tr.track(patch(render(Ts[k]), size), None, k / FPS, rel_gyro(Ts, k) if k else None) for k in range(n)]
    return Ts, res, tr


def test_a_dense_young_scene_stays_out_of_the_memory():
    """A small dense part (a 72 mm patch): while the model is young, frames that fail few_inliers on the full border
    are registered again on the small border (the young rule of trigger (b)), but the full border keeps more than
    sparse_fragmented_ratio of it, so the model is not fragmented and no frame enters the memory; every small-border
    pose is counted."""
    _, res, tr = _patch_run(100)
    assert not any("sparse_mode" in r.info for r in res), [r.info.get("sparse_mode") for r in res]
    small = [r.info for r in res if r.ok and r.info.get("sparse_model") is True]
    assert len(small) >= 3, [r.info.get("reason") for r in res]
    assert all(i["sparse_ratio"] >= 0.6 and i["sparse_rule"] == "young" for i in small), small
    assert tr.sparse_frames == len(small)


def test_a_small_part_leaves_the_small_border_at_the_recheck():
    """A small part on its own (an 87 mm patch) stays "fragmented" by the ratio however dense its depth (the 8 mm
    rule trims its rim: under 0.6). It enters the memory, and at the re-check the frame registers against the full
    border, passes, and leaves the small border."""
    Ts, res, _ = _patch_run(120)
    assert all(r.ok for r in res), [r.info.get("reason") for r in res]
    assert res[1].info["sparse_model"] is True and res[1].info["sparse_ratio"] < 0.6
    assert res[2].info.get("sparse_mode")
    assert res[3].info["sparse_ratio"] < 0.6  # still "fragmented" by the ratio: without the registration it stayed
    _check_recheck_exit(Ts, res, 3)


def _patch_model(n_frames: int, sb: float | None, size: int = 80) -> MarkerlessTracker:
    """A model of one ``size`` x ``size`` patch of depth fused ``n_frames`` times at the identity."""
    Ts = path(1)
    tr = MarkerlessTracker(K, (W, H), params(sparse_border_mm=sb))
    d = patch(render(Ts[0]), size)
    for _ in range(n_frames):
        tr.integrate(d, None, np.eye(4))
    return tr


def test_a_model_between_300_and_1200_px_is_unchanged():
    """A cast with 300 to 1200 px used to pass as it was: it still does, on an old model and on a young one (the
    small border is cast only for a frame the full border cannot register)."""
    old = FusionParams().sparse_young_frames + 1
    a, b = _patch_model(old, 2.0), _patch_model(old, None)
    va, vb = a._raycast(np.eye(4)), b._raycast(np.eye(4))
    assert 300 <= vb.n_valid < 1200, vb.n_valid
    assert va.sparse is None and va.border_mm == 8.0 and np.array_equal(va.valid, vb.valid)
    # a frame of it fails few_inliers against the 8 mm cast: lost without the small border; with it, the isolated
    # 58 mm patch counts as fragmented (the 8 mm rule keeps under 0.6 of the 2 mm cast) and the frame is registered
    # again: a small part on its own is treated like fragments
    d = patch(render(path(1)[0]), 80)
    ra, rb = a.track(d, None, 1.0, np.eye(3)), b.track(d, None, 1.0, np.eye(3))
    assert not rb.ok and rb.info["reason"] == "few_inliers"
    assert ra.info["sparse_rule"] == "fragmented" and ra.info["sparse_ratio"] < 0.6
    ya, yb = _patch_model(1, 2.0)._raycast(np.eye(4)), _patch_model(1, None)._raycast(np.eye(4))
    assert 300 <= yb.n_valid < 1200, yb.n_valid
    assert ya.sparse is None and ya.border_mm == 8.0 and np.array_equal(ya.valid, yb.valid)


def test_a_scan_that_registers_on_the_full_border_is_unchanged():
    """The invariant (module docstring, "A sparse first model"): a scan whose every frame registers on the full
    border, young or not, is unchanged bit for bit, poses and pixels, and makes no second cast. Here a young model of
    a 94 mm patch whose 8 mm casts (1295 to 1512 px) lie partly under what the finest ICP level needs for
    min_inliers (4 model pixels a source point: the removed rule's 1320 px), and every frame registers."""
    Ts = path(10)
    out = []
    for sb in (2.0, None):
        tr = MarkerlessTracker(K, (W, H), params(sparse_border_mm=sb, min_inliers=330))
        out.append([tr.track(patch(render(Ts[k]), 130), None, k / FPS, rel_gyro(Ts, k) if k else None)
                    for k in range(len(Ts))])
        assert tr.sparse_frames == 0
    a, b = out
    assert all(r.ok for r in a + b), [r.info.get("reason") for r in a + b]
    per = (tr._strides[-1] * tr._ray_size[0] / W) ** 2
    assert any(r.info["n_model_px"] < 330 * per for r in a[1:]), [r.info["n_model_px"] for r in a]
    for ra, rb in zip(a, b):
        assert np.array_equal(ra.T_wc, rb.T_wc)
        assert ra.info.get("n_model_px") == rb.info.get("n_model_px")
        assert not any(k in ra.info for k in ("sparse_model", "n_small_px", "n_full_px", "sparse_frames"))


def test_the_other_depth_map_comes_before_the_small_border():
    """A frame whose main depth fails few_inliers on the full border and whose other depth map (``alt_depth``)
    registers there: it registers as it did without the small border (the second registration comes after)."""
    Ts = path(2)
    out = []
    for sb in (2.0, None):
        tr = MarkerlessTracker(K, (W, H), params(sparse_border_mm=sb))
        assert tr.track(patch(render(Ts[0]), 130), None, 0.0).ok
        out.append(tr.track(patch(render(Ts[1]), 100), None, 1 / FPS, rel_gyro(Ts, 1),
                            alt_depth=patch(render(Ts[1]), 130)))
    ra, rb = out
    assert ra.ok and rb.ok and ra.info["input"] == rb.info["input"] == "alt", (ra.info.get("reason"), rb.info)
    assert np.array_equal(ra.T_wc, rb.T_wc) and "sparse_model" not in ra.info


def test_second_cast_tried_and_not_used():
    """A one-frame model too small for either border: the second cast is tried, not used, the frame is lost."""
    Ts = path(2)
    tr = MarkerlessTracker(K, (W, H), params())
    assert tr.track(patch(render(Ts[0])), None, 0.0).ok
    r = tr.track(render(Ts[1]), None, 1 / FPS, rel_gyro(Ts, 1))
    assert not r.ok and r.info["reason"] == "model_not_visible"
    assert r.info["sparse_model"] is False and r.info["raycast_border_mm"] == 8.0


def test_slip_check_and_agreement_cast_with_the_views_border():
    """Every candidate of the slip check and every agreement cast uses the border of the frame's own view."""
    p = params(slip_check_mm=1e-9)
    tr = MarkerlessTracker(K, (W, H), p)
    calls: list = []
    orig = tr._raycast

    def spy(T_wc, border_mm=None):
        calls.append(border_mm)
        return orig(T_wc, border_mm=border_mm)

    tr._raycast = spy
    Ts = path(2)
    assert tr.track(strips(render(Ts[0])), None, 0.0).ok
    calls.clear()
    r = tr.track(strips(render(Ts[1])), None, 1 / FPS, rel_gyro(Ts, 1))
    assert r.ok and r.info["sparse_model"] is True and "slip_check" in r.info, r.info.get("reason")
    assert calls[0] is None  # the frame's own cast: the model's rule (it took the 2 mm cast)
    assert len(calls) > 1 and all(c == 2.0 for c in calls[1:]), calls


# ---------------------------------------------------------------- the re-seed
def test_a_young_model_that_stays_lost_starts_again():
    Ts = path(26)
    tr = MarkerlessTracker(K, (W, H), params(reseed_after_lost=15))
    res = [tr.track(patch(render(Ts[0])), None, 0.0)]
    assert res[0].ok and tr.n_integrated == 1
    empty = {3, 7, 9}  # no_depth frames: they do not count towards the run
    seed = None
    for k in range(1, len(Ts)):
        d = np.zeros((H, W), np.float32) if k in empty else render(Ts[k])
        r = tr.track(d, None, k / FPS, rel_gyro(Ts, k))
        res.append(r)
        if r.info.get("reseeded"):
            assert seed is None
            seed = k
    usable_lost = [k for k in range(1, seed) if k not in empty]
    assert all(not res[k].ok for k in range(1, seed))
    assert all(res[k].info["reason"] == "no_depth" for k in empty)
    assert len(usable_lost) == 14  # the 15th usable lost frame is the seed
    r = res[seed]
    assert r.ok and r.info["first_frame"] and r.info["reseeded"] and r.info["reseed_dropped"] == 1
    # at the last good pose turned by the gyro: the rotation since frame 0 is right, the position held
    R_true = Ts[0][:3, :3].T @ Ts[seed][:3, :3]
    assert G.rotation_angle_deg(R_true.T @ r.T_wc[:3, :3]) < 1e-6
    assert np.allclose(r.T_wc[:3, 3], 0.0)
    assert tr.n_integrated == 1 + (len(Ts) - 1 - seed)
    for k in range(seed + 1, len(Ts)):
        assert res[k].ok, (k, res[k].info.get("reason"))
        rot, trans = rel_error(Ts, res, seed, k)
        assert rot < 0.5 and trans < 1.5, (k, rot, trans)


def test_an_established_model_is_never_reset_by_a_long_loss():
    Ts = path(6)
    rng = np.random.default_rng(5)
    tr = MarkerlessTracker(K, (W, H), params(reseed_after_lost=15))
    for k, T in enumerate(Ts):
        assert tr.track(render(T, rng), None, k / FPS, rel_gyro(Ts, k) if k else None).ok
    n_int = tr.n_integrated
    assert n_int == 6
    blobs = rng.uniform(150, 450, size=(H // 9 + 1, W // 9 + 1)).astype(np.float32)
    patchy = np.kron(blobs, np.ones((9, 9), np.float32))[:H, :W]  # usable depth (smooth patches) that never fits
    for k in range(30):
        r = tr.track(patchy, None, (6 + k) / FPS, np.eye(3))
        assert not r.ok and r.info["reason"] not in ("no_depth", "bad_depth") and not r.info.get("reseeded")
    assert tr.n_integrated == n_int


def test_the_reseed_is_off_by_default():
    assert FusionParams().reseed_after_lost is None  # until the pipeline and the session handle a re-seed
    Ts = path(20)
    tr = MarkerlessTracker(K, (W, H), params())
    assert tr.track(patch(render(Ts[0])), None, 0.0).ok
    for k in range(1, len(Ts)):
        r = tr.track(render(Ts[k]), None, k / FPS, rel_gyro(Ts, k))
        assert not r.ok and not r.info.get("reseeded")
    assert tr.n_integrated == 1


# ---------------------------------------------------------------- the GPU model (skips without a GPU)
@gpu
def test_gpu_border_override_reaches_the_ray_cast():
    Ts = path(1)
    T0 = np.eye(4)
    tr = MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, model_backend="gpu"))
    assert tr.track(strips(render(Ts[0])), None, 0.0).ok
    vol = tr.gpu_volume
    assert vol.border_mm == 8.0
    args = (T0, tr._K_ray, tr._ray_size, tr._raycast_weight_threshold())

    def n(**kw) -> int:
        return int(np.count_nonzero(vol.raycast(*args, **kw)[:, 0] > 0))

    n_default, n_same, n_small = n(), n(border_mm=8.0), n(border_mm=2.0)
    assert n_default < 300 and n_small > 3 * max(n_default, 300), (n_default, n_small)
    assert np.array_equal(vol.raycast(*args), vol.raycast(*args, border_mm=8.0))
    assert n_same == n_default


@gpu
def test_gpu_established_strip_model_keeps_tracking():
    for recheck in (0, 3):
        p = FusionParams(voxel_mm=2.0, model_backend="gpu", sparse_young_frames=2, sparse_recheck_frames=recheck)
        Ts, res = _strip_run(p, 9)
        assert all(r.ok for r in res), (recheck, [r.info.get("reason") for r in res])
        # every frame on the small border, unless a re-check registered it on the full border (then it left the memory)
        assert all(r.info.get("sparse_model") is True or r.info.get("sparse_recheck") == "passed" for r in res[1:])
        assert res[1].info["sparse_model"] is True
        if recheck:
            assert res[2].info.get("sparse_mode")
            mode = [r.info for r in res if r.info.get("sparse_mode")]
            assert all(i["n_model_px"] == (i["n_full_px"] if i.get("sparse_recheck") == "passed" else i["n_small_px"])
                       for i in mode)
        for k in range(1, len(Ts)):
            rot, trans = rel_error(Ts, res, 0, k)
            assert rot < 0.5 and trans < 1.5, (recheck, k, rot, trans)


@gpu
def test_gpu_memory_recheck():
    """The memory's re-check on the GPU (the small maps kept while the full border is cast into the staging buffer):
    each re-check frame's pose comes from the view it names, and the scan stays on track."""
    p = FusionParams(voxel_mm=2.0, model_backend="gpu", sparse_young_frames=2, sparse_recheck_frames=2)
    Ts, res = _strip_run(p, 9, **WIDE)
    assert all(r.ok for r in res), [r.info.get("reason") for r in res]
    checked = [r.info for r in res if "sparse_recheck" in r.info]
    assert checked, [r.info.get("sparse_model") for r in res]
    for i in checked:
        on_full = i["sparse_recheck"] == "passed"
        assert i["n_model_px"] == (i["n_full_px"] if on_full else i["n_small_px"]), i
        assert i["raycast_border_mm"] == (8.0 if on_full else 2.0) and i["sparse_model"] is (not on_full), i
    for k in range(1, len(Ts)):
        rot, trans = rel_error(Ts, res, 0, k)
        assert rot < 0.5 and trans < 1.5, (k, rot, trans)


@gpu
def test_gpu_dense_old_model_never_accepts_a_small_border_pose():
    Ts = path(6)
    rng = np.random.default_rng(5)
    blobs = rng.uniform(150, 450, size=(H // 9 + 1, W // 9 + 1)).astype(np.float32)
    patchy = np.kron(blobs, np.ones((9, 9), np.float32))[:H, :W]
    tr = MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, model_backend="gpu", sparse_young_frames=3))
    for k, T in enumerate(Ts):
        assert tr.track(render(T, np.random.default_rng(k)), None, k / FPS, rel_gyro(Ts, k) if k else None).ok
    for k in range(3):
        r = tr.track(patchy, None, (6 + k) / FPS, np.eye(3))
        assert not r.ok
        if "sparse_retry" in r.info:
            assert r.info["sparse_rule"] == "dense" and r.info["sparse_ratio"] > 0.8 and r.info["sparse_model"] is False


@gpu
def test_gpu_second_cast_tried_and_not_used():
    """The GPU branch that copies the first maps and keeps them: both casts too small, the frame is lost."""
    Ts = path(2)
    tr = MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, model_backend="gpu"))
    assert tr.track(patch(render(Ts[0])), None, 0.0).ok
    r = tr.track(render(Ts[1]), None, 1 / FPS, rel_gyro(Ts, 1))
    assert not r.ok and r.info["reason"] == "model_not_visible"
    assert r.info["sparse_model"] is False and r.info["raycast_border_mm"] == 8.0


@gpu
def test_gpu_trigger_b_and_slip_border():
    p = FusionParams(voxel_mm=2.0, model_backend="gpu")
    Ts, res = _strip_run(p, 3, **WIDE)
    assert all(r.ok for r in res), [r.info.get("reason") for r in res]
    assert any(r.info.get("sparse_model") for r in res[1:])
    tr = MarkerlessTracker(K, (W, H), replace(p, slip_check_mm=1e-9))
    calls: list = []
    orig = tr._raycast
    tr._raycast = lambda T_wc, border_mm=None: (calls.append(border_mm), orig(T_wc, border_mm=border_mm))[1]
    _, res = _strip_run(None, 2, tr=tr)
    assert res[1].ok and "slip_check" in res[1].info
    assert calls and all(c == res[1].info["raycast_border_mm"] for c in calls), calls


@gpu
def test_gpu_strip_model_tracks_with_the_second_cast():
    p = FusionParams(voxel_mm=2.0, model_backend="gpu")
    _, res = _strip_run(replace(p, sparse_border_mm=None), 2)
    assert not res[1].ok and res[1].info["reason"] == "model_not_visible"
    Ts, res = _strip_run(p)
    assert res[1].ok and res[1].info["sparse_model"] is True and res[1].info["raycast_border_mm"] == 2.0
    for k in range(1, len(Ts)):
        assert res[k].ok, (k, res[k].info.get("reason"))
        rot, trans = rel_error(Ts, res, 0, k)
        assert rot < 0.5 and trans < 1.5, (k, rot, trans)
