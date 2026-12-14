"""The stress check and the lighter parts (``ohs.fea``, FEATURE_PLAN X5a), against beam theory and plain geometry."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fea_shapes import box, signed_volume  # noqa: E402

from ohs.fea import Hold, Load, StressRefused, lighten, material, stress_check  # noqa: E402
from ohs.fea import hexfem as H  # noqa: E402
from ohs.fea.lattice import GYROID_AREA, sheet_level  # noqa: E402
from ohs.fea.regions import grow_face  # noqa: E402
from ohs.fea.surface_nets import surface_nets  # noqa: E402
from ohs.fea.voxelize import VoxelGrid, voxelize, voxelize_fraction  # noqa: E402
from ohs.mesh.stats import mesh_stats  # noqa: E402

PLA = material("pla")


# --------------------------------------------------------------------------- cubes
def test_a_box_is_cut_into_its_cubes():
    V, F = box((0, 0, 0), (10, 6, 4), n=3)
    g = voxelize(V, F, 1.0)
    assert g.solid.sum() == 10 * 6 * 4


def test_cubes_that_count_their_share_give_the_volume_whatever_the_pitch():
    """Each face can fall up to half a small cube (pitch / 4) off: the bound is that, on all six faces, not the cube's
    own half pitch on each (which would be 11 to 30 % here)."""
    V, F = box((0.3, -0.2, 0.1), (20.3, 9.8, 7.1), n=2)
    for p in (0.7, 1.3, 1.9):
        g = voxelize_fraction(V, F, p)
        bound = sum(p / 4 / e for e in (20.0, 10.0, 7.0))
        assert abs(g.fraction.sum() * p ** 3 - 1400.0) / 1400.0 < bound, p


# --------------------------------------------------------------------------- the solver against beam theory
def test_a_cantilever_bends_and_is_stressed_as_beam_theory_says():
    L, b, h, E, P = 100.0, 10.0, 10.0, 2000.0, 100.0
    g = VoxelGrid(np.zeros(3), 1.0, np.ones((100, 10, 10), bool))
    br = H.bricks_of(g)
    X = br.node_xyz()
    tip = np.abs(X[:, 0] - L) < 1e-9
    f = np.zeros((len(X), 3))
    f[tip, 2] = -P / tip.sum()
    s = H.solve(br, E, 0.3, X[:, 0] < 1e-9, f)
    I = b * h ** 3 / 12
    assert s.converged
    assert abs(-s.u[tip, 2].mean() / (P * L ** 3 / (3 * E * I)) - 1) < 0.10
    vm = H.von_mises(s.node_stress)
    for x in (30.0, 50.0):
        m = (np.abs(X[:, 0] - x) < 1e-9) & (np.abs(X[:, 2] - h) < 1e-9)
        assert abs(vm[m].mean() / (P * (L - x) * (h / 2) / I) - 1) < 0.10, x


def test_the_check_of_a_beam_mesh_reads_beam_theory():
    V, F = box((0, 0, 0), (100, 10, 10), n=10)
    r = stress_check(V, F, PLA, [Hold((0, 5, 5))], [Load((100, 5, 5), 100.0, (0, 0, -1))], max_cubes=10000)
    I = 10 * 10 ** 3 / 12
    assert abs(r.summary["max_displacement_mm"] / (100 * 100 ** 3 / (3 * PLA.E_mpa * I)) - 1) < 0.10
    mid = (np.abs(V[:, 0] - 50) < 1e-6) & (np.abs(V[:, 2] - 10) < 1e-6)
    assert abs(r.von_mises[mid].mean() / (100 * 50 * 5 / I) - 1) < 0.10
    assert r.summary["mass_g"] == pytest.approx(10.0 * PLA.density_g_cm3, rel=1e-6)
    assert r.held_faces.sum() == 2 * 10 * 10 and r.pushed_faces.sum() == 2 * 10 * 10


def test_a_pulled_bar_reads_force_over_area_and_stretches_fl_over_ea():
    V, F = box((0, 0, 0), (100, 10, 10), n=10)
    r = stress_check(V, F, PLA, [Hold((0, 5, 5))], [Load((100, 5, 5), 1000.0, (1, 0, 0))], max_cubes=10000)
    mid = np.abs(V[:, 0] - 50) < 1e-6
    assert abs(r.von_mises[mid].mean() / 10.0 - 1) < 0.02
    assert abs(r.displacement[np.abs(V[:, 0] - 100) < 1e-6, 0].mean() / (1000 * 100 / (100 * PLA.E_mpa)) - 1) < 0.02


def test_twice_the_force_is_twice_the_stress():
    V, F = box((0, 0, 0), (60, 10, 10), n=6)
    a = stress_check(V, F, PLA, [Hold((0, 5, 5))], [Load((60, 5, 5), 50.0, (0, 0, -1))], max_cubes=4000)
    b = stress_check(V, F, PLA, [Hold((0, 5, 5))], [Load((60, 5, 5), 100.0, (0, 0, -1))], max_cubes=4000)
    assert np.allclose(b.von_mises, 2 * a.von_mises, rtol=1e-4, atol=1e-6)
    assert b.summary["min_safety_away"] == pytest.approx(a.summary["min_safety_away"] / 2, rel=1e-3)


def test_a_force_without_direction_presses_into_its_face():
    V, F = box((0, 0, 0), (60, 10, 10), n=6)
    r = stress_check(V, F, PLA, [Hold((0, 5, 5))], [Load((30, 5, 10), 50.0)], max_cubes=4000)
    assert r.summary["total_force_n"] == pytest.approx([0.0, 0.0, -50.0], abs=1e-6)


# --------------------------------------------------------------------------- refusals in words
def test_refusals():
    V, F = box((0, 0, 0), (20, 10, 10), n=2)
    with pytest.raises(StressRefused, match="not held"):
        stress_check(V, F, PLA, [], [Load((20, 5, 5), 10.0)])
    with pytest.raises(StressRefused, match="Nothing pushes"):
        stress_check(V, F, PLA, [Hold((0, 5, 5))], [])
    with pytest.raises(StressRefused, match="above zero"):
        stress_check(V, F, PLA, [Hold((0, 5, 5))], [Load((20, 5, 5), -1.0)])
    with pytest.raises(StressRefused, match="not closed") as e:
        stress_check(V, F[:-2], PLA, [Hold((0, 5, 5))], [Load((20, 5, 5), 10.0)])
    assert "Fill holes" in e.value.hint
    with pytest.raises(ValueError, match="No material"):
        material("unobtainium")
    assert material("316l", yield_mpa=300).yield_mpa == 300.0


def test_a_picked_point_grows_to_its_flat_face_only():
    V, F = box((0, 0, 0), (20, 10, 10), n=4)
    m = grow_face(V, F, (20.0, 3.0, 4.0))
    assert m.sum() == 2 * 4 * 4 and np.allclose(V[F[m]][..., 0], 20.0)
    m = grow_face(V, F, (20.0, 3.0, 4.0), radius_mm=3.0)
    assert 0 < m.sum() < 2 * 4 * 4


# --------------------------------------------------------------------------- surfaces and lattices
def test_surface_nets_closes_a_sphere_outwards_to_its_volume():
    p, n = 0.5, 50
    g = np.stack(np.meshgrid(*[np.arange(n) * p - 12.25] * 3, indexing="ij"), -1)
    V, F = surface_nets(np.linalg.norm(g, axis=-1) - 10.0, (-12.25,) * 3, p)
    st = mesh_stats(V, F)
    assert st["watertight"]
    assert abs(signed_volume(V, F) / (4 / 3 * np.pi * 1000) - 1) < 0.01


@pytest.mark.parametrize("wall,cell", [(1.0, 8.0), (0.6, 5.0), (2.0, 12.0)])
def test_the_lattice_has_the_wall_it_was_asked_for(wall, cell):
    _, rho = sheet_level(wall, cell)
    assert abs(rho * cell / GYROID_AREA / wall - 1) < 0.10


def test_a_lighter_part_is_closed_keeps_its_outside_and_weighs_what_it_says():
    V, F = box((0, 0, 0), (60, 30, 16), n=3)
    r = stress_check(V, F, PLA, [Hold((0, 15, 8))], [Load((60, 15, 8), 20.0, (0, 0, -1))], max_cubes=8000)
    L = lighten(V, F, r, PLA, skin_mm=2.0, cell_mm=8.0, wall_mm=1.2, target_safety=2.0)
    st = mesh_stats(L.V, L.F)
    assert st["watertight"]
    assert np.array_equal(L.V[:len(V)], V) and np.array_equal(L.F[:len(F)], F)
    s = L.summary
    assert s["volume_after_mm3"] == pytest.approx(signed_volume(L.V, L.F), rel=1e-3)
    assert s["mass_after_g"] == pytest.approx(s["volume_after_mm3"] / 1000 * PLA.density_g_cm3, rel=1e-3)
    # the lattice's share of the core, as asked: the core (2 mm in) is 56 x 26 x 12 mm
    core = 56 * 26 * 12
    solid_core = core - (s["volume_before_mm3"] - s["volume_after_mm3"])
    assert abs(solid_core / core / s["lattice_share_of_solid"] - 1) < 0.15
    assert s["saved_pct"] > 25 and s["cavities"] >= 1 and s["min_safety_lattice"] >= 2.0


def test_a_heavier_load_keeps_more_of_the_part_solid():
    V, F = box((0, 0, 0), (60, 30, 16), n=3)
    out = []
    for force in (20.0, 2000.0):
        r = stress_check(V, F, PLA, [Hold((0, 15, 8))], [Load((60, 15, 8), force, (0, 0, -1))], max_cubes=6000)
        out.append(lighten(V, F, r, PLA, skin_mm=2.0, cell_mm=8.0, wall_mm=1.2, target_safety=2.0).summary)
    assert out[1]["saved_pct"] < out[0]["saved_pct"]
    assert out[1]["lattice_cubes_pct"] < out[0]["lattice_cubes_pct"]


def test_a_lattice_too_fine_for_the_samples_is_refused_in_words():
    V, F = box((0, 0, 0), (60, 30, 16), n=2)
    r = stress_check(V, F, PLA, [Hold((0, 15, 8))], [Load((60, 15, 8), 20.0, (0, 0, -1))], max_cubes=3000)
    with pytest.raises(StressRefused, match="samples"):
        lighten(V, F, r, PLA, wall_mm=0.2, cell_mm=3.0, max_samples=100_000)
    with pytest.raises(StressRefused, match="no room"):
        lighten(V, F, r, PLA, wall_mm=4.0, cell_mm=5.0)
