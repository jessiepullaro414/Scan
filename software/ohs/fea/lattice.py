"""Lighter parts for printing: a solid skin, a gyroid lattice inside, solid where the stress needs it (FEATURE_PLAN X5).

:func:`lighten` takes a closed mesh and its :func:`~ohs.fea.stress.stress_check` and returns a new closed mesh: the
original outside unchanged, plus the inner surfaces of the cavities between the lattice's walls. The lattice is a
sheet gyroid (|g| < level, g = sin X cos Y + sin Y cos Z + sin Z cos X): one wall, curved and connected, that divides
the inside into two connected labyrinths.

Where the lattice may go: deeper than the skin, and where the solid part's von Mises stress times the target safety
factor stays under what the lattice can carry. What a lattice carries is an estimate from the Gibson-Ashby scaling
laws, conservative for a sheet gyroid: stiffness E rho², strength 0.3 yield rho^1.5 (rho the lattice's share of
solid). The lighter part is then checked again on the stress check's cubes, each with the stiffness of what it
holds, and the answer gives the lowest safety factor in the solid and in the lattice.

Closed cavities: each labyrinth inside the skin is closed. A powder-bed print (metal, SLS or MJF nylon) or a resin
print keeps its powder or resin inside them; the answer counts them and says so. Drain holes are not made (yet).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from scipy import ndimage

from ohs.fea import hexfem as H
from ohs.fea.materials import Material
from ohs.fea.stress import StressRefused, StressResult, closed_volume
from ohs.fea.surface_nets import surface_nets
from ohs.fea.voxelize import grid_for, voxelize

#: the gyroid's surface area in one cubic cell of side 1 (Schoen's G; a cell of side c has 3.0919 c²)
GYROID_AREA = 3.0919
#: the most grid samples the lattice is built on
MAX_SAMPLES = 40_000_000
#: Gibson-Ashby: stiffness share rho**N_E, strength C_S rho**N_S of the solid's
N_E, C_S, N_S = 2.0, 0.3, 1.5
#: the thinnest walls that print, as a rule of thumb (a warning, not a limit)
MIN_WALL_MM = {"plastic": 0.8, "metal": 0.3}


def gyroid_axes(origin: np.ndarray, shape, pitch: float, cell: float):
    """The gyroid's six one-dimensional factors on a grid (sin and cos of each axis), so that the 3-D field is a sum of
    three outer products."""
    ax = [origin[i] + (np.arange(shape[i]) + 0.5) * pitch for i in range(3)]
    k = 2.0 * np.pi / cell
    return [np.sin(k * a).astype(np.float32) for a in ax], [np.cos(k * a).astype(np.float32) for a in ax]


def gyroid_field(origin, shape, pitch, cell) -> np.ndarray:
    (sx, sy, sz), (cx, cy, cz) = gyroid_axes(np.asarray(origin, np.float64), shape, pitch, cell)
    g = sx[:, None, None] * cy[None, :, None]
    g = g + sy[None, :, None] * cz[None, None, :]
    g = g + sz[None, None, :] * cx[:, None, None]
    return g


def sheet_density(level: float, n: int = 64) -> float:
    """The share of a cell inside the sheet |g| < ``level`` (sampled on n³ points)."""
    g = gyroid_field(np.zeros(3), (n, n, n), 1.0 / n, 1.0)
    return float(np.mean(np.abs(g) < level))


def sheet_level(wall_mm: float, cell_mm: float) -> tuple[float, float]:
    """The level and the share of solid of a sheet gyroid of cell ``cell_mm`` whose wall is about ``wall_mm`` thick
    (wall = share x cell / 3.0919: the volume over the area)."""
    rho = wall_mm * GYROID_AREA / cell_mm
    if not 0.0 < rho < 0.9:
        raise StressRefused(f"A wall of {wall_mm:g} mm in cells of {cell_mm:g} mm leaves no room for a lattice.",
                            "Make the cells larger, or the walls thinner.")
    lo, hi = 0.0, 1.5
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if sheet_density(mid) < rho:
            lo = mid
        else:
            hi = mid
    lvl = 0.5 * (lo + hi)
    return lvl, sheet_density(lvl)


@dataclass
class LightResult:
    V: np.ndarray
    F: np.ndarray
    summary: dict
    brick_safety: np.ndarray | None = None
    brick_share: np.ndarray | None = None
    warnings: list = field(default_factory=list)


def _dense_nodes(br: H.Bricks, values: np.ndarray) -> np.ndarray:
    out = np.zeros(br.node_shape, np.float32)
    out.ravel()[br.nodes] = values
    return out


def lighten(V: np.ndarray, F: np.ndarray, check: StressResult, material: Material, skin_mm: float = 2.0,
            cell_mm: float = 8.0, wall_mm: float = 1.0, target_safety: float = 2.0,
            max_samples: int = MAX_SAMPLES, progress: Callable[[float, str], None] | None = None) -> LightResult:
    """The lighter part (module docstring). ``check`` is the stress check of the same mesh and material."""
    V = np.asarray(V, np.float64)
    F = np.asarray(F, np.int64)
    say = progress or (lambda f, m: None)
    for name, v in (("skin", skin_mm), ("cell", cell_mm), ("wall", wall_mm), ("target safety factor", target_safety)):
        if not np.isfinite(v) or v <= 0:
            raise StressRefused(f"The {name} must be a number above zero.", "Change it and try again.")
    if check.bricks is None or check.solution is None:
        raise StressRefused("There is no stress check to build on.", "Run the stress check first.")
    vol = closed_volume(V, F)
    level, rho = sheet_level(wall_mm, cell_mm)
    wall = rho * cell_mm / GYROID_AREA
    ext = V.max(0) - V.min(0)
    h = wall_mm / 2.5
    h_min = (float(np.prod(ext + 4 * h)) / max_samples) ** (1.0 / 3.0)
    if h_min > wall_mm / 2.0:
        raise StressRefused(f"A part this large would need more than {max_samples:,} samples to draw walls of "
                            f"{wall_mm:g} mm.", f"Make the walls at least {2.0 * h_min:.1f} mm thick, or the part smaller.")
    h = max(h, h_min)
    warnings: list[str] = []
    if wall < MIN_WALL_MM[material.process]:
        warnings.append(f"Walls of {wall:.2f} mm are thinner than {material.process} prints reliably "
                        f"(about {MIN_WALL_MM[material.process]:g} mm).")
    say(0.05, "finding the inside")
    origin, shape = grid_for(V, h, pad=2)
    inside = voxelize(V, F, h, origin=origin, shape=shape).solid
    depth = (ndimage.distance_transform_edt(inside).astype(np.float32) - 0.5) * np.float32(h)
    say(0.3, "drawing the lattice")
    g = gyroid_field(origin, shape, h, cell_mm)
    k = np.float32(2.0 * np.pi / cell_mm)
    v = np.minimum(depth - np.float32(skin_mm), (np.abs(g) - np.float32(level)) / k)
    del g
    # solid where the part's stress, times the target, is more than the lattice carries
    lim = C_S * rho ** N_S * material.yield_mpa / target_safety
    br, sol = check.bricks, check.solution
    vm_nodes = _dense_nodes(br, H.von_mises(sol.node_stress))
    cg = br.grid
    coords = [((origin[i] + (np.arange(shape[i]) + 0.5) * h) - cg.origin[i]) / cg.pitch for i in range(3)]
    for i in range(shape[0]):  # one slab at a time: the coordinates of a whole grid would be large
        pts = np.stack(np.meshgrid(np.full(1, coords[0][i]), coords[1], coords[2], indexing="ij"), 0).reshape(3, -1)
        vm = ndimage.map_coordinates(vm_nodes, pts, order=1, mode="nearest").reshape(shape[1], shape[2])
        v[i] = np.minimum(v[i], (np.float32(lim) - vm) / np.float32(lim) * np.float32(cell_mm))
    void = (v > 0) & inside
    say(0.55, "meshing the cavities")
    Vv, Fv = surface_nets(-v, origin + 0.5 * h, h)
    del v
    Fv = Fv[:, ::-1]  # the material's outside faces into the cavity
    V2 = np.concatenate([V, Vv])
    F2 = np.concatenate([F, Fv + len(V)])
    v0, v1, v2_ = Vv[Fv[:, 0]], Vv[Fv[:, 1]], Vv[Fv[:, 2]]
    void_mm3 = -float(np.einsum("ij,ij->i", v0, np.cross(v1, v2_)).sum()) / 6.0 if len(Fv) else 0.0
    lab, n_cav = ndimage.label(void)
    after = vol - void_mm3
    say(0.65, "checking the lighter part")
    # each stress-check cube: its share of material now (fine samples of solid / all its samples)
    ci = [np.clip(((origin[i] + (np.arange(shape[i]) + 0.5) * h - cg.origin[i]) // cg.pitch).astype(np.int64), 0,
                  cg.shape[i] - 1) for i in range(3)]
    flat_c = (ci[0][:, None, None] * cg.shape[1] + ci[1][None, :, None]) * cg.shape[2] + ci[2][None, None, :]
    total = np.bincount(flat_c.ravel(), minlength=int(np.prod(cg.shape))).astype(np.float64)
    solid_now = np.bincount(flat_c.ravel(), (inside & ~void).ravel().astype(np.float64), minlength=total.size)
    del flat_c
    share_now = (solid_now / np.maximum(total, 1)).reshape(cg.shape)[tuple(br.cells.T)]
    share_before = cg.fraction[tuple(br.cells.T)] if cg.fraction is not None else np.ones(len(br.cells))
    r = np.clip(share_now / np.maximum(share_before, 1e-9), 0.0, 1.0)
    lattice_brick = r < 0.95
    e_scale = np.where(lattice_brick, r ** N_E, 1.0)

    def sub(f, m):
        say(0.65 + 0.3 * f, m)

    s2 = H.solve(br, material.E_mpa, material.poisson, check.fixed, check.forces, scale=share_before * e_scale,
                 progress=sub)
    macro = s2.von_mises * e_scale
    allow = np.where(lattice_brick, C_S * np.maximum(r, 1e-6) ** N_S * material.yield_mpa, material.yield_mpa)
    with np.errstate(divide="ignore"):
        sf = np.where(macro > 0, allow / np.where(macro > 0, macro, 1.0), np.inf)
    centres = cg.centres(br.cells)
    held_pts = br.node_xyz()[check.fixed] if check.fixed is not None and check.fixed.ndim == 1 else None
    away = np.ones(len(br.cells), bool)
    if held_pts is not None and len(held_pts):
        from scipy.spatial import cKDTree  # noqa: PLC0415
        away = cKDTree(held_pts).query(centres)[0] > 2.0 * cg.pitch
    has = share_before > 0.2

    def low(m):
        m = m & away & has & np.isfinite(sf)
        return None if not m.any() else float(round(sf[m].min(), 3))

    min_lat, min_sol = low(lattice_brick), low(~lattice_brick)
    worst = [x for x in (min_lat, min_sol) if x is not None]
    if worst and min(worst) < target_safety:
        warnings.append(f"The lowest safety factor is {min(worst):.2f}, under the target {target_safety:g}: make the "
                        "walls thicker, the skin thicker, or the cells smaller, and check again.")
    if n_cav and material.process == "metal":
        warnings.append(f"{n_cav} closed cavities: a powder-bed print keeps unmelted powder in them. Add drain holes "
                        "before printing.")
    elif n_cav:
        warnings.append(f"{n_cav} closed cavities: an SLS, MJF or resin print keeps powder or resin in them (add drain "
                        "holes); a filament print leaves them hollow.")
    if not s2.converged:
        warnings.append("The second solve stopped before its tolerance: read the safety factors as rough.")
    summary = {
        "skin_mm": float(skin_mm), "cell_mm": float(cell_mm), "wall_mm": float(round(wall, 3)),
        "lattice_share_of_solid": float(round(rho, 4)), "target_safety": float(target_safety),
        "sample_mm": float(round(h, 4)),
        "volume_before_mm3": float(round(vol, 1)), "volume_after_mm3": float(round(after, 1)),
        "mass_before_g": float(round(vol / 1000.0 * material.density_g_cm3, 2)),
        "mass_after_g": float(round(after / 1000.0 * material.density_g_cm3, 2)),
        "saved_pct": float(round(100.0 * void_mm3 / vol, 1)) if vol > 0 else 0.0,
        "cavities": int(n_cav),
        "min_safety_lattice": min_lat, "min_safety_solid": min_sol,
        "lattice_cubes_pct": float(round(100.0 * lattice_brick[has].mean(), 1)) if has.any() else 0.0,
        "triangles": int(len(F2)),
        "estimate": "The lattice's stiffness and strength are estimates (Gibson-Ashby scaling, on the stress check's "
                    "cubes). Test a printed part before trusting it with a load that matters.",
        "warnings": warnings,
    }
    say(1.0, "done")
    return LightResult(V2, F2, summary, sf, share_now, warnings)
