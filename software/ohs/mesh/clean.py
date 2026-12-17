"""Removing parts of a mesh: floaters (small disconnected pieces) and face selections.

* :func:`remove_floaters` drops connected pieces that are small: fewer
  than ``min_triangles`` triangles, fewer than ``min_fraction`` of all triangles, or a bounding-box
  diagonal under ``min_size_mm``; or, with ``keep_largest_only``, every piece but the one with
  the most triangles. The largest piece is always kept, so the scan itself never disappears.
  A piece is faces joined through shared *edges*: a lone triangle or a flap that touches the
  surface at one vertex is a piece of its own and is judged by its own size (on simulated scans
  such pieces lie 5 to 7 times further from the true surface than the surface they hang on;
  ``VALIDATION.md``, "Pieces that hang on by a vertex").
  With ``measured_points`` (the scan's laser points, ``laser_points.ply``) a piece the laser lines
  measured (:func:`measured_pieces`) is spared the share rule (``min_fraction``) only: a loose piece
  of real surface, e.g. a thin part standing apart, stays however small its share of the mesh. The
  size rule and ``min_triangles`` still apply.
* :func:`delete_faces` / :func:`keep_faces` drop or keep faces by index (a selection made in the
  viewer, in the indices of the mesh it was made on).

Vertices that no face uses any more are removed and the faces re-indexed; the order of the kept
vertices and faces is preserved.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from ohs.mesh.topology import as_mesh, compact, edge_components

__all__ = ["remove_floaters", "delete_faces", "keep_faces", "piece_sizes", "measured_pieces", "read_laser_points"]

log = logging.getLogger(__name__)

# "Measured by the lasers" (measured_pieces), measured on the real scans and the scorecard's scenes (ENGINE_PLAN X24):
#: a laser point this close to its nearest surface lies on it (the cloud is a 0.2 mm voxel average; the lines'
#: scatter is well under this)
MEASURED_ON_MM = 1.0
#: the points this close to a piece are the lines that passed near it; those that do not lie on it contradict it
MEASURED_NEAR_MM = 5.0
#: so many points on it at least: 20 points of a 0.2 mm cloud are a few mm of laser line, not a stray speck of
#: the cloud (the limit the real scans and the scorecard were judged at)
MEASURED_MIN_POINTS = 20
#: and at least this share of the points near it on it: a ghost layer beside the real surface has the lines that
#: passed near it lie mostly on the real surface
MEASURED_MIN_SHARE = 0.5


def piece_sizes(V: np.ndarray, F: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(face labels (M,), triangles per piece, bounding-box diagonal per piece in mm)``; a piece
    is faces joined through shared edges (module docstring)."""
    n_comp, flab = edge_components(F, len(V))
    tri = np.bincount(flab, minlength=n_comp)
    diag = np.zeros(n_comp)
    if n_comp == 0:
        return flab, tri, diag
    # a vertex can be in two pieces, so the boxes are taken over the faces. The largest piece is
    # nearly all of a scan: its box needs no sorting, and only the other pieces' faces are sorted.
    largest = int(np.argmax(tri))
    is_largest = flab == largest
    P = np.take(V, F[is_largest].reshape(-1), axis=0)
    diag[largest] = np.linalg.norm(P.max(axis=0) - P.min(axis=0))
    rest = np.flatnonzero(~is_largest)
    if len(rest):
        lab = flab[rest]
        order = np.argsort(lab, kind="stable")
        rest, lab = rest[order], lab[order]
        starts = np.flatnonzero(np.r_[True, lab[1:] != lab[:-1]])
        P = np.take(V, F[rest].reshape(-1), axis=0).reshape(-1, 3, 3)
        lo = np.minimum.reduceat(P.min(axis=1), starts, axis=0)
        hi = np.maximum.reduceat(P.max(axis=1), starts, axis=0)
        diag[lab[starts]] = np.linalg.norm(hi - lo, axis=1)
    return flab, tri, diag


def read_laser_points(path: str | Path) -> np.ndarray | None:
    """The laser points of ``laser_points.ply`` as an (N, 3) float array, or None when the file is missing, cannot
    be read, or holds no finite point (the edits that use them then work as without them)."""
    from ohs.track.export import load_ply  # noqa: PLC0415

    try:
        P = np.asarray(load_ply(path)["vertices"], dtype=np.float64)
    except (OSError, ValueError, KeyError, IndexError, TypeError, UnicodeDecodeError) as e:
        if Path(path).is_file():
            log.warning("laser points %s cannot be read (%s: %s); loose bits are judged without them",
                        path, type(e).__name__, e)
        return None
    if P.ndim != 2 or P.shape[1] != 3:
        return None
    P = P[np.isfinite(P).all(axis=1)]
    return P if len(P) else None


def measured_pieces(V: np.ndarray, F: np.ndarray, points: np.ndarray | None,
                    flab: np.ndarray | None = None, n_pieces: int | None = None) -> np.ndarray:
    """Which pieces of ``(V, F)`` the laser lines measured: a bool per piece (the pieces of :func:`piece_sizes`,
    or of ``flab`` / ``n_pieces`` when given). ``points``: the scan's laser points in the mesh's frame. Each point
    goes to the piece its nearest point of the mesh is on; ``n1`` counts those within :data:`MEASURED_ON_MM` of it,
    ``n5`` those within :data:`MEASURED_NEAR_MM`. A piece is measured when ``n1 >=`` :data:`MEASURED_MIN_POINTS`
    and ``n1 >=`` :data:`MEASURED_MIN_SHARE` ``* n5``: the lines near it lie on it. A ghost layer beside the real
    surface fails (the lines lie on the real surface, which is nearer), so does a piece no line came near. No
    points: nothing is measured."""
    if flab is None or n_pieces is None:
        flab, tri, _ = piece_sizes(V, F)
        n_pieces = len(tri)
    out = np.zeros(int(n_pieces), dtype=bool)
    if points is None or len(points) == 0 or len(F) == 0:
        return out
    import open3d as o3d  # noqa: PLC0415

    P = np.ascontiguousarray(np.asarray(points, dtype=np.float32).reshape(-1, 3))
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.core.Tensor(np.ascontiguousarray(V, dtype=np.float32)),
                        o3d.core.Tensor(np.ascontiguousarray(F, dtype=np.uint32)))
    r = scene.compute_closest_points(o3d.core.Tensor(P))
    piece = np.asarray(flab)[r["primitive_ids"].numpy().astype(np.int64)]
    d = np.linalg.norm(r["points"].numpy() - P, axis=1)
    n1 = np.bincount(piece[d <= MEASURED_ON_MM], minlength=len(out))
    n5 = np.bincount(piece[d <= MEASURED_NEAR_MM], minlength=len(out))
    return (n1 >= MEASURED_MIN_POINTS) & (n1 >= MEASURED_MIN_SHARE * n5)


def remove_floaters(V: np.ndarray, F: np.ndarray, min_triangles: int | None = None, min_size_mm: float | None = None,
                    keep_largest_only: bool = False, min_fraction: float | None = None,
                    return_kept: bool = False, by_position: bool = False,
                    measured_points: np.ndarray | None = None) -> tuple:
    """Drop small disconnected pieces (see the module docstring). Returns ``(V, F)``; with
    ``return_kept`` also the indices of the faces kept, in order (what
    :func:`ohs.mesh.carry_sigma` needs to follow the vertices without a search).
    ``by_position``: the pieces are judged on the mesh numbered by position
    (:mod:`ohs.mesh.order`), so of two pieces with the same count of triangles the same one is
    "the largest" whatever order the mesh lists its faces in; the kept faces stay in their order.
    ``measured_points``: the scan's laser points; a piece they measured (:func:`measured_pieces`) is spared the
    share rule (``min_fraction``) only. None (or no point): exactly as without. ``keep_largest_only`` ignores it."""
    V, F = as_mesh(V, F)
    if len(F) == 0:
        return (V.copy(), F.copy(), np.zeros(0, dtype=np.int64)) if return_kept else (V.copy(), F.copy())
    if by_position:
        from ohs.mesh.order import canonical, faces_back  # noqa: PLC0415

        c = canonical(V, F)
        _, _, kc = remove_floaters(c.V, c.F, min_triangles, min_size_mm, keep_largest_only, min_fraction, return_kept=True,
                                   measured_points=measured_points)
        if len(kc) == len(F):
            return (V.copy(), F.copy(), np.arange(len(F), dtype=np.int64)) if return_kept else (V.copy(), F.copy())
        kept = faces_back(c, kc)
        V2, F2, _ = compact(V, F[kept])
        V2 = V2.copy() if V2 is V else V2
        return (V2, F2, kept) if return_kept else (V2, F2)
    flab, tri, diag = piece_sizes(V, F)
    largest = int(np.argmax(tri))
    if keep_largest_only:
        keep = np.zeros(len(tri), dtype=bool)
    else:
        keep = np.ones(len(tri), dtype=bool)
        if min_triangles is not None:
            keep &= tri >= int(min_triangles)
        if min_size_mm is not None:
            keep &= diag >= float(min_size_mm)
        if min_fraction is not None:
            share = tri >= float(min_fraction) * len(F)
            only_share = keep & ~share  # what the share rule alone would take
            only_share[largest] = False
            if measured_points is not None and len(measured_points) and only_share.any():
                share |= only_share & measured_pieces(V, F, measured_points, flab, len(tri))
            keep &= share
    keep[largest] = True
    if keep.all():
        return (V.copy(), F.copy(), np.arange(len(F), dtype=np.int64)) if return_kept else (V.copy(), F.copy())
    fkeep = keep[flab]
    V2, F2, _ = compact(V, F[fkeep])
    log.debug("remove_floaters: kept %d of %d pieces (%d of %d triangles)", int(keep.sum()), len(keep), len(F2), len(F))
    V2 = V2.copy() if V2 is V else V2
    return (V2, F2, np.flatnonzero(fkeep)) if return_kept else (V2, F2)


def _face_index(faces: np.ndarray | list[int], n_faces: int) -> np.ndarray:
    idx = np.asarray(faces).reshape(-1)
    if idx.size == 0:
        return np.zeros(0, dtype=np.int64)
    if not np.issubdtype(idx.dtype, np.integer):
        raise ValueError("face indices must be integers")
    idx = idx.astype(np.int64)
    if idx.min() < 0 or idx.max() >= n_faces:
        raise ValueError(f"face index out of range: the mesh has {n_faces} faces")
    return idx


def delete_faces(V: np.ndarray, F: np.ndarray, faces: np.ndarray | list[int]) -> tuple[np.ndarray, np.ndarray]:
    """Drop the faces with these indices (duplicates allowed), then unused vertices."""
    V, F = as_mesh(V, F)
    idx = _face_index(faces, len(F))
    keep = np.ones(len(F), dtype=bool)
    keep[idx] = False
    V2, F2, _ = compact(V, F[keep])
    return (V2.copy() if V2 is V else V2), F2


def keep_faces(V: np.ndarray, F: np.ndarray, faces: np.ndarray | list[int]) -> tuple[np.ndarray, np.ndarray]:
    """Keep only the faces with these indices (in their original order), then their vertices."""
    V, F = as_mesh(V, F)
    idx = _face_index(faces, len(F))
    keep = np.zeros(len(F), dtype=bool)
    keep[idx] = True
    V2, F2, _ = compact(V, F[keep])
    return (V2.copy() if V2 is V else V2), F2
