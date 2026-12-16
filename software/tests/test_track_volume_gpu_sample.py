"""The GPU tracking model's point look-up (``ohs_tsdf_sample``, :meth:`GpuTsdfVolume.sample`) against its processor
twin (:func:`ohs.track.volume_gpu.sample_host` on the downloaded volume): identical TSDF and weight at every point,
hence identical classes of ``MarkerlessTracker._empty_frac`` (ENGINE_PLAN X4q, "How empty_frac is measured").

The volume of a few fused frames (the scenes of test_track_volume_gpu) is sampled at points on the surface, in the band,
in free space in front of it, behind it, never observed, and outside the window (negative and past the edge), and
after a window shift (the toroidal brick addressing). GPU only: skipped when ``ohs.compute`` finds no GPU (e.g.
``OHS_COMPUTE=cpu``).
"""
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs import compute  # noqa: E402
from ohs import geometry as G  # noqa: E402
from ohs.track import markerless as M  # noqa: E402
from ohs.track.markerless import FusionParams, MarkerlessTracker  # noqa: E402
from ohs.track.volume_gpu import sample_host  # noqa: E402
from test_track_volume_gpu import H, K, W, poses, render  # noqa: E402

gpu = pytest.mark.skipif(compute.get_device() is None, reason=f"no GPU: {compute.status()}")


def _points(tr: MarkerlessTracker, T: np.ndarray, rng) -> np.ndarray:
    """World points (mm): the frame's surface at ``T`` moved along its rays from 40 mm in front to 20 mm behind, plus
    random points over and beyond the window."""
    d = render(T, K, (W, H), "sphere")
    vs, us = np.nonzero(d > 0)
    pick = rng.choice(len(vs), 4000, replace=False)
    z = d[vs[pick], us[pick]].astype(np.float64)
    off = rng.uniform(-40.0, 20.0, len(z))
    zz = z + off
    Xc = np.stack([(us[pick] - K[0, 2]) / K[0, 0] * zz, (vs[pick] - K[1, 2]) / K[1, 1] * zz, zz], 1)
    Xw = Xc @ T[:3, :3].T + T[:3, 3]
    o = tr._gpu.origin_voxels * tr._gpu.voxel_mm
    span = tr._gpu.size_mm
    far = o + rng.uniform(-0.3 * span, 1.3 * span, (3000, 3))  # over the window and outside it on every side
    return np.vstack([Xw, far, _border(tr, rng)])


def _border(tr: MarkerlessTracker, rng) -> np.ndarray:
    """World points (mm) at the window's faces: local voxel -1, 0, edge - 1 and edge along each axis (the others
    inside), the first and last inside and the nearest outside."""
    e = tr._gpu.edge
    loc = rng.integers(0, e, (4 * 3 * 20, 3))
    k = 0
    for ax in range(3):
        for v in (-1, 0, e - 1, e):
            loc[k:k + 20, ax] = v
            k += 20
    return (tr._gpu.origin_voxels + loc) * tr._gpu.voxel_mm


def _twin(tr: MarkerlessTracker, Xw: np.ndarray):
    g = np.rint(Xw / tr._gpu.voxel_mm).astype(np.int64)
    ts, wt = tr._gpu.download()
    return tr._gpu.sample(g), sample_host(ts, wt, tr._gpu.origin_voxels, g)


@gpu
@pytest.mark.parametrize("shift", [False, True], ids=["placed", "after-a-shift"])
def test_the_kernel_samples_what_the_processor_twin_reads(shift):
    rng = np.random.default_rng(1)
    Ts = poses(6)
    tr = MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, model_backend="gpu", gpu_volume_voxels=128))
    try:
        assert tr._gpu is not None
        for k in range(5):
            tr.integrate(render(Ts[k], K, (W, H), "sphere", rng), None, Ts[k])
        if shift:  # move the window (128 voxels: 256 mm) so the brick slots wrap
            T = Ts[4].copy()
            T[:3, 3] += np.array([150.0, -60.0, 70.0])
            o0 = tr._gpu.origin_voxels.copy()
            tr._gpu.follow(T)
            tr.integrate(render(T, K, (W, H), "sphere", rng), None, T)
            assert not np.array_equal(tr._gpu.origin_voxels, o0)
        Xw = _points(tr, Ts[5], rng)
        (ts_k, wt_k), (ts_h, wt_h) = _twin(tr, Xw)
        assert np.array_equal(ts_k, ts_h) and np.array_equal(wt_k, wt_h)
        seen = wt_k > 0
        # every class is there: empty, band, never observed
        assert np.count_nonzero(seen & (ts_k >= M.EMPTY_TSDF)) > 50
        assert np.count_nonzero(seen & (ts_k < M.EMPTY_TSDF)) > 50
        assert np.count_nonzero(~seen) > 50
    finally:
        tr.close()


@gpu
def test_the_measure_is_the_same_through_the_kernel_and_the_twin(monkeypatch):
    """``_empty_frac`` of a frame at a right and at a wrong pose: the same number with the kernel and with the twin."""
    rng = np.random.default_rng(2)
    Ts = poses(6)
    tr = MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, model_backend="gpu"))
    try:
        for k in range(5):
            tr.integrate(render(Ts[k], K, (W, H), "sphere", rng), None, Ts[k])
        P = tr._source_points(tr._clean_depth(render(Ts[5], K, (W, H), "sphere", rng)))[-1][0]
        view = tr._raycast(Ts[5])
        view.maps = view.maps.copy()
        out = {}
        for name, D in (("right", np.eye(4)), ("wrong", G.make_se3(np.eye(3), np.array([0.0, 0.0, -25.0])))):
            out[name, "kernel"] = tr._empty_frac(P, view, D)
        ts, wt = tr._gpu.download()

        def twin(Xw):
            return sample_host(ts, wt, tr._gpu.origin_voxels, np.rint(Xw / tr._gpu.voxel_mm).astype(np.int64))

        monkeypatch.setattr(tr, "_sample_model", twin)
        for name, D in (("right", np.eye(4)), ("wrong", G.make_se3(np.eye(3), np.array([0.0, 0.0, -25.0])))):
            out[name, "twin"] = tr._empty_frac(P, view, D)
        assert out["right", "kernel"] == out["right", "twin"] and out["wrong", "kernel"] == out["wrong", "twin"], out
        assert out["right", "kernel"] < 0.02 < out["wrong", "kernel"], out
    finally:
        tr.close()
