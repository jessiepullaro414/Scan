"""ohs.inspect.verify: the accuracy standards' quantities on synthetic scans with known errors.

* Each quantity finds the error built into the points (probing form and size, sphere spacing, a
  length over a long bar, flatness, step height, a pin's and a hole's diameter), within its ±.
* The rule of the reference: a difference the reference does not resolve 5 times over is "within
  X" (X = |difference| + U), never a bare number; a fine reference gives the number.
* The temperature: a bar's length is taken to the scan's temperature, with its formula and its
  coefficient in the output, and the correction's uncertainty in the reference's.
* A coat: twice its thickness on a ball or a pin, off a hole.
* Several positions: the largest absolute error and the spread, not the mean alone.
* Limits: passes, fails and cannot tell.
* Shapes on a scan: the points off the shape (a table under a ball) and the unmeasured ones are set
  aside and counted, outliers only up to the share allowed, and a hole's edge found on a mesh.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from ohs.inspect.verify import (ScanData, centre_distance, diameter, expansion, fit_shape, flatness, probing_form,
                                probing_size, step_height, summarise)

NOISE = 0.02


def cap(rng, center, radius, cap_deg=160.0, n=3000, noise=NOISE, view=(0.0, 0.0, 1.0)):
    view = np.asarray(view, float) / np.linalg.norm(view)
    u = np.cross(view, [1.0, 0.0, 0.0] if abs(view[0]) < 0.9 else [0.0, 1.0, 0.0])
    u /= np.linalg.norm(u)
    v = np.cross(view, u)
    z = rng.uniform(math.cos(math.radians(cap_deg / 2)), 1.0, n)
    phi = rng.uniform(0, 2 * np.pi, n)
    s = np.sqrt(1 - z * z)
    E = z[:, None] * view + (s * np.cos(phi))[:, None] * u + (s * np.sin(phi))[:, None] * v
    return np.asarray(center, float) + radius * E + rng.normal(0, noise, (n, 3))


def patch(rng, center, half, n=3000, noise=NOISE, bow_mm=0.0):
    """A square patch of the plane z = center z, ``half`` mm each way, bowed up by ``bow_mm`` at its middle."""
    xy = rng.uniform(-half, half, (n, 2))
    z = bow_mm * (1.0 - (xy ** 2).sum(axis=1) / (2 * half * half)) + rng.normal(0, noise, n)
    return np.asarray(center, float) + np.c_[xy, z]


def cloud(P, measured=None, name="scan") -> ScanData:
    from scipy.spatial import cKDTree

    d, _ = cKDTree(P).query(P[::10], k=2)
    return ScanData(name, P, None, None, None, np.ones(len(P), bool) if measured is None else measured,
                    float(np.median(d[:, 1])))


def sphere_shape(rng, center, radius, **kw):
    P = cap(rng, center, radius, **kw)
    return fit_shape(cloud(P), "sphere", np.asarray(center) + [0, 0, radius], radius * 1.2)


# --------------------------------------------------------------------------- sphere: form and size
def test_probing_size_finds_a_ball_read_large_and_counts_the_coat():
    rng = np.random.default_rng(1)
    s = sphere_shape(rng, [0, 0, 0], 12.7 + 0.010 + 0.05)  # coat 0.010, read 0.05 mm large in radius
    r = probing_size(s, diameter_mm=25.4, diameter_u_mm=0.0025, coat_mm=0.010, coat_u_mm=0.002, position="p1")
    assert r.reference_mm == pytest.approx(25.42)
    assert r.reference_u_mm == pytest.approx(math.hypot(0.0025, 0.004))
    assert r.resolved and r.within_mm is None
    assert abs(r.difference_mm - 0.10) < 2 * r.u_mm
    assert "too coarse" not in r.verdict() and "error" in r.verdict()
    assert any("twice its thickness" in n for n in r.notes)


def test_probing_form_is_the_band_of_all_points_or_95_percent():
    rng = np.random.default_rng(2)
    s = sphere_shape(rng, [5, 5, 5], 12.7)
    all_ = probing_form(s, form_mm=0.0006, form_u_mm=0.0006)
    p95 = probing_form(s, form_mm=0.0006, form_u_mm=0.0006, band="95")
    assert all_.measured_mm == pytest.approx(s.fit.form_mm) and p95.measured_mm == pytest.approx(s.fit.form95_mm)
    assert 3.6 * NOISE < p95.measured_mm < 4.3 * NOISE < all_.measured_mm
    assert all_.resolved and all_.fit_sigma_mm is None
    assert "all the points" in " ".join(all_.notes) and "95 %" in " ".join(p95.notes)
    with pytest.raises(ValueError, match="band"):
        probing_form(s, band="99")


def test_a_coarse_reference_gives_within_never_a_bare_number():
    rng = np.random.default_rng(3)
    s = sphere_shape(rng, [0, 0, 0], 12.7 + 0.02)  # 0.04 mm large in diameter
    r = probing_size(s, diameter_mm=25.4, diameter_u_mm=0.03)  # calipers: 5 x 0.03 = 0.15 > 0.04
    assert not r.resolved
    assert r.within_mm == pytest.approx(abs(r.difference_mm) + r.u_mm)
    assert r.verdict().startswith("within ± ") and "too coarse" in r.verdict()
    fine = probing_size(s, diameter_mm=25.4, diameter_u_mm=0.002)  # 5 x 0.002 = 0.01 < 0.04
    assert fine.resolved and fine.verdict().startswith("error ")


def test_a_small_cap_says_the_size_is_less_certain():
    rng = np.random.default_rng(4)
    small, big = sphere_shape(rng, [0, 0, 0], 12.7, cap_deg=70), sphere_shape(rng, [0, 0, 0], 12.7, cap_deg=180)
    rs = probing_size(small, diameter_mm=25.4, diameter_u_mm=0.001)
    rb = probing_size(big, diameter_mm=25.4, diameter_u_mm=0.001)
    assert rs.fit_sigma_mm > 3 * rb.fit_sigma_mm
    assert any("strongly coupled" in n for n in rs.notes) and not any("strongly coupled" in n for n in rb.notes)


# --------------------------------------------------------------------------- spacing and length, temperature
def test_sphere_spacing_with_the_bar_expanded_to_the_scan_temperature():
    rng = np.random.default_rng(5)
    a = sphere_shape(rng, [0, 0, 0], 12.7, view=(0, 1, 0))
    b = sphere_shape(rng, [250.1, 0, 0], 12.7, view=(0, 1, 0))
    ex = expansion(250.0, 25.0, material="aluminium", measured_at_c=20.0, temperature_u_c=0.5)
    assert ex.length_mm == pytest.approx(250.0 * (1 + 23.1e-6 * 5.0))
    assert ex.u_mm == pytest.approx(250.0 * math.hypot(1.0e-6 * 5.0, 23.1e-6 * 0.5))
    assert "23.10e-6" in ex.formula() and "aluminium" in ex.formula()
    r = centre_distance(a, b, length_mm=250.0, length_u_mm=0.002, expansion_=ex, position="p1")
    assert r.quantity == "sphere_spacing"
    assert r.reference_mm == pytest.approx(ex.length_mm)
    assert r.reference_u_mm == pytest.approx(math.hypot(0.002, ex.u_mm))
    assert abs(r.difference_mm - (0.1 - ex.correction_mm)) < 2 * r.u_mm
    assert any("L = L0 (1 + α (T − T0))" in n for n in r.notes)
    d = json.loads(json.dumps(r.to_dict()))
    assert d["details"]["expansion"]["alpha_per_k"] == pytest.approx(23.1e-6)
    # the ± along the bar comes from the centres across their views: small against the radius's
    assert r.fit_sigma_mm < 3 * max(a.fit.center_sigma_mm, b.fit.center_sigma_mm)


def test_length_without_a_material_says_so_and_a_given_alpha_is_used():
    rng = np.random.default_rng(6)
    a, b = sphere_shape(rng, [0, 0, 0], 10.0), sphere_shape(rng, [1000.3, 0, 0], 10.0)
    r = centre_distance(a, b, length_mm=1000.0, length_u_mm=0.05, quantity="length")
    assert r.quantity == "length" and any("not taken into account" in n for n in r.notes)
    assert abs(r.difference_mm - 0.3) < 2 * r.u_mm and r.resolved
    ex = expansion(1000.0, 30.0, alpha_per_k=0.5e-6, alpha_u_per_k=0.2e-6)
    assert ex.length_mm == pytest.approx(1000.005) and ex.material is None
    with pytest.raises(ValueError, match="unknown material"):
        expansion(1000.0, 21.0, material="unobtainium")
    with pytest.raises(ValueError, match="needs a material"):
        expansion(1000.0, 21.0)


# --------------------------------------------------------------------------- flatness, steps, diameters
def test_flatness_finds_a_bow_and_says_which_band():
    rng = np.random.default_rng(7)
    P = patch(rng, [0, 0, 100], 50.0, bow_mm=0.2)
    s = fit_shape(cloud(P), "plane", [0, 0, 100], 80.0)
    r = flatness(s, flatness_mm=0.005, flatness_u_mm=0.005)
    assert 0.2 < r.measured_mm < 0.2 + 8 * NOISE  # the bow, plus the noise's tails
    r95 = flatness(s, flatness_mm=0.005, flatness_u_mm=0.005, band="95")
    assert r95.measured_mm < r.measured_mm
    assert "all the points" in " ".join(r.notes) and "95 %" in " ".join(r95.notes)
    assert r.resolved


def test_step_height_between_a_gauge_block_and_its_plate():
    rng = np.random.default_rng(8)
    top = fit_shape(cloud(patch(rng, [0, 0, 10.03], 4.0, n=1500)), "plane", [0, 0, 10.03], 6.0)
    base = fit_shape(cloud(patch(rng, [20, 0, 0], 8.0)), "plane", [20, 0, 0], 12.0)
    r = step_height(top, base, height_mm=10.0, height_u_mm=0.001,
                    expansion_=expansion(10.0, 20.0, material="steel"), position="p1")
    assert abs(r.difference_mm - 0.03) < 2 * r.u_mm and r.resolved
    tilted = fit_shape(cloud(patch(rng, [0, 0, 10], 4.0) @ np.array([[1, 0, 0], [0, 0.99, -0.14], [0, 0.14, 0.99]])),
                       "plane", [0, -1.4, 9.9], 8.0)
    with pytest.raises(ValueError, match="not parallel"):
        step_height(tilted, base, height_mm=10.0, height_u_mm=0.001)


def _cylinder(rng, r, n=3000, length=20.0, arc=360.0, noise=NOISE):
    phi = rng.uniform(0, math.radians(arc), n)
    t = rng.uniform(-length / 2, length / 2, n)
    return np.c_[r * np.cos(phi), r * np.sin(phi), t] + rng.normal(0, noise, (n, 3))


def test_pin_and_hole_diameters_with_the_coat():
    rng = np.random.default_rng(9)
    pin = fit_shape(cloud(_cylinder(rng, 3.0 + 0.01 + 0.015)), "cylinder", [3, 0, 0], 12.0)
    r = diameter(pin, diameter_mm=6.0, diameter_u_mm=0.002, form="pin", coat_mm=0.01, coat_u_mm=0.002)
    assert r.reference_mm == pytest.approx(6.02) and abs(r.difference_mm - 0.03) < 2 * r.u_mm
    hole = fit_shape(cloud(_cylinder(rng, 3.0 - 0.01 - 0.02, arc=200)), "cylinder", [3, 0, 0], 12.0)
    r = diameter(hole, diameter_mm=6.0, diameter_u_mm=0.002, form="hole", coat_mm=0.01, coat_u_mm=0.002)
    assert r.reference_mm == pytest.approx(5.98) and abs(r.difference_mm + 0.04) < 2 * r.u_mm
    with pytest.raises(ValueError, match="form"):
        diameter(hole, diameter_mm=6.0, diameter_u_mm=0.002, form="bore")


# --------------------------------------------------------------------------- limits and summaries
def test_limits_pass_fail_and_cannot_tell():
    rng = np.random.default_rng(10)
    s = sphere_shape(rng, [0, 0, 0], 12.75)  # 0.1 mm large in diameter
    kw = dict(diameter_mm=25.4, diameter_u_mm=0.002)
    assert probing_size(s, limit_mm=0.5, **kw).conformity == "passes"
    assert probing_size(s, limit_mm=0.02, **kw).conformity == "fails"
    r = probing_size(s, limit_mm=abs(probing_size(s, **kw).difference_mm), **kw)
    assert r.conformity == "cannot tell against" and "cannot tell against the limit" in r.verdict()


def test_several_positions_give_the_largest_error_and_the_spread():
    rng = np.random.default_rng(11)
    out = []
    for k, err in enumerate((0.10, -0.05, 0.20)):
        a, b = sphere_shape(rng, [0, 0, 0], 12.7), sphere_shape(rng, [250 + err, 0, 0], 12.7)
        out.append(centre_distance(a, b, length_mm=250.0, length_u_mm=0.002, position=f"p{k}"))
    out.append(probing_size(sphere_shape(rng, [0, 0, 0], 12.7), diameter_mm=25.4, diameter_u_mm=0.03, position="p0"))
    sums = summarise(out)
    sd = next(s for s in sums if s.quantity == "sphere_spacing")
    d = [r.difference_mm for r in out[:3]]
    assert sd.n == 3 and sd.largest_abs_mm == pytest.approx(max(map(abs, d)))
    assert sd.spread_mm == pytest.approx(max(d) - min(d)) and sd.spread_mm > 0.2
    assert sd.resolved and "largest error" in sd.verdict() and "spread" in sd.verdict()
    ps = next(s for s in sums if s.quantity == "probing_size")
    assert not ps.resolved and ps.within_mm == pytest.approx(out[3].within_mm)
    json.dumps([s.to_dict() for s in sums])


# --------------------------------------------------------------------------- shapes on a scan
def test_a_table_under_the_ball_is_set_aside_and_counted():
    rng = np.random.default_rng(12)
    ball = cap(rng, [0, 0, 12.7], 12.7, cap_deg=200)  # a ball lying on a table at z = 0
    table = patch(rng, [0, 0, 0], 20.0, n=4000)
    P = np.r_[ball, table]
    s = fit_shape(cloud(P), "sphere", [0, 0, 12.7], 18.0)  # takes in the table within 12.6 mm of the contact
    assert s.set_aside["off the shape"] > 1000  # of about 1,250 table points in the region
    assert any("set aside" in n for n in s.notes)
    assert s.n_used + s.set_aside["off the shape"] == s.n_region
    # the table within the shell round the contact (a disc of about 3.6 mm) stays and pulls the
    # radius out by 0.05 mm: the instructions say to keep the region away from contacts
    assert abs(s.fit.radius_mm - 12.7) < 0.1
    clear = fit_shape(cloud(P), "sphere", [0, 0, 25.4], 18.0)  # the region above the equator
    assert "off the shape" not in clear.set_aside and abs(clear.fit.radius_mm - 12.7) < 4 * clear.fit.radius_sigma_mm


def test_unmeasured_points_and_outliers_are_counted_never_dropped_silently():
    rng = np.random.default_rng(13)
    P = cap(rng, [0, 0, 0], 12.7, n=2000)
    P[:30] += 0.3 * (P[:30] / 12.7)  # 1.5 % of the points 0.3 mm out: inside the shell, outliers
    measured = np.ones(len(P), bool)
    measured[-50:] = False
    sc = cloud(P, measured)
    keep_all = fit_shape(sc, "sphere", [0, 0, 6.0], 20.0)
    assert keep_all.set_aside == {"not measured": 50}
    assert keep_all.fit.form_mm > 0.3
    trimmed = fit_shape(sc, "sphere", [0, 0, 6.0], 20.0, outlier_share=0.03)
    assert 25 <= trimmed.set_aside["outliers"] <= 60  # at most 3 % of 1950, only beyond 3 robust spreads
    assert trimmed.fit.form_mm < keep_all.fit.form_mm
    assert any("outliers" in n and "allowed" in n for n in trimmed.notes)
    with pytest.raises(ValueError, match="at most 0.1"):
        fit_shape(sc, "sphere", [0, 0, 6.0], 20.0, outlier_share=0.5)


def test_a_seed_that_misses_says_so():
    rng = np.random.default_rng(14)
    sc = cloud(cap(rng, [0, 0, 0], 12.7, n=500))
    with pytest.raises(ValueError, match="measured points within"):
        fit_shape(sc, "sphere", [100, 0, 0], 5.0)
    with pytest.raises(ValueError, match="seed"):
        fit_shape(sc, "sphere", [0, 0], 5.0)
    with pytest.raises(ValueError, match="fit must be"):
        fit_shape(sc, "cone", [0, 0, 12.7], 5.0)


def plate_with_hole(radius=3.0, half=15.0, step=0.5, noise=0.0, seed=0):
    """A flat mesh (z = 0) with a round hole at the origin: (V, F)."""
    from scipy.spatial import Delaunay

    rng = np.random.default_rng(seed)
    g = np.arange(-half, half + 1e-9, step)
    X, Y = np.meshgrid(g, g)
    xy = np.c_[X.ravel(), Y.ravel()]
    xy = xy[np.hypot(xy[:, 0], xy[:, 1]) > radius + step * 0.6]
    phi = np.linspace(0, 2 * np.pi, int(2 * np.pi * radius / (step * 0.7)), endpoint=False)
    xy = np.r_[xy, radius * np.c_[np.cos(phi), np.sin(phi)]]
    F = Delaunay(xy).simplices
    c = xy[F].mean(axis=1)
    F = F[np.hypot(c[:, 0], c[:, 1]) > radius]
    V = np.c_[xy, rng.normal(0, noise, len(xy)) if noise else np.zeros(len(xy))]
    return V, F


def test_a_hole_edge_on_a_mesh():
    V, F = plate_with_hole(radius=3.0)
    from ohs.inspect.verify import load_scan
    from ohs.track.export import save_mesh
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as td:
        p = save_mesh(Path(td) / "mesh.ply", V, F)
        sc = load_scan(p)
    s = fit_shape(sc, "edge", [3.5, 0, 0], 5.0)
    assert s.kind == "edge" and abs(s.fit.radius_mm - 3.0) < 0.01
    r = diameter(s, diameter_mm=6.0, diameter_u_mm=0.005, form="hole")
    assert abs(r.difference_mm) < 0.02
    assert any("edge on the mesh" in n for n in r.notes)
