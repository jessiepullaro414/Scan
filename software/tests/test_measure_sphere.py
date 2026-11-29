"""ohs.measure.fit.fit_sphere and form_band: spheres on whole and partial caps, with honest ± values.

* Exact points: the centre and radius to 1e-9 mm, from caps of 30° to a whole ball.
* Noise: the centre and radius within 4σ, the RMS is the noise, the form bands as the noise says.
* Partial caps of 60, 90, 120 and 180° (a scan sees a third to a half of a ball), 200 seeded trials
  each: ±2σ covers the truth 90-99 % of the time for the radius and the centre along the view,
  95-100 % for the 3D centre, the mean of ``(error / σ)^2`` about 1; the ± grows as the cap shrinks
  and the radius and the centre along the view are coupled (correlation near -1).
* Weights: points with a large sigma pull less; a sigma too small is caught by the chi-square.
* Outliers: never left out by the fit; they widen the form band and show in the RMS.
* Bad input raises ValueError with a plain message.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from ohs.measure import fit_sphere, form_band

NOISE = 0.05
TRIALS = 200
CENTER = np.array([10.0, -20.0, 150.0])
RADIUS = 12.7  # a 1 inch ball
VIEW = np.array([0.2, -0.3, -0.9]) / np.linalg.norm([0.2, -0.3, -0.9])  # from the centre towards the scanner


def cap_points(rng, cap_deg, n=2000, noise=NOISE, center=CENTER, radius=RADIUS, view=VIEW) -> np.ndarray:
    """Points spread evenly over a cap of the sphere, ``cap_deg`` across (180 = a half ball)."""
    u = np.cross(view, [1.0, 0.0, 0.0])
    u /= np.linalg.norm(u)
    v = np.cross(view, u)
    z = rng.uniform(math.cos(math.radians(cap_deg / 2.0)), 1.0, n)
    phi = rng.uniform(0.0, 2.0 * np.pi, n)
    s = np.sqrt(1.0 - z * z)
    E = z[:, None] * view + (s * np.cos(phi))[:, None] * u + (s * np.sin(phi))[:, None] * v
    return center + radius * E + rng.normal(0.0, 1.0, (n, 3)) * np.reshape(noise, (-1, 1))


@pytest.mark.parametrize("cap", [30, 60, 90, 180, 300, 360])
def test_exact_points_give_the_sphere(cap):
    f = fit_sphere(cap_points(np.random.default_rng(1), cap, n=300, noise=0.0))
    assert np.allclose(f.center, CENTER, atol=1e-8) and abs(f.radius_mm - RADIUS) < 1e-8
    assert f.rms_mm < 1e-8 and f.form_mm < 1e-7 and f.n == 300
    assert abs(f.cap_deg - cap) < 3.0 if cap <= 180 else f.cap_deg > 270  # near a whole ball the mean direction is noise
    assert f.view @ VIEW > 0.99 or cap > 180


def test_noise_within_four_sigma_and_the_form_as_the_noise_says():
    rng = np.random.default_rng(2)
    f = fit_sphere(cap_points(rng, 180, n=5000))
    assert np.linalg.norm(f.center - CENTER) < 4 * f.center_sigma_mm
    assert abs(f.radius_mm - RADIUS) < 4 * f.radius_sigma_mm
    # noise 0.05 mm per coordinate is 0.05 mm along the normal
    assert 0.045 < f.rms_mm < 0.055
    assert 3.6 * NOISE < f.form95_mm < 4.2 * NOISE  # ± 1.96σ: a band of 3.92σ
    assert f.form_mm > f.form95_mm
    assert f.diameter_mm == pytest.approx(2 * f.radius_mm) and f.diameter_sigma_mm == pytest.approx(2 * f.radius_sigma_mm)


def test_form_band():
    r = np.arange(100, dtype=float)  # 0..99
    assert form_band(r) == 99.0
    assert form_band(r, 0.95) == 94.0  # 95 values: the narrowest holds 0..94
    assert form_band(np.r_[np.zeros(96), 50.0, 60.0, 70.0, 80.0], 0.95) == 0.0
    with pytest.raises(ValueError, match="share"):
        form_band(r, 0.0)
    with pytest.raises(ValueError, match="no residuals"):
        form_band([])


def _cap_trials(cap, seed):
    rng = np.random.default_rng(seed)
    out = {"radius": ([], []), "centre along the view": ([], []), "centre": ([], [])}
    fits = []
    for _ in range(TRIALS):
        f = fit_sphere(cap_points(rng, cap, n=2000))
        out["radius"][0].append(f.radius_mm - RADIUS)
        out["radius"][1].append(f.radius_sigma_mm)
        out["centre along the view"][0].append((f.center - CENTER) @ VIEW)
        out["centre along the view"][1].append(f.center_view_sigma_mm)
        out["centre"][0].append(np.linalg.norm(f.center - CENTER))
        out["centre"][1].append(f.center_sigma_mm)
        fits.append(f)
    return out, fits


@pytest.mark.parametrize("cap", [60, 90, 120, 180])
def test_the_plus_minus_is_honest_on_partial_caps(cap):
    out, fits = _cap_trials(cap, 300 + cap)
    for q, (err, sig) in out.items():
        z = np.abs(np.asarray(err)) / np.asarray(sig)
        cover, z2 = float(np.mean(z <= 2.0)), float(np.mean(z * z))
        top = 1.0 if q == "centre" else 0.99  # a 3D error's ±2σ (σ: its RMS) covers 95-100 %
        assert 0.90 <= cover <= top and 0.7 <= z2 <= 1.35, f"cap {cap}°, {q}: ±2σ covers {cover:.1%}, (err/σ)² {z2:.2f}"
    corr = np.median([f.radius_center_correlation for f in fits])
    assert corr < -0.8  # the centre comes nearer the cap as the radius comes out smaller
    assert np.median([f.cap_deg for f in fits]) == pytest.approx(cap, abs=3.0)


def test_a_smaller_cap_has_a_larger_plus_minus():
    sig = [np.median(_cap_trials(cap, 7)[0]["radius"][1][:20]) for cap in (180, 120, 90, 60)]
    assert all(a < b for a, b in zip(sig, sig[1:]))
    assert sig[-1] > 8 * sig[0]  # 60° against a half ball: about twelve times


def test_points_with_a_large_sigma_pull_less_and_a_small_sigma_is_caught():
    rng = np.random.default_rng(4)
    P = cap_points(rng, 180, n=1000, noise=0.02)
    s = np.full(len(P), 0.02)
    P[:100] += VIEW * 1.0  # a lump 1 mm proud
    s[:100] = 5.0  # ... flagged as poorly measured
    weighted, plain = fit_sphere(P, s), fit_sphere(P)
    assert abs(weighted.radius_mm - RADIUS) < 0.2 * abs(plain.radius_mm - RADIUS)
    P2 = cap_points(rng, 180, n=1000, noise=0.05)
    right, small = fit_sphere(P2, np.full(1000, 0.05)), fit_sphere(P2, np.full(1000, 0.01))
    assert small.radius_sigma_mm == pytest.approx(right.radius_sigma_mm, rel=0.1)


def test_outliers_are_kept_and_show_in_the_form():
    rng = np.random.default_rng(5)
    P = cap_points(rng, 150, n=2000)
    clean = fit_sphere(P)
    P[:20] += 2.0 * (P[:20] - CENTER) / RADIUS  # 1 % of the points 2 mm off
    dirty = fit_sphere(P)
    assert dirty.n == 2000  # nothing left out
    assert dirty.form_mm > 1.9 and clean.form_mm < 0.5
    assert dirty.rms_mm > 3 * clean.rms_mm
    assert dirty.form95_mm < 2 * clean.form95_mm  # the 95 % band hardly sees 1 % of outliers


def test_plain_json():
    f = fit_sphere(cap_points(np.random.default_rng(6), 120, n=300))
    d = json.loads(json.dumps(f.to_dict()))
    assert d["kind"] == "sphere" and len(d["center"]) == 3 and len(d["covariance"]) == 4
    assert d["diameter_mm"] == pytest.approx(2 * f.radius_mm)
    for k in ("radius_sigma_mm", "center_sigma_mm", "center_view_sigma_mm", "radius_center_correlation", "cap_deg",
              "form_mm", "form95_mm", "rms_mm"):
        assert isinstance(d[k], float)


def _bad():
    rng = np.random.default_rng(8)
    flat = np.c_[rng.uniform(-20, 20, (200, 2)), rng.normal(0, NOISE, 200)]
    sliver = cap_points(rng, 3, n=200)  # 3° of a ball: its 0.004 mm depth drowns in the noise
    line = np.c_[np.linspace(0, 10, 20), np.zeros(20), np.zeros(20)]
    nan = cap_points(rng, 90, n=50)
    nan[3, 0] = np.nan
    return [
        ("too few points", lambda: fit_sphere(nan[4:8]), "at least 5 points"),
        ("flat patch", lambda: fit_sphere(flat, NOISE), "do not fix a sphere"),
        ("sliver of a cap", lambda: fit_sphere(sliver, NOISE), "do not fix a sphere"),
        ("on a line", lambda: fit_sphere(line), "straight line"),
        ("at one place", lambda: fit_sphere(np.tile(CENTER, (10, 1))), "one place"),
        ("NaN", lambda: fit_sphere(nan), "NaN"),
        ("2D points", lambda: fit_sphere(flat[:, :2]), r"\(N, 3\)"),
        ("bad sigma", lambda: fit_sphere(flat, np.zeros(len(flat))), "positive"),
    ]


@pytest.mark.parametrize("name, call, message", _bad(), ids=[c[0] for c in _bad()])
def test_bad_input_raises_a_plain_value_error(name, call, message):
    with pytest.raises(ValueError, match=message):
        call()
