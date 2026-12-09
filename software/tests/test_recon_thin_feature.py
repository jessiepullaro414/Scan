"""Fusion keeps a feature narrower than its brick-search step (ENGINE_PLAN SR1, thin-parts rule).

The confidence TSDF fuses a frame only into the bricks its brick search reaches. Today the search reads one pixel
per ``_step`` x ``_step`` block (4 x 4 at 1280 px and 1 mm voxels), so a strip 3 px wide that stands 50 mm proud
of a plane and falls between the sampled columns gets no brick, hence no observation, and is missing from the
mesh however many frames see it.

The scene is the probe of VALIDATION.md "A probe of fusion and thin features", changed so that it tests this
limit alone: the strip is 1.8 mm wide, wider than a voxel (the probe's 0.5 mm strip is also narrower than a voxel,
a separate limit), and the camera moves along the strip, so its columns stay where they are. 160 rows, seconds.
The block search (``block_search=True``; off by default, see ENGINE_PLAN SR1) reaches it; with the search off (the
samples alone) it is missing, and the control, the same strip over a sampled column, is meshed either way.
"""
from __future__ import annotations

import numpy as np
import pytest

from ohs.geometry import make_se3
from ohs.track.recon_tsdf import ConfidenceTsdf

W, H, FX = 1280, 160, 720.0
CX, CY = (W - 1) / 2, (H - 1) / 2
K = np.array([[FX, 0, CX], [0, FX, CY], [0, 0, 1.0]])
ZP, ZS = 480.0, 430.0  # the plane, the strip's top (mm); 0.6 mm a pixel at the strip
# ten frames, the camera moved 0.05..0.3 mm each frame along the strip (y)
SHIFTS = [0.0, 0.0714, 0.1806, 0.4309, 0.6265, 0.7, 0.8583, 1.0281, 1.118, 1.3516]


def strip_x(u0: int, n_px: int = 3) -> tuple[float, float]:
    """World x range of a strip covering pixel columns u0 .. u0 + n_px - 1, at z = ZS."""
    return (u0 - 0.5 - CX) / FX * ZS, (u0 + n_px - 0.5 - CX) / FX * ZS


def depth(T: np.ndarray, xr: tuple[float, float]) -> np.ndarray:
    vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
    d = np.stack([(us - CX) / FX, (vs - CY) / FX, np.ones_like(us)], axis=-1) @ T[:3, :3].T
    lam_s = (ZS - T[2, 3]) / d[..., 2]
    xs = T[0, 3] + lam_s * d[..., 0]
    on = (xs >= xr[0]) & (xs <= xr[1])
    return np.where(on, lam_s, (ZP - T[2, 3]) / d[..., 2]).astype(np.float32)


def strip_top_vertices(u0: int, block_search: bool | None = None) -> int:
    """Mesh vertices on the strip's top after the ten frames (processor path)."""
    pytest.importorskip("open3d")
    xr = strip_x(u0)
    v = ConfidenceTsdf(K, (W, H), backend="cpu", block_search=block_search)  # defaults: 1 mm voxels, trunc 4 mm
    assert v._step == 4  # the case of the finding: one sampled pixel per 4 x 4 block (columns 2, 6, ..., 642, 646)
    for sy in SHIFTS:
        T = make_se3(np.eye(3), np.array([0.0, sy, 0.0]))
        v.integrate(depth(T, xr), None, T)
    V, _, _ = v.extract_mesh()
    return int((np.abs(V[:, 2] - ZS) < 2.0 * v.voxel_mm).sum()) if len(V) else 0


@pytest.mark.parametrize("block_search", [True, False])
def test_thin_strip_on_a_sampled_column_is_meshed(block_search):
    """Control: the strip on columns 641..643 holds the sampled column 642; it is meshed with the search or without."""
    assert strip_top_vertices(641, block_search) > 0


def test_thin_strip_between_samples_is_meshed():
    """SR1: the strip on columns 643..645 lies between the sampled columns 642 and 646 in every frame. The block
    search reaches it; the samples alone (the search off) never do, so it gets no observation at all. The search is
    off by default: a strip narrower than a voxel can be lost with it (ENGINE_PLAN SR1); this tests the switch."""
    assert strip_top_vertices(643, block_search=True) > 0
    assert strip_top_vertices(643, block_search=False) == 0


# --------------------------------------------------------------------------- strips narrower than a voxel (SR1b)
# VALIDATION.md's sweep (subvoxel.py of SR1): a strip w mm wide standing 50 mm proud of a plane, seen by a camera
# that moves ACROSS it, -20 .. +20 mm, over 30 frames; 1280 x 64 px, fx 720, 1 mm voxels, trunc 4 mm. With the
# block search on, more bricks are fused in more frames, and the voxel whose centre pixel lands on the plane is
# carved: strips of 0.3 and 0.5 mm that the samples alone mesh were lost. With the footprint read (SR1b) the voxel
# reads the strip in its footprint instead.
SW_, SH_, SZS, SZP = 1280, 64, 250.0, 300.0
SK_ = np.array([[FX, 0, (SW_ - 1) / 2], [0, FX, (SH_ - 1) / 2], [0, 0, 1.0]])


def sweep_depth(tx: float, x0: float, wd: float) -> np.ndarray:
    """Depth of a camera at (tx, 0, 0) looking along +z: the strip x0 +- wd/2 from SZS to SZP (its top and side
    walls), the plane at SZP, 30 mm of it either side of the strip."""
    vs, us = np.mgrid[0:SH_, 0:SW_].astype(np.float64)
    a = (us - SK_[0, 2]) / FX
    xl, xr = x0 - wd / 2, x0 + wd / 2
    xs = tx + SZS * a
    zhit = np.where((xs >= xl) & (xs <= xr), SZS, np.inf)
    with np.errstate(divide="ignore", invalid="ignore"):
        for xw in (xl, xr):
            zw = (xw - tx) / a
            zhit = np.where((zw > SZS) & (zw <= SZP) & (zw < zhit), zw, zhit)
    xp = tx + SZP * a
    zhit = np.where(np.isinf(zhit), SZP, zhit)
    keep = np.abs(np.where(zhit == SZP, xp, xs) - x0) < 30.0
    return np.where(keep, zhit, 0.0).astype(np.float32)


def sweep_strip(wd: float, phase: float, block_search: bool, footprint: bool) -> tuple[int, int]:
    """(vertices on the strip, of them on its top) after the 30-frame sweep; the strip's centre on column
    643 + phase at the middle frame. Needs Open3D: the mesh is made by its marching cubes (``extract_mesh``)."""
    pytest.importorskip("open3d")
    x0 = (643 + phase - SK_[0, 2]) / FX * SZS
    v = ConfidenceTsdf(SK_, (SW_, SH_), backend="cpu", block_search=block_search, footprint=footprint)
    for tx in np.linspace(-20.0, 20.0, 30):
        v.integrate(sweep_depth(tx, x0, wd), None, make_se3(np.eye(3), np.array([tx, 0.0, 0.0])))
    V, _, _ = v.extract_mesh()
    if not len(V):
        return 0, 0
    strip = (np.abs(V[:, 1]) < 0.35 * SH_ / FX * SZS) & (V[:, 2] < SZP - 5.0) & (np.abs(V[:, 0] - x0) < 6.0)
    return int(strip.sum()), int((strip & (np.abs(V[:, 2] - SZS) < 2.0)).sum())


@pytest.mark.parametrize("wd,phase", [(0.3, 0.0), (0.5, 0.0), (0.5, 1 / 3)])
def test_strips_narrower_than_a_voxel_the_block_search_lost_are_meshed_with_the_footprint(wd, phase):
    """SR1b: the strips the block search lost (their top, or all of it) are meshed with the footprint read, top
    and all; without it (the block search alone) the top is lost, as VALIDATION.md's sweep found."""
    assert sweep_strip(wd, phase, True, False)[1] < sweep_strip(wd, phase, False, False)[1]  # SR1's loss
    n, top = sweep_strip(wd, phase, True, True)
    assert n > 0 and top > 0, (n, top)


@pytest.mark.parametrize("wd", [0.3, 0.5, 0.7, 1.0])
def test_the_footprint_loses_no_strip_that_is_meshed_today(wd):
    """SR1b, the samples alone (the block search off): every strip that is meshed today, and its top, is meshed with
    the footprint read too, with at least 80 % of today's vertices on it and on its top, at three sub-pixel
    positions."""
    for phase in (0.0, 1 / 3, 2 / 3):
        n0, top0 = sweep_strip(wd, phase, False, False)
        n1, top1 = sweep_strip(wd, phase, False, True)
        assert (n1 > 0 or n0 == 0) and (top1 > 0 or top0 == 0), (wd, phase, n0, top0, n1, top1)
        assert n1 >= 0.8 * n0 and top1 >= 0.8 * top0, (wd, phase, n0, top0, n1, top1)
