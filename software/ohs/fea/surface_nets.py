"""A closed surface from a field sampled on a grid: naive surface nets (FEATURE_PLAN X5).

One vertex in each grid cell whose corners change sign, at the mean of the cell's edge crossings; one quad (two
triangles) across each grid edge that changes sign, joining the four cells round it. The field is negative inside.
The grid must be positive on its border (the caller pads it), so the surface is closed. Triangles face outwards
(towards the positive side).
"""
from __future__ import annotations

import numpy as np

# the 12 edges of a cell as pairs of corners (dx, dy, dz)
_C = np.array([[a, b, c] for c in (0, 1) for b in (0, 1) for a in (0, 1)])
_EDGES = [(i, j) for i in range(8) for j in range(i + 1, 8) if np.abs(_C[i] - _C[j]).sum() == 1]


def resolve_saddles(inside: np.ndarray, f: np.ndarray, max_rounds: int = 20) -> int:
    """Squares of four samples whose inside corners lie diagonally (a saddle) would give an edge shared by four
    triangles. Each such square's inside corner nearest zero is put outside (in place), until none is left; returns
    how many samples were changed. Thin necks of the inside are cut, never joined: for a lattice's cavities this
    keeps material."""
    changed = 0
    for _ in range(max_rounds):
        n_round = 0
        for ax in range(3):
            o1, o2 = [(1, 2), (2, 0), (0, 1)][ax]
            s = [slice(None)] * 3

            def view(d1, d2, arr):
                q = list(s)
                q[o1] = slice(d1, arr.shape[o1] - 1 + d1)
                q[o2] = slice(d2, arr.shape[o2] - 1 + d2)
                return arr[tuple(q)]

            a, b, c, d = view(0, 0, inside), view(1, 0, inside), view(0, 1, inside), view(1, 1, inside)
            sad = (a == d) & (b == c) & (a != b)
            if not sad.any():
                continue
            idx = np.argwhere(sad)
            # the inside pair of each saddle: (0,0)+(1,1) when a is inside, else (1,0)+(0,1)
            a_in = a[tuple(idx.T)]
            p1, p2 = idx.copy(), idx.copy()
            p1[:, o1] += np.where(a_in, 0, 1)
            p2[:, o1] += np.where(a_in, 1, 0)
            p2[:, o2] += 1
            f1, f2 = f[tuple(p1.T)], f[tuple(p2.T)]
            pick = np.where((np.abs(f1) <= np.abs(f2))[:, None], p1, p2)
            pick = np.unique(pick, axis=0)
            pick = pick[inside[tuple(pick.T)]]
            inside[tuple(pick.T)] = False
            f[tuple(pick.T)] = np.float32(1e-4)
            n_round += len(pick)
        changed += n_round
        if not n_round:
            break
    return changed


def surface_nets(f: np.ndarray, origin, pitch: float, manifold: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """``(V, F)`` of the surface f = 0 of the samples ``f[i, j, k]`` at ``origin + (i, j, k) * pitch``. With
    ``manifold`` the saddles are resolved first (:func:`resolve_saddles`, on a copy), so no edge is shared by more
    than two triangles."""
    f = np.array(f, np.float32, copy=True) if manifold else np.asarray(f, np.float32)
    nx, ny, nz = f.shape
    inside = f < 0
    if manifold:
        resolve_saddles(inside, f)
    # cells with mixed corners
    cs = (nx - 1, ny - 1, nz - 1)
    cnt = np.zeros(cs, np.int8)
    for a, b, c in _C:
        cnt += inside[a:a + cs[0], b:b + cs[1], c:c + cs[2]]
    active = (cnt > 0) & (cnt < 8)
    cell_id = np.full(cs, -1, np.int64)
    idx = np.argwhere(active)
    cell_id[tuple(idx.T)] = np.arange(len(idx))
    # vertex per active cell: the mean of its edge crossings
    acc = np.zeros((len(idx), 3))
    num = np.zeros(len(idx))
    i, j, k = idx.T
    for e0, e1 in _EDGES:
        p0, p1 = _C[e0], _C[e1]
        f0 = f[i + p0[0], j + p0[1], k + p0[2]].astype(np.float64)
        f1 = f[i + p1[0], j + p1[1], k + p1[2]].astype(np.float64)
        x = (f0 < 0) != (f1 < 0)
        t = np.where(x, f0 / np.where(x, f0 - f1, 1.0), 0.0)
        pos = p0[None, :] + t[:, None] * (p1 - p0)[None, :]
        acc += np.where(x[:, None], pos, 0.0)
        num += x
    Vc = idx + acc / np.maximum(num, 1)[:, None]
    V = np.asarray(origin, np.float64) + Vc * pitch
    # a quad across each sign-changing grid edge, from the four cells round it
    quads = []
    for ax in range(3):
        o1, o2 = [(1, 2), (2, 0), (0, 1)][ax]
        sl0 = [slice(None)] * 3
        sl1 = [slice(None)] * 3
        sl0[ax] = slice(0, -1)
        sl1[ax] = slice(1, None)
        a0, a1 = inside[tuple(sl0)], inside[tuple(sl1)]
        e = np.argwhere(a0 != a1)
        # the four cells sharing the edge: offsets -1 / 0 along the two other axes
        ok = (e[:, o1] >= 1) & (e[:, o2] >= 1) & (e[:, o1] <= cs[o1] - 1 + 0) & (e[:, o2] <= cs[o2] - 1 + 0)
        e = e[ok]
        if not len(e):
            continue
        out_dir = a0[tuple(e.T)]  # inside below, outside above: the surface faces +ax
        cells = []
        for d1, d2 in ((-1, -1), (0, -1), (0, 0), (-1, 0)):
            q = e.copy()
            q[:, o1] += d1
            q[:, o2] += d2
            cells.append(cell_id[tuple(q.T)])
        Q = np.stack(cells, 1)
        Q[~out_dir] = Q[~out_dir][:, ::-1]
        quads.append(Q)
    if not quads:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    Q = np.concatenate(quads)
    Q = Q[(Q >= 0).all(axis=1)]
    F = np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]])
    return V, F
