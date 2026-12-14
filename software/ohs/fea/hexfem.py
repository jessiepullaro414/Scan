"""Linear-elastic finite elements on cubes (FEATURE_PLAN X5).

Each solid cube of a :class:`~ohs.fea.voxelize.VoxelGrid` is an eight-node brick of the same material (its
stiffness can be scaled per cube: a lattice's own stiffness). The global matrix is never built: the conjugate
gradient method multiplies by it cube by cube (gather, 24 x 24 product, scatter), with the diagonal as the
preconditioner. Memory is a few arrays the size of the cube count, so 100,000 cubes fit easily; time grows with the
number of iterations, which grows with how long and thin the part is.

Units: mm, N, MPa (N/mm²). Strains are engineering strains (exx, eyy, ezz, gxy, gyz, gzx).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from ohs.fea.voxelize import VoxelGrid

#: the corners of a brick: n = a + 2 b + 4 c for (a, b, c) in {0, 1}³
CORNERS = np.array([[a, b, c] for c in (0, 1) for b in (0, 1) for a in (0, 1)], np.int64)


def elasticity(E: float, nu: float) -> np.ndarray:
    """The isotropic 6 x 6 elasticity matrix."""
    lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    mu = E / (2 * (1 + nu))
    D = np.zeros((6, 6))
    D[:3, :3] = lam
    D[np.arange(3), np.arange(3)] += 2 * mu
    D[np.arange(3, 6), np.arange(3, 6)] = mu
    return D


def strain_matrix(xi: np.ndarray, h: float) -> np.ndarray:
    """B (6 x 24) of a cube of side ``h`` at the natural coordinates ``xi`` in [-1, 1]³."""
    s = 2.0 * CORNERS - 1.0  # (8, 3)
    one = 1.0 + s * xi[None, :]  # (8, 3)
    dN = np.empty((8, 3))
    dN[:, 0] = s[:, 0] * one[:, 1] * one[:, 2] / 8.0
    dN[:, 1] = s[:, 1] * one[:, 0] * one[:, 2] / 8.0
    dN[:, 2] = s[:, 2] * one[:, 0] * one[:, 1] / 8.0
    dN *= 2.0 / h  # d/dx = (2/h) d/dxi
    B = np.zeros((6, 24))
    for n in range(8):
        dx, dy, dz = dN[n]
        c = 3 * n
        B[0, c] = dx
        B[1, c + 1] = dy
        B[2, c + 2] = dz
        B[3, c], B[3, c + 1] = dy, dx
        B[4, c + 1], B[4, c + 2] = dz, dy
        B[5, c], B[5, c + 2] = dz, dx
    return B


def brick_stiffness(E: float, nu: float, h: float) -> np.ndarray:
    """The 24 x 24 stiffness of a cube of side ``h`` (2 x 2 x 2 Gauss points)."""
    D = elasticity(E, nu)
    g = 1.0 / np.sqrt(3.0)
    K = np.zeros((24, 24))
    for c in (-g, g):
        for b in (-g, g):
            for a in (-g, g):
                B = strain_matrix(np.array([a, b, c]), h)
                K += B.T @ D @ B
    return K * (h / 2.0) ** 3


def von_mises(S: np.ndarray) -> np.ndarray:
    """Von Mises stress of stresses (k, 6) in the order (sxx, syy, szz, txy, tyz, tzx)."""
    sx, sy, sz, txy, tyz, tzx = (S[:, i] for i in range(6))
    return np.sqrt(0.5 * ((sx - sy) ** 2 + (sy - sz) ** 2 + (sz - sx) ** 2) + 3.0 * (txy ** 2 + tyz ** 2 + tzx ** 2))


@dataclass
class Bricks:
    """The solid cubes of a grid as bricks: ``cells`` (ne, 3) their indices, ``nodes`` (nn,) the global numbers of the
    corners in use (``(i (ny+1) + j) (nz+1) + k`` on a grid of nodes one larger than the cubes), ``conn`` (ne, 8)
    each brick's corners as rows of ``nodes``."""

    grid: VoxelGrid
    cells: np.ndarray
    nodes: np.ndarray
    conn: np.ndarray

    @property
    def node_shape(self) -> tuple[int, int, int]:
        nx, ny, nz = self.grid.shape
        return nx + 1, ny + 1, nz + 1

    def node_ijk(self) -> np.ndarray:
        return np.stack(np.unravel_index(self.nodes, self.node_shape), axis=1)

    def node_xyz(self) -> np.ndarray:
        return self.grid.origin + self.node_ijk() * self.grid.pitch


def bricks_of(grid: VoxelGrid) -> Bricks:
    cells = np.argwhere(grid.solid)
    ns = (grid.shape[0] + 1, grid.shape[1] + 1, grid.shape[2] + 1)
    corner = cells[:, None, :] + CORNERS[None, :, :]  # (ne, 8, 3)
    g = np.ravel_multi_index((corner[..., 0], corner[..., 1], corner[..., 2]), ns)
    nodes, inv = np.unique(g, return_inverse=True)
    return Bricks(grid, cells, nodes, inv.reshape(-1, 8).astype(np.int64))


@dataclass
class Solution:
    u: np.ndarray  # (nn, 3) displacement of each node in use, mm
    stress: np.ndarray  # (ne, 6) at each brick's centre, MPa
    von_mises: np.ndarray  # (ne,) MPa
    iterations: int
    relative_residual: float
    converged: bool
    info: dict = field(default_factory=dict)


class Cancelled(Exception):
    """Raised by a progress callback to stop the solve."""


def solve(br: Bricks, E: float, nu: float, fixed: np.ndarray, forces: np.ndarray, scale: np.ndarray | None = None,
          rtol: float = 1e-6, max_iter: int = 20000,
          progress: Callable[[float, str], None] | None = None) -> Solution:
    """Displacements and stresses of the bricks ``br`` held at the nodes ``fixed`` (bool (nn,) or (nn, 3)) under the
    nodal forces ``forces`` (nn, 3) in N. ``scale`` (ne,): each brick's stiffness as a share of the material's (a
    cube only partly inside the part, or a lattice). The stresses are those of the material itself (D times the
    strain), not scaled."""
    h = br.grid.pitch
    KE = brick_stiffness(E, nu, h)
    ne, nn = len(br.conn), len(br.nodes)
    s = np.ones(ne) if scale is None else np.asarray(scale, np.float64)
    edofs = (3 * br.conn[:, :, None] + np.arange(3)[None, None, :]).reshape(ne, 24)
    flat = edofs.ravel()
    ndof = 3 * nn
    fixed = np.asarray(fixed, bool)
    fx = np.repeat(fixed[:, None], 3, axis=1) if fixed.ndim == 1 else fixed
    free = ~fx.ravel()
    f = np.asarray(forces, np.float64).ravel().copy()
    f[~free] = 0.0
    diag = np.bincount(flat, (s[:, None] * np.diag(KE)[None, :]).ravel(), minlength=ndof)
    inv_d = np.where(free & (diag > 0), 1.0 / np.where(diag > 0, diag, 1.0), 0.0)

    def K(x):
        y = np.bincount(flat, ((x[edofs] @ KE) * s[:, None]).ravel(), minlength=ndof)
        y[~free] = 0.0
        return y

    x = np.zeros(ndof)
    fn = float(np.linalg.norm(f))
    if fn == 0.0:
        return Solution(np.zeros((nn, 3)), np.zeros((ne, 6)), np.zeros(ne), 0, 0.0, True)
    r = f.copy()
    z = inv_d * r
    p = z.copy()
    rz = float(r @ z)
    it, rel = 0, 1.0
    log_goal = np.log(rtol)
    for it in range(1, max_iter + 1):
        Ap = K(p)
        alpha = rz / float(p @ Ap)
        x += alpha * p
        r -= alpha * Ap
        rel = float(np.linalg.norm(r)) / fn
        if rel < rtol:
            break
        z = inv_d * r
        rz_new = float(r @ z)
        p = z + (rz_new / rz) * p
        rz = rz_new
        if progress is not None and it % 25 == 0:
            progress(min(0.99, max(0.0, np.log(max(rel, 1e-300)) / log_goal)), f"solving: {it} steps")
    u = x.reshape(nn, 3)
    B0 = strain_matrix(np.zeros(3), h)
    D = elasticity(E, nu)
    strain = x[edofs] @ B0.T  # (ne, 6)
    stress = strain @ D.T
    sol = Solution(u, stress, von_mises(stress), it, rel, rel < rtol, {"dofs": int(free.sum()), "bricks": ne})
    sol.node_stress = node_stress(br, x[edofs], D, h, s)
    return sol


def node_stress(br: Bricks, ue: np.ndarray, D: np.ndarray, h: float, s: np.ndarray) -> np.ndarray:
    """Stress (nn, 6) at each node: each brick's stress at that corner, averaged over the bricks that share it,
    weighted by their stiffness share (what a surface reads: a brick's centre lies half a pitch inside)."""
    nn = len(br.nodes)
    acc = np.zeros((nn, 6))
    cnt = np.zeros(nn)
    for n in range(8):
        Bn = strain_matrix(2.0 * CORNERS[n] - 1.0, h)
        Sn = (ue @ Bn.T) @ D.T
        cnt += np.bincount(br.conn[:, n], s, minlength=nn)
        for c in range(6):
            acc[:, c] += np.bincount(br.conn[:, n], Sn[:, c] * s, minlength=nn)
    return acc / np.where(cnt > 0, cnt, 1.0)[:, None]
