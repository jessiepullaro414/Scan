"""Closed test meshes for the stress check and the lighter parts (``ohs.fea``)."""
from __future__ import annotations

import numpy as np


def box(lo, hi, n: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """A closed box from ``lo`` to ``hi``, outward faces, each side cut into n x n squares (two triangles each)."""
    lo, hi = np.asarray(lo, np.float64), np.asarray(hi, np.float64)
    Vs, Fs = [], []
    t = np.linspace(0.0, 1.0, n + 1)
    for ax in range(3):
        u, w = (ax + 1) % 3, (ax + 2) % 3
        for side in (0, 1):
            a, b = np.meshgrid(t, t, indexing="ij")
            P = np.zeros((n + 1, n + 1, 3))
            P[..., ax] = hi[ax] if side else lo[ax]
            P[..., u] = lo[u] + a * (hi[u] - lo[u])
            P[..., w] = lo[w] + b * (hi[w] - lo[w])
            base = sum(len(v) for v in Vs)
            idx = np.arange((n + 1) ** 2).reshape(n + 1, n + 1) + base
            q0, q1, q2, q3 = idx[:-1, :-1].ravel(), idx[1:, :-1].ravel(), idx[1:, 1:].ravel(), idx[:-1, 1:].ravel()
            f = np.concatenate([np.stack([q0, q1, q2], 1), np.stack([q0, q2, q3], 1)])
            if not side:
                f = f[:, ::-1]
            Vs.append(P.reshape(-1, 3))
            Fs.append(f)
    V = np.concatenate(Vs)
    F = np.concatenate(Fs)
    # weld the shared edge vertices
    key = np.round(V * 1e6).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    return V[first], inv.ravel()[F]


def signed_volume(V: np.ndarray, F: np.ndarray) -> float:
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6.0
