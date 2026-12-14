"""A closed mesh cut into cubes (FEATURE_PLAN X5).

A cube is inside when its centre is: rays along +z through the centres of each column of cubes cross the mesh, and
the crossings below a centre are counted (odd: inside). The rays are moved by a tiny, fixed offset off the column
centres so that they do not run exactly through a mesh edge or vertex on a part drawn on a grid.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

#: the rays' offset off the column centres, in pitches (irrational-looking, fixed: results repeat)
_RAY_OFFSET = (1.234567e-4, 2.718281e-4)


@dataclass
class VoxelGrid:
    """Cubes of side ``pitch`` mm; cube ``(i, j, k)`` spans ``origin + (i, j, k) * pitch`` to one pitch more.
    ``solid[i, j, k]`` is True inside the part; ``fraction`` (same shape, or None) the share of each cube inside it."""

    origin: np.ndarray
    pitch: float
    solid: np.ndarray
    fraction: np.ndarray | None = None

    @property
    def shape(self) -> tuple[int, int, int]:
        return tuple(int(x) for x in self.solid.shape)  # type: ignore[return-value]

    def centres(self, idx: np.ndarray) -> np.ndarray:
        """Centres (k, 3) of the cubes of index (k, 3)."""
        return self.origin + (np.asarray(idx, np.float64) + 0.5) * self.pitch


def grid_for(V: np.ndarray, pitch: float, pad: int = 1) -> tuple[np.ndarray, tuple[int, int, int]]:
    """The origin and shape of a grid of cubes of ``pitch`` round the points ``V``, ``pad`` empty cubes on each side."""
    lo, hi = V.min(axis=0), V.max(axis=0)
    n = np.ceil((hi - lo) / pitch).astype(int) + 2 * pad
    origin = lo - pad * pitch - 0.5 * (n * pitch - (hi - lo) - 2 * pad * pitch)
    return origin, (int(n[0]), int(n[1]), int(n[2]))


def voxelize(V: np.ndarray, F: np.ndarray, pitch: float, pad: int = 1, origin: np.ndarray | None = None,
             shape: tuple[int, int, int] | None = None) -> VoxelGrid:
    """The cubes of side ``pitch`` whose centres lie inside the closed mesh ``(V, F)``."""
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    if origin is None or shape is None:
        origin, shape = grid_for(V, pitch, pad)
    nx, ny, nz = shape
    origin = np.asarray(origin, np.float64)
    # ray (i, j) runs through x = origin.x + (i + 0.5 + off) * pitch, and likewise in y
    ox = origin[0] + (0.5 + _RAY_OFFSET[0]) * pitch
    oy = origin[1] + (0.5 + _RAY_OFFSET[1]) * pitch
    A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    xs = np.stack([A[:, 0], B[:, 0], C[:, 0]], 1)
    ys = np.stack([A[:, 1], B[:, 1], C[:, 1]], 1)
    i0 = np.clip(np.ceil((xs.min(1) - ox) / pitch).astype(np.int64), 0, nx)
    i1 = np.clip(np.floor((xs.max(1) - ox) / pitch).astype(np.int64), -1, nx - 1)
    j0 = np.clip(np.ceil((ys.min(1) - oy) / pitch).astype(np.int64), 0, ny)
    j1 = np.clip(np.floor((ys.max(1) - oy) / pitch).astype(np.int64), -1, ny - 1)
    ci, cj = np.maximum(i1 - i0 + 1, 0), np.maximum(j1 - j0 + 1, 0)
    cnt = ci * cj
    keep = np.flatnonzero(cnt > 0)
    toggles = np.zeros((nx, ny, nz + 1), np.int32)
    # in chunks of triangles, every (triangle, ray) pair inside its xy box
    chunk_pairs = 4_000_000
    start = 0
    csum = np.cumsum(cnt[keep])
    while start < len(keep):
        base = csum[start - 1] if start else 0
        stop = int(np.searchsorted(csum, base + chunk_pairs, side="right"))
        stop = max(stop, start + 1)
        t = keep[start:stop]
        n_t = cnt[t]
        tri = np.repeat(t, n_t)
        off = np.arange(len(tri)) - np.repeat(np.cumsum(n_t) - n_t, n_t)
        ii = i0[tri] + off % ci[tri]
        jj = j0[tri] + off // ci[tri]
        px, py = ox + ii * pitch, oy + jj * pitch
        a, b, c = A[tri], B[tri], C[tri]
        # barycentric coordinates in xy
        d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
        ok = np.abs(d) > 1e-18
        d = np.where(ok, d, 1.0)
        l1 = ((b[:, 1] - c[:, 1]) * (px - c[:, 0]) + (c[:, 0] - b[:, 0]) * (py - c[:, 1])) / d
        l2 = ((c[:, 1] - a[:, 1]) * (px - c[:, 0]) + (a[:, 0] - c[:, 0]) * (py - c[:, 1])) / d
        l3 = 1.0 - l1 - l2
        hit = ok & (l1 >= 0) & (l2 >= 0) & (l3 >= 0)
        z = l1 * a[:, 2] + l2 * b[:, 2] + l3 * c[:, 2]
        # the first cube whose centre lies above the crossing toggles
        kz = np.clip(np.ceil((z - origin[2]) / pitch - 0.5).astype(np.int64), 0, nz)
        np.add.at(toggles, (ii[hit], jj[hit], kz[hit]), 1)
        start = stop
    solid = (np.cumsum(toggles, axis=2)[:, :, :nz] % 2).astype(bool)
    return VoxelGrid(origin, float(pitch), solid)


def pitch_for(V: np.ndarray, volume_mm3: float, max_cubes: int) -> float:
    """A pitch that cuts a part of ``volume_mm3`` into about ``max_cubes`` cubes, and at most a quarter of its
    smallest side: at least four cubes across it."""
    ext = V.max(axis=0) - V.min(axis=0)
    p = (max(volume_mm3, 1e-9) / max_cubes) ** (1.0 / 3.0)
    return float(min(p, max(ext.min(), 1e-6) / 4.0))


def voxelize_fraction(V: np.ndarray, F: np.ndarray, pitch: float, sub: int = 4, pad: int = 1) -> VoxelGrid:
    """The cubes of side ``pitch`` that hold any of the part, each with the share of it inside (``fraction``, from
    ``sub``³ smaller cubes): a cube at the surface counts for the material it holds, so the volume and the stiffness
    do not depend on how the grid falls on the part."""
    V = np.asarray(V, np.float64)
    origin, shape = grid_for(V, pitch, pad)
    fine = voxelize(V, F, pitch / sub, origin=origin, shape=(shape[0] * sub, shape[1] * sub, shape[2] * sub))
    frac = fine.solid.reshape(shape[0], sub, shape[1], sub, shape[2], sub).mean(axis=(1, 3, 5))
    return VoxelGrid(origin, float(pitch), frac > 0, frac)
