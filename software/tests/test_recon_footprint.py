"""A voxel reads the pixels of its own footprint, not only the one its centre projects to (ENGINE_PLAN SR1b).

In fusion every voxel took the depth of the one pixel its centre projects to. A feature narrower than a voxel (a
strip, a wall seen edge-on) is then fused as empty space in every frame where that pixel lands on what is behind
it. With ``footprint=True`` (``FOOTPRINT``, off by default) a voxel whose centre pixel would carve it as empty space,
or has no depth, reads instead the nearest pixel of its footprint (the pixels whose centre lies within half a voxel
of its centre's projection, at most ``FOOTPRINT_PX`` from the centre pixel) whose truncation band holds the voxel and
that has a carving pixel on either side along its row or its column: a proud feature narrower than the footprint.
An edge or a slot has carving pixels on one side only, so neither grows (measured: reading every footprint pixel, or
any whose band holds the voxel, grew free edges by 0.4 mm, closed slots by a voxel and read strips 0.5 mm wider).

* A voxel whose centre pixel sees the background while a footprint pixel sees a strip at the voxel is not carved.
* Off by default, and then every channel is, bit for bit, what the integration before it wrote (a reference copy).
* What it costs: a plane at 45 degrees, a plate's free edge and a slot do not move (measured: not at all); a
  0.5 mm plate and standing walls of 1 and 2 mm do not read thicker (the scorecard's alarm: 0.05 mm) or thinner.
"""
from __future__ import annotations

import numpy as np
import pytest

from ohs.geometry import make_se3
from ohs.track import recon_tsdf as RT
from ohs.track.recon_tsdf import BACK_VOXELS, BACK_WEIGHT, BRICK, NVOX, OPPOSITE_VOXELS, ConfidenceTsdf, pixel_weights


# --------------------------------------------------------------------------- a strip beside the centre pixel
SW, SH, SFX = 160, 120, 720.0
SK = np.array([[SFX, 0.0, 80.0], [0.0, SFX, 60.0], [0.0, 0.0, 1.0]])
STRIP_U = 78  # the strip's one column (x = -0.69 mm at 250 mm); voxel x = -1 projects to column 77 near 250 mm


def strip_frame(background: bool) -> np.ndarray:
    d = np.full((SH, SW), 300.0 if background else np.nan, np.float32)
    d[:, STRIP_U] = 250.0
    return d


def voxel_channels(v: ConfidenceTsdf, xyz: tuple[int, int, int]) -> dict:
    """The channels of the voxel at world (x, y, z) (in voxels)."""
    keys, ch = v.download()
    b = np.asarray(xyz) // BRICK
    i = np.flatnonzero((keys == b).all(axis=1))
    assert len(i) == 1, xyz
    lx, ly, lz = np.asarray(xyz) - b * BRICK
    return {c: float(a[i[0], lz, ly, lx]) for c, a in ch.items()}


@pytest.mark.parametrize("background", [True, False])
def test_a_voxel_whose_centre_pixel_misses_a_strip_is_not_carved(background):
    """A strip one pixel wide (0.35 mm at 250 mm) 50 mm proud of a plane, or over no depth at all. The voxel at
    x = -1, 1 mm behind the strip's top, projects to column 77.1, beside the strip (78), but its footprint (1.43 px
    either way at 1 mm and 251 mm: columns 76 to 78) holds the strip. Before: the centre pixel sees the plane 49 mm
    behind, and the voxel is carved as empty space (the truncation, 4 mm); over no depth it gets no observation. With
    the footprint: it reads the strip (the plane, or no depth, on either side of it), 1 mm in front of it. A voxel one
    column over, whose footprint does not reach the strip, is as before."""
    T = np.eye(4)
    got = {}
    for fp in (False, True):
        v = ConfidenceTsdf(SK, (SW, SH), backend="cpu", footprint=fp, gap_guard_px=None if background else 0.0)
        assert v._step == 1 and v.voxel_mm == 1.0 and v.trunc_mm == 4.0
        v.integrate(strip_frame(background), None, T)
        got[fp] = (voxel_channels(v, (-1, 0, 251)), voxel_channels(v, (-2, 0, 251)))
    (off0, off1), (on0, on1) = got[False], got[True]
    if background:
        assert off0["nobs"] == 1 and off0["tsdf"] == 4.0  # today: carved
    else:
        assert off0["nobs"] == 0  # today: never seen
    assert on0["nobs"] == 1 and on0["tsdf"] == -1.0, on0  # the strip's top is 1 mm in front of the voxel
    assert on1 == off1  # beyond the footprint: as before


# --------------------------------------------------------------------------- off by default: the old integration
def today_integrate_cpu(self, slots, keys, depth, wmap, sigma_mm, R_cw, t_cw, seen=None) -> None:
    """``ConfidenceTsdf._integrate_cpu`` as it was before the footprint read (a copy): what the switch off must give."""
    h, w = depth.shape
    gd = depth if seen is None else seen
    g2 = self._gap2(gd).ravel()
    guard = self._guard_mask(gd, sigma_mm)
    gg = self._gap2(np.where(guard, np.float32(0.0), gd)).ravel() if guard.any() else g2
    guard = guard.ravel()
    cmap = self._cos_map(depth).ravel()
    if sigma_mm is None:
        _, vmap = pixel_weights(depth, None, self.trunc_mm)
    else:
        sg = np.asarray(sigma_mm, dtype=np.float32)
        f = np.float32(1.0) + np.float32(self.hole_amp) * np.exp(-g2 / np.float32(self.hole_r_px ** 2))
        with np.errstate(invalid="ignore"):
            snh = np.where(np.isfinite(sg).ravel(), sg.ravel() / f, np.float32(np.inf)).reshape(h, w)
        _, vmap = pixel_weights(depth, snh, self.trunc_mm)
    K = self.K
    P = ((keys.astype(np.int64)[:, None, :] * BRICK + self._local[None]) * self.voxel_mm).reshape(-1, 3)
    Pc = (P @ R_cw.T + t_cw).astype(np.float32)
    z = Pc[:, 2]
    ok = z > 1e-3
    iz = np.float32(1.0) / np.where(ok, z, np.float32(1.0))
    u = np.float32(K[0, 0]) * Pc[:, 0] * iz + np.float32(K[0, 1]) * Pc[:, 1] * iz + np.float32(K[0, 2])
    v = np.float32(K[1, 1]) * Pc[:, 1] * iz + np.float32(K[1, 2])
    ok &= (u >= -0.5) & (u < w - 0.5) & (v >= -0.5) & (v < h - 0.5)
    sel = np.flatnonzero(ok)
    ui = np.minimum(np.floor(u[sel] + 0.5).astype(np.int64), w - 1)
    vi = np.minimum(np.floor(v[sel] + 0.5).astype(np.int64), h - 1)
    pix = vi * w + ui
    d = depth.ravel()[pix]
    sdf = d - z[sel]
    wt = wmap.ravel()[pix]
    if self.back_mm is not None:
        deep = sdf * cmap[pix] < -np.float32(self.back_mm)
        wt = np.where(deep, np.float32(BACK_WEIGHT) * wt, wt).astype(np.float32)
    good = (d > 0) & (d <= self.depth_max_mm) & (sdf >= -self.trunc_mm) & (wt > 0) & ~guard[pix]
    sel, sdf, wt, ui, vi, pix = sel[good], sdf[good], wt[good], ui[good], vi[good], pix[good]
    a = (slots.astype(np.int64)[:, None] * NVOX + np.arange(NVOX)[None]).reshape(-1)[sel]
    b = self._bufs
    x = np.minimum(sdf, np.float32(self.trunc_mm))
    W0, m0 = b["wsum"][a], b["tsdf"][a]
    W1 = W0 + wt
    m1 = m0 + (wt / W1) * (x - m0)
    b["m2"][a] += wt * (x - m0) * (x - m1)
    b["snh2"][a] += wt * wt * vmap.ravel()[pix]
    xn = x * cmap[pix]
    q0 = b["xc"][a]
    q1 = q0 + (wt / W1) * (xn - q0)
    b["mxc"][a] += wt * (xn - q0) * (xn - q1)
    b["xc"][a] = q1
    b["hnear"][a] += (gg[pix] < np.float32(self.gap_near_px ** 2)).astype(np.float32)
    b["tsdf"][a] = m1
    b["wsum"][a] = W1
    b["nobs"][a] += 1.0
    if self.opposite_mm is not None:
        wb = np.where(sdf * cmap[pix] < -np.float32(self.opposite_mm), np.float32(BACK_WEIGHT),
                      np.float32(1.0)).astype(np.float32)
        V1 = b["w2"][a] + wb
        b["t2"][a] += (wb / V1) * (x - b["t2"][a])
        b["w2"][a] = V1
        b["npos"][a] += (sdf >= 0).astype(np.float32)
        sg = np.where(sdf >= 0, 1.0, np.where(wb < 1.0, -1.0, 0.0)).astype(np.float32)
        rc = Pc[sel]
        nc = rc / np.linalg.norm(rc, axis=1, keepdims=True)
        nm = self._normal_map(depth).reshape(-1, 3)[pix]
        has = np.isfinite(nm[:, 0])
        nc[has] = nm[has]
        rw = nc @ R_cw
        for j, c in enumerate(("dx", "dy", "dz")):
            b[c][a] += sg * rw[:, j].astype(np.float32)
    uv = b["luv"][a]
    du = ui.astype(np.float32) - (uv & 0xFFFF).astype(np.float32)
    dv = vi.astype(np.float32) - (uv >> 16).astype(np.float32)
    look = (b["nlook"][a] == 0) | (du * du + dv * dv >= np.float32(self.look_px ** 2))
    al = a[look]
    b["nlook"][al] += 1.0
    b["luv"][al] = (ui[look].astype(np.uint32) | (vi[look].astype(np.uint32) << 16))


def mixed_frames(rng, n: int = 4) -> list:
    """Frames of thin features at 45 degrees and square on, with what every rule of the integration looks at: a
    strip, a plate's edge over the background and over no depth (the gap guard), single pixels without depth, depth
    out of range, sigmas that vary (some NaN), and a part of each frame left out on purpose (``seen``)."""
    from scipy.spatial.transform import Rotation

    out = []
    for k in range(n):
        ang = (0.0, 45.0, -30.0, 15.0)[k % 4]
        T = camera_looking_at(np.array([3.0 * k, -2.0 * k, 275.0]), 250.0, ang, Rotation)
        d = render(T, [STRIP_BOX(0.5), ((-40.0, -40.0, 245.0), (-10.0, 40.0, 247.0)), BASE_BOX], FX_S, SIZE_S)
        d[rng.random(d.shape) < 0.01] = np.nan
        d[5:25, 100:130] = 0.0  # a patch without depth: the gap guard
        d[-10:, :15] = 900.0  # beyond depth_max_mm (model(): 500 mm): out of range
        s = (0.2 + 0.4 * rng.random(d.shape)).astype(np.float32)
        s[rng.random(d.shape) < 0.01] = np.nan
        seen = d.copy()
        d[40:50, 200:230] = 0.0  # left out on purpose: measured as seen
        out.append((d, s, T, seen))
    return out


@pytest.mark.parametrize("kw", [{}, {"back_mm": 2.0, "opposite_mm": 1.0}, {"gap_guard_px": 0.0},
                                {"sigma_guard_mm": 1.0, "back_mm": 2.0}])
def test_the_footprint_is_off_by_default_and_the_integration_is_the_old_one(kw, monkeypatch):
    """Off (the default), every channel of every voxel is, bit for bit, what the integration before the footprint
    read wrote (a copy of it), with sigmas or without, with the band behind the surface and the second mean, the
    gap guard on and off, the guard by the matcher's doubt, and depth left out on purpose. On, it is not."""
    assert RT.FOOTPRINT is False
    assert model(**kw).depth_max_mm < 900.0  # mixed_frames' out-of-range strip is out of range
    rng = np.random.default_rng(11)
    frames = mixed_frames(rng)
    vols = {}
    for name in ("default", "reference", "on"):
        v = model(**kw) if name != "on" else model(footprint=True, **kw)
        if name == "reference":
            monkeypatch.setattr(v, "_integrate_cpu", today_integrate_cpu.__get__(v))
        for d, s, T, seen in frames:
            v.integrate(d, s, T, seen=seen)
            v.integrate(d, None, T)
        vols[name] = v.download()
    assert vols["default"][0].shape[0] > 200
    (k0, c0), (k1, c1), (k2, c2) = vols["default"], vols["reference"], vols["on"]
    assert np.array_equal(k0, k1) and set(c0) == set(c1)
    for ch in c0:
        assert c0[ch].tobytes() == c1[ch].tobytes(), ch
    assert np.array_equal(k0, k2) and not c0["tsdf"].tobytes() == c2["tsdf"].tobytes()
    assert model().footprint is False and model(footprint=True).footprint is True


# --------------------------------------------------------------------------- what it costs: scenes of boxes
FX_S = 713.0  # the scorecard's camera: 1280 px, fx 713
SIZE_S = (320, 240)
BASE_BOX = ((-200.0, -200.0, 300.0), (200.0, 200.0, 310.0))  # a table 50 mm behind the features


def STRIP_BOX(t: float) -> tuple:
    return ((-t / 2, -40.0, 250.0), (t / 2, 40.0, 300.0))


def model(**kw) -> ConfidenceTsdf:
    """The scorecard's camera at 320 x 240 px (the brick search reads every pixel there), 1 mm voxels, trunc 4 mm."""
    w, h = SIZE_S
    Ks = np.array([[FX_S, 0.0, (w - 1) / 2], [0.0, FX_S, (h - 1) / 2], [0.0, 0.0, 1.0]])
    return ConfidenceTsdf(Ks, SIZE_S, backend="cpu", **kw)


def render(T: np.ndarray, boxes: list, fx: float, size: tuple[int, int]) -> np.ndarray:
    """Exact depth (camera z, mm; 0 = nothing) of axis-aligned boxes ``(lo, hi)`` seen from ``T`` (camera to world),
    one ray through each pixel's centre."""
    w, h = size
    vs, us = np.mgrid[0:h, 0:w].astype(np.float64)
    r = np.stack([(us - (w - 1) / 2) / fx, (vs - (h - 1) / 2) / fx, np.ones_like(us)], axis=-1)
    dr = r @ T[:3, :3].T
    dr = np.where(np.abs(dr) < 1e-12, 1e-12, dr)
    o = T[:3, 3]
    best = np.full((h, w), np.inf)
    for lo, hi in boxes:
        t1, t2 = (np.asarray(lo) - o) / dr, (np.asarray(hi) - o) / dr
        tn, tf = np.minimum(t1, t2).max(axis=-1), np.maximum(t1, t2).min(axis=-1)
        hit = (tf >= tn) & (tn > 0) & (tn < best)
        best = np.where(hit, tn, best)
    return np.where(np.isfinite(best), best, 0.0).astype(np.float32)


def camera_looking_at(p: np.ndarray, dist: float, ang_y: float, Rotation=None) -> np.ndarray:
    """A camera ``dist`` mm from ``p``, its axis turned ``ang_y`` degrees about y from +z, looking at ``p``."""
    if Rotation is None:
        from scipy.spatial.transform import Rotation
    R = Rotation.from_euler("y", ang_y, degrees=True).as_matrix()
    return make_se3(R, p - dist * R[:, 2])


def fuse(frames: list, **kw) -> ConfidenceTsdf:
    v = model(**kw)
    for d, T in frames:
        v.integrate(d, None, T)
    return v


def slanted_plane_shift(fp: bool) -> float:
    """A plane (z = 300) seen at 45 degrees from 250 mm, five frames: the median of its vertices' z - 300 in the
    middle of the view (mm; negative: towards the cameras)."""
    frames = []
    for k in range(5):
        T = camera_looking_at(np.array([4.0 * k - 8.0, 0.0, 300.0]), 250.0, 45.0)
        frames.append((render(T, [BASE_BOX], FX_S, SIZE_S), T))
    V = fuse(frames, footprint=fp).extract_mesh()[0]
    mid = (np.abs(V[:, 0]) < 20.0) & (np.abs(V[:, 1]) < 20.0) & (np.abs(V[:, 2] - 300.0) < 3.0)
    assert mid.sum() > 500
    return float(np.median(V[mid, 2] - 300.0))


EDGE_X = (10.0, 10.2, 10.4, 10.6, 10.8)  # five places of the edge across a voxel


def plate_edge(fp: bool, background: bool, guard: bool = True) -> float:
    """A plate (front face z = 250, 5 mm thick) whose free edge x lies at each of ``EDGE_X``, over the table 50 mm
    behind or over nothing (with the gap guard, as in a scan, or without), five frames square on: how far the
    plate's mesh reaches past the true edge (mm, the 99.5th percentile of x of its vertices, rows |y| < 20, its
    front face and side), the mean over the five places."""
    err = []
    for xe in EDGE_X:
        plate = ((-60.0, -60.0, 250.0), (xe, 60.0, 255.0))
        frames = []
        for k in range(5):
            T = make_se3(np.eye(3), np.array([3.0 * k - 6.0, 0.0, 0.0]))
            frames.append((render(T, [plate, BASE_BOX] if background else [plate], FX_S, SIZE_S), T))
        V = fuse(frames, footprint=fp, gap_guard_px=None if guard else 0.0).extract_mesh()[0]
        part = (V[:, 2] > 249.0) & (V[:, 2] < 256.0) & (np.abs(V[:, 1]) < 20.0)
        assert part.sum() > 200
        err.append(float(np.percentile(V[part, 0], 99.5)) - xe)
    return float(np.mean(err))


SLOT_X = (0.0, 0.2, 0.4, 0.6, 0.8)  # five places of the slot's centre across a voxel


def slot_opening(fp: bool, wd: float, x0: float = 0.13) -> tuple[int, float]:
    """A plate (front face z = 250) with a slot ``wd`` mm wide centred at ``x0`` over the table, five frames square
    on: (front-face vertices inside the slot, the gap between the face's vertices left and right of it, mm), rows
    |y| < 20."""
    boxes = [((-60.0, -60.0, 250.0), (x0 - wd / 2, 60.0, 255.0)), ((x0 + wd / 2, -60.0, 250.0), (60.0, 60.0, 255.0)),
             BASE_BOX]
    frames = []
    for k in range(5):
        T = make_se3(np.eye(3), np.array([3.0 * k - 6.0, 0.0, 0.0]))
        frames.append((render(T, boxes, FX_S, SIZE_S), T))
    V = fuse(frames, footprint=fp).extract_mesh()[0]
    face = (np.abs(V[:, 2] - 250.0) < 0.5) & (np.abs(V[:, 1]) < 20.0) & (np.abs(V[:, 0] - x0) < 10.0)
    xs = V[face, 0]
    left, right = xs[xs < x0], xs[xs >= x0]
    assert len(left) > 50 and len(right) > 50
    return int((np.abs(xs - x0) < wd / 2).sum()), float(right.min() - left.max())


def test_a_slanted_plane_a_free_edge_and_a_slot_do_not_move():
    """What reading the footprint costs where nothing is thin: nothing, measured (ENGINE_PLAN SR1b). A plane at 45
    degrees does not move (reading the nearest pixel of the footprint moved it 0.21 mm towards the camera), a
    plate's free edge does not grow over the table or over nothing, with the gap guard or without (reading any
    footprint pixel whose band holds the voxel grew it by 0.4 mm), and slots of 0.5 and 2 mm stay as open (that
    rule put the face into both), each at five places across a voxel."""
    s0, s1 = slanted_plane_shift(False), slanted_plane_shift(True)
    assert abs(s1 - s0) <= 0.01, (s0, s1)
    for bg, guard in ((True, True), (False, True), (False, False)):
        e0, e1 = plate_edge(False, bg, guard), plate_edge(True, bg, guard)
        assert abs(e1 - e0) <= 0.01, (bg, guard, e0, e1)
    for wd in (0.5, 2.0):
        for x0 in SLOT_X:
            (n0, g0), (n1, g1) = slot_opening(False, wd, x0), slot_opening(True, wd, x0)
            assert n1 <= n0 and abs(g1 - g0) <= 0.01, (wd, x0, n0, g0, n1, g1)


def thin_plate_thickness(fp: bool, t: float = 0.5) -> float:
    """A plate ``t`` mm thick (z = 250 .. 250 + t) seen square on from both sides, four frames each, with the thin
    walls rules of a markerless scan (``back_mm`` 2 voxels, ``opposite_mm`` 1 voxel): the mean z of its back face's
    vertices minus that of its front face (mm)."""
    plate = ((-60.0, -60.0, 250.0), (60.0, 60.0, 250.0 + t))
    flip = np.diag([1.0, -1.0, -1.0])
    frames = []
    for k in range(4):
        Tf = make_se3(np.eye(3), np.array([3.0 * k, 0.0, 0.0]))
        Tb = make_se3(flip, np.array([3.0 * k, 0.0, 500.0 + t]))
        frames += [(render(Tf, [plate], FX_S, SIZE_S), Tf), (render(Tb, [plate], FX_S, SIZE_S), Tb)]
    V = fuse(frames, footprint=fp, back_mm=BACK_VOXELS, opposite_mm=OPPOSITE_VOXELS).extract_mesh()[0]
    mid = (np.abs(V[:, 0]) < 25.0) & (np.abs(V[:, 1]) < 25.0) & (np.abs(V[:, 2] - 250.0 - t / 2) < 3.0)
    front, back = V[mid & (V[:, 2] < 250.0 + t / 2), 2], V[mid & (V[:, 2] >= 250.0 + t / 2), 2]
    assert len(front) > 200 and len(back) > 200
    return float(back.mean() - front.mean())


def wall_thickness(fp: bool, t: float) -> float:
    """A wall ``t`` mm thick (x = -t/2 .. t/2) standing 50 mm on the table, seen from both sides at 30 to 40
    degrees, three frames each, with the thin walls rules of a markerless scan: the mean x of the vertices of its
    face at +x minus that of its face at -x, in its middle (mm)."""
    frames = []
    for k, ang in enumerate((30.0, 35.0, 40.0)):
        for side in (1.0, -1.0):
            T = camera_looking_at(np.array([0.0, 3.0 * k, 275.0]), 250.0, side * ang)
            frames.append((render(T, [STRIP_BOX(t), BASE_BOX], FX_S, SIZE_S), T))
    V = fuse(frames, footprint=fp, back_mm=BACK_VOXELS, opposite_mm=OPPOSITE_VOXELS).extract_mesh()[0]
    mid = (np.abs(V[:, 0]) < t / 2 + 2.0) & (np.abs(V[:, 1]) < 20.0) & (np.abs(V[:, 2] - 275.0) < 15.0)
    left, right = V[mid & (V[:, 0] < 0.0), 0], V[mid & (V[:, 0] >= 0.0), 0]
    assert len(left) > 100 and len(right) > 100, (len(left), len(right))
    return float(right.mean() - left.mean())


def test_a_thin_plate_and_thin_walls_do_not_read_thicker():
    """Thin-parts rule both ways: with the footprint a 0.5 mm plate seen from both sides and standing walls of 1 and
    2 mm read no more than 0.01 mm thicker or thinner than without (the scorecard's alarm is 0.05 mm; measured: the
    same to 0.0001 mm; reading the nearest pixel of the footprint read the 1 mm wall 0.64 mm thicker
    and lost the 2 mm wall's faces)."""
    for name, f in (("plate 0.5", lambda fp: thin_plate_thickness(fp, 0.5)),
                    ("wall 1", lambda fp: wall_thickness(fp, 1.0)), ("wall 2", lambda fp: wall_thickness(fp, 2.0))):
        off, on = f(False), f(True)
        assert abs(on - off) <= 0.01, (name, off, on)


# --------------------------------------------------------------------------- the fine model follows the switch
@pytest.mark.parametrize("fp", [False, True])
def test_the_fine_walls_model_reads_the_footprint_as_the_model_it_follows(fp):
    """Make mesh finer makes a second model from the first one's recorded settings (``ohs.app.fine_walls``): it reads
    the footprint as the first one did, also through the settings' JSON; settings recorded before the switch existed
    leave it to the default (``FOOTPRINT``)."""
    import json

    from ohs.app.fine_walls import _model_kwargs, fine_model

    kw = _model_kwargs(model(footprint=fp))
    assert kw["footprint"] is fp
    assert fine_model(json.loads(json.dumps(kw)), voxel_mm=0.5, backend="cpu").footprint is fp
    old = {k: v for k, v in kw.items() if k != "footprint"}
    assert fine_model(old, voxel_mm=0.5, backend="cpu").footprint is RT.FOOTPRINT


# --------------------------------------------------------------------------- noise (ENGINE_PLAN SR1b, review)
# A thin feature is a pixel with depth in the voxel's band and a carving pixel on either side; so is a lone outlier.
# Scenes, five frames square on, the camera moved 1.5 mm a frame: (outliers) a plane with 1 % isolated pixels 20 mm
# in front of it; (step-line, step-sparse) a 30 mm step whose far side's first pixel holds a depth in between, in
# every row or in half of them, as an interpolating matcher leaves it; (speck2, speck6) a square plate 2 or 6 px
# wide (at its depth) with no depth round it; (pin) a rod 1 px square (at its tip) seen end-on, 30 mm proud of a
# plane: a thin part, the cost of any rule against noise. At 150 and 400 mm with 1 mm voxels and at 250 mm with 0.5 mm voxels
# (trunc 4 voxels), the gap guard at its default and at 0.
NOISE_SCENES = ("outliers", "step-line", "step-sparse", "speck2", "speck6", "pin")
NOISE_SETTINGS = ((150.0, 1.0), (400.0, 1.0), (250.0, 0.5))
STEP_MM, SPECK_XY = 30.0, (0.13, 0.07)


def noise_frames(scene: str, z0: float, rng) -> list:
    """``(depth, T)`` of a noise scene (above) at depth ``z0``."""
    frames = []
    xe = 0.31  # the step's edge
    for k in range(5):
        T = make_se3(np.eye(3), np.array([1.5 * k - 3.0, 0.0, 0.0]))
        if scene == "outliers":
            d = render(T, [((-200.0, -200.0, z0), (200.0, 200.0, z0 + 10.0))], FX_S, SIZE_S)
            d[(rng.random(d.shape) < 0.01) & (d > 0)] -= 20.0
        elif scene.startswith("step"):
            d = render(T, [((-200.0, -200.0, z0), (xe, 200.0, z0 + 5.0)),
                           ((-200.0, -200.0, z0 + STEP_MM), (200.0, 200.0, z0 + STEP_MM + 10.0))], FX_S, SIZE_S)
            jump = (d[:, 1:] - d[:, :-1]) > 0.5 * STEP_MM  # near on the left, far on the right: the far side's first
            rows, cols = np.nonzero(jump)
            keep = np.ones(len(rows), bool) if scene == "step-line" else rng.random(len(rows)) < 0.5
            d[rows[keep], cols[keep] + 1] = (z0 + rng.uniform(0.2, 0.8, keep.sum()) * STEP_MM).astype(np.float32)
        elif scene == "pin":
            a = z0 / FX_S / 2
            x0, y0 = SPECK_XY
            d = render(T, [((x0 - a, y0 - a, z0), (x0 + a, y0 + a, z0 + STEP_MM)),
                           ((-200.0, -200.0, z0 + STEP_MM), (200.0, 200.0, z0 + STEP_MM + 10.0))], FX_S, SIZE_S)
        else:
            px = 2 if scene == "speck2" else 6
            a = px * z0 / FX_S / 2
            x0, y0 = SPECK_XY
            d = render(T, [((x0 - a, y0 - a, z0), (x0 + a, y0 + a, z0 + 2.0))], FX_S, SIZE_S)
        frames.append((d, T))
    return frames


def true_distance(scene: str, z0: float, V: np.ndarray, vox: float) -> np.ndarray:
    """Each vertex's distance (mm) to the scene's true surfaces."""
    x, y, z = V[:, 0], V[:, 1], V[:, 2]
    if scene == "outliers":
        return np.abs(z - z0)
    if scene.startswith("step"):
        xe, z1 = 0.31, z0 + STEP_MM
        d1 = np.hypot(np.maximum(x - xe, 0.0), z - z0)
        d2 = np.hypot(np.maximum(xe - x, 0.0), z - z1)
        d3 = np.hypot(x - xe, np.maximum.reduce([z0 - z, z - z1, np.zeros_like(z)]))
        return np.minimum.reduce([d1, d2, d3])
    px = 1 if scene == "pin" else 2 if scene == "speck2" else 6
    a = px * z0 / FX_S / 2
    x0, y0 = SPECK_XY
    dx = np.maximum.reduce([x0 - a - x, x - x0 - a, np.zeros_like(x)])
    dy = np.maximum.reduce([y0 - a - y, y - y0 - a, np.zeros_like(y)])
    zl = STEP_MM if scene == "pin" else 2.0
    dz = np.maximum.reduce([z0 - z, z - z0 - zl, np.zeros_like(z)])
    box = np.sqrt(dx * dx + dy * dy + dz * dz)
    return np.minimum(box, np.abs(z - z0 - STEP_MM)) if scene == "pin" else box


def noise_case(scene: str, z0: float, vox: float, guard: float | None) -> dict:
    """Footprint off against on in a noise scene: ``new_obs`` (voxels observed with it that were never observed
    without), ``changed`` (voxels whose mean or count differs), ``verts`` and ``spurious`` (mesh vertices farther
    than 2 voxels from the true surfaces), off and on."""
    out: dict = {}
    got = {}
    w, h = SIZE_S
    Ks = np.array([[FX_S, 0.0, (w - 1) / 2], [0.0, FX_S, (h - 1) / 2], [0.0, 0.0, 1.0]])
    for fp in (False, True):
        v = ConfidenceTsdf(Ks, SIZE_S, voxel_mm=vox, trunc_mm=4.0 * vox, backend="cpu", footprint=fp, gap_guard_px=guard)
        for d, T in noise_frames(scene, z0, np.random.default_rng(5)):
            v.integrate(d, None, T)
        got[fp] = v.download()
        V = v.extract_mesh()[0]
        far = true_distance(scene, z0, V, vox) > 2.0 * vox if len(V) else np.zeros(0, bool)
        out["verts_on" if fp else "verts_off"] = int(len(V))
        out["spurious_on" if fp else "spurious_off"] = int(far.sum())
        if scene == "pin":  # vertices on the pin, above the plane
            on_pin = (~far) & (V[:, 2] < z0 + STEP_MM - 3.0 * vox) if len(V) else far
            out["pin_on" if fp else "pin_off"] = int(on_pin.sum())
    (k0, c0), (k1, c1) = got[False], got[True]
    assert np.array_equal(k0, k1)  # the footprint read does not change what bricks a frame reaches
    out["new_obs"] = int(((c0["nobs"] == 0) & (c1["nobs"] > 0)).sum())
    out["changed"] = int(((c0["nobs"] != c1["nobs"]) | (c0["tsdf"] != c1["tsdf"])).sum())
    return out


# Mesh vertices away from the true surfaces that the footprint may add, per scene, over every setting.
# UNMEASURED (written while the PC was busy): 0 is the expectation to test; set from the measurement when first run.
NOISE_SPURIOUS_ADDED = {"outliers": 0, "step-line": 0, "step-sparse": 0, "speck2": 0, "speck6": 0, "pin": 0}


@pytest.mark.parametrize("scene", NOISE_SCENES)
def test_noise_gets_no_surface_from_the_footprint(scene):
    """Noise is read as no feature (ENGINE_PLAN SR1b, review): where every centre pixel has depth (outliers, steps)
    the footprint read gives no voxel an observation it did not have, and it adds at most
    ``NOISE_SPURIOUS_ADDED[scene]`` mesh vertices farther than 2 voxels from the true surfaces, at 150 and 400 mm
    with 1 mm voxels and 250 mm with 0.5 mm voxels, the gap guard on and off. A speck with no depth round it is a
    thin part, not noise: the gap guard drops it (nothing changes); without the guard it may grow by at most what
    the bound says."""
    added = 0
    for z0, vox in NOISE_SETTINGS:
        for guard in (None, 0.0):
            r = noise_case(scene, z0, vox, guard)
            if not scene.startswith("speck"):
                assert r["new_obs"] == 0, (z0, vox, guard, r)
            elif guard is None:
                assert r["changed"] == 0, (z0, vox, guard, r)
            added = max(added, r["spurious_on"] - r["spurious_off"])
    assert added <= NOISE_SPURIOUS_ADDED[scene], added
