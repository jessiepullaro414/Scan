"""Laser anchoring: pull the dense surface onto the laser points with a smooth correction
(research plan 4.2.4, "Refine with lasers").

The laser lines are triangulated on calibrated planes, independently of the dense stereo, so
they are free of the dense depth's slow biases (calibration, real optics). This module measures
the mesh against the laser cloud and moves the vertices along their normals by a smooth field
that explains the disagreement:

1. **Residuals.** Each laser point is paired with its nearest vertex; its residual is its signed
   distance along that vertex's normal (+ = the laser sees the surface further out). Points that
   project off the mesh (an edge, a hole) are ignored; points more than ``gate_mm`` away are
   outliers against the dense surface (glints, reflections).
2. **A smooth field** by normalized convolution on the mesh: the weighted residuals and the
   weights are both blurred by heat diffusion (a random walk on the mesh graph, so the two sides
   of a thin wall never mix) with a Gaussian scale ``smooth_mm``, and divided. Where the laser
   coverage thins out (below ``coverage`` of the typical density), the field fades to zero.
3. **Robust re-weighting** (Tukey) drops the points the field can't explain, ``iterations``
   times.
4. **Only significant corrections:** the laser cloud has its own correlated errors (one line
   per frame shares its plane and its centre biases). A correction under ``min_mm`` is taken as
   that error and not applied; from ``2 * min_mm`` it is applied in full (a smooth step between).
5. **Only where the lines confirm it** (X4r-11, with ``halves``: which half of the frames each
   point comes from, :func:`time_halves`: alternating blocks of 3 s, different moments; even
   and odd frames are neighbours that share their error and always agree). Near each vertex, the correction each half asks
   for alone must bring the other half's points there closer to the surface about as much as
   their own half's correction does (at least ``agree`` x 1/2 of it, both ways); otherwise the
   lines disagree with each other more than with the surface, and the surface there stays. A
   place only one half saw cannot be checked: it takes the verdict of the checked surface
   around it (over ``check_mm``), else the scan's own; with nothing checked anywhere the step is
   as without halves (``report["held_back"]``: the share held back, and the check's numbers).
   Without ``halves`` (a laser cloud without frame halves, e.g. older scans) the step is as
   before.
   What it cannot see: it compares frames with frames, so an error that all frames share passes
   it. A whole pass that is off (two passes 0.6 mm apart are not held back) is for Straighten;
   a laser whose sheet is off as a whole, for the laser check of Follow the camera.

On the simulator (``VALIDATION.md``, "Refine with lasers"): a 0.25 mm smooth depth bias near the
laser lines drops to 0.05-0.06 mm (median error), and without a bias the mesh is unchanged
within 1 %. Each vertex keeps its sigma (the correction is smooth; the random error it carries
stays).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from ohs.mesh.topology import as_mesh, edge_table, rows, vertex_normals

__all__ = ["AnchorParams", "anchor_to_points", "time_halves", "HALF_BLOCK_S", "HALF_GAP_S", "laser_agreement", "laser_agreement_by_line", "AGREEMENT_GATE_MM"]

AGREEMENT_GATE_MM = 3.0  # laser_agreement: laser points farther than this from the surface are stray
#: the frame halves of :func:`anchor_to_points`' check are alternating blocks of this much time (s): a scan's laser
#: error stays alike over 20-50 frames and is gone by about 100 (3 s, the owner's scan), so the halves are different
#: moments by principle (even and odd frames are 33 ms apart and always agree)
HALF_BLOCK_S = 3.0
#: ... with this much time (s) around each block boundary in neither half (a visit across a boundary)
HALF_GAP_S = 1.0

Progress = Callable[[float, str], None]


@dataclass(frozen=True)
class AnchorParams:
    smooth_mm: float = 5.0  # Gaussian scale of the correction field
    min_mm: float = 0.1  # corrections below are the lasers' own error; in full from twice this
    gate_mm: float = 2.0  # laser points farther from the surface are outliers
    lateral: float = 1.5  # x the median edge: points projecting farther from their vertex are off the mesh
    coverage: float = 0.1  # full strength where the laser density is at least this share of the typical
    iterations: int = 3  # robust re-weighting rounds
    # X4r-11: with ``halves`` (each point's half of the frames), the step applies only when each half's correction
    # brings the other half's points closer (module docstring, 5); 0 turns the check off
    agree: float = 1.0
    #: X4r-11: the reach of that check (mm): a patch of surface about this wide must be confirmed as a whole
    check_mm: float = 25.0


def _stats(x: np.ndarray) -> dict:
    if not len(x):
        return {"median": None, "p95": None, "mean": None}
    return {"median": round(float(np.median(np.abs(x))), 4), "p95": round(float(np.percentile(np.abs(x), 95)), 4),
            "mean": round(float(np.mean(x)), 4)}


def _smoothstep(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def time_halves(t: np.ndarray, source: np.ndarray | None = None, block_s: float = HALF_BLOCK_S,
                gap_s: float = HALF_GAP_S) -> np.ndarray:
    """The halves for :func:`anchor_to_points`' check from each point's time ``t`` (s) and recording ``source``
    (a merge: each recording's own clock, from its own first time): int8, 1 and 0 for alternating blocks of
    ``block_s``, -1 (neither half) within ``gap_s / 2`` of a block boundary, at the start and for a NaN time."""
    t = np.asarray(t, dtype=np.float64).reshape(-1)
    src = np.zeros(len(t), np.int64) if source is None else np.asarray(source, dtype=np.int64).reshape(-1)
    out = np.full(len(t), -1, dtype=np.int8)
    ok = np.isfinite(t)
    for s in np.unique(src[ok]):
        k = ok & (src == s)
        x = t[k] - float(t[k].min())
        b = np.floor(x / block_s)
        ph = x - b * block_s
        half = ((b.astype(np.int64) + int(s)) % 2).astype(np.int8)
        out[k] = np.where((ph < 0.5 * gap_s) | (ph > block_s - 0.5 * gap_s), np.int8(-1), half)
    return out


def _wide_blur(VU: np.ndarray, NU: np.ndarray, a0: np.ndarray, a1: np.ndarray, m: int, p: AnchorParams, h: float,
               alpha: float, say: Progress):
    """The blur over ``p.check_mm`` of the frame-halves check, on a coarse graph: the vertices (``VU``, normals
    ``NU``; mesh edges ``a0``-``a1``) gathered into cells of about check_mm / 10 that hold vertices facing the same way
    only (so the two faces of a thin wall stay apart), joined where a mesh edge joins them (along the surface).
    Returns ``wide(x)``: per vertex, its cell's blurred sum. About as costly as one blur of the step's own, at any
    edge length."""
    from scipy.sparse import coo_matrix, diags, identity  # noqa: PLC0415

    c = max(float(p.check_mm) / 10.0, h)
    ax = np.argmax(np.abs(NU), axis=1)
    face = ax * 2 + (NU[np.arange(len(NU)), ax] < 0)  # which of six directions the vertex faces
    key = np.c_[np.floor(VU / c).astype(np.int64), face]
    _, cell = np.unique(key, axis=0, return_inverse=True)
    cell = cell.reshape(-1)
    k = int(cell.max()) + 1 if len(cell) else 0
    b0, b1 = cell[a0], cell[a1]
    cross = b0 != b1
    A = coo_matrix((np.ones(2 * int(cross.sum())), (np.r_[b0[cross], b1[cross]], np.r_[b1[cross], b0[cross]])),
                   shape=(k, k)).tocsr()
    A.data[:] = 1.0  # one link per pair of cells
    deg = np.asarray(A.sum(axis=1)).ravel()
    deg[deg == 0] = 1.0
    S = ((1.0 - alpha) * identity(k, format="csr") + alpha * (diags(1.0 / deg) @ A)).tocsr()
    steps = max(1, int(round(2.0 * float(p.check_mm) ** 2 / (alpha * c * c))))

    def wide(x: np.ndarray) -> np.ndarray:
        y = np.bincount(cell, weights=x, minlength=k)
        for i in range(steps):
            if i % 50 == 0:
                say(i / steps, "checking the laser lines against each other")
            y = S @ y
        return y[cell]

    return wide


def anchor_to_points(V: np.ndarray, F: np.ndarray, P: np.ndarray, params: AnchorParams | None = None, *,
                     N: np.ndarray | None = None, progress: Progress | None = None,
                     halves: np.ndarray | None = None
                     ) -> tuple[np.ndarray, np.ndarray, dict]:
    """Pull the mesh ``(V, F)`` onto the laser points ``P`` (M,3), all in mm in one frame.

    Returns ``(V2, delta, report)``: the moved vertices, each vertex's offset along its normal
    (mm), and what happened: ``points``, ``on_surface`` (projecting onto the mesh), ``outliers``
    (beyond ``gate_mm``, or rejected by the robust fit), ``used``; ``residual_before`` /
    ``residual_after`` (``median`` and ``p95`` of the absolute residuals of the used points,
    ``mean`` signed, mm); ``moved_share`` (vertices moved by at least 0.01 mm) and ``moved``
    (``median``, ``p95``, ``max`` of their offsets, mm); ``held_back``: of the vertices the step
    would move by 0.01 mm or more (``would_share`` of all vertices), the share it held back
    because the frame halves did not confirm it there (``share``), of which seen by both halves
    (``disagree``) or by one only and held with the checked surface around it (``one_half``);
    ``checked`` (False: nothing could be checked, the step as without halves; None without
    ``halves``); and ``check`` (per half: the other half's points, their median distance
    ``before_mm``, ``after_mm`` that half's correction and ``own_mm`` their own half's; None
    without ``halves``); ``ms``.
    """
    from scipy.sparse import coo_matrix, diags, identity  # noqa: PLC0415
    from scipy.spatial import cKDTree  # noqa: PLC0415

    p = params or AnchorParams()
    t0 = time.perf_counter()
    say = progress or (lambda f, m: None)
    V, F = as_mesh(V, F)
    P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
    if halves is not None and np.asarray(halves).reshape(-1).shape[0] != len(P):
        raise ValueError(f"halves has {np.asarray(halves).reshape(-1).shape[0]} entries for {len(P)} laser points")
    finite = np.all(np.isfinite(P), axis=1)
    P = P[finite]
    n = len(V)
    report: dict = {"points": int(len(P)), "on_surface": 0, "outliers": 0, "used": 0,
                    "residual_before": _stats(np.zeros(0)), "residual_after": _stats(np.zeros(0)),
                    "moved_share": 0.0, "moved": {"median": None, "p95": None, "max": None}, "ms": 0.0}
    delta = np.zeros(n)
    if n == 0 or len(F) == 0 or len(P) == 0:
        report["ms"] = round(1e3 * (time.perf_counter() - t0), 1)
        return V.copy(), delta, report

    # 1. residuals along the normals
    say(0.05, "matching the laser points to the surface")
    if N is None:
        N = vertex_normals(V, F)
    et = edge_table(F, n)
    h = float(np.median(np.linalg.norm(rows(V, et.v0) - rows(V, et.v1), axis=1)))
    _, j = cKDTree(V).query(P, workers=-1)
    Nj = rows(N, j)
    rv = P - rows(V, j)
    r = np.einsum("ij,ij->i", rv, Nj)
    lateral = np.linalg.norm(rv - r[:, None] * Nj, axis=1)
    on = lateral <= p.lateral * h
    ok = on & (np.abs(r) <= p.gate_mm)
    report["on_surface"] = int(on.sum())
    if not ok.any():
        report["outliers"] = int(on.sum())
        report["ms"] = round(1e3 * (time.perf_counter() - t0), 1)
        return V.copy(), delta, report

    # 2. the region the field can reach, and the diffusion on it
    say(0.2, "working out where the surface must move")
    reach, _ = cKDTree(P[ok]).query(V, distance_upper_bound=3.0 * p.smooth_mm, workers=-1)
    U = np.flatnonzero(np.isfinite(reach))
    pos = np.full(n, -1, dtype=np.int64)
    pos[U] = np.arange(len(U))
    m = len(U)
    inside = (pos[et.v0] >= 0) & (pos[et.v1] >= 0)
    a0, a1 = pos[et.v0[inside]], pos[et.v1[inside]]
    A = coo_matrix((np.ones(2 * len(a0)), (np.r_[a0, a1], np.r_[a1, a0])), shape=(m, m)).tocsr()
    deg = np.asarray(A.sum(axis=1)).ravel()
    deg[deg == 0] = 1.0
    alpha = 0.8  # a lazy random walk: no oscillation on near-bipartite patches
    S = ((1.0 - alpha) * identity(m, format="csr") + alpha * (diags(1.0 / deg) @ A)).tocsr()
    steps = max(1, int(round(2.0 * p.smooth_mm ** 2 / (alpha * h * h))))  # variance per step: alpha h^2 / 2 per axis

    def blur(x: np.ndarray) -> np.ndarray:
        for _ in range(steps):
            x = S @ x
        return x

    jU = pos[j]
    w = (ok & (jU >= 0)).astype(np.float64)
    field = np.zeros(m)
    for it in range(max(1, int(p.iterations))):
        say(0.25 + 0.65 * it / max(1, p.iterations), "fitting the surface to the laser lines")
        sel = w > 0
        bw = blur(np.bincount(jU[sel], weights=w[sel], minlength=m))
        br = blur(np.bincount(jU[sel], weights=w[sel] * r[sel], minlength=m))
        typical = float(np.percentile(bw[bw > 0], 90)) if np.any(bw > 0) else 1.0
        q = _smoothstep((bw / typical - 0.1 * p.coverage) / (0.9 * p.coverage))  # fades where the lasers thin out
        field = np.divide(br, bw, out=np.zeros(m), where=bw > 0) * q
        e = r - np.where(jU >= 0, field[np.maximum(jU, 0)], 0.0)
        scale = 1.4826 * float(np.median(np.abs(e[sel]))) if sel.any() else 0.0
        c = 4.685 * max(scale, 0.02)
        u = e / c
        w = np.where(ok & (jU >= 0) & (np.abs(u) < 1.0), (1.0 - u * u) ** 2, 0.0)

    # 3. only the significant part, and only where the lines agree with each other
    say(0.92, "moving the surface")
    step = _smoothstep(np.abs(field) / p.min_mm - 1.0) if p.min_mm > 0 else np.ones(m)
    held: dict = {"share": 0.0, "disagree": 0.0, "one_half": 0.0, "would_share": 0.0, "checked": None, "check": None}
    if halves is not None and p.agree > 0:
        # X4r-11: near each vertex, the correction one half of the frames asks for must help the OTHER half's points
        # about as much as that half's own correction does (both ways): cross gain / own gain, each the mean of
        # |distance| before - after over about ``check_mm`` along the surface. The ratio, not the gain itself: the
        # surface's own scatter shrinks both alike. Full step from a ratio of ``agree`` x 1/2, none at 0 or below.
        hv = np.asarray(halves).reshape(-1)[finite]
        # bool: True / False; or 1 / 0 with -1 in neither half (:func:`time_halves`)
        ha, hb = (hv, ~hv) if hv.dtype == bool else (hv == 1, hv == 0)
        sel = (w > 0) & (jU >= 0)
        wide = _wide_blur(V[U], N[U], a0, a1, m, p, h, alpha, lambda f, msg: say(0.92 + 0.06 * f, msg))
        fields = {}
        for name, side in (("a", ha), ("b", hb)):
            k = sel & side
            bwh = blur(np.bincount(jU[k], weights=w[k], minlength=m))
            brh = blur(np.bincount(jU[k], weights=w[k] * r[k], minlength=m))
            fh = np.divide(brh, bwh, out=np.zeros(m), where=bwh > 0) * q
            fields[name] = fh * (_smoothstep(np.abs(fh) / p.min_mm - 1.0) if p.min_mm > 0 else 1.0)
        # a half "saw" a place when it holds at least a tenth of the points there
        allw = wide(np.bincount(jU[sel], minlength=m).astype(np.float64))
        ratios, seen, check = [], [], {}
        floor = 0.5 * max(p.min_mm, 0.02)  # own gain per point below this: nothing to gain, no full step
        for name, theirs, other in (("a", hb, "b"), ("b", ha, "a")):
            o = sel & theirs  # the other half's points: this half's correction against their own half's
            e0 = np.abs(r[o])
            e1, es = np.abs(r[o] - fields[name][jU[o]]), np.abs(r[o] - fields[other][jU[o]])
            bn = wide(np.bincount(jU[o], minlength=m).astype(np.float64))
            cross = wide(np.bincount(jU[o], weights=e0 - e1, minlength=m))
            own = wide(np.bincount(jU[o], weights=e0 - es, minlength=m))
            there = (bn > 0.1 * allw) & (allw > 0)
            seen.append(there)
            ratios.append(np.where(there, cross / np.maximum(own, floor * np.maximum(bn, 1e-12)), np.nan))
            check[name] = {"points": int(o.sum()), "before_mm": round(float(np.median(e0)), 4) if o.any() else None,
                           "after_mm": round(float(np.median(e1)), 4) if o.any() else None,
                           "own_mm": round(float(np.median(es)), 4) if o.any() else None}
        both = seen[0] & seen[1]
        would = np.abs(field * step) >= 0.01
        gate = np.ones(m)
        gate[both] = _smoothstep(np.minimum(ratios[0], ratios[1])[both] / (0.5 * p.agree))
        checked = both & (q > 0)
        if checked.any():
            # a place only one half saw takes the verdict of the checked surface around it (over ``check_mm``),
            # where nothing near was checked the scan's own: cannot be checked is not no
            cw = wide(checked.astype(np.float64))
            near = wide(np.where(checked, gate, 0.0))
            mine = float(gate[checked & would].mean()) if (checked & would).any() else float(gate[checked].mean())
            fill = np.divide(near, cw, out=np.full(m, mine), where=cw > 1e-3 * float(cw.max()))
            gate[~both] = np.clip(fill[~both], 0.0, 1.0)
        kept = would & (gate < 0.5)
        nw = max(int(would.sum()), 1)
        held = {"share": round(float(kept.sum() / nw), 4), "disagree": round(float((kept & both).sum() / nw), 4),
                "one_half": round(float((kept & ~both).sum() / nw), 4), "would_share": round(float(would.sum() / n), 4),
                "checked": bool(checked.any()), "check": check}
        step = step * gate
    delta[U] = field * step
    V2 = V + delta[:, None] * N
    used = w > 0
    moved = np.abs(delta) >= 0.01
    report.update({
        "outliers": int(report["on_surface"] - used.sum()), "used": int(used.sum()),
        "residual_before": _stats(r[used]), "residual_after": _stats((r - delta[j])[used]),
        "moved_share": round(float(moved.mean()), 4),
        "moved": {"median": round(float(np.median(np.abs(delta[moved]))), 4),
                  "p95": round(float(np.percentile(np.abs(delta[moved]), 95)), 4),
                  "max": round(float(np.abs(delta[moved]).max()), 4)} if moved.any() else report["moved"],
        "smooth_mm": p.smooth_mm, "min_mm": p.min_mm, "held_back": held,
        "ms": round(1e3 * (time.perf_counter() - t0), 1),
    })
    return V2, delta, report


def laser_agreement(V: np.ndarray, F: np.ndarray, P: np.ndarray, *, N: np.ndarray | None = None,
                    gate_mm: float = AGREEMENT_GATE_MM, lateral: float = 1.5) -> tuple[np.ndarray, dict]:
    """Where the laser points and the mesh disagree: for each vertex of ``(V, F)``, the mean signed
    distance (mm, along the vertex normal) of the laser points ``P`` (M,3) nearest to it. + = the
    lasers see the surface further out than the mesh, - = further in; NaN where no laser point came
    near (most of a mesh: the lasers draw lines). Nothing is moved: :func:`anchor_to_points` does that.

    The laser points are paired with the mesh as there (step 1 of the module docstring): a point
    belongs to its nearest vertex; one that projects more than ``lateral`` median edges from it is
    off the mesh (past an edge, over a hole) and ignored; one farther than ``gate_mm`` from the
    surface is *stray* (a glint, a reflection) and left out of the map, but counted.

    Returns ``(values (N,) float32, report)``: ``gate_mm``; ``points`` (``total``, ``on_surface``,
    ``used``, ``stray``); ``stats``: ``n`` vertices with a value, ``covered`` (their share of the
    surface, by area), the signed ``mean_mm``, ``rms_mm``, ``p50_mm`` / ``p95_mm`` / ``max_mm`` of the
    absolute values, and ``within_0_1`` / ``within_0_3`` (the share of those vertices within 0.1 and
    0.3 mm). The numbers are None when no vertex has a value.
    """
    from scipy.spatial import cKDTree  # noqa: PLC0415

    V, F = as_mesh(V, F)
    P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
    finite = np.all(np.isfinite(P), axis=1)
    P = P[finite]
    n = len(V)
    values = np.full(n, np.nan, dtype=np.float32)
    stats: dict = {"n": 0, "covered": None, "mean_mm": None, "rms_mm": None, "p50_mm": None, "p95_mm": None,
                   "max_mm": None, "within_0_1": None, "within_0_3": None}
    report: dict = {"gate_mm": float(gate_mm), "points": {"total": int(len(P)), "on_surface": 0, "used": 0, "stray": 0},
                    "stats": stats}
    if n == 0 or len(F) == 0 or len(P) == 0:
        return values, report
    if N is None:
        N = vertex_normals(V, F)
    et = edge_table(F, n)
    h = float(np.median(np.linalg.norm(rows(V, et.v0) - rows(V, et.v1), axis=1)))
    _, j = cKDTree(V).query(P, workers=-1)
    Nj = rows(N, j)
    rv = P - rows(V, j)
    r = np.einsum("ij,ij->i", rv, Nj)
    on = np.linalg.norm(rv - r[:, None] * Nj, axis=1) <= lateral * h
    ok = on & (np.abs(r) <= gate_mm)
    report["points"].update(on_surface=int(on.sum()), used=int(ok.sum()), stray=int(on.sum() - ok.sum()))
    area = 0.5 * np.linalg.norm(np.cross(rows(V, F[:, 1]) - rows(V, F[:, 0]), rows(V, F[:, 2]) - rows(V, F[:, 0])), axis=1)
    vertex_area = np.bincount(F.reshape(-1), weights=np.repeat(area / 3.0, 3), minlength=n)
    total_area = float(vertex_area.sum())
    if not ok.any():
        stats["covered"] = 0.0 if total_area > 0 else None
        return values, report
    count = np.bincount(j[ok], minlength=n)
    has = count > 0
    d = np.bincount(j[ok], weights=r[ok], minlength=n)[has] / count[has]
    values[has] = d
    a = np.abs(d)
    p50, p95 = np.percentile(a, [50, 95])
    stats.update({"n": int(has.sum()), "covered": round(float(vertex_area[has].sum() / total_area), 4) if total_area > 0 else None,
                  "mean_mm": round(float(d.mean()), 4), "rms_mm": round(float(np.sqrt(np.mean(d * d))), 4),
                  "p50_mm": round(float(p50), 4), "p95_mm": round(float(p95), 4), "max_mm": round(float(a.max()), 4),
                  "within_0_1": round(float(np.mean(a <= 0.1)), 4), "within_0_3": round(float(np.mean(a <= 0.3)), 4)})
    return values, report


def laser_agreement_by_line(V: np.ndarray, F: np.ndarray, lines: dict[str, np.ndarray], *, N: np.ndarray | None = None,
                            gate_mm: float = AGREEMENT_GATE_MM, lateral: float = 1.5) -> dict[str, dict]:
    """The laser points of each line against the mesh ``(V, F)``, paired as in :func:`laser_agreement`.

    ``lines``: ``{name: points (M,3)}``, the same frame and units as the mesh. A laser plane that
    moved since it was calibrated puts its line's points off the surface while the other lines
    stay on it, so each line is summarised alone, by its points' signed distances (mm, along the
    nearest vertex's normal, + = the laser sees the surface further out): ``points``, ``used``
    (on the surface and within ``gate_mm``), ``stray`` (on the surface, farther), ``median_mm`` and
    ``mean_mm`` (signed) and ``abs_p95_mm`` of the used points (None without any). Calibration
    health (FEATURE_PLAN H1).
    """
    from scipy.spatial import cKDTree  # noqa: PLC0415

    V, F = as_mesh(V, F)
    n = len(V)
    empty = {"points": 0, "used": 0, "stray": 0, "median_mm": None, "mean_mm": None, "abs_p95_mm": None}
    out: dict[str, dict] = {}
    tree = h = None
    if n and len(F):
        if N is None:
            N = vertex_normals(V, F)
        et = edge_table(F, n)
        h = float(np.median(np.linalg.norm(rows(V, et.v0) - rows(V, et.v1), axis=1)))
    for name, P in lines.items():
        P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
        P = P[np.all(np.isfinite(P), axis=1)]
        s = dict(empty, points=int(len(P)))
        out[name] = s
        if h is None or not len(P):
            continue
        if tree is None:
            tree = cKDTree(V)
        _, j = tree.query(P, workers=-1)
        Nj = rows(N, j)
        rv = P - rows(V, j)
        r = np.einsum("ij,ij->i", rv, Nj)
        on = np.linalg.norm(rv - r[:, None] * Nj, axis=1) <= lateral * h
        ok = on & (np.abs(r) <= gate_mm)
        s.update(used=int(ok.sum()), stray=int(on.sum() - ok.sum()))
        if ok.any():
            d = r[ok]
            s.update(median_mm=round(float(np.median(d)), 4), mean_mm=round(float(d.mean()), 4),
                     abs_p95_mm=round(float(np.percentile(np.abs(d), 95)), 4))
    return out
