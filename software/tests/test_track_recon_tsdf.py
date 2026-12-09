"""Tests for ohs.track.recon_tsdf.ConfidenceTsdf (synthetic depth of a plane).

* It averages like Open3D: with no sigmas its mesh is Open3D's, vertex for vertex.
* GPU and numpy twins agree (the GPU part is skipped without a GPU).
* The vertex sigma is honest: a scanner that doesn't move gets one independent look, however many
  frames it takes; one that moves gets one per dot spacing, and 2 sigma then covers the true error.
* The sigma model's parts: the scatter along the normal, observations next to pixels without depth
  (the distance to them, the same on the GPU and in numpy), scatter beyond the prediction, and the
  mesh's curvature and open border.
* The gap guard: depth next to a patch without depth is not fused (the matcher carries a surface a
  few pixels into a hole), the same on the GPU and in numpy; single missing pixels do not count.
* The short band behind the surface (``back_mm``): a thin plate seen from both sides keeps its
  thickness, a surface seen from one side is untouched, the same on the GPU and in numpy.
* The mesh's sigma reaches a PLY file and back.
"""
import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs import compute  # noqa: E402
from ohs.geometry import make_se3  # noqa: E402
from ohs.track.export import load_ply, save_mesh  # noqa: E402
from ohs.track.markerless import FusionParams, MarkerlessTracker  # noqa: E402
from ohs.track.recon_tsdf import (A_BORDER, A_CURV, A_GAP, A_SCATTER, BORDER_MM, C_NOISE,  # noqa: E402
                                  GUARD_PX_1280, ConfidenceTsdf, bias_scale, gap_guard_mask, mesh_sigma_terms,
                                  voxel_sigma)

W, H, FX = 320, 200, 180.0
K = np.array([[FX, 0.0, (W - 1) / 2], [0.0, FX, (H - 1) / 2], [0.0, 0.0, 1.0]])
Z0 = 300.0  # the world plane z = Z0, seen from cameras looking along +z


def plane_depth(T_wc: np.ndarray, noise: float = 0.0, rng=None, z: float = Z0) -> np.ndarray:
    vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
    r = np.stack([(us - K[0, 2]) / FX, (vs - K[1, 2]) / FX, np.ones_like(us)], axis=-1)
    d = r @ T_wc[:3, :3].T
    lam = (z - T_wc[2, 3]) / d[..., 2]  # camera z of the hit (rays have z = 1)
    if noise:
        lam = lam + rng.normal(0.0, noise, lam.shape)
    return lam.astype(np.float32)


def poses(n: int, step_mm: float) -> list[np.ndarray]:
    return [make_se3(np.eye(3), np.array([k * step_mm, 0.0, 0.0])) for k in range(n)]


def volume(backend: str, **kw) -> ConfidenceTsdf:
    return ConfidenceTsdf(K, (W, H), voxel_mm=2.0, trunc_mm=8.0, depth_min_mm=150.0, depth_max_mm=450.0, backend=backend,
                          **kw)


def test_without_sigmas_it_meshes_like_open3d():
    rng = np.random.default_rng(0)
    frames = [(plane_depth(T, 0.3, rng), T) for T in poses(6, 4.0)]
    ours = volume("cpu")
    o3 = MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, depth_min_mm=150.0, depth_max_mm=450.0,
                                                   model_backend="open3d"))
    for d, T in frames:
        ours.integrate(d, None, T)
        o3.integrate(d, None, T)
    V, F, _ = ours.extract_mesh()
    Vo, Fo, _ = o3.extract_mesh()
    assert len(V) > 1000 and abs(len(V) - len(Vo)) <= 0.01 * len(Vo)
    from scipy.spatial import cKDTree

    dist, _ = cKDTree(Vo).query(V)
    # the same vertices, apart from the rim of the scanned area (the two allocate bricks a little differently)
    assert np.median(dist) < 1e-6 and np.mean(dist > 1e-3) < 0.03 and np.percentile(dist, 99.9) < 3 * 2.0  # 3 voxels


def test_gpu_and_numpy_agree():
    if compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    rng = np.random.default_rng(1)
    frames = [(plane_depth(T, 0.3, rng), np.full((H, W), 0.4, np.float32), T) for T in poses(5, 5.0)]
    vols = [volume("cpu"), volume("gpu")]
    assert vols[1].backend == "gpu"
    for d, s, T in frames:
        for v in vols:
            v.integrate(d, s, T)
    (kc, c), (kg, g) = vols[0].download(), vols[1].download()
    assert np.array_equal(kc, kg)
    same = c["nobs"] == g["nobs"]
    assert same.mean() > 0.999  # a voxel can round to the neighbouring pixel in float32
    both = same & (c["nobs"] > 0)
    for ch in ("tsdf", "snh2", "nlook", "xc", "mxc", "hnear"):
        close = np.abs(c[ch] - g[ch])[both] <= 1e-3 * np.maximum(1.0, np.abs(c[ch][both]))
        assert close.mean() > 0.99, ch  # the rest sampled the neighbouring pixel once
    Vc, _, _, Sc = vols[0].extract_mesh(with_sigma=True)
    Vg, _, _, Sg = vols[1].extract_mesh(with_sigma=True)
    assert abs(len(Vc) - len(Vg)) <= 0.002 * len(Vc) and abs(np.median(Sc) - np.median(Sg)) < 1e-3


def gappy_frames(rng, n: int = 5) -> list:
    """Frames of the plane seen at 35 degrees, with what the sigma model looks at: single pixels and a
    block without depth, a strip out of range, and sigmas that vary, some of them NaN."""
    from scipy.spatial.transform import Rotation

    R = Rotation.from_euler("y", 35.0, degrees=True).as_matrix()
    out = []
    for k in range(n):
        T = make_se3(R, np.array([-200.0 + 5.0 * k, 0.0, 40.0]))
        d = plane_depth(T, 0.3, rng)
        d[rng.random(d.shape) < 0.02] = np.nan
        d[60:90, 120 + k:160 + k] = 0.0
        d[150:, :25] = 900.0
        s = (0.2 + 0.4 * rng.random(d.shape)).astype(np.float32)
        s[rng.random(d.shape) < 0.01] = np.nan
        out.append((d, s, T))
    return out


def test_gpu_and_numpy_agree_on_the_sigma_channels():
    if compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    frames = gappy_frames(np.random.default_rng(4))
    vols = [volume("cpu"), volume("gpu")]
    for d, s, T in frames:
        for v in vols:
            v.integrate(d, s, T)
    (kc, c), (kg, g) = vols[0].download(), vols[1].download()
    assert np.array_equal(kc, kg)
    both = (c["nobs"] == g["nobs"]) & (c["nobs"] > 0)
    assert both.sum() > 20000 and (c["hnear"][both] > 0).mean() > 0.05  # the gaps are seen
    for ch in ("tsdf", "m2", "snh2", "nlook", "xc", "mxc", "hnear"):
        close = np.abs(c[ch] - g[ch])[both] <= 1e-3 * np.maximum(1.0, np.abs(c[ch][both]))
        assert close.mean() > 0.99, ch
    Pc, _, Sc = vols[0].extract_points(with_sigma=True)
    Pg, _, Sg = vols[1].extract_points(with_sigma=True)
    assert abs(len(Pc) - len(Pg)) <= 0.002 * len(Pc) and abs(np.median(Sc) - np.median(Sg)) < 2e-3
    assert abs(np.percentile(Sc, 90) - np.percentile(Sg, 90)) < 0.02 * np.percentile(Sc, 90)


def test_gap_distance_is_euclidean_and_the_same_on_the_gpu():
    """The squared distance (px) to the nearest pixel without depth, at most (R + 1)^2: numpy's equals
    a Euclidean distance transform, and the GPU's two kernels give the same numbers."""
    from scipy.ndimage import distance_transform_edt

    d, _, _ = gappy_frames(np.random.default_rng(5), 1)[0]
    d[20:25, 300:] = np.nan  # a gap at the image border
    v = volume("cpu")
    dz = np.where(np.isfinite(d) & (d >= 150.0) & (d <= 450.0), d, 0.0).astype(np.float32)
    g2 = v._gap2(dz)
    cap = (v._gap_r + 1) ** 2
    assert v._gap_r >= 15 and g2.dtype == np.float32
    assert np.array_equal(g2, np.minimum(np.rint(distance_transform_edt(dz > 0) ** 2), cap))
    full = np.full((H, W), 300.0, np.float32)  # no gap anywhere: the cap
    assert np.all(v._gap2(full) == cap)
    if compute.get_device() is None:
        return
    vg = volume("gpu", gap_guard_px=0.0)  # the distance alone, without the gap guard's marks
    for img, ref in ((d, g2), (full, v._gap2(full))):
        hold = vg._upload_images(np.ascontiguousarray(img), None)
        vg._queue_gaps(img.shape)
        got = np.empty((H, W), np.float32)
        vg.cl.enqueue_copy(vg.queue, got, vg._img_bufs[4], is_blocking=True)
        del hold
        assert np.array_equal(got, ref)
    vg.close()


def test_gap_guard_mask_and_its_gpu_twin():
    """The guard's rule, against an independent computation: a pixel without depth is part of a patch
    when at least 13 of the 5x5 around it (the border repeated) have none; a pixel with depth within
    the radius (Euclidean) of a patch is dropped. The GPU marks the same pixels."""
    from scipy.ndimage import convolve, distance_transform_edt

    rng = np.random.default_rng(8)
    d = np.full((H, W), 300.0, np.float32)
    d[rng.random(d.shape) < 0.03] = 0.0  # single gaps between dots: no patch
    d[40:70, 60:95] = 0.0  # a hole
    d[100:103, 200:203] = 0.0  # 3x3: too small to hold a patch pixel
    d[150:156, 250:256] = 0.0  # 6x6: its middle is a patch
    d[:9, 300:] = 0.0  # a patch in the image corner
    gap = ~(d > 0)
    seed = gap & (convolve(gap.astype(np.int32), np.ones((5, 5), np.int32), mode="nearest") >= 13)
    assert seed[55, 75] and seed[152:154, 252:254].all() and not seed[100:103, 200:203].any() and seed[2, 310]
    dist = distance_transform_edt(~seed)
    for r in (2.0, 2.5, 4.0, 8.0):
        m = gap_guard_mask(d, r)
        assert m.dtype == bool and np.array_equal(m, ~gap & (dist <= r)), r
    assert m[55, 52] and not m[55, 51] and not m[101, 198]  # 8 px from the hole; 9 px; next to the 3x3
    assert not gap_guard_mask(d, 0.0).any()
    lone = np.full((H, W), 300.0, np.float32)
    lone[rng.random(lone.shape) < 0.03] = 0.0
    assert not gap_guard_mask(lone, 8.0).any()  # no patch anywhere
    # on by default, with the measured radius: 8 px at 1280 px width; 0 turns it off
    assert GUARD_PX_1280 == 8.0 and volume("cpu").gap_guard_px == pytest.approx(8.0 * W / 1280.0)
    assert volume("cpu", gap_guard_px=0.0).gap_guard_px == 0.0
    if compute.get_device() is None:
        return
    for r in (2.0, 2.5, 8.0, 0.0):
        vg = volume("gpu", gap_guard_px=r)
        for img in (d, lone):
            hold = vg._upload_images(np.ascontiguousarray(img), None)
            vg._queue_gaps(img.shape)
            raw, got = np.empty((H, W), np.float32), np.empty((H, W), np.float32)
            vg.cl.enqueue_copy(vg.queue, raw, vg._img_bufs[4], is_blocking=True)
            del hold
            assert np.array_equal(raw, vg._gap2(img)), r  # the distance on the depth as it came
            if r > 0:  # and with what the guard drops counted as missing: 0 at the dropped pixels
                vg.cl.enqueue_copy(vg.queue, got, vg._img_bufs[7], is_blocking=True)
                mask = gap_guard_mask(img, r)
                assert np.array_equal(got, vg._gap2(np.where(mask, np.float32(0.0), img))), r
                assert np.array_equal((got == 0) & (img > 0), mask), r
        vg.close()


def holed_frames(rng, fill_mm: float, n: int = 10) -> list:
    """Frames of the plane with a hole of radius 25 mm around world (40, 0), of which every frame
    "sees" the first ``fill_mm`` as plane: what the matcher's windows do at an edge with nothing
    behind it."""
    vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
    out = []
    for T in poses(n, 6.0):
        d = plane_depth(T, 0.1, rng)
        ray = np.stack([(us - K[0, 2]) / FX, (vs - K[1, 2]) / FX, np.ones_like(us)], axis=-1) @ T[:3, :3].T
        X = T[:3, 3] + ray * d[..., None]
        d[np.hypot(X[..., 0] - 40.0, X[..., 1]) < 25.0 - fill_mm] = 0.0
        out.append((d, np.full((H, W), 0.2, np.float32), T))
    return out


# another camera (a scan of another calibration in a merge): another size, focal length and centre
W2, H2 = 400, 250
K2 = np.array([[226.0, 0.0, 201.3], [0.0, 225.4, 122.6], [0.0, 0.0, 1.0]])


def plane_depth_at(Kc: np.ndarray, size: tuple[int, int], T_wc: np.ndarray, noise: float, rng) -> np.ndarray:
    """:func:`plane_depth` for camera ``Kc`` at ``size``."""
    w, h = size
    vs, us = np.mgrid[0:h, 0:w].astype(np.float64)
    y = (vs - Kc[1, 2]) / Kc[1, 1]
    r = np.stack([(us - Kc[0, 2]) / Kc[0, 0], y, np.ones_like(us)], axis=-1)
    d = r @ T_wc[:3, :3].T
    lam = (Z0 - T_wc[2, 3]) / d[..., 2] + rng.normal(0.0, noise, us.shape)
    return lam.astype(np.float32)


def two_camera_frames() -> tuple[list, list]:
    """Three frames from the test camera, then three from camera 2, with holes and sigmas."""
    rng = np.random.default_rng(21)
    out = []
    for Kc, (w, h), x0 in ((K, (W, H), 0.0), (K2, (W2, H2), 30.0)):
        fr = []
        for k in range(3):
            T = make_se3(np.eye(3), np.array([x0 + 5.0 * k, 2.0 * k, 0.0]))
            d = plane_depth_at(Kc, (w, h), T, 0.3, rng)
            d[40:70, 100 + 3 * k:140 + 3 * k] = 0.0
            fr.append((d, (0.2 + 0.4 * rng.random((h, w))).astype(np.float32), T))
        out.append(fr)
    return out[0], out[1]


@pytest.mark.parametrize("opposite", [None, 2.0])
@pytest.mark.parametrize("backend", ["cpu", "gpu"])
def test_a_volume_switched_to_another_camera_fuses_as_one_made_for_it(backend, opposite):
    """``set_camera``: frames of a second camera fused after the first camera's are fused exactly
    as by a volume made for the second camera (whichever camera it was made for, and with the gap
    guard scaled to the new width); what the first camera fused stays. Also with the channels of
    "seen from opposite sides" (a merge of scans of two calibrations hands the model on)."""
    if backend == "gpu" and compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    first, second = two_camera_frames()

    def run(start_K, start_size, frames_by_camera):
        v = ConfidenceTsdf(start_K, start_size, voxel_mm=2.0, trunc_mm=8.0, depth_min_mm=150.0, depth_max_mm=450.0,
                           backend=backend, back_mm=None if opposite is None else 4.0, opposite_mm=opposite)
        for (Kc, size), frames in frames_by_camera:
            if not np.array_equal(Kc, v.K) or size != v.image_size:
                v.set_camera(Kc, size)
            for d, s, T in frames:
                v.integrate(d, s, T)
        return v

    cam1, cam2 = (K, (W, H)), (K2, (W2, H2))
    a = run(*cam1, [(cam1, first), (cam2, second)])  # made for camera 1, switched to 2
    b = run(*cam2, [(cam1, first), (cam2, second)])  # made for camera 2, switched to 1 and back
    assert a.gap_guard_px == pytest.approx(GUARD_PX_1280 * W2 / 1280.0) and a._step == b._step
    (ka, ca), (kb, cb) = a.download(), b.download()
    assert np.array_equal(ka, kb) and all(np.array_equal(ca[c], cb[c]) for c in ca)
    assert ("dx" in ca) == (opposite is not None)
    # only the second camera's frames: switched before the first frame, or made for camera 2
    c = run(*cam1, [(cam2, second)])
    d = run(*cam2, [(cam2, second)])
    (kc, cc), (kd, cd) = c.download(), d.download()
    assert np.array_equal(kc, kd) and all(np.array_equal(cc[ch], cd[ch]) for ch in cc)
    # the first camera's surface is still in the model: more of the plane than camera 2 saw
    assert len(ka) > len(kd) and a.n_integrated == 6
    for v in (a, b, c, d):
        v.close()


def test_open3d_model_switched_to_another_camera_fuses_as_one_made_for_it():
    """The same for the Open3D model (:class:`MarkerlessTracker`, the CPU path's mesh model)."""
    first, second = two_camera_frames()
    fp = FusionParams(voxel_mm=2.0, depth_min_mm=150.0, depth_max_mm=450.0, model_backend="open3d")

    def mesh(start, frames_by_camera):
        m = MarkerlessTracker(*start, fp)
        for cam, frames in frames_by_camera:
            m.set_camera(*cam)
            for d, _, T in frames:
                m.integrate(d, None, T)
        V, F, _ = m.extract_mesh()
        m.close()
        return V[np.lexsort(V.T[::-1])], len(F)  # Open3D lists the vertices in no fixed order

    cam1, cam2 = (K, (W, H)), (K2, (W2, H2))
    Va, nfa = mesh(cam1, [(cam1, first), (cam2, second)])
    Vb, nfb = mesh(cam2, [(cam1, first), (cam2, second)])
    assert len(Va) > 1000 and np.array_equal(Va, Vb) and nfa == nfb
    Vc, _ = mesh(cam1, [(cam2, second)])
    Vd, _ = mesh(cam2, [(cam2, second)])
    assert np.array_equal(Vc, Vd)
    assert Va[:, 0].min() < Vd[:, 0].min() - 5.0  # camera 1's surface is still there (it reaches further left)


@pytest.mark.parametrize("backend", ["cpu", "gpu"])
def test_gap_guard_keeps_the_fill_out_of_the_mesh(backend):
    """A hole whose first 2 mm every frame fills in: without the guard the mesh reaches into the
    hole; with it (2 px = 3.3 mm here) the mesh stops outside the hole's true edge."""
    if backend == "gpu" and compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    frames = holed_frames(np.random.default_rng(9), fill_mm=2.0)
    reach = {}
    for px in (None, 0.0):
        v = volume(backend, gap_guard_px=px)
        for d, sg, T in frames:
            v.integrate(d, sg, T)
        V, _, _ = v.extract_mesh()
        reach[px] = np.hypot(V[:, 0] - 40.0, V[:, 1]).min()
        assert len(V) > 5000
        v.close()
    assert reach[0.0] < 24.0  # the fill is in the mesh
    assert 25.0 < reach[None] < 29.0  # the hole's true edge is at 25 mm: no fill, and not much of the plane lost


PLATE_MM = 5.0  # a plate between z = Z0 and Z0 + 5 mm, seen square on from both sides


def plate_frames(n: int = 4) -> list:
    """Exact depth of the plate's two faces: ``n`` cameras in front of it (looking along +z, as
    everywhere in this file) and ``n`` behind it, looking back along -z."""
    flip = np.diag([1.0, -1.0, -1.0])
    out = []
    for k in range(n):
        Tf = make_se3(np.eye(3), np.array([4.0 * k, 0.0, 0.0]))
        Tb = make_se3(flip, np.array([4.0 * k, 0.0, 2.0 * Z0 + PLATE_MM]))
        out += [(plane_depth(Tf), Tf), (plane_depth(Tb, z=Z0 + PLATE_MM), Tb)]
    return out


def plate_thickness(vol: ConfidenceTsdf) -> float:
    V = np.asarray(vol.extract_mesh()[0])
    middle = (np.abs(V[:, 0] - 6.0) < 60.0) & (np.abs(V[:, 1]) < 60.0)  # away from the views' borders
    front = V[middle & (V[:, 2] < Z0 + PLATE_MM / 2), 2]
    back = V[middle & (V[:, 2] > Z0 + PLATE_MM / 2), 2]
    assert len(front) > 500 and len(back) > 500
    return float(back.mean() - front.mean())


@pytest.mark.parametrize("backend", ["cpu", "gpu"])
def test_a_short_band_behind_the_surface_keeps_a_thin_plate_thin(backend):
    """A TSDF writes "inside" behind every surface it sees, as far as its truncation (8 mm here).
    Through a 5 mm plate that reaches 3 mm into the air on the far side, where the views from that
    side say "outside": the two average to "inside", and each face moves out by about 3 mm. With
    ``back_mm=4`` a view counts in full only down to 4 mm behind its surface (with 0.001 beyond), so
    the far side's own views decide there and the plate keeps its thickness. (What is left, 0.4 mm,
    is the voxel next to the back face averaging the two sides' distances.)"""
    if backend == "gpu" and compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    read = {}
    for back in (None, 4.0):
        v = volume(backend, back_mm=back)
        for d, T in plate_frames():
            v.integrate(d, None, T)
        read[back] = plate_thickness(v)
        v.close()
    assert read[None] > 9.0, f"the whole truncation behind the surface: the plate reads {read[None]:.2f} mm"
    assert 4.5 < read[4.0] < 6.0, f"with the short band the 5 mm plate reads {read[4.0]:.2f} mm"


def test_the_short_band_leaves_a_surface_seen_from_one_side_alone():
    """Nothing else looks at the space behind a surface that is seen from one side, so the low
    weight of what lies deep behind it moves no vertex: the band in front is as it was, and the
    voxels next to the surface keep their full weight. (The normals are the TSDF's slope, which
    reaches a voxel further back, to where noisy frames fall on either side of the cut: the sigma's
    curvature term moves by a few thousandths of a mm.)"""
    rng = np.random.default_rng(2)
    frames = [(plane_depth(T, 0.3, rng), np.full((H, W), 0.4, np.float32), T) for T in poses(6, 4.0)]
    got = []
    for back in (None, 4.0):
        v = volume("cpu", back_mm=back)
        for d, s, T in frames:
            v.integrate(d, s, T)
        got.append(v.extract_mesh(with_sigma=True))
        v.close()
    (V0, F0, _, S0), (V1, F1, _, S1) = got
    assert len(V0) > 5000 and len(V0) == len(V1) and len(F0) == len(F1)
    # Open3D hands the vertices out in another order every time: compare them sorted
    o0, o1 = np.lexsort(np.round(V0, 3).T), np.lexsort(np.round(V1, 3).T)
    assert np.abs(V0[o0] - V1[o1]).max() < 1e-4 and np.abs(S0[o0] - S1[o1]).max() < 0.01


def test_gpu_and_numpy_agree_with_the_short_band():
    """The rule measures "behind" at right angles to the surface (the distance along the view times
    the cosine of the ray with the depth map's normal): the plate square on, and a plane at 35 degrees."""
    if compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    for frames in ([(d, None, T) for d, T in plate_frames()], gappy_frames(np.random.default_rng(4))):
        vols = [volume("cpu", back_mm=4.0), volume("gpu", back_mm=4.0)]
        for d, s, T in frames:
            for v in vols:
                v.integrate(d, s, T)
        (kc, c), (kg, g) = vols[0].download(), vols[1].download()
        assert np.array_equal(kc, kg)
        both = (c["nobs"] == g["nobs"]) & (c["nobs"] > 0)
        assert both.sum() > 20000
        low = both & (c["wsum"] < 0.75 * c["nobs"])  # voxels that lie deep behind what most of their views saw
        assert low.sum() > 2000
        for ch in ("tsdf", "wsum", "m2", "snh2", "nlook", "xc", "mxc", "hnear"):
            close = np.abs(c[ch] - g[ch])[both] <= 1e-3 * np.maximum(1.0, np.abs(c[ch][both]))
            assert close.mean() > 0.99, ch
        for v in vols:
            v.close()


def border_frames(rng, n: int = 3, turned: bool = False) -> list:
    """The plane with one-pixel proud strips at the image's border (columns 0, 1 and W - 2, row 1), sigmas that vary
    (some NaN), and a patch left out on purpose (``seen``: the frame as the camera saw it): ``(depth, sigma, T,
    seen)``. ``turned``: every camera turned a little about x and y and moved by no multiple of a voxel, so no frame
    is square to the voxel lattice."""
    out = []
    for k in range(n):
        if turned:
            from scipy.spatial.transform import Rotation

            R = Rotation.from_euler("xy", [0.9 + 0.4 * k, -0.7 - 0.3 * k], degrees=True).as_matrix()
            T = make_se3(R, np.array([1.5 * k + 0.29, -k + 0.43, 0.0]))
        else:
            T = make_se3(np.eye(3), np.array([1.5 * k, -k, 0.0]))
        d = plane_depth(T, 0.2, rng)
        for c in (0, 1, W - 2):
            d[:, c] -= 40.0
        d[1, :] -= 40.0
        s = (0.2 + 0.4 * rng.random(d.shape)).astype(np.float32)
        s[rng.random(d.shape) < 0.01] = np.nan
        seen = d.copy()
        d[80:110, 150:190] = 0.0  # left out on purpose
        out.append((d, s, T, seen))
    return out


# the least number of voxels the footprint read changes on the processor, per scene (ENGINE_PLAN SR1b); the graphics
# card must change the same ones. About 80 % of what the processor gives with the turned poses (2508 / 3853 / 2696 /
# 0 / 6841).
FOOTPRINT_CHANGED_FLOOR = {"features": 2000, "features-sigma": 3080, "gappy": 2150, "plate": 0, "border": 5470}


def test_gpu_and_numpy_agree_with_the_footprint():
    """The footprint read (ENGINE_PLAN SR1b, ``footprint=True``): the kernel picks the same pixel as numpy and reads
    everything from it (depth, sigma, the distance to missing depth, the gap guard, the four neighbours of the
    normal, the look's pixel). Scenes: strips, a slot and a step narrower than the brick step, holes and depth out
    of range (``feature_depth``; with sigmas too, and at 4 mm voxels on an odd image size); the plane at 35 degrees
    with gaps and sigmas; the plate seen from both sides with the band behind the surface and the second mean; and
    strips at the image's border with sigmas and depth left out on purpose (``seen``).

    Besides the whole volume (as the other both-paths tests), the voxels the footprint read CHANGES on the processor
    (where its run differs from the run without it) are compared one by one: there the graphics card must give the
    same ``nobs`` and ``luv`` exactly and ``tsdf`` to this file's tolerance (1e-3 relative, at least 1e-3 mm), so a
    kernel that picks other pixels cannot pass. A voxel whose centre rounds to the neighbouring pixel in float32 (the
    same 0.1 % the whole-volume comparisons allow) may differ: at most 0.5 % of the changed voxels.

    No frame is square to the voxel lattice (each camera is turned a little about two axes and moved by no multiple of
    a voxel): square on, whole rows of voxel edges project exactly onto pixel boundaries (7e-15 px off in float64)
    and the card's float32 rounds some to the other side; measured on the card, 63 voxels in the three square frames
    (47 in the features scene's, 2263 changed) and 0 in every turned one, all 63 with a window edge or the centre
    within 1e-3 px of a pixel boundary. What a square frame does is pinned by
    ``test_a_frame_square_to_the_voxel_lattice_differs_only_on_knife_edges``."""
    if compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    from scipy.spatial.transform import Rotation

    rng = np.random.default_rng(9)
    # the first camera turned by 1.3 degrees (x) and -0.65 (y) and moved by no multiple of a voxel: none is square
    feat = [make_se3(Rotation.from_euler("xy", [ang, -0.5 * ang], degrees=True).as_matrix(), np.asarray(t, float))
            for ang, t in ((1.3, (0.37, 0.61, 0.0)), (15.0, (2.0, 1.0, 0.0)), (-25.0, (4.0, 2.0, 0.0)))]
    cases = [("features", {}, (W, H), 2.0), ("features-sigma", {"back_mm": 4.0, "opposite_mm": 2.0}, (322, 203), 4.0),
             ("gappy", {}, (W, H), 2.0), ("plate", {"back_mm": 4.0, "opposite_mm": 2.0}, (W, H), 2.0),
             ("border", {}, (W, H), 2.0)]
    for scene, kw, size, vox in cases:
        w, h = size
        Ks = np.array([[FX, 0.0, (w - 1) / 2], [0.0, FX, (h - 1) / 2], [0.0, 0.0, 1.0]])
        trunc = 2.0 * vox if scene.startswith("features") else 8.0

        def make(backend: str, fp: bool) -> ConfidenceTsdf:
            return ConfidenceTsdf(Ks, size, voxel_mm=vox, trunc_mm=trunc, depth_min_mm=150.0, depth_max_mm=450.0,
                                  backend=backend, footprint=fp, **kw)

        vols = [make("cpu", True), make("gpu", True), make("gpu", False), make("cpu", False)]
        assert vols[1].backend == "gpu" and vols[1].footprint and not vols[2].footprint
        if scene.startswith("features"):
            frames = []
            for T in feat:
                d = feature_depth(vols[0], T, rng)
                s = (0.2 + 0.4 * rng.random(d.shape)).astype(np.float32) if scene == "features-sigma" else None
                frames.append((d, s, T, None))
        elif scene == "gappy":
            frames = [(d, s, T, None) for d, s, T in gappy_frames(np.random.default_rng(4))]
        elif scene == "plate":
            frames = [(d, None, T, None) for d, T in plate_frames()]
        else:
            frames = border_frames(rng, turned=True)
        for d, s, T, seen in frames:
            for v in vols:
                v.integrate(d, s, T, seen=seen)
        (kc, c), (kg, g), (ko, o), (kc0, c0) = (v.download() for v in vols)
        assert np.array_equal(kc, kg) and np.array_equal(kc, kc0), scene
        both = (c["nobs"] == g["nobs"]) & (c["nobs"] > 0)
        assert (c["nobs"] == g["nobs"]).mean() > 0.999, scene
        assert both.sum() > 5000, scene
        for ch in c:
            if ch == "luv":
                continue
            close = np.abs(c[ch] - g[ch])[both] <= 1e-3 * np.maximum(1.0, np.abs(c[ch][both]))
            assert close.mean() > 0.99, (scene, ch)
        # the voxels the footprint read changes on the processor: the graphics card changes them the same way
        changed = (c["nobs"] != c0["nobs"]) | (c["tsdf"] != c0["tsdf"]) | (c["luv"] != c0["luv"])
        n = int(changed.sum())
        assert n >= FOOTPRINT_CHANGED_FLOOR[scene], (scene, n)
        if n:
            same = ((c["nobs"] == g["nobs"]) & (c["luv"] == g["luv"])
                    & (np.abs(c["tsdf"] - g["tsdf"]) <= 1e-3 * np.maximum(1.0, np.abs(c["tsdf"]))))[changed]
            assert (~same).sum() <= max(1, int(0.005 * n)), (scene, n, int((~same).sum()))
            # and without the footprint the graphics card does not change them (it is the switch that does)
            assert (g["nobs"] != o["nobs"])[changed].any() or (g["tsdf"] != o["tsdf"])[changed].any(), scene
        for v in vols:
            v.close()


def test_a_frame_square_to_the_voxel_lattice_differs_only_on_knife_edges():
    """The footprint read on a frame square to the voxel lattice (the camera at identity, the features scene at 2 mm
    voxels): whole rows of voxel edges then project exactly onto pixel boundaries, and the graphics card's float32
    rounds some of them to the other side of the processor's. Measured on the card: 47 of the 2263 voxels the
    footprint changes (2.1 %) differ, every one with an edge of its window (``u -+ hu``, ``v -+ hv``) or its centre
    (``u + 0.5``, ``v + 0.5``) no more than 1.1e-14 px from an integer in float64. Pinned: at most 3 % differ, and each one
    lies within 1e-3 px of such a boundary (a real scan is never square to the lattice; the turned frames of
    ``test_gpu_and_numpy_agree_with_the_footprint`` give 0)."""
    if compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    vox = 2.0

    def make(backend: str, fp: bool) -> ConfidenceTsdf:
        return ConfidenceTsdf(K, (W, H), voxel_mm=vox, trunc_mm=2.0 * vox, depth_min_mm=150.0, depth_max_mm=450.0,
                              backend=backend, footprint=fp)

    vols = [make("cpu", True), make("gpu", True), make("cpu", False)]
    assert vols[1].backend == "gpu" and vols[1].footprint
    T = np.eye(4)
    d = feature_depth(vols[0], T, np.random.default_rng(9))
    for v in vols:
        v.integrate(d, None, T)
    (kc, c), (kg, g), (k0, c0) = (v.download() for v in vols)
    for v in vols:
        v.close()
    assert np.array_equal(kc, kg) and np.array_equal(kc, k0)
    changed = (c["nobs"] != c0["nobs"]) | (c["tsdf"] != c0["tsdf"]) | (c["luv"] != c0["luv"])
    n = int(changed.sum())
    assert n >= 1810, n  # about 80 % of the 2263 measured
    same = ((c["nobs"] == g["nobs"]) & (c["luv"] == g["luv"])
            & (np.abs(c["tsdf"] - g["tsdf"]) <= 1e-3 * np.maximum(1.0, np.abs(c["tsdf"]))))
    differ = changed & ~same
    m = int(differ.sum())
    assert m <= 0.03 * n, (n, m)
    # each differing voxel, in float64 (the camera at identity: camera = world): its window's edges and its centre
    idx = np.argwhere(differ)  # (brick, z, y, x): voxel l = z * 64 + y * 8 + x
    P = (kc[idx[:, 0]].astype(np.float64) * 8 + idx[:, [3, 2, 1]]) * vox  # 8: BRICK
    u = FX * P[:, 0] / P[:, 2] + K[0, 2]
    v = FX * P[:, 1] / P[:, 2] + K[1, 2]
    hw = 0.5 * vox * FX / P[:, 2]
    edges = np.stack([u - hw, u + hw, v - hw, v + hw, u + 0.5, v + 0.5], axis=1)
    near = np.abs(edges - np.round(edges)).min(axis=1)
    assert (near < 1e-3).all(), np.round(near[near >= 1e-3], 4)


def test_the_short_band_must_be_positive():
    with pytest.raises(ValueError, match="back_mm"):
        volume("cpu", back_mm=0.0)
    assert volume("cpu").back_mm is None and volume("cpu", back_mm=4.0).back_mm == 4.0


def test_scatter_is_measured_along_the_normal_and_gaps_are_counted():
    """On a plane seen at an angle the scatter kept for the sigma is that of the distance along the
    normal: the camera-z scatter times the cosine of the ray with the normal, voxel by voxel. And the
    voxels next to a gap in the depth know it: all of their observations were next to a pixel without
    depth."""
    from scipy.spatial.transform import Rotation

    rng = np.random.default_rng(6)
    R = Rotation.from_euler("y", 35.0, degrees=True).as_matrix()
    v = volume("cpu", gap_guard_px=0.0)  # without the gap guard, which would not fuse what is counted here
    Ts = [make_se3(R, np.array([-180.0 + 6.0 * k, 0.0, 30.0])) for k in range(10)]
    vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
    for T in Ts:
        d = plane_depth(T, 0.1, rng)
        ray = np.stack([(us - K[0, 2]) / FX, (vs - K[1, 2]) / FX, np.ones_like(us)], axis=-1) @ T[:3, :3].T
        X = T[:3, 3] + ray * d[..., None]
        d[np.abs(X[..., 0] - 30.0) < 12.0] = 0.0  # a strip of the plane gives no depth, in every frame
        # sigmas as the matcher gives them: 0.5 mm, times its factor next to missing depth
        g2 = v._gap2(np.where((d >= 150.0) & (d <= 450.0), d, 0.0).astype(np.float32))
        v.integrate(d, (0.5 * (1.0 + v.hole_amp * np.exp(-g2 / v.hole_r_px ** 2))).astype(np.float32), T)
    keys, ch = v.download()
    P = (keys[:, None, None, None, :] * 8 + np.stack(np.meshgrid(np.arange(8), np.arange(8), np.arange(8),
                                                               indexing="ij"), axis=-1)[None, ..., ::-1]) * v.voxel_mm
    x = P[..., 0]
    to_cam = P - 0.5 * (Ts[4][:3, 3] + Ts[5][:3, 3])
    cos_true = np.abs(to_cam[..., 2]) / np.linalg.norm(to_cam, axis=-1)
    surf = (ch["nobs"] >= 8) & (np.abs(ch["tsdf"]) < 2.0) & (np.abs(x - 30.0) > 40.0)
    ratio = np.sqrt(ch["mxc"][surf] / ch["m2"][surf])
    assert surf.sum() > 5000 and np.percentile(cos_true[surf], 5) < 0.65 < 0.9 < np.percentile(cos_true[surf], 95)
    assert np.median(np.abs(ratio - cos_true[surf])) < 0.03 and np.percentile(np.abs(ratio - cos_true[surf]), 95) < 0.1
    share = ch["hnear"] / np.maximum(ch["nobs"], 1.0)
    far = (ch["nobs"] >= 8) & (x < -10.0)  # well away from the strip, and from the far end of the depth range
    # on the surface, within 1 mm of the strip's edge (1.5 px, the model's "next to" here, are about 3 mm)
    near = (ch["nobs"] >= 3) & (np.abs(ch["tsdf"]) < 1.5) & (np.abs(np.abs(x - 30.0) - 12.0) < 1.0)
    assert far.sum() > 1000 and near.sum() > 100
    assert np.all(share[far] == 0.0) and np.median(share[near]) == 1.0
    Pt, _, S = v.extract_points(with_sigma=True)
    # the surface ends 1 to 2 mm before the strip; its last 2 mm are rated mostly by the gap term, and away
    # from the strip the factor is out of the sigmas again: no scatter beyond the prediction
    edge = np.abs(np.abs(Pt[:, 0] - 30.0) - 12.0) < 3.0
    assert edge.sum() > 200 and np.median(S[edge]) > 0.5 * A_GAP and np.percentile(S[Pt[:, 0] < -10.0], 95) < 0.2


def test_gpu_brick_search_finds_the_cpu_bricks():
    """The GPU's brick search gives the numpy search's bricks, in the same order; beyond its key
    range (512 bricks from the first camera) the volume searches on the CPU and still fuses."""
    if compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    from scipy.spatial.transform import Rotation

    v = volume("gpu")
    rng = np.random.default_rng(2)
    for k, ang in enumerate((0.0, 12.0, -20.0, 35.0)):
        T = make_se3(Rotation.from_euler("xy", [ang, 0.5 * ang], degrees=True).as_matrix(), np.array([3.0 * k, -2.0 * k, 0.0]))
        d = plane_depth(T, 0.3, rng)
        d[40:60, 100:140] = np.nan  # holes and out-of-range depth are skipped like on the CPU
        d[150:, :30] = 900.0
        hold = v._upload_images(np.ascontiguousarray(d), None)
        gpu = v._frame_bricks_gpu(v._img_bufs[1], T, d.shape)
        v.queue.finish()
        del hold
        assert gpu is not None and len(gpu) > 50
        assert np.array_equal(gpu, v._frame_bricks(d, T)), ang
        v.integrate(d, None, T)
    # the block search (SR1) on features narrower than the step, on and off, also where the blocks run past the
    # image (322 x 203 at a step of 4)
    from ohs.track import recon_tsdf as RT

    span0 = RT.BLOCK_SPAN
    try:
        for size, vox in (((W, H), 2.0), ((322, 203), 4.0)):
            for on, span in ((True, span0), (False, span0), (True, -1.0)):  # -1: every block
                RT.BLOCK_SPAN = span
                vf = feature_volume("gpu", size, vox, on)
                for k, ang in enumerate((0.0, 15.0)):
                    T = make_se3(Rotation.from_euler("xy", [ang, -0.5 * ang], degrees=True).as_matrix(),
                                 np.array([2.0 * k, 1.0 * k, 0.0]))
                    d = feature_depth(vf, T, rng)
                    hold = vf._upload_images(np.ascontiguousarray(d), None)
                    gpu = vf._frame_bricks_gpu(vf._img_bufs[1], T, d.shape)
                    vf.queue.finish()
                    del hold
                    assert gpu is not None and len(gpu) > 50
                    assert np.array_equal(gpu, vf._frame_bricks(d, T)), (size, on, span, ang)
                vf.close()
    finally:
        RT.BLOCK_SPAN = span0
    far = make_se3(np.eye(3), np.array([0.0, 0.0, -2.0 * 512 * 8 * v.voxel_mm]))  # 2 x the key range behind
    d = plane_depth(far)
    d[:] = 300.0
    n0 = v.n_bricks
    v.integrate(d, None, far)
    assert v.n_bricks > n0  # fused, through the CPU search


# --------------------------------------------------------------------------- the block search (ENGINE_PLAN SR1)
def feature_volume(backend: str, size=(W, H), voxel_mm: float = 2.0, block_search: bool = True) -> ConfidenceTsdf:
    w, h = size
    Ks = np.array([[FX, 0.0, (w - 1) / 2], [0.0, FX, (h - 1) / 2], [0.0, 0.0, 1.0]])
    return ConfidenceTsdf(Ks, size, voxel_mm=voxel_mm, trunc_mm=2.0 * voxel_mm, depth_min_mm=150.0,
                          depth_max_mm=450.0, backend=backend, block_search=block_search)


def feature_depth(v: ConfidenceTsdf, T: np.ndarray, rng=None) -> np.ndarray:
    """A plane (noisy with ``rng``) with features between the sampled pixels (``v._step``): a proud strip one
    pixel wide, a recessed slot, a depth step, ties (a flat patch), blocks whose sample has no depth but whose
    other pixels stand proud, holes and depth out of range."""
    w, h = v.image_size
    s = v._step
    vs, us = np.mgrid[0:h, 0:w].astype(np.float64)
    K_ = v.K
    r = np.stack([(us - K_[0, 2]) / K_[0, 0], (vs - K_[1, 2]) / K_[1, 1], np.ones_like(us)], axis=-1) @ T[:3, :3].T
    d = ((Z0 - T[2, 3]) / r[..., 2]).astype(np.float32)
    if rng is not None:
        d += rng.normal(0.0, 0.3, d.shape).astype(np.float32)
    off = (s // 2 + 1) % s  # a column / row no sample is on
    d[:, 40 + off] -= 45.0  # proud strip
    d[:, 80 + off] += 40.0  # recessed slot
    d[:, w - 60:] += 30.0  # depth step
    d[20:40, 100:140] = 280.0  # flat: ties everywhere
    blk = d[60:80, 160:200]
    blk[:] -= 60.0  # a proud patch ...
    blk[(s // 2 - 60 % s) % s::s, (s // 2 - 160 % s) % s::s] = np.nan  # ... whose sampled pixels have no depth
    d[100:110, 20:30] = np.nan
    d[h - 20:, :20] = 900.0
    return d


def today_frame_bricks(v: ConfidenceTsdf, depth: np.ndarray, T_wc: np.ndarray) -> np.ndarray:
    """``ConfidenceTsdf._frame_bricks`` as it was before the block search (a copy): what the search off must give."""
    from ohs.track.recon_tsdf import BRICK, _decode, _encode

    h, w = depth.shape
    s = v._step
    K_ = v.K
    vs, us = np.mgrid[s // 2:h:s, s // 2:w:s].astype(np.float64)
    y = (vs - K_[1, 2]) / K_[1, 1]
    x = (us - K_[0, 2] - K_[0, 1] * y) / K_[0, 0]
    rays = np.stack([x, y, np.ones_like(x)], axis=-1).astype(np.float32)
    z = depth[s // 2::s, s // 2::s]
    ok = (z >= v.depth_min_mm) & (z <= v.depth_max_mm)
    if not ok.any():
        return np.zeros((0, 3), dtype=np.int64)
    inv = np.float32(1.0 / (BRICK * v.voxel_mm))
    R = (T_wc[:3, :3] * inv).astype(np.float32)
    D = rays @ R.T
    zz = np.where(ok, z, np.float32(0.0)).astype(np.float32)
    P0 = D * zz[..., None] + (T_wc[:3, 3] * inv).astype(np.float32)
    tr = np.float32(v.trunc_mm)
    parts = []
    for off in (-tr, np.float32(0.0), tr):
        enc = _encode(np.floor(P0 + off * D).reshape(-1, 3).astype(np.int64)).reshape(z.shape)
        dup = np.zeros(z.shape, dtype=bool)
        dup[:, 1:] = (enc[:, 1:] == enc[:, :-1]) & ok[:, :-1]
        dup[1:, :] |= (enc[1:, :] == enc[:-1, :]) & ok[:-1, :]
        parts.append(enc[ok & ~dup])
    return _decode(np.unique(np.concatenate(parts)))


def reference_block_bricks(v: ConfidenceTsdf, depth: np.ndarray, T_wc: np.ndarray) -> np.ndarray:
    """The block search written plainly, as the kernel does it: today's bricks, and per block (rows from
    ``j * step``, columns from ``i * step``, inside the image) whose sample has no depth or whose valid depths
    span more than ``BLOCK_SPAN`` times the truncation, the first nearest and the first farthest valid pixel in
    row-major order, each ray at d - trunc, d, d + trunc."""
    from ohs.track.recon_tsdf import BLOCK_SPAN, BRICK, _decode, _encode

    h, w = depth.shape
    s = v._step
    gh, gw = len(range(s // 2, h, s)), len(range(s // 2, w, s))
    inf = np.float32(np.inf)
    zlo, zhi = np.full((gh, gw), inf, np.float32), np.full((gh, gw), -inf, np.float32)
    klo, khi = np.full((gh, gw), -1), np.full((gh, gw), -1)
    jj, ii = np.mgrid[0:gh, 0:gw]
    for k in range(s * s):  # row-major in the block; strictly nearer / farther: the first one on a tie
        yy, xx = jj * s + k // s, ii * s + k % s
        inside = (yy < h) & (xx < w)
        dk = np.full((gh, gw), np.nan, np.float32)
        dk[inside] = depth[yy[inside], xx[inside]]
        okk = (dk >= v.depth_min_mm) & (dk <= v.depth_max_mm)
        a = okk & (dk < zlo)
        zlo[a], klo[a] = dk[a], k
        b = okk & (dk > zhi)
        zhi[b], khi[b] = dk[b], k
    zs = depth[s // 2::s, s // 2::s]
    sample_ok = (zs >= v.depth_min_mm) & (zs <= v.depth_max_mm)
    with np.errstate(invalid="ignore"):
        take = (klo >= 0) & (~sample_ok | ((zhi - zlo) > np.float32(BLOCK_SPAN * v.trunc_mm)))
    pts = []
    for kk, zk in ((klo, zlo), (khi, zhi)):
        m = take
        pts.append(((ii * s + kk % s)[m], (jj * s + kk // s)[m], zk[m]))
    u = np.concatenate([p[0] for p in pts]).astype(np.float64)
    vv = np.concatenate([p[1] for p in pts]).astype(np.float64)
    z = np.concatenate([p[2] for p in pts]).astype(np.float32)
    y = (vv - v.K[1, 2]) / v.K[1, 1]
    x = (u - v.K[0, 2] - v.K[0, 1] * y) / v.K[0, 0]
    inv = np.float32(1.0 / (BRICK * v.voxel_mm))
    R = (T_wc[:3, :3] * inv).astype(np.float32)
    D = np.stack([x, y, np.ones_like(x)], axis=-1).astype(np.float32) @ R.T
    P = D * z[:, None] + (T_wc[:3, 3] * inv).astype(np.float32)
    tr = np.float32(v.trunc_mm)
    enc = [_encode(np.floor(P + off * D).astype(np.int64)) for off in (-tr, np.float32(0.0), tr)]
    enc.append(_encode(today_frame_bricks(v, depth, T_wc)))
    return _decode(np.unique(np.concatenate(enc)))


def test_the_block_search_is_off_by_default_and_the_search_is_the_old_one():
    """The block search stays off unless asked for (ENGINE_PLAN SR1: a feature narrower than a voxel can be lost
    with it): the default model's brick list is, bit for bit, the old search's."""
    from ohs.track import recon_tsdf as RT

    assert RT.BLOCK_SEARCH is False
    v = ConfidenceTsdf(K, (W, H), voxel_mm=2.0, trunc_mm=4.0, depth_min_mm=150.0, depth_max_mm=450.0, backend="cpu")
    assert v.block_search is False
    rng = np.random.default_rng(7)
    for ang in (0.0, 20.0):
        T = make_se3(np.eye(3), np.array([ang / 10.0, 0.0, 0.0]))
        d = feature_depth(v, T, rng)
        b = v._frame_bricks(d, T)
        assert len(b) > 50 and np.array_equal(b, today_frame_bricks(v, d, T)), ang


@pytest.mark.parametrize("span", [None, -1.0])
@pytest.mark.parametrize("size,voxel_mm", [((W, H), 2.0), ((322, 203), 4.0)])
def test_the_block_search_finds_each_blocks_nearest_and_farthest(size, voxel_mm, span, monkeypatch):
    """The numpy brick search with the block search on gives the plain reference's bricks (a strip and a slot
    between the samples, a depth step, ties, blocks whose sample has no depth; the span as it is, and every
    block); off, exactly the bricks of the search before it. On, it has every brick of the search off, and
    those of the features too."""
    from scipy.spatial.transform import Rotation

    from ohs.track import recon_tsdf as RT
    from ohs.track.recon_tsdf import _encode

    if span is not None:
        monkeypatch.setattr(RT, "BLOCK_SPAN", span)

    on, off = feature_volume("cpu", size, voxel_mm, True), feature_volume("cpu", size, voxel_mm, False)
    assert on._step == (2 if voxel_mm == 2.0 else 4)
    rng = np.random.default_rng(5)
    for k, ang in enumerate((0.0, 10.0, -25.0)):
        T = make_se3(Rotation.from_euler("xy", [ang, 0.5 * ang], degrees=True).as_matrix(), np.array([3.0 * k, -k, 0.0]))
        for noisy in (None, rng):
            d = feature_depth(on, T, noisy)
            b_on, b_off = on._frame_bricks(d, T), off._frame_bricks(d, T)
            assert np.array_equal(b_off, today_frame_bricks(off, d, T)), (ang, noisy)
            assert np.array_equal(b_on, reference_block_bricks(on, d, T)), (ang, noisy)
            assert np.isin(_encode(b_off), _encode(b_on)).all() and len(b_on) > len(b_off)
    plain = plane_depth(make_se3(np.eye(3), np.zeros(3)))[:size[1], :size[0]] if size == (W, H) else None
    if plain is not None:  # a frame with no sample's depth at all still gets the bricks of its other pixels
        s = on._step
        plain[s // 2::s, s // 2::s] = np.nan
        T0 = make_se3(np.eye(3), np.zeros(3))
        assert len(off._frame_bricks(plain, T0)) == 0 and len(on._frame_bricks(plain, T0)) > 50


def test_gpu_integration_needs_no_wait_after_a_frame():
    """Nothing has to be waited for after ``integrate``: the volume equals, bit for bit, the one that
    waits for the device after every frame; the caller's arrays are its own again once the call
    returns; and the pool can grow, and ``reset`` and ``close`` work, straight after a frame."""
    if compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    rng = np.random.default_rng(3)
    # four frames side by side, then three over fresh ground (so the small pool has to grow there)
    Ts = poses(4, 5.0) + [make_se3(np.eye(3), np.array([600.0 + 5.0 * k, 0.0, 0.0])) for k in range(3)]
    frames = [(plane_depth(T, 0.3, rng), np.full((H, W), 0.4, np.float32), T) for T in Ts]

    def small() -> ConfidenceTsdf:
        return ConfidenceTsdf(K, (W, H), voxel_mm=2.0, trunc_mm=8.0, depth_min_mm=150.0, depth_max_mm=450.0,
                              backend="gpu", initial_bricks=64)

    waited, free = small(), small()
    caps = []
    for d, s, T in frames:
        waited.integrate(d, s, T)
        waited.queue.finish()
        d2, s2 = d.copy(), s.copy()
        free.integrate(d2, s2, T)
        d2[:] = 0.0
        s2[:] = 50.0
        caps.append(free.capacity)
    assert caps[-1] > caps[3]  # the pool grew straight after a frame
    (kw, cw), (kf, cf) = waited.download(), free.download()
    assert len(kw) > 500 and np.array_equal(kw, kf)
    for ch in cw:
        assert cw[ch].tobytes() == cf[ch].tobytes(), ch
    d, s, T = frames[0]
    free.integrate(d, s, T)
    free.reset()
    assert free.n_bricks == 0 and free.n_integrated == 0
    one = small()
    for v in (free, one):
        v.integrate(d, s, T)
    one.queue.finish()
    (kf, cf), (k1, c1) = free.download(), one.download()
    assert np.array_equal(kf, k1)
    for ch in c1:
        assert cf[ch].tobytes() == c1[ch].tobytes(), ch
    free.integrate(d, s, T)
    free.close()
    waited.close()
    one.close()


@pytest.mark.slow
def test_sigma_counts_independent_looks_only():
    rng = np.random.default_rng(2)
    noise = 0.5
    sig = np.full((H, W), noise, np.float32)
    # a scanner that stands still: 10 frames are one look, the sigma stays that of one frame
    still = volume("cpu")
    for T in poses(10, 0.0):
        still.integrate(plane_depth(T, noise, rng), sig, T)
    _, ch = still.download()
    seen = ch["nobs"] >= 10
    assert np.all(ch["nlook"][seen] == 1)
    # the fused noise term: the model's share (C_NOISE) of one frame's scatter, not that over sqrt(10);
    # and 30 more frames from the same place do not lower it
    _, _, S = still.extract_points(with_sigma=True)
    assert 0.8 * C_NOISE * noise < np.median(S) < 1.2 * C_NOISE * noise
    for T in poses(30, 0.0):
        still.integrate(plane_depth(T, noise, rng), sig, T)
    _, _, S40 = still.extract_points(with_sigma=True)
    assert 0.9 * np.median(S) < np.median(S40) < 1.2 * C_NOISE * noise
    # one that moves 6 mm (3.6 px > the 2.5 px dot spacing at 320 px) per frame: a look per frame,
    # and 2 sigma covers the true error of the averaged surface
    moving = volume("cpu")
    for T in poses(10, 6.0):
        moving.integrate(plane_depth(T, noise, rng), sig, T)
    _, ch = moving.download()
    assert np.median(ch["nlook"][ch["nobs"] >= 8]) >= 7
    V, _, _, S = moving.extract_mesh(with_sigma=True)
    err = np.abs(V[:, 2] - Z0)
    inner = S < 0.3  # where many frames overlap
    assert inner.mean() > 0.3 and np.median(S[inner]) < 0.6 * noise
    assert 0.9 < np.mean(err[inner] < 2 * S[inner]) <= 1.0


def test_voxel_sigma_formula():
    four, zero = np.array([4.0]), np.array([0.0])
    # noise: 4 observations, 2 independent looks, normal-distance scatter 1.0 / 4 = 0.25 mm^2
    s = voxel_sigma(four, m2=zero, nobs=four, nlook=np.array([2.0]), mxc=np.array([1.0]), hnear=zero, snh2=zero)
    assert s[0] == pytest.approx(C_NOISE * np.sqrt(0.25 / 2))
    # half of the observations next to a gap: A_GAP * 0.5, added in quadrature
    s = voxel_sigma(four, m2=zero, nobs=four, nlook=np.array([2.0]), mxc=np.array([1.0]), hnear=np.array([2.0]),
                    snh2=zero)
    assert s[0] == pytest.approx(np.sqrt(C_NOISE ** 2 * 0.125 + (A_GAP * 0.5) ** 2))
    # the gap term is a length: it grows with the voxel size, and is never below the fitted 1 mm
    assert bias_scale(2.0) == 2.0 and bias_scale(1.0) == 1.0 and bias_scale(0.5) == 1.0
    s = voxel_sigma(four, m2=zero, nobs=four, nlook=np.array([2.0]), mxc=np.array([1.0]), hnear=np.array([2.0]),
                    snh2=zero, voxel_mm=2.0)
    assert s[0] == pytest.approx(np.sqrt(C_NOISE ** 2 * 0.125 + (A_GAP * 2.0 * 0.5) ** 2))
    # scatter beyond what the pixels' sigmas predict: observed 16 / 4 = 4, predicted 4 * 4 / 16 = 1
    s = voxel_sigma(four, m2=np.array([16.0]), nobs=four, nlook=four, mxc=zero, hnear=zero, snh2=four)
    assert s[0] == pytest.approx(A_SCATTER * np.sqrt(3.0))
    # scatter below the prediction adds nothing; an unobserved voxel gets 0
    s = voxel_sigma(np.array([4.0, 0.0]), m2=np.array([1.0, 0.0]), nobs=np.array([4.0, 0.0]), nlook=np.array([4.0, 0.0]),
                    mxc=np.array([0.0, 0.0]), hnear=np.array([0.0, 0.0]), snh2=np.array([4.0, 0.0]))
    assert s[0] == 0.0 and s[1] == 0.0


def _grid_mesh(nx: int, ny: int, fold_at: int | None = None) -> tuple:
    """A sheet of nx x ny vertices 1 mm apart (two triangles per cell); with ``fold_at``, bent by 90
    degrees along that column. Vertex normals: of the face they lie in, their mean on the fold."""
    ii, jj = np.meshgrid(np.arange(nx), np.arange(ny), indexing="ij")
    V = np.stack([ii, jj, np.zeros_like(ii)], axis=-1).astype(np.float64)
    N = np.zeros_like(V)
    N[..., 2] = 1.0
    if fold_at is not None:
        right = ii > fold_at
        V[right] = np.stack([np.full(right.sum(), fold_at), jj[right], -(ii[right] - fold_at)], axis=-1)
        N[right] = (1.0, 0.0, 0.0)
        N[ii == fold_at] = (np.sqrt(0.5), 0.0, np.sqrt(0.5))
    idx = (ii * ny + jj)
    a, b, c, d = idx[:-1, :-1].ravel(), idx[1:, :-1].ravel(), idx[1:, 1:].ravel(), idx[:-1, 1:].ravel()
    F = np.concatenate([np.stack([a, b, c], axis=1), np.stack([a, c, d], axis=1)])
    return V.reshape(-1, 3), F, N.reshape(-1, 3), ii.ravel(), jj.ravel()


def test_mesh_sigma_terms_border_and_curvature():
    # a flat sheet: no curvature; on the open border A_BORDER^2, falling off with the distance to it
    V, F, N, ii, jj = _grid_mesh(25, 25)
    t = mesh_sigma_terms(V, F, N)
    d = np.minimum.reduce([ii, jj, 24 - ii, 24 - jj]).astype(np.float64)
    assert np.allclose(t, (A_BORDER * np.exp(-d / BORDER_MM)) ** 2, atol=1e-12)
    t2 = mesh_sigma_terms(V, F, N, voxel_mm=2.0)  # at 2 mm voxels: twice the size, twice the reach
    assert np.allclose(t2, (2 * A_BORDER * np.exp(-d / (2 * BORDER_MM))) ** 2, atol=1e-12)
    # a sheet folded by 90 degrees: compare with the definition, vertex by vertex (sets, no matrices)
    V, F, N, ii, jj = _grid_mesh(25, 25, fold_at=12)
    t = mesh_sigma_terms(V, F, N)
    nb: list[set] = [set() for _ in V]
    for f in F:
        for k in range(3):
            nb[f[k]].update((f[(k + 1) % 3], f[(k + 2) % 3]))
    ring2 = [set().union(*(nb[j] for j in nb[i])) for i in range(len(V))]  # paths of two edges: i itself, 1-ring, 2-ring
    curv = np.zeros(len(V))
    for i, r in enumerate(ring2):
        m = N[sorted(r)].sum(0)
        curv[i] = 1.0 - N[i] @ (m / np.linalg.norm(m))
    c2 = np.array([max(curv[j] for j in r) for r in ring2])
    e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    u, n = np.unique(e, axis=0, return_counts=True)
    bv = np.unique(u[n == 1])
    dist = np.linalg.norm(V[:, None, :] - V[None, bv, :], axis=-1).min(1)
    assert np.allclose(t, A_CURV ** 2 * c2 + (A_BORDER * np.exp(-dist / BORDER_MM)) ** 2, atol=1e-9)
    mid = jj == 12
    assert t[mid & (ii == 12)].min() > 0.05 and t[mid & (np.abs(ii - 12) > 4) & (np.abs(ii - 12) < 8)].max() < 1e-3
    # nothing to do, and a vertex no face uses
    assert mesh_sigma_terms(np.zeros((0, 3)), np.zeros((0, 3), int), np.zeros((0, 3))).shape == (0,)
    V1 = np.vstack([V, [[99.0, 99.0, 99.0]]])
    t1 = mesh_sigma_terms(V1, F, np.vstack([N, [[0.0, 0.0, 1.0]]]))
    assert np.allclose(t1[:-1], t) and t1[-1] == pytest.approx(0.0, abs=1e-12)


def test_mesh_sigma_has_the_border_term():
    """``extract_mesh`` adds the mesh's own terms to the fused sigma: at the rim of the scanned patch
    the vertices are less sure than the points that only carry the fused part."""
    rng = np.random.default_rng(7)
    v = volume("cpu")
    for T in poses(10, 6.0):
        v.integrate(plane_depth(T, 0.2, rng), np.full((H, W), 0.2, np.float32), T)
    V, F, Nrm, S = v.extract_mesh(with_sigma=True)
    P, _, Sp = v.extract_points(with_sigma=True)
    terms = mesh_sigma_terms(V, F, Nrm, voxel_mm=v.voxel_mm)
    rim = terms > (0.9 * A_BORDER * bias_scale(v.voxel_mm)) ** 2
    assert rim.sum() > 100 and np.all(S[rim] >= 0.9 * A_BORDER * bias_scale(v.voxel_mm))
    assert np.all(S >= np.sqrt(terms) - 1e-6) and np.median(S) < 2.0 * np.median(Sp) + 0.05


def test_mesh_sigma_round_trips_through_ply(tmp_path):
    V = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0]])
    F = np.array([[0, 1, 2]])
    q = np.array([0.05, 0.2, 7.5], np.float32)
    save_mesh(tmp_path / "m.ply", V, F, quality=q)
    d = load_ply(tmp_path / "m.ply")
    assert np.allclose(d["quality"], q) and np.allclose(d["vertices"], V) and d["faces"].tolist() == [[0, 1, 2]]
    save_mesh(tmp_path / "plain.ply", V, F)
    assert load_ply(tmp_path / "plain.ply")["quality"] is None
    with pytest.raises(ValueError):
        save_mesh(tmp_path / "bad.ply", V, F, quality=q[:2])
