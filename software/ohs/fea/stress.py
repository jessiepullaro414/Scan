"""The stress check: where a closed part is stressed under its load, and whether it holds (FEATURE_PLAN X5).

:func:`stress_check` cuts the mesh into cubes, holds the nodes at the held faces, spreads each force over its face,
solves (:mod:`ohs.fea.hexfem`) and reads the von Mises stress and the displacement back at every mesh vertex
(trilinear between the nodes; the stress at a node is that of its bricks' corners, averaged). The safety factor is
the yield strength over the von Mises stress.

An estimate, and the answer says so: linear elastic, small deflections, the cube pitch as resolution, a printed
plastic weaker across its layers than the table's value. The stress right at the edge of a held face reads high in
any such model; the answer also gives the largest stress two pitches away from the held faces.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from ohs.fea import hexfem as H
from ohs.fea.materials import Material
from ohs.fea.regions import face_neighbours, grow_face, sample_faces
from ohs.fea.voxelize import VoxelGrid, pitch_for, voxelize_fraction
from ohs.mesh.stats import mesh_stats
from ohs.mesh.topology import face_normals

#: the cube count aimed at by default, and the most allowed
DEFAULT_CUBES = 60_000
MAX_CUBES = 400_000


@dataclass
class Hold:
    """A face where the part is held: the face ``point`` lies on (:func:`ohs.fea.regions.grow_face`)."""

    point: tuple[float, float, float]
    kind: str = "flat"
    max_angle_deg: float | None = None
    radius_mm: float | None = None


@dataclass
class Load:
    """A force of ``force_n`` newtons spread over the face ``point`` lies on (by area), along ``direction`` (any
    length), or pressing straight into the face when ``direction`` is None."""

    point: tuple[float, float, float]
    force_n: float
    direction: tuple[float, float, float] | None = None
    kind: str = "flat"
    max_angle_deg: float | None = None
    radius_mm: float | None = None


@dataclass
class StressResult:
    von_mises: np.ndarray  # (len(V),) MPa at each vertex
    safety: np.ndarray  # (len(V),) yield / von Mises (inf where unstressed)
    displacement: np.ndarray  # (len(V), 3) mm
    held_faces: np.ndarray  # bool (len(F),)
    pushed_faces: np.ndarray  # bool (len(F),)
    summary: dict
    grid: VoxelGrid | None = None
    bricks: H.Bricks | None = None
    solution: H.Solution | None = None
    fixed: np.ndarray | None = None
    forces: np.ndarray | None = None
    warnings: list = field(default_factory=list)


class StressRefused(ValueError):
    """A check refused, in words: ``detail`` (what is wrong) and ``hint`` (what to do)."""

    def __init__(self, detail: str, hint: str):
        super().__init__(f"{detail} {hint}")
        self.detail, self.hint = detail, hint


def closed_volume(V: np.ndarray, F: np.ndarray) -> float:
    """The volume of the closed mesh in mm³, or a refusal in words when it is not closed."""
    st = mesh_stats(V, F)
    if not st.get("watertight"):
        raise StressRefused(
            f"The mesh is not closed: it has {st.get('boundary_edges', 0)} open edges and "
            f"{st.get('non_manifold_edges', 0)} edges shared by more than two triangles.",
            "Close it first (Fill holes, with the outer borders too), then run the check again.")
    return float(st["volume_cm3"]) * 1000.0


def node_lookup(br: H.Bricks, P: np.ndarray, values: np.ndarray) -> np.ndarray:
    """``values`` (nn, k) of the nodes in use, trilinear at the points ``P`` (only the corners in use count)."""
    g = br.grid
    ns = br.node_shape
    t = (P - g.origin) / g.pitch
    c0 = np.clip(np.floor(t).astype(np.int64), 0, np.array(ns) - 2)
    w = np.clip(t - c0, 0.0, 1.0)
    acc = np.zeros((len(P), values.shape[1]))
    ws = np.zeros(len(P))
    for a, b, c in H.CORNERS:
        idx = np.ravel_multi_index((c0[:, 0] + a, c0[:, 1] + b, c0[:, 2] + c), ns)
        pos = np.searchsorted(br.nodes, idx)
        pos = np.minimum(pos, len(br.nodes) - 1)
        ok = br.nodes[pos] == idx
        wt = (w[:, 0] if a else 1 - w[:, 0]) * (w[:, 1] if b else 1 - w[:, 1]) * (w[:, 2] if c else 1 - w[:, 2])
        wt = np.where(ok, wt, 0.0)
        acc += wt[:, None] * values[pos]
        ws += wt
    out = acc / np.where(ws > 0, ws, 1.0)[:, None]
    if np.any(ws <= 0):  # no corner in use round it: the nearest node
        miss = ws <= 0
        _, j = cKDTree(br.node_xyz()).query(P[miss])
        out[miss] = values[j]
    return out


def _say(x: float) -> float:
    return float(round(float(x), 4))


def stress_check(V: np.ndarray, F: np.ndarray, material: Material, holds: list[Hold], loads: list[Load],
                 max_cubes: int = DEFAULT_CUBES, pitch: float | None = None, rtol: float = 1e-6,
                 progress: Callable[[float, str], None] | None = None) -> StressResult:
    """The stress in the closed mesh ``(V, F)`` of ``material``, held at ``holds`` and pushed by ``loads``
    (module docstring). Refuses in words (:class:`StressRefused`)."""
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    say = progress or (lambda f, m: None)
    if not holds:
        raise StressRefused("The part is not held anywhere.", "Pick at least one face where it is held.")
    if not loads:
        raise StressRefused("Nothing pushes on the part.", "Pick at least one face where it is pushed, with a force.")
    if any(not np.isfinite(ld.force_n) or ld.force_n <= 0 for ld in loads):
        raise StressRefused("A force is zero, negative or not a number.", "Give each force in newtons, above zero.")
    vol = closed_volume(V, F)
    say(0.02, "cutting the part into cubes")
    p = float(pitch) if pitch else pitch_for(V, vol, int(max_cubes))
    est = vol / p ** 3
    if est > MAX_CUBES * 1.2:
        raise StressRefused(f"At {p:.2f} mm the part is about {int(est):,} cubes, over the {MAX_CUBES:,} allowed.",
                            "Choose a coarser pitch, or leave the pitch to the check.")
    grid = voxelize_fraction(V, F, p)
    warnings: list[str] = []
    # pieces of the solid (cubes sharing a face): each must be held
    lab, n_lab = ndimage.label(grid.solid)
    if grid.solid.sum() == 0:
        raise StressRefused(f"At {p:.2f} mm no cube lies inside the part.", "Choose a finer pitch.")
    br = H.bricks_of(grid)
    X = br.node_xyz()
    tree_nodes = cKDTree(X)
    nb = face_neighbours(F)
    held = np.zeros(len(F), bool)
    for h in holds:
        held |= grow_face(V, F, h.point, h.kind, h.max_angle_deg, h.radius_mm, _nb=nb)
    Ph, _ = sample_faces(V, F, held, 0.5 * p)
    fixed = np.zeros(len(X), bool)
    for li in tree_nodes.query_ball_point(Ph, r=0.75 * p):
        fixed[li] = True
    if not fixed.any():
        raise StressRefused("No part of the held face meets a cube.", "Choose a finer pitch, or a larger face.")
    forces = np.zeros((len(X), 3))
    pushed = np.zeros(len(F), bool)
    Nf, _ = face_normals(V, F)
    total = np.zeros(3)
    for ld in loads:
        fm = grow_face(V, F, ld.point, ld.kind, ld.max_angle_deg, ld.radius_mm, _nb=nb)
        pushed |= fm
        Pl, wl = sample_faces(V, F, fm, 0.5 * p)
        if ld.direction is None:
            _, A = face_normals(V, F[fm])
            d = -(Nf[fm] * A[:, None]).sum(axis=0)
        else:
            d = np.asarray(ld.direction, np.float64)
        if not np.linalg.norm(d) > 0:
            raise StressRefused("A force has no direction.", "Give it a direction, or let it press into its face.")
        d = d / np.linalg.norm(d)
        _, j = tree_nodes.query(Pl)
        share = wl / wl.sum()
        for c in range(3):
            forces[:, c] += np.bincount(j, share * ld.force_n * d[c], minlength=len(X))
        total += ld.force_n * d
    if (held & pushed).any():
        warnings.append("A pushed face is also held: the force there goes straight into the hold.")
    # a piece with no held node cannot carry a force
    cell_lab = lab[tuple(br.cells.T)]
    node_held_lab = np.unique(cell_lab[np.isin(br.conn, np.flatnonzero(fixed)).any(axis=1)])
    free_pieces = sorted(set(range(1, n_lab + 1)) - set(node_held_lab.tolist()))
    if free_pieces:
        loaded = np.zeros(len(X), bool)
        loaded[np.abs(forces).sum(1) > 0] = True
        loose = np.isin(cell_lab, free_pieces)
        if np.isin(br.conn[loose], np.flatnonzero(loaded)).any():
            raise StressRefused("A piece of the part that is pushed is not held: it would fly away.",
                                "Hold that piece too, or check that the part is in one piece.")
        warnings.append(f"{int(loose.sum())} cubes in {len(free_pieces)} loose pieces carry no load and were left out.")
        keep = ~loose
        grid2 = VoxelGrid(grid.origin, grid.pitch, np.zeros_like(grid.solid), grid.fraction)
        grid2.solid[tuple(br.cells[keep].T)] = True
        br_old_X = X
        br = H.bricks_of(grid2)
        X = br.node_xyz()
        m = cKDTree(br_old_X).query(X)[1]
        fixed, forces = fixed[m], forces[m]
        grid = grid2
    thin = 0
    for ax in range(3):
        s = grid.solid
        thin += int((s & ~np.roll(s, 1, ax) & ~np.roll(s, -1, ax)).sum())
    if thin > 0.05 * grid.solid.sum():
        warnings.append("Parts of it are only one cube thick at this pitch: the stress there is rough. A finer pitch "
                        "reads them better.")
    say(0.1, f"solving on {len(br.cells):,} cubes")

    def sub(f, m):
        say(0.1 + 0.8 * f, m)

    share = grid.fraction[tuple(br.cells.T)] if grid.fraction is not None else None
    sol = H.solve(br, material.E_mpa, material.poisson, fixed, forces, scale=share, rtol=rtol, progress=sub)
    if not sol.converged:
        warnings.append(f"The solver stopped after {sol.iterations} steps before reaching its tolerance "
                        f"(left over {sol.relative_residual:.1e}): read the numbers as rough.")
    say(0.92, "reading the stress at the surface")
    S = node_lookup(br, V, sol.node_stress)
    vm = H.von_mises(S)
    u = node_lookup(br, V, sol.u)
    with np.errstate(divide="ignore"):
        sf = np.where(vm > 0, material.yield_mpa / np.where(vm > 0, vm, 1.0), np.inf)
    used = np.zeros(len(V), bool)
    used[F.ravel()] = True
    # the summary reads the solid's surface nodes (fewer than 8 bricks round them), whatever the mesh's density
    Xn = br.node_xyz()
    surf = np.bincount(br.conn.ravel(), minlength=len(br.nodes)) < 8
    vm_n = H.von_mises(sol.node_stress)
    Pp, _ = sample_faces(V, F, pushed, 0.5 * p)
    away = surf & (cKDTree(Ph).query(Xn)[0] > 2.0 * p) & (cKDTree(Pp).query(Xn)[0] > 1.0 * p)
    i_max = int(np.argmax(np.where(surf, vm_n, -1)))
    i_away = int(np.argmax(np.where(away, vm_n, -1))) if away.any() else None
    dn_n = np.linalg.norm(sol.u, axis=1)
    i_u = int(np.argmax(dn_n))
    dn = np.linalg.norm(u, axis=1)
    with np.errstate(divide="ignore"):
        sf_n = np.where(vm_n > 0, material.yield_mpa / np.where(vm_n > 0, vm_n, 1.0), np.inf)
    ext = V[used].max(0) - V[used].min(0)
    if dn_n[i_u] > 0.05 * ext.max():
        warnings.append("The part moves more than a twentieth of its size: past what a linear check is good for.")
    if material.process == "plastic":
        warnings.append("Printed plastic is weaker across its layers: where the load pulls the layers apart, count "
                        "on about half the strength.")
    _, Ah = face_normals(V, F[held])
    _, Ap = face_normals(V, F[pushed])
    summary = {
        "material": material.as_dict(),
        "pitch_mm": _say(p), "cubes": int(len(br.cells)), "nodes_held": int(fixed.sum()),
        "held_area_mm2": _say(Ah.sum()), "pushed_area_mm2": _say(Ap.sum()),
        "total_force_n": [_say(x) for x in total],
        "max_von_mises_mpa": _say(vm_n[i_max]), "max_at": [_say(x) for x in Xn[i_max]],
        "max_von_mises_away_mpa": None if i_away is None else _say(vm_n[i_away]),
        "max_away_at": None if i_away is None else [_say(x) for x in Xn[i_away]],
        "min_safety": _say(sf_n[i_max]) if np.isfinite(sf_n[i_max]) else None,
        "min_safety_away": None if i_away is None or not np.isfinite(sf_n[i_away]) else _say(sf_n[i_away]),
        "max_displacement_mm": _say(dn_n[i_u]), "max_displacement_at": [_say(x) for x in Xn[i_u]],
        "volume_mm3": _say(vol), "mass_g": _say(vol / 1000.0 * material.density_g_cm3),
        "solver": {"iterations": sol.iterations, "relative_residual": float(sol.relative_residual),
                   "converged": bool(sol.converged)},
        "estimate": "An estimate: linear elastic, small deflections, resolved to the cube pitch. The stress right at "
                    "the edge of a held face reads high in any such model; look a little away from it.",
        "warnings": warnings,
    }
    say(1.0, "done")
    return StressResult(vm, sf, u, held, pushed, summary, grid, br, sol, fixed, forces, warnings)
