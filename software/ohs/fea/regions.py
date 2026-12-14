"""Where a part is held and where it is pushed: a picked point grown to the face it lies on (FEATURE_PLAN X5).

``"flat"``: the faces connected to the picked one whose normals lie within ``max_angle_deg`` of its normal (a flat
face of the part, as one picks a face in CAD). ``"smooth"``: the faces connected through edges whose two normals
differ by less than ``max_angle_deg`` (a bore, a fillet: a face that curves). Either can be held to ``radius_mm``
round the picked point (a patch of a large face).
"""
from __future__ import annotations

from collections import deque

import numpy as np

from ohs.mesh.topology import face_normals


def face_neighbours(F: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Pairs of faces that share an edge: ``(a, b)``, each pair once in each direction."""
    m = len(F)
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    e.sort(axis=1)
    fid = np.tile(np.arange(m), 3)
    key = e[:, 0] * (int(F.max()) + 1) + e[:, 1]
    o = np.argsort(key, kind="stable")
    key, fid = key[o], fid[o]
    same = key[1:] == key[:-1]
    a, b = fid[:-1][same], fid[1:][same]
    return np.concatenate([a, b]), np.concatenate([b, a])


def nearest_face(V: np.ndarray, F: np.ndarray, point: np.ndarray) -> int:
    """The face whose centre is nearest ``point`` among the faces whose corners come near it."""
    c = V[F].mean(axis=1)
    return int(np.argmin(np.linalg.norm(c - np.asarray(point, np.float64), axis=1)))


def grow_face(V: np.ndarray, F: np.ndarray, point, kind: str = "flat", max_angle_deg: float | None = None,
              radius_mm: float | None = None, _nb: tuple[np.ndarray, np.ndarray] | None = None) -> np.ndarray:
    """Bool (len(F),): the face of the part that ``point`` lies on (module docstring)."""
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    if kind not in ("flat", "smooth"):
        raise ValueError("A face is 'flat' or 'smooth'.")
    ang = float(max_angle_deg if max_angle_deg is not None else (15.0 if kind == "flat" else 8.0))
    cos_lim = np.cos(np.radians(ang))
    N, _ = face_normals(V, F)
    a, b = _nb if _nb is not None else face_neighbours(F)
    o = np.argsort(a, kind="stable")
    a, b = a[o], b[o]
    start = np.searchsorted(a, np.arange(len(F) + 1))
    seed = nearest_face(V, F, point)
    p = np.asarray(point, np.float64)
    centre = V[F].mean(axis=1)
    inside_r = np.ones(len(F), bool) if radius_mm is None else np.linalg.norm(centre - p, axis=1) <= float(radius_mm)
    out = np.zeros(len(F), bool)
    out[seed] = True
    q = deque([seed])
    n0 = N[seed]
    while q:
        f = q.popleft()
        for g in b[start[f]:start[f + 1]]:
            if out[g] or not inside_r[g]:
                continue
            ref = n0 if kind == "flat" else N[f]
            if float(N[g] @ ref) >= cos_lim:
                out[g] = True
                q.append(g)
    return out


def face_vertices(F: np.ndarray, faces: np.ndarray, n_vertices: int) -> np.ndarray:
    m = np.zeros(n_vertices, bool)
    m[F[faces].ravel()] = True
    return m


def vertex_areas(V: np.ndarray, F: np.ndarray, faces: np.ndarray | None = None) -> np.ndarray:
    """A third of the area of each face (of ``faces``, or all) at each of its corners, mmÂ²."""
    sel = F if faces is None else F[faces]
    _, A = face_normals(V, sel)
    w = np.zeros(len(V))
    for c in range(3):
        np.add.at(w, sel[:, c], A / 3.0)
    return w


def sample_faces(V: np.ndarray, F: np.ndarray, faces: np.ndarray, spacing: float) -> tuple[np.ndarray, np.ndarray]:
    """Points spread over the faces ``faces`` about ``spacing`` mm apart (at least each face's centre and corners),
    and the area each stands for (mm²; they sum to the faces' area)."""
    sel = F[faces]
    if not len(sel):
        return np.zeros((0, 3)), np.zeros(0)
    _, A = face_normals(V, sel)
    a, b, c = V[sel[:, 0]], V[sel[:, 1]], V[sel[:, 2]]
    n = np.clip(np.ceil(np.sqrt(A / max(spacing, 1e-9) ** 2 * 2.0)).astype(np.int64), 1, 64)
    pts, wts = [], []
    for k in np.unique(n):
        m = n == k
        # a triangular lattice of barycentric points, k steps along each edge
        ij = np.array([(i, j) for i in range(k + 1) for j in range(k + 1 - i)], np.float64) / k
        l1, l2 = ij[:, 0], ij[:, 1]
        l3 = 1.0 - l1 - l2
        P = l1[None, :, None] * a[m][:, None] + l2[None, :, None] * b[m][:, None] + l3[None, :, None] * c[m][:, None]
        pts.append(P.reshape(-1, 3))
        wts.append(np.repeat(A[m] / len(ij), len(ij)))
    return np.concatenate(pts), np.concatenate(wts)
