"""Round retro-reflective targets (``ohs.vision.targets``): the detector, its gates and the perspective bias.

The images are rendered here by true projection of a tilted 3D disc through the pinhole camera
(:func:`render`: each pixel is the mean of ``ss x ss`` rays, each ray intersected with the target's plane),
then blurred by the lens PSF, given the camera's noise (read 2 DN, shot 0.02 DN per DN, as
``ohs.sim.render.RenderParams``), clipped at 255 and quantised. A 2D ellipse drawn instead would not hold
the perspective bias of the ellipse's centre.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import pytest

from ohs.vision.targets import (
    REJECT_REASONS,
    TargetDetections,
    TargetParams,
    correct_centre_bias,
    detect_targets,
    ellipse_centre_bias,
    near_edge,
)

W, H = 1280, 800
F = 720.0
K = np.array([[F, 0.0, (W - 1) / 2.0], [0.0, F, (H - 1) / 2.0], [0.0, 0.0, 1.0]])
NOISE_DN, SHOT = 2.0, 0.02  # ohs.sim.render.RenderParams noise_sigma, shot_noise


# --------------------------------------------------------------------------- the renderer
@dataclass
class Target:
    """A round target: dot of radius ``R`` mm inside a black ring to ``R_ring`` mm, centre ``C`` and unit
    normal ``n`` in the camera frame (mm). ``level``: the dot's brightness in DN before clipping (above
    255 it saturates); ``albedo``: the dot's diffuse share for the projector's dots and the laser."""

    C: np.ndarray
    n: np.ndarray
    R: float = 3.0
    R_ring: float = 5.0
    level: float = 220.0
    ring_level: float = 3.0
    albedo: float = 0.3


def tilted_normal(tilt_deg: float, azimuth_deg: float = 0.0) -> np.ndarray:
    """A unit normal facing the camera (toward -z), tilted ``tilt_deg`` about an axis in the image plane."""
    t, a = np.radians(tilt_deg), np.radians(azimuth_deg)
    return np.array([np.sin(t) * np.cos(a), np.sin(t) * np.sin(a), -np.cos(t)])


def at_pixel(u: float, v: float, z: float) -> np.ndarray:
    """The 3D point at depth ``z`` (mm) on the ray of pixel ``(u, v)``."""
    return np.array([(u - K[0, 2]) / F * z, (v - K[1, 2]) / F * z, z])


def project(P: np.ndarray, Kc: np.ndarray = K) -> np.ndarray:
    q = Kc @ np.asarray(P, float)
    return q[:2] / q[2]


def true_ellipse_centre(t: Target, Kc: np.ndarray = K, n_pts: int = 20000) -> np.ndarray:
    """The image ellipse's centre, independently: the area centroid of the projected circle (shoelace on
    densely projected boundary points). The filled image of a disc is an ellipse, so this is its centre."""
    n = t.n / np.linalg.norm(t.n)
    u = np.cross(n, [1.0, 0.0, 0.0] if abs(n[0]) < 0.9 else [0.0, 1.0, 0.0])
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    s = np.linspace(0, 2 * np.pi, n_pts, endpoint=False)
    P = t.C[None, :] + t.R * (np.cos(s)[:, None] * u + np.sin(s)[:, None] * v)
    q = P @ Kc.T
    x, y = q[:, 0] / q[:, 2], q[:, 1] / q[:, 2]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    cr = x * y1 - x1 * y
    A = 0.5 * cr.sum()
    return np.array([((x + x1) * cr).sum() / (6 * A), ((y + y1) * cr).sum() / (6 * A)])


def _supersample(t: Target, x0: int, y0: int, w: int, h: int, ss: int, Kc: np.ndarray):
    """Per-pixel shares of the dot and of the ring in the window ``[x0, x0+w) x [y0, y0+h)``."""
    off = (np.arange(ss) + 0.5) / ss - 0.5
    xs = (np.arange(x0, x0 + w)[:, None] + off[None, :]).ravel()
    ys = (np.arange(y0, y0 + h)[:, None] + off[None, :]).ravel()
    X, Y = np.meshgrid((xs - Kc[0, 2]) / Kc[0, 0], (ys - Kc[1, 2]) / Kc[1, 1])
    n = t.n / np.linalg.norm(t.n)
    den = n[0] * X + n[1] * Y + n[2]
    tt = float(n @ t.C) / den
    d2 = (tt * X - t.C[0]) ** 2 + (tt * Y - t.C[1]) ** 2 + (tt - t.C[2]) ** 2
    dot = (d2 < t.R ** 2).astype(np.float32)
    ring = ((d2 >= t.R ** 2) & (d2 < t.R_ring ** 2)).astype(np.float32)
    dot = dot.reshape(h, ss, w, ss).mean(axis=(1, 3))
    ring = ring.reshape(h, ss, w, ss).mean(axis=(1, 3))
    return dot, ring


def render(targets: list[Target], size=(W, H), surface: float | np.ndarray = 30.0, blur: float = 0.6,
           dots_dn: float = 0.0, dot_spacing: float = 10.0, lines: tuple = (), seed: int = 0,
           ss: int = 10, noise: float = 1.0, float_out: bool = False, Kc: np.ndarray = K, occluder=None):
    """A rendered grey image (uint8; float32 DN with ``float_out``) of ``targets`` on a flat ``surface``.

    ``dots_dn``: the projector's dots (Gaussian, 2.2 px FWHM, one per ``dot_spacing``^2 px, brightness
    x0.8-1.2) at this peak on the surface (albedo 1), on the dot times its ``albedo``, on the ring times
    0.05. ``lines``: laser lines ``(u, v, angle_deg, peak_dn)`` (Gaussian, sigma 1.2 px), scaled alike."""
    w, h = size
    rng = np.random.default_rng(seed)
    img = np.empty((h, w), np.float32)
    img[:] = surface
    alb = np.ones((h, w), np.float32)
    for t in targets:
        pc = project(t.C, Kc)
        rr = F * t.R_ring / t.C[2] / abs(t.n[2] / np.linalg.norm(t.n)) * 1.3 + 4
        x0, x1 = int(max(0, np.floor(pc[0] - rr))), int(min(w, np.ceil(pc[0] + rr) + 1))
        y0, y1 = int(max(0, np.floor(pc[1] - rr))), int(min(h, np.ceil(pc[1] + rr) + 1))
        if x1 <= x0 or y1 <= y0:
            continue
        dot, ring = _supersample(t, x0, y0, x1 - x0, y1 - y0, ss, Kc)
        rest = 1.0 - dot - ring
        sub = img[y0:y1, x0:x1]
        img[y0:y1, x0:x1] = dot * t.level + ring * t.ring_level + rest * sub
        alb[y0:y1, x0:x1] = dot * t.albedo + ring * 0.05 + rest * alb[y0:y1, x0:x1]
    light = np.zeros((h, w), np.float32)
    if dots_dn > 0:
        nd = int(w * h / dot_spacing ** 2)
        px, py = rng.uniform(0, w - 1, nd), rng.uniform(0, h - 1, nd)
        amp = dots_dn * rng.uniform(0.8, 1.2, nd)
        spl = np.zeros((h, w), np.float32)
        ix, iy = np.floor(px).astype(int), np.floor(py).astype(int)
        fx, fy = px - ix, py - iy
        for dx, dy, ww in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)), (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
            np.add.at(spl, (np.minimum(iy + dy, h - 1), np.minimum(ix + dx, w - 1)), amp * ww)
        sd = 2.2 / 2.3548
        light += cv2.GaussianBlur(spl, (0, 0), sd) * (2 * np.pi * sd * sd)
    if lines:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        for (lu, lv, ang, pk) in lines:
            a = np.radians(ang)
            d = -(xx - lu) * np.sin(a) + (yy - lv) * np.cos(a)
            light += pk * np.exp(-0.5 * (d / 1.2) ** 2)
    if occluder is not None:  # a nearer surface in front: (covered(x, y) -> bool on pixel coordinates, its DN)
        cover_fn, level = occluder
        off = (np.arange(ss) + 0.5) / ss - 0.5
        X = (np.arange(w)[:, None] + off[None, :]).ravel()
        Y = (np.arange(h)[:, None] + off[None, :]).ravel()
        XX, YY = np.meshgrid(X, Y)
        cov = cover_fn(XX, YY).astype(np.float32).reshape(h, ss, w, ss).mean(axis=(1, 3))
        img = img * (1 - cov) + level * cov
        alb = alb * (1 - cov) + cov
    img = img + light * alb
    if blur > 0:
        img = cv2.GaussianBlur(img, (0, 0), blur)
    if noise:  # the camera's noise, times ``noise``
        img = img + float(noise) * rng.standard_normal(img.shape).astype(np.float32) * np.sqrt(
            NOISE_DN ** 2 + SHOT * np.maximum(img, 0)).astype(np.float32)
    img = np.clip(img, 0, 255)
    if float_out:
        return np.round(img).astype(np.float32)
    return np.round(img).astype(np.uint8)


def facing_normal(C: np.ndarray, tilt_deg: float, azimuth_deg: float = 0.0) -> np.ndarray:
    """A unit normal tilted ``tilt_deg`` away from the line of sight to ``C`` (toward the camera at 0)."""
    d = -np.asarray(C, float) / np.linalg.norm(C)
    e1 = np.cross(d, [0.0, 1.0, 0.0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(d, e1)
    t, a = np.radians(tilt_deg), np.radians(azimuth_deg)
    return np.cos(t) * d + np.sin(t) * (np.cos(a) * e1 + np.sin(a) * e2)


def one_target(z=250.0, R=3.0, tilt=0.0, azimuth=0.0, u=640.3, v=400.7, **kw) -> Target:
    """A target whose centre is seen at ``(u, v)`` at depth ``z``, tilted ``tilt`` degrees from the line of
    sight; ring 2 mm wide for a 6 mm dot, 1.5 mm for a 3 mm one."""
    ring = kw.pop("R_ring", R + max(1.5, 2.0 * R / 3.0))
    C = at_pixel(u, v, z)
    return Target(C=C, n=facing_normal(C, tilt, azimuth), R=R, R_ring=ring, **kw)


def crop_render(t: Target, half: int = 40, **kw):
    """A small image (``2 half`` square) around one target, rendered with the camera's principal point
    moved so that the crop is exactly that part of the full image, and the true ellipse centre in it."""
    pc = project(t.C)
    x0, y0 = int(pc[0]) - half, int(pc[1]) - half
    Kc = K.copy()
    Kc[0, 2] -= x0
    Kc[1, 2] -= y0
    if kw.get("lines"):  # laser lines are given in the full image's pixels
        kw["lines"] = tuple((lu - x0, lv - y0, ang, pk) for (lu, lv, ang, pk) in kw["lines"])
    return render([t], size=(2 * half, 2 * half), Kc=Kc, **kw), true_ellipse_centre(t, Kc)


def errors(n: int, params: TargetParams | None = None, half: int = 40, seed: int = 0, **kw):
    """Centre errors (n,2) px and sigma_px (n,) of one target (``one_target(**target)``) over ``n`` renders,
    each at a random sub-pixel position and noise seed (NaN where it is not found within 2 px)."""
    tk = kw.pop("target", {})
    rng = np.random.default_rng(seed)
    out, sig = np.full((n, 2), np.nan), np.full(n, np.nan)
    for s in range(n):
        t = one_target(u=640 + rng.uniform(0, 1), v=400 + rng.uniform(0, 1), **tk)
        img, true = crop_render(t, half=half, seed=seed * 1000 + s, **kw)
        det = detect_targets(img, params)
        if len(det):
            i = int(np.argmin(np.linalg.norm(det.uv - true, axis=1)))
            if np.linalg.norm(det.uv[i] - true) < 2:
                out[s] = det.uv[i] - true
                sig[s] = det.sigma_px[i]
    return out, sig


def rms(e: np.ndarray) -> float:
    """Per-axis RMS of the errors found (NaN rows: not found)."""
    e = e[np.isfinite(e[:, 0])]
    return float(np.sqrt((e ** 2).mean()))


SAT = dict(level=900.0)  # a 6 mm dot 3.5 times brighter than the clip level
UNSAT = dict(level=220.0)


# --------------------------------------------------------------------------- the contract
def test_contract_shapes_and_types():
    t = one_target()
    img, true = crop_render(t, seed=1)
    det = detect_targets(img)
    assert isinstance(det, TargetDetections)
    assert len(det) == 1
    assert det.uv.shape == (1, 2) and det.axes.shape == (1, 2)
    for a in (det.angle, det.sigma_px, det.peak, det.saturated):
        assert a.shape == (1,)
    assert det.saturated.dtype == bool and det.uv.dtype == np.float64
    assert det.sigma_px.dtype == np.float64 and det.peak.dtype == np.float64
    assert set(det.rejected) == set(REJECT_REASONS)
    assert all(isinstance(v, int) for v in det.rejected.values())
    assert np.linalg.norm(det.uv[0] - true) < 0.05
    # the half axes of a 6 mm dot at 250 mm facing the camera: 3 * 720 / 250 = 8.64 px
    assert det.axes[0, 0] >= det.axes[0, 1]
    assert abs(det.axes[0].mean() - 8.64) < 0.3
    assert not det.saturated[0] and det.peak[0] == pytest.approx(220, abs=8)


def test_empty_dark_and_bright_images():
    for img in (np.zeros((800, 1280), np.uint8), np.full((800, 1280), 3, np.uint8),
                np.full((800, 1280), 255, np.uint8), np.zeros((5, 5), np.uint8), np.zeros((0, 0), np.uint8)):
        det = detect_targets(img)
        assert len(det) == 0
        assert det.uv.shape == (0, 2) and det.axes.shape == (0, 2) and det.sigma_px.shape == (0,)
        assert det.saturated.dtype == bool
    with pytest.raises(ValueError):
        detect_targets(np.zeros((10, 10, 3), np.uint8))


def test_uint8_and_float_give_the_same_answer():
    t = one_target(**SAT, tilt=30)
    img, _ = crop_render(t, seed=2)
    a, b = detect_targets(img), detect_targets(img.astype(np.float32))
    c = detect_targets(img.astype(np.float64))
    assert len(a) == len(b) == len(c) == 1
    for x in (b, c):
        np.testing.assert_array_equal(a.uv, x.uv)
        np.testing.assert_array_equal(a.sigma_px, x.sigma_px)
        assert a.saturated[0] == x.saturated[0]


# --------------------------------------------------------------------------- accuracy (synthetic, fixed seeds)
@pytest.mark.parametrize("name, kw, bound", [
    ("unsaturated", dict(target=UNSAT), 0.015),
    ("saturated", dict(target=SAT), 0.03),
    ("unsaturated tilt 45", dict(target=dict(UNSAT, tilt=45, azimuth=30)), 0.015),
    ("saturated tilt 60", dict(target=dict(SAT, tilt=60, azimuth=30)), 0.03),
    ("dots on the disc, ratio 2", dict(target=dict(UNSAT, albedo=110 / 130), dots_dn=130.0), 0.03),
    ("laser line 4 px off the centre", dict(target=UNSAT, lines=((644.0, 400.0, 70.0, 300.0),)), 0.04),
    ("blur 1.2 px", dict(target=UNSAT, blur=1.2), 0.02),
    ("noise x2", dict(target=SAT, noise=2.0), 0.03),
])
def test_six_mm_at_250_mm_is_placed_to_005_px(name, kw, bound):
    """The X23 goal, 0.05 px at 1 sigma for a 6 mm dot at 250 mm, with stated tighter bounds per case."""
    e, s = errors(12, **kw)
    assert np.isfinite(e[:, 0]).all(), name
    assert rms(e) < bound, (name, rms(e))
    assert rms(e) < 0.05


@pytest.mark.parametrize("R, z, bound", [(1.5, 250.0, 0.03), (1.5, 450.0, 0.05), (3.0, 150.0, 0.03), (3.0, 450.0, 0.03)])
def test_sizes_and_distances(R, z, bound):
    e, _ = errors(8, target=dict(SAT, R=R, z=z), half=60 if z < 200 else 40)
    assert np.isfinite(e[:, 0]).all()
    assert rms(e) < bound, rms(e)


def test_sigma_px_is_honest():
    """Per-axis errors within 2 sigma_px: at least 85 % over a mix of cases (clean, tilted, blurred, noisy)."""
    es, ss = [], []
    for i, kw in enumerate((dict(target=UNSAT), dict(target=SAT), dict(target=dict(SAT, tilt=50)),
                            dict(target=dict(UNSAT, R=1.5)), dict(target=UNSAT, blur=1.5), dict(target=SAT, noise=3.0))):
        e, s = errors(8, seed=i, **kw)
        es.append(e)
        ss.append(s)
    e, s = np.concatenate(es), np.concatenate(ss)
    ok = np.isfinite(s)
    assert ok.all()
    share = np.mean(np.abs(e[ok]) <= 2 * s[ok, None])
    assert share >= 0.92, share  # an honest sigma gives 0.95; 96 per-axis errors: 2 binomial sigmas below
    assert np.median(s) < 0.05  # and not uselessly wide


@pytest.mark.parametrize("noise", [0.5, 1.0, 2.0, 3.0, 4.0])
def test_sigma_px_is_honest_at_any_noise(noise):
    """sigma_px follows the image's own noise, not only the model's: at 0.5 to 4 times the camera's noise
    at least 92 % of the per-axis errors lie within 2 sigma (0.95 expected; 2 x 2 x 12 renders)."""
    es, ss = [], []
    for i, tk in enumerate((UNSAT, dict(UNSAT, R=1.5))):
        e, s = errors(12, seed=100 + i, target=tk, noise=noise)
        es.append(e)
        ss.append(s)
    e, s = np.concatenate(es), np.concatenate(ss)
    assert np.isfinite(s).all()
    share = np.mean(np.abs(e) <= 2 * s[:, None])
    assert share >= 0.92, share


def test_noise_scale_reads_the_image():
    for noise, lo, hi in ((1.0, 0.99, 1.4), (3.0, 2.3, 3.6)):
        img, _ = crop_render(one_target(**UNSAT), seed=5, noise=noise)
        det = detect_targets(img)
        assert len(det) == 1 and lo <= det.noise_scale[0] <= hi, (noise, det.noise_scale)


def test_saturated_flag():
    for lvl, sat in ((200.0, False), (300.0, True), (1800.0, True)):
        img, _ = crop_render(one_target(level=lvl), seed=3)
        det = detect_targets(img)
        assert len(det) == 1 and det.saturated[0] == sat, lvl


# --------------------------------------------------------------------------- the gates
def test_projector_dots_and_laser_lines_are_not_targets():
    lines = ((150.0, 200.0, 80.0, 400.0), (320.0, 120.0, 5.0, 400.0), (450.0, 200.0, 100.0, 600.0))
    for dots, surface in ((130.0, 30.0), (160.0, 40.0), (870.0, 28.0), (1500.0, 40.0)):
        img = render([], size=(640, 400), dots_dn=dots, surface=surface, lines=lines, seed=7, ss=1)
        det = detect_targets(img)
        assert len(det) == 0, (dots, det.uv)
        assert sum(det.rejected.values()) > 100  # counted, not dropped silently


def test_targets_among_dots_and_lines():
    rng = np.random.default_rng(11)
    ts = []
    for u, v in ((120.0, 100.0), (330.0, 90.0), (520.0, 120.0), (140.0, 300.0), (320.0, 210.0), (500.0, 310.0)):
        ts.append(Target(C=at_pixel(u + rng.uniform(0, 1), v + rng.uniform(0, 1), 250.0),
                         n=tilted_normal(rng.uniform(0, 45), rng.uniform(0, 360)), level=900.0))
    lines = ((330.0, 200.0, 85.0, 400.0),)  # crosses the target at (320, 210)
    img = render(ts, size=(640, 400), dots_dn=130.0, lines=lines, seed=5, ss=6)
    det = detect_targets(img)
    true = np.array([true_ellipse_centre(t) for t in ts])
    d = np.linalg.norm(det.uv[:, None] - true[None], axis=2)
    assert len(det) == len(ts)
    assert (d.min(0) < 0.08).all(), d.min(0)
    assert np.sqrt((d.min(0) ** 2).mean() / 2) < 0.04


def test_border_gate():
    t = one_target(**SAT)
    img, true = crop_render(t, seed=4)
    cut = img[:, int(true[0]) - 3:]  # the left part of the disc cut off
    det = detect_targets(cut)
    assert len(det) == 0 and det.rejected["border"] >= 1
    near = img[:, int(true[0]) - 22:]  # the disc and its ring inside, near the edge
    det = detect_targets(near)
    assert len(det) == 1
    assert np.linalg.norm(det.uv[0] - (true - [int(true[0]) - 22, 0])) < 0.05


def test_axis_ratio_gate():
    ok, _ = crop_render(one_target(**SAT, tilt=60), seed=1)
    assert len(detect_targets(ok)) == 1
    # on a dark surface, so that nothing else is seeded (a lit surface next to the thin black ring is seeded
    # too, and joins the dot: that one is rejected under contrast)
    thin, _ = crop_render(one_target(**SAT, tilt=72), seed=1, surface=5.0)
    det = detect_targets(thin)
    assert len(det) == 0 and det.rejected["axis_ratio"] == 1
    thin, _ = crop_render(one_target(**SAT, tilt=72), seed=1)
    det = detect_targets(thin)
    assert len(det) == 0 and sum(det.rejected.values()) >= 1


def test_size_gate():
    img, _ = crop_render(one_target(**SAT), seed=1, surface=5.0)
    det = detect_targets(img, TargetParams(max_diameter_px=12.0))
    assert len(det) == 0 and det.rejected["size"] == 1


def test_contrast_gate():
    """A bright round patch with no dark ring around it (a lit surface) is no target."""
    img, _ = crop_render(one_target(**UNSAT, ring_level=60.0), seed=1)
    det = detect_targets(img)
    assert len(det) == 0 and det.rejected["contrast"] == 1


def test_flat_and_sharpness_gates():
    yy, xx = np.mgrid[0:80, 0:80].astype(np.float32)
    blob = 3.0 + 200.0 * np.exp(-((xx - 40.3) ** 2 + (yy - 39.6) ** 2) / (2 * 3.0 ** 2))  # a broad glow
    img = np.round(blob).astype(np.uint8)
    det = detect_targets(img)
    assert len(det) == 0 and det.rejected["flat"] == 1
    # a moving or defocused target: its soft edge also lights its ring, so the contrast gate takes it first;
    # with that gate and the flat one open, the sharpness gate does
    soft, _ = crop_render(one_target(**UNSAT), seed=1, blur=4.0)
    det = detect_targets(soft)
    assert len(det) == 0 and det.rejected["contrast"] + det.rejected["flat"] + det.rejected["sharpness"] == 1
    det = detect_targets(soft, TargetParams(min_flat=0.0, max_ring_frac=1.0, max_fit_rms_px=10.0, min_edge_share=0.0))
    assert len(det) == 0 and det.rejected["sharpness"] == 1


def test_fit_gate():
    img = np.full((80, 80), 3, np.uint8)
    img[25:55, 25:55] = 230  # a square: bright, flat, sharp, with a dark surround, but not an ellipse
    img = cv2.GaussianBlur(img, (0, 0), 0.6)
    det = detect_targets(img)
    assert len(det) == 0 and det.rejected["fit"] == 1


def test_two_targets_close_together():
    def pair(gap: float, level: float):
        ring = 3.0 + gap / 2 * 250.0 / F + 0.01  # the two black rings meet halfway
        t1 = one_target(level=level, R_ring=ring)
        u1, v1 = project(t1.C)
        t2 = Target(C=at_pixel(u1 + 2 * 8.64 + gap, v1, 250.0), n=t1.n, R=3.0, R_ring=ring, level=level)
        x0, y0 = int(u1) - 40, int(v1) - 40
        Kc = K.copy()
        Kc[0, 2] -= x0
        Kc[1, 2] -= y0
        return render([t1, t2], size=(110, 80), Kc=Kc, seed=2), true_ellipse_centre(t1, Kc), true_ellipse_centre(t2, Kc)
    img, a, b = pair(5.0, 900.0)  # apart: both found, both exact
    det = detect_targets(img)
    assert len(det) == 2
    d = np.linalg.norm(det.uv[:, None] - np.array([a, b])[None], axis=2)
    assert (d.min(0) < 0.05).all(), d
    img, a, b = pair(1.5, 150.0)  # too close: one blob, or no dark ring between them; rejected, counted
    det = detect_targets(img)
    assert len(det) == 0 and sum(det.rejected.values()) >= 1
    img, a, b = pair(5.0, 900.0)  # the neighbour gate itself, with a wider gap required
    det = detect_targets(img, TargetParams(min_gap_px=6.0))
    assert len(det) == 0 and det.rejected["neighbour"] == 2
    img, a, b = pair(0.3, 900.0)  # touching: one blob, no target
    det = detect_targets(img)
    assert len(det) == 0 and sum(det.rejected.values()) >= 1


# --------------------------------------------------------------------------- the perspective bias
def test_bias_formula_matches_the_projected_circle():
    rng = np.random.default_rng(3)
    for _ in range(20):
        t = Target(C=at_pixel(rng.uniform(0, W), rng.uniform(0, H), rng.uniform(150, 450)),
                   n=tilted_normal(rng.uniform(0, 70), rng.uniform(0, 360)), R=rng.choice([1.5, 3.0]))
        got = project(t.C) + ellipse_centre_bias(t.C, t.n, t.R, K)[0]
        np.testing.assert_allclose(got, true_ellipse_centre(t), atol=1e-6)
        # either sign of the normal gives the same
        np.testing.assert_allclose(ellipse_centre_bias(t.C, -t.n, t.R, K), ellipse_centre_bias(t.C, t.n, t.R, K))
    # on the optical axis: f R^2 sin(2 tilt) / (2 z^2); 6 mm at 250 mm and 45 deg: 0.052 px
    b = ellipse_centre_bias([0.0, 0.0, 250.0], tilted_normal(45.0), 3.0, K)[0]
    assert np.linalg.norm(b) == pytest.approx(F * 9.0 / (2 * 250.0 ** 2), rel=2e-3)
    assert ellipse_centre_bias([10.0, -5.0, 250.0], [0.0, 0.0, 1.0], 3.0, K) == pytest.approx(0.0, abs=1e-12)


def test_bias_correction_on_rendered_tilted_discs():
    """A 6 mm dot at 150 mm, tilted 45 and 60 degrees: the ellipse's centre is 0.14-0.25 px from the image of
    the circle's centre; corrected with the true normal and depth, the detection lands on it."""
    for u, v, tilt, az in ((640.4, 400.2, 45.0, 0.0), (1000.6, 650.3, 60.0, 30.0), (200.2, 150.7, 45.0, 200.0)):
        t = one_target(u=u, v=v, z=150.0, tilt=tilt, azimuth=az, **SAT)
        pc = project(t.C)
        x0, y0 = int(pc[0]) - 60, int(pc[1]) - 60
        Kc = K.copy()
        Kc[0, 2] -= x0
        Kc[1, 2] -= y0
        errs_raw, errs_cor = [], []
        for s in range(4):
            img = render([t], size=(120, 120), Kc=Kc, seed=s)
            det = detect_targets(img)
            assert len(det) == 1
            uv = det.uv[0] + [x0, y0]
            errs_raw.append(np.linalg.norm(uv - pc))
            cor = correct_centre_bias(uv, t.n, t.C[2], t.R, K)[0]
            errs_cor.append(np.linalg.norm(cor - pc))
        bias = np.linalg.norm(ellipse_centre_bias(t.C, t.n, t.R, K))
        assert bias > 0.12
        assert np.mean(errs_raw) > 0.6 * bias
        assert np.mean(errs_cor) < 0.04, (errs_cor, bias)


def test_near_edge_flags_a_laser_line_along_the_edge():
    t = one_target(**UNSAT)
    img, true = crop_render(t, seed=1)
    det = detect_targets(img)
    vs = np.arange(0, 80, 1.0)
    along = np.c_[np.full_like(vs, true[0] + 8.64), vs]  # a line along the right edge
    across = np.c_[np.full_like(vs, true[0]), vs]  # through the centre, across the edge twice
    far = np.c_[np.full_like(vs, true[0] + 20.0), vs]
    assert near_edge(det, along)[0] and near_edge(det, across)[0]
    assert not near_edge(det, far)[0]
    assert near_edge(det, np.zeros((0, 2))).shape == (1,)

# --------------------------------------------------------------------------- review, round 2
def test_non_contiguous_and_fortran_arrays():
    img, true = crop_render(one_target(**SAT), seed=1)
    ref = detect_targets(img)
    big = np.zeros((img.shape[0], 2 * img.shape[1]), np.uint8)
    big[:, ::2] = img
    for x in (big[:, ::2], np.asfortranarray(img)):
        det = detect_targets(x)
        np.testing.assert_array_equal(det.uv, ref.uv)


def test_bad_input_types_raise():
    img, _ = crop_render(one_target(**SAT), seed=1)
    for x in (img.astype(np.int8), img > 100, img.astype(np.int32)):
        with pytest.raises(ValueError):
            detect_targets(x)
    with pytest.raises(ValueError):  # more than 8 bits, full scale not stated
        detect_targets(img.astype(np.uint16) * 16)


def test_uint16_with_its_full_scale():
    img, _ = crop_render(one_target(**SAT, tilt=30), seed=2)
    ref = detect_targets(img)
    det = detect_targets(img.astype(np.uint16), None)  # uint16 holding 8-bit values: as uint8
    np.testing.assert_array_equal(det.uv, ref.uv)
    det = detect_targets(img.astype(np.uint16) * 16, TargetParams(full_scale=255.0 * 16))
    assert len(det) == 1
    np.testing.assert_allclose(det.uv, ref.uv, atol=1e-9)
    assert det.peak[0] == pytest.approx(ref.peak[0] * 16)


def test_nan_and_inf_pixels():
    img, true = crop_render(one_target(**SAT), seed=1)
    f = img.astype(np.float32)
    det = detect_targets(np.full((80, 80), np.nan, np.float32))
    assert len(det) == 0 and det.warnings
    g = f.copy()
    g[2, 2] = np.inf  # far from the target: no harm
    det = detect_targets(g)
    assert len(det) == 1 and np.linalg.norm(det.uv[0] - true) < 0.05
    g = f.copy()
    g[int(true[1]), int(true[0]) + 3] = np.nan  # on the dot
    det = detect_targets(g)
    assert len(det) == 0 and det.rejected["invalid"] == 1 and det.warnings


@pytest.mark.parametrize("surface", [20.0, 100.0, 180.0, 230.0, 250.0])
def test_targets_on_any_background(surface):
    """A dot is found by its dark ring, whatever the surface beyond it: 20 to 250 DN."""
    for lvl in (220.0, 900.0):
        img, true = crop_render(one_target(level=lvl), seed=3, surface=surface, dots_dn=130.0)
        det = detect_targets(img)
        assert len(det) == 1, (surface, lvl, det.rejected)
        assert np.linalg.norm(det.uv[0] - true) < 0.06


def test_half_dark_half_bright_frame_and_a_clipped_block():
    ts = [Target(C=at_pixel(u + 0.3, v + 0.6, 250.0), n=tilted_normal(20.0, 40.0 * i), level=900.0 if i % 2 else 220.0)
          for i, (u, v) in enumerate(((150, 150), (450, 250), (800, 150), (1100, 250)))]
    surf = np.full((400, 1280), 25.0, np.float32)
    surf[:, 640:] = 240.0
    img = render(ts, size=(1280, 400), surface=surf, dots_dn=130.0, seed=1, ss=4)
    det = detect_targets(img)
    true = np.array([true_ellipse_centre(t) for t in ts])
    d = np.linalg.norm(det.uv[:, None] - true[None], axis=2)
    assert len(det) == 4 and (d.min(0) < 0.06).all(), d.min(0)
    # next to a large region that clips (a lit part filling the view): found, and the frame says it clips
    surf = np.full((400, 640), 30.0, np.float32)
    surf[40:360, 100:540] = 255.0
    ts = [Target(C=at_pixel(560.3, 200.6, 250.0), n=tilted_normal(0.0), level=900.0),
          Target(C=at_pixel(320.4, 200.2, 250.0), n=tilted_normal(0.0), level=900.0)]  # the second inside it
    img = render(ts, size=(640, 400), surface=surf, seed=2, ss=4)
    det = detect_targets(img)
    true = np.array([true_ellipse_centre(t) for t in ts])
    d = np.linalg.norm(det.uv[:, None] - true[None], axis=2)
    assert len(det) == 2 and (d.min(0) < 0.06).all(), d.min(0)
    assert any("clips" in s for s in det.warnings)


@pytest.mark.parametrize("angle", [0.0, 10.0, 45.0, 90.0])
def test_a_bright_laser_line_through_a_target(angle):
    """A line as bright on the dot as the dot (and saturating far beyond on the surface) joins the dot's
    component across the ring; the split step finds the dot again (at 10 degrees the review lost it)."""
    t = one_target(**SAT)
    img, true = crop_render(t, seed=4, lines=((640.3, 400.7, angle, 900.0 / 0.3),))
    det = detect_targets(img)
    assert len(det) == 1, det.rejected
    assert np.linalg.norm(det.uv[0] - true) < 0.08


def test_the_dual_conic_against_the_other_centres():
    """The comparison of the record, on fixed seeds: the centroid is better on a clean unsaturated dot and
    fails with a laser line on the dot; the edge points on rays lock to the pixels."""
    from ohs.vision.targets import _detect

    def rms_of(method, n=10, **kw):
        es = []
        rng = np.random.default_rng(9)
        for s in range(n):
            t = one_target(u=640 + rng.uniform(0, 1), v=400 + rng.uniform(0, 1), **UNSAT)
            img, true = crop_render(t, seed=s, **kw)
            det = _detect(img, TargetParams(), method)
            assert len(det) == 1
            es.append(det.uv[0] - true)
        return float(np.sqrt((np.array(es) ** 2).mean()))
    dual, cen, edge = rms_of("dual"), rms_of("centroid"), rms_of("edge")
    assert dual < 0.012 and cen < 0.012 and edge > 2 * dual, (dual, cen, edge)
    line = dict(lines=((644.0, 400.0, 70.0, 300.0),))
    assert rms_of("dual", **line) < 0.04 < 0.1 < rms_of("centroid", **line)


# --------------------------------------------------------------------------- partly hidden targets (round 3)
def _occluded(share: float, level: float = 30.0, kind: str = "edge", **kw):
    """A 6 mm dot at 250 mm (saturated) with a straight nearer edge hiding ``share`` of its ring's middle
    circle (halfway between the dot's edge and the ring's outer edge), never its centre. ``kind="edge"``: one half-plane (10 and 25 %); ``"corner"``: the outside of a
    right-angled corner whose apex lies off the centre (two straight edges; 50 %); ``"outside"``: a
    half-plane just touching the ring's outside. Returns the image, the true centre and the dot's radius px."""
    t = one_target(**dict(SAT, **kw))
    half = 40
    pc = project(t.C)
    x0, y0 = int(pc[0]) - half, int(pc[1]) - half
    Kc = K.copy()
    Kc[0, 2] -= x0
    Kc[1, 2] -= y0
    cx, cy = project(t.C, Kc)
    r_dot = F * t.R / t.C[2]
    r_out = F * t.R_ring / t.C[2]
    r_mid = 0.5 * (r_dot + r_out)
    if kind == "edge":
        d = r_mid * np.cos(np.pi * share)
        fn = lambda x, y: (x - cx) * 0.8 + (y - cy) * 0.6 > d  # noqa: E731
    elif kind == "outside":
        fn = lambda x, y: (x - cx) * 0.8 + (y - cy) * 0.6 > r_out + 0.7  # noqa: E731
    else:  # covered: everything but the quadrant below-left of an apex at (cx + e, cy + e)
        phi = np.linspace(0, 2 * np.pi, 3600, endpoint=False)
        es = np.linspace(0.05, 1.0, 400) * r_mid
        hid = [np.mean((np.cos(phi) * r_mid > e) | (np.sin(phi) * r_mid > e)) for e in es]
        e = float(es[int(np.argmin(np.abs(np.array(hid) - share)))])
        fn = lambda x, y: (x - cx > e) | (y - cy > e)  # noqa: E731
    img = render([t], size=(2 * half, 2 * half), Kc=Kc, seed=3, occluder=(fn, level))
    return img, true_ellipse_centre(t, Kc), r_dot


@pytest.mark.parametrize("share, level, kind", [(0.25, 30.0, "edge"), (0.50, 30.0, "corner"),
                                                 (0.25, 150.0, "edge"), (0.50, 150.0, "corner")])
def test_a_partly_hidden_target_is_rejected(share, level, kind):
    """A nearer edge (grey, black or lit) hiding 10 to 50 % of the ring, but not the centre, is counted as hidden
    (a lit one that joins the dot's component reaches the crop's border: rejected there, counted)."""
    img, true, _ = _occluded(share, level, kind)
    det = detect_targets(img)
    near = [k for k in range(len(det)) if np.linalg.norm(det.uv[k] - true) < 3]
    assert not near, (share, level, det.uv)
    if level < 100:
        assert det.rejected["hidden"] >= 1, det.rejected
    else:
        assert det.rejected["hidden"] + det.rejected["border"] >= 1, det.rejected


def test_a_dark_edge_counts_only_where_it_cuts_the_dot():
    """A black nearer edge over the black ring changes nothing the centre is read from: kept, and exact. Where it
    cuts 1.5 px into the dot (a quarter of the ring hidden and more), the target is rejected as hidden."""
    t = one_target(**SAT)
    pc = project(t.C)
    x0, y0 = int(pc[0]) - 40, int(pc[1]) - 40
    Kc = K.copy()
    Kc[0, 2] -= x0
    Kc[1, 2] -= y0
    cx, cy = project(t.C, Kc)
    r_dot = F * t.R / t.C[2]
    for d, kept in ((r_dot + 1.5, True), (r_dot - 1.5, False)):
        fn = lambda x, y, d=d: (x - cx) * 0.6 - (y - cy) * 0.8 > d  # noqa: E731
        img = render([t], size=(80, 80), Kc=Kc, seed=4, occluder=(fn, 3.0))
        det = detect_targets(img)
        true = true_ellipse_centre(t, Kc)
        if kept:
            assert len(det) == 1 and np.linalg.norm(det.uv[0] - true) < 0.05, det.rejected
        else:
            assert len(det) == 0 and det.rejected["hidden"] == 1, det.rejected


def test_an_edge_touching_only_the_rings_outside_keeps_the_target():
    img, true, _ = _occluded(0.0, 30.0, "outside")
    det = detect_targets(img)
    assert len(det) == 1 and det.rejected["hidden"] == 0
    assert np.linalg.norm(det.uv[0] - true) < 0.05


@pytest.mark.parametrize("name, tk, rk", [
    ("tilt 65, saturated", dict(level=900.0, tilt=65.0, azimuth=30.0), {}),
    ("tilt 65, unsaturated", dict(level=220.0, tilt=65.0, azimuth=30.0), {}),
    ("3 mm at 400 mm", dict(level=900.0, R=1.5, z=400.0), {}),
    ("a laser line across the ring", dict(level=900.0), dict(lines=((652.0, 400.0, 80.0, 400.0),))),
    ("a laser line across the dot and ring", dict(level=220.0), dict(lines=((643.0, 400.0, 30.0, 300.0),))),
    ("projector dots on the ring", dict(level=220.0), dict(dots_dn=130.0, dot_spacing=8.0)),
    ("bright projector dots on the ring", dict(level=900.0), dict(dots_dn=250.0, dot_spacing=10.0)),
    ("a bright background", dict(level=900.0), dict(surface=240.0)),
    ("a dim dot on a grey surface", dict(level=60.0), dict(surface=30.0)),
])
def test_the_hidden_gate_keeps_healthy_targets(name, tk, rk):
    for s in range(3):
        img, true = crop_render(one_target(u=640.0 + 0.3 * s, v=400.4, **tk), seed=20 + s, **rk)
        det = detect_targets(img)
        k = int(np.argmin(np.linalg.norm(det.candidates_uv - true, axis=1)))
        assert det.candidates_fate[k] == "", (name, s, det.candidates_fate[k])  # projector dots may be "hidden"
        # (bright projector dots, 250 DN 10 px apart, can make one more, false, target beside it)
        assert np.linalg.norm(det.uv - true, axis=1).min() < 0.1, (name, s, det.rejected)


def test_the_hidden_gate_keeps_two_targets_close_together():
    ring = 3.0 + 2.5 * 250.0 / F + 0.01
    t1 = one_target(level=900.0, R_ring=ring)
    u1, v1 = project(t1.C)
    t2 = Target(C=at_pixel(u1 + 2 * 8.64 + 5.0, v1, 250.0), n=t1.n, R=3.0, R_ring=ring, level=900.0)
    x0, y0 = int(u1) - 40, int(v1) - 40
    Kc = K.copy()
    Kc[0, 2] -= x0
    Kc[1, 2] -= y0
    det = detect_targets(render([t1, t2], size=(110, 80), Kc=Kc, seed=2))
    assert len(det) == 2 and det.rejected["hidden"] == 0


# --------------------------------------------------------------------------- a line brighter than the film (x23h)
def film_line(d: float, laser_albedo: float, level: float = 100.0, angle: float = 80.0, seed: int = 0, du: float = 0.0,
              ring: float = 3.0):
    """An unsaturated 6 mm dot at 250 mm (``level`` DN, as the ball bar's in the laser frames) with a laser line across
    it as a chord ``d`` dot radii from its centre: 100 DN on the table, 5 DN on the black ring, ``laser_albedo`` x 100
    DN more on the film (the film sends the laser back to where it came from: to the camera beside the laser, 10 gives
    a line clipped at 255 over the dot; to the other camera much less, 0.5: 150 DN); the ring ``ring`` DN. Returns the
    image, the true centre."""
    t = one_target(u=640.0 + du, v=400.4, level=level, albedo=laser_albedo, ring_level=ring)
    r = F * t.R / t.C[2]
    pc = project(t.C)
    a = np.radians(angle)
    return crop_render(t, seed=seed, lines=((pc[0] - d * r * np.sin(a), pc[1] + d * r * np.cos(a), angle, 100.0),))


@pytest.mark.parametrize("angle", [80.0, 20.0])
def test_a_line_brighter_than_the_film_on_the_dot_is_not_taken(angle):
    """The ball-bar recordings at 150 mm camera spacing (x23h): a laser beside the right camera, its line across a dot
    near the dot's edge; the film sends the line back to that camera, so there it clips (255 on a dot of 100 DN) and
    its sides look like the dot's edge to the centre's fit: the right eye's centres were 0.26 to 0.85 px off with a
    sigma of 0.02, and targets were said to have moved or been replaced although nothing moved. Staged here: the
    line's return on the film 1000 DN, a chord 0.7 of the dot's radius from its centre (taken before x23h, 0.38 to
    0.41 px off). Such a view is not taken (``bright_line``, counted); a dot with no line, or with the line as dim as
    the other eye saw it (half the dot's contrast over its level), is kept."""
    d = 0.7
    for s in range(2):
        img, true = film_line(d, 10.0, angle=angle, seed=70 + s, du=0.3 * s)
        det = detect_targets(img)
        near = [k for k in range(len(det)) if np.linalg.norm(det.uv[k] - true) < 3]
        assert all(np.linalg.norm(det.uv[k] - true) < 0.1 for k in near), [det.uv[k] - true for k in near]
        assert not near and det.rejected["bright_line"] == 1, det.rejected
        for alb in (0.0, 0.5):
            img, true = film_line(d, alb, angle=angle, seed=70 + s, du=0.3 * s)
            det = detect_targets(img)
            assert len(det) == 1 and det.rejected["bright_line"] == 0, (alb, det.rejected)


@pytest.mark.parametrize("level", [130.0, 240.0])
@pytest.mark.parametrize("angle", [80.0, 20.0])
def test_a_clipped_line_on_a_bright_dot_is_not_taken(level, angle):
    """The review's R1: on a dot brighter than about 117 DN the line clips at 255 before it is 1.2 contrasts over the
    dot's level, so that rule cannot see it; staged as above at 130 and 240 DN, the centre was 0.32 to 0.38 px off with
    a sigma of 0.013 (kept before the second mend). A dot that does not clip itself (its level 2 noise sigmas under
    the clip at least) with clipped samples near its rim (0.7 to 0.85 of its radius) on a run of more than 15 % of its
    rays holds such a line: not taken (``bright_line``); the same dot without the line is kept."""
    for s in range(2):
        img, true = film_line(0.7, 10.0, level=level, angle=angle, seed=70 + s, du=0.3 * s)
        det = detect_targets(img)
        near = [k for k in range(len(det)) if np.linalg.norm(det.uv[k] - true) < 3]
        assert all(np.linalg.norm(det.uv[k] - true) < 0.1 for k in near), [det.uv[k] - true for k in near]
        assert not near and det.rejected["bright_line"] == 1, det.rejected
        img, true = film_line(0.7, 0.0, level=level, angle=angle, seed=70 + s, du=0.3 * s)
        det = detect_targets(img)
        assert len(det) == 1 and det.rejected["bright_line"] == 0, det.rejected

def _line_fate(d, alb, s, ring=3.0):
    """film_line on a dim dot (80 DN) as staged in x23h exp_pins2.py (seed 90 + s, angle 80 or 20 degrees): kept?"""
    img, true = film_line(d, alb, level=80.0, angle=(80.0, 20.0)[s % 2], seed=90 + s, du=0.3 * (s // 2), ring=ring)
    det = detect_targets(img)
    return bool(len(det)) and float(np.min(np.linalg.norm(det.uv - true, axis=1))) < 3, det.rejected["bright_line"]


def test_the_bright_line_limit_from_both_sides():
    """The pins of ``max_over`` (1.2 contrasts) and of the samples it reads (7 radii to ``over_reach``, 0.75 of the
    radius), on a dim dot (80 DN, ring 3 DN) with a line on its film a chord 0.6 of its radius from the centre: the
    line 1.08 to 1.17 contrasts over the level is kept (0.08 to 0.09 px off), 1.42 to 1.50 is not taken (x23h
    exp_pins2.py). A line (1.3 x 100 DN on the film) at 0.9 of the radius lies outside the samples' reach: kept,
    0.13 to 0.16 px off (with a reach of 0.95 not taken; exp_pins3.py); the tracker distrusts a view with a laser line
    that near."""
    for s in range(4):
        assert _line_fate(0.6, 1.0, s) == (True, 0), s
    for s in range(3):
        assert _line_fate(0.6, 1.3, s) == (False, 1), s
    for s in (0, 1, 3):
        assert _line_fate(0.9, 1.3, s) == (True, 0), s


def test_the_bright_line_limit_counts_from_the_ring():
    """The limit is the level plus 1.2 times the contrast (level less ring), not 2.2 times the level: with a ring of 10
    DN under a dot of 80 DN, a line 1.21 to 1.28 contrasts over the level (only 1.04 to 1.13 times the level) is not
    taken (x23h exp_pins2.py)."""
    for s in range(3):
        assert _line_fate(0.6, 1.0, s, ring=10.0) == (False, 1), s

def ball_in_front(cover: float, seed: int = 0, du: float = 0.0):
    """A small, tilted, unsaturated target as the ball bar's far ones (6 mm at 400 mm, tilted 55 degrees, 55 DN: half
    axes about 5.4 and 3.1 px, perimeter about 25 px) with a ball's silhouette (radius 40 px, 45 DN) in front of it
    from one side, reaching ``cover`` px inside the ring's outer edge (its ring 3.6 px wide along the major axis).
    Returns the image and the true centre."""
    t = one_target(u=640.0 + du, v=400.4, z=400.0, tilt=55.0, azimuth=90.0, level=55.0)
    half = 30
    pc = project(t.C)
    x0, y0 = int(pc[0]) - half, int(pc[1]) - half
    Kc = K.copy()
    Kc[0, 2] -= x0
    Kc[1, 2] -= y0
    cx, cy = project(t.C, Kc)
    r_out, rb, ang = F * t.R_ring / t.C[2], 40.0, np.radians(200.0)
    bx, by = cx + (r_out - cover + rb) * np.cos(ang), cy + (r_out - cover + rb) * np.sin(ang)
    fn = lambda x, y: (x - bx) ** 2 + (y - by) ** 2 < rb ** 2  # noqa: E731
    return render([t], size=(2 * half, 2 * half), Kc=Kc, seed=seed, occluder=(fn, 45.0)), true_ellipse_centre(t, Kc)


def small_target_behind(R: float, z: float, tilt: float, level: float, cover: float, seed: int = 0):
    """A target ``R`` mm in radius at ``z`` mm, tilted ``tilt`` degrees, ``level`` DN, with a ball's silhouette (radius 40
    px, 45 DN) over its ring from one side, ``cover`` px inside the ring's outer edge. The image and the true centre."""
    t = one_target(u=640.3, v=400.4, z=z, R=R, tilt=tilt, azimuth=90.0, level=level)
    half = 30
    pc = project(t.C)
    x0, y0 = int(pc[0]) - half, int(pc[1]) - half
    Kc = K.copy()
    Kc[0, 2] -= x0
    Kc[1, 2] -= y0
    cx, cy = project(t.C, Kc)
    r_out, rb, ang = F * t.R_ring / t.C[2], 40.0, np.radians(200.0)
    bx, by = cx + (r_out - cover + rb) * np.cos(ang), cy + (r_out - cover + rb) * np.sin(ang)
    fn = lambda x, y: (x - bx) ** 2 + (y - by) ** 2 < rb ** 2  # noqa: E731
    return render([t], size=(2 * half, 2 * half), Kc=Kc, seed=seed, occluder=(fn, 45.0)), true_ellipse_centre(t, Kc)


@pytest.mark.parametrize("case", ["6 mm 400 cover 2.5", "6 mm 400 cover 3", "6 mm 400 cover 3.5", "6 mm 400 cover 4",
                                  "6 mm 400 cover 5", "3 mm 300 cover 3", "3 mm 300 cover 4"])
def test_a_ball_over_the_ring_of_a_small_target_is_seen(case):
    """The ball-bar recordings (x23h): far, tilted targets coming out from behind a ball in one eye, their centres 0.3 to
    2.8 px off; targets were said to have moved or been replaced although nothing moved. The ball over the ring lights
    a few px of it, under the lit arc's floor of 10 px (kept for a laser line across the ring, which is harmless), but
    it covers the ring and what lies beyond it along one arc (a line across the ring is a band a few px wide, dark
    again beyond). Staged (the review's cases, R2: before the second mend 0.21 to 1.21 px off, kept): no view more
    than 0.15 px off is taken, and the refused ones are counted as hidden."""
    if case.startswith("6 mm"):
        cover = float(case.split()[-1])
        imgs = [ball_in_front(cover, seed=50 + s, du=0.3 * (s % 3)) for s in range(6)]
    else:
        imgs = [small_target_behind(1.5, 300.0, 55.0, 55.0, float(case.split()[-1]), seed=s) for s in range(6)]
    n_hidden = 0
    for img, true in imgs:
        det = detect_targets(img)
        near = [k for k in range(len(det)) if np.linalg.norm(det.uv[k] - true) < 3]
        assert all(np.linalg.norm(det.uv[k] - true) < 0.15 for k in near), [det.uv[k] - true for k in near]
        n_hidden += det.rejected["hidden"]
    assert n_hidden >= 3, n_hidden


def test_a_ball_just_touching_the_ring_keeps_the_target():
    """The other side of the covered-arc rule: a ball reaching 1 px into the ring's outer edge leaves the centre within
    0.1 px (staged as above): kept."""
    for s in range(6):
        img, true = ball_in_front(1.0, seed=50 + s, du=0.3 * (s % 3))
        det = detect_targets(img)
        assert len(det) == 1 and np.linalg.norm(det.uv[0] - true) < 0.1, (s, det.rejected)


@pytest.mark.parametrize("R, z, level, d", [(3.0, 450.0, 220.0, 1.3), (3.0, 450.0, 220.0, 1.5), (3.0, 450.0, 100.0, 1.3),
                                            (1.5, 250.0, 100.0, 1.3), (1.5, 250.0, 220.0, 1.3)])
def test_a_laser_line_across_the_dark_ring_keeps_small_targets(R, z, level, d):
    """The review's R3: a laser line (300 DN on the surface) across the dark ring of a small or far target, a chord ``d``
    dot radii from the centre, lights the ring along 4 to 7 px, more than 15 % of a small target's perimeter; the views
    stay within 0.12 px (before x23h kept 100 %; the first mend's floor of 4 px refused up to all of them). Kept: the
    lit arc's floor is 10 px again, and a line is no covered arc."""
    rng = np.random.default_rng(int(10 * R + z + level + 10 * d))
    for s in range(8):
        t = one_target(R=R, z=z, level=level, u=640.0 + rng.uniform(0, 1), v=400.0 + rng.uniform(0, 1))
        rpx = F * R / z
        pc = project(t.C)
        a = np.radians(rng.uniform(0, 180))
        img, true = crop_render(t, seed=s, lines=((pc[0] - d * rpx * np.sin(a), pc[1] + d * rpx * np.cos(a),
                                                   float(np.degrees(a)), 300.0),))
        det = detect_targets(img)
        near = [k for k in range(len(det)) if np.linalg.norm(det.uv[k] - true) < 2]
        assert len(near) == 1 and np.linalg.norm(det.uv[near[0]] - true) < 0.15, (s, det.rejected)


def test_a_short_lit_arc_on_a_tiny_target_is_kept():
    """A laser line across the ring of a 3 mm dot at 400 mm (100 DN, perimeter about 17 px) lights 2.1 to 3.1 px of it,
    12 to 18 % of its perimeter; its centre stays within 0.13 px (x23h exp_small_line.py), and the tracker distrusts it
    for the line: kept."""
    for s in range(3):
        t = one_target(u=640.0 + 0.3 * s, v=400.4, level=100.0, R=1.5, z=400.0)
        ro = F * t.R_ring / t.C[2]
        pc = project(t.C)
        a = np.radians(80.0)
        img, true = crop_render(t, half=30, seed=80 + s,
                                lines=((pc[0] - 1.28 * ro * np.sin(a), pc[1] + 1.28 * ro * np.cos(a), 80.0, 300.0),))
        det = detect_targets(img)
        assert len(det) == 1 and det.rejected["hidden"] == 0, (s, det.rejected)
        assert np.linalg.norm(det.uv[0] - true) < 0.2