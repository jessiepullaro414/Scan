"""ohs.mesh.anchor: pulling the dense surface onto the laser points ("Refine with lasers").

A 120 x 120 mm sheet (1 mm grid) and laser "sweeps" across its middle (lines 4 mm apart, a point
every 0.2 mm, 0.05 mm noise), as a scan leaves them:

* a dense surface 0.3 mm off is pulled onto the lasers where they are, and left where they aren't;
* without an offset nothing moves: the lasers' own scatter is below what gets corrected;
* glints far off the surface are outliers and change nothing;
* the laser agreement map: each vertex's distance to the laser points near it, none where no laser
  point came near.
"""
from __future__ import annotations

import numpy as np
import pytest

from mesh_shapes import grid
from ohs.mesh import AnchorParams, anchor_to_points, laser_agreement, time_halves
from ohs.mesh.topology import vertex_normals


def sweeps(rng, noise=0.05, z=0.0):
    ys = np.arange(30.0, 91.0, 4.0)
    xs = np.arange(30.0, 90.0, 0.2)
    X, Y = np.meshgrid(xs, ys)
    P = np.stack([X.ravel(), Y.ravel(), np.full(X.size, z)], axis=1)
    P[:, 2] += rng.normal(0.0, noise, len(P))
    return P


def test_a_dense_surface_off_the_lasers_is_pulled_onto_them():
    rng = np.random.default_rng(0)
    V, F = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    V2, delta, rep = anchor_to_points(V, F, sweeps(rng))
    inner = (np.abs(V[:, 0] - 60) < 25) & (np.abs(V[:, 1] - 60) < 25)
    assert np.abs(V2[inner, 2]).max() < 0.05  # the 0.3 mm offset is gone where the lasers swept
    far = (np.abs(V[:, 0] - 60) > 45) | (np.abs(V[:, 1] - 60) > 45)  # beyond 3 smoothing lengths of any line
    assert np.all(V2[far] == V[far])
    assert rep["residual_before"]["median"] > 0.25 and rep["residual_after"]["median"] < 0.06
    assert rep["outliers"] < 0.01 * rep["points"] and 0.2 < rep["moved_share"] < 0.6
    assert abs(rep["moved"]["median"] - 0.3) < 0.03 and np.allclose(V2[:, :2], V[:, :2])


def test_nothing_moves_when_the_surface_already_agrees():
    rng = np.random.default_rng(1)
    V, F = grid(121, 121, 1.0)
    V2, delta, rep = anchor_to_points(V, F, sweeps(rng))
    assert np.array_equal(V2, V) and rep["moved_share"] == 0.0
    assert rep["residual_before"]["median"] < 0.05


def test_glints_are_outliers():
    rng = np.random.default_rng(2)
    V, F = grid(121, 121, 1.0)
    P = sweeps(rng)
    glints = P[rng.choice(len(P), len(P) // 20, replace=False)] + [0.0, 0.0, 1.5]  # a mirrored line 1.5 mm off
    far = P[:100] + [0.0, 0.0, 6.0]  # beyond the gate
    V2, _, rep = anchor_to_points(V, F, np.vstack([P, glints, far]), AnchorParams())
    assert np.abs(V2[:, 2]).max() < 0.02
    assert rep["outliers"] >= len(glints) + len(far) - 50


def test_laser_agreement_map():
    """A sheet 0.3 mm off its laser lines: the vertices under the lines read 0.3 mm (signed along
    their normal: the lasers see the surface further in), the rest have no value."""
    rng = np.random.default_rng(3)
    V, F = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    up = float(np.sign(vertex_normals(V, F)[:, 2].mean()))  # the sheet's normal: +z or -z
    P = sweeps(rng)
    val, rep = laser_agreement(V, F, P)
    assert val.shape == (len(V),) and val.dtype == np.float32
    has = np.isfinite(val)
    on_line = (V[:, 1] >= 30) & (V[:, 1] <= 90) & (V[:, 1] % 4 == 2) & (V[:, 0] >= 30) & (V[:, 0] < 90)
    assert has[on_line].all() and not has[(V[:, 1] % 4 == 0) | (V[:, 0] < 29) | (V[:, 0] > 91)].any()
    assert np.allclose(val[has], -0.3 * up, atol=0.12) and abs(float(val[has].mean()) + 0.3 * up) < 0.01
    assert rep["points"] == {"total": len(P), "on_surface": len(P), "used": len(P), "stray": 0}
    st = rep["stats"]
    assert st["n"] == int(has.sum()) and abs(st["mean_mm"] + 0.3 * up) < 0.01 and abs(st["p50_mm"] - 0.3) < 0.01
    assert st["within_0_1"] == 0.0 and 0.05 < st["covered"] < 0.09  # 16 lines of 60 mm, a 1 mm strip each, of 120 x 120
    assert rep["gate_mm"] == 3.0

    # a surface that agrees; glints beyond the gate are stray, points past the sheet's edge are not on it
    V, F = grid(121, 121, 1.0)
    glints = P[:200] + [0.0, 0.0, 5.0]
    off_mesh = P[:100] - [80.0, 0.0, 0.0]
    val, rep = laser_agreement(V, F, np.vstack([P, glints, off_mesh]))
    has = np.isfinite(val)
    assert rep["points"] == {"total": len(P) + 300, "on_surface": len(P) + 200, "used": len(P), "stray": 200}
    assert np.abs(val[has]).max() < 0.15 and rep["stats"]["within_0_1"] > 0.99 and rep["stats"]["within_0_3"] == 1.0
    assert abs(rep["stats"]["mean_mm"]) < 0.01 and rep["stats"]["max_mm"] < 0.15

    # nothing to compare with
    for pts in (np.zeros((0, 3)), glints):
        val, rep = laser_agreement(V, F, pts)
        assert np.isnan(val).all() and rep["stats"]["n"] == 0 and rep["stats"]["covered"] in (None, 0.0)
        assert rep["stats"]["mean_mm"] is None and rep["stats"]["within_0_1"] is None


# --------------------------------------------------------------------------------------------- X4r-11: lines that disagree
def halves_of(P):
    """Each sweep line from its own frame, the frames alternating between the two halves."""
    ys = np.unique(P[:, 1])
    return np.isin(P[:, 1], ys[::2])


def disagreeing_sweeps(rng, spread=0.5, noise=0.05, z=0.0):
    """The sweeps, each line (one y) moved as a whole by its own random offset (sd ``spread``): lines from different
    frames whose planes or poses do not agree (the owner's scan: about 0.5 mm)."""
    P = sweeps(rng, noise, z)
    ys = np.unique(P[:, 1])
    off = dict(zip(ys, rng.normal(0.0, spread, len(ys))))
    P[:, 2] += np.array([off[y] for y in P[:, 1]])
    return P


def test_lines_that_disagree_more_than_with_the_surface_leave_it_alone():
    """Each line 0.5 mm off at random, the surface where it should be: the plain step follows the lines' local
    averages (0.1-0.3 mm bumps on a flat sheet); checked by the frame halves, nothing moves and the report says why."""
    rng = np.random.default_rng(5)  # (with 16 random lines, some seeds give runs of lines that agree: seed 4 does)
    V, F = grid(121, 121, 1.0)
    P = disagreeing_sweeps(rng)
    _, d_plain, _ = anchor_to_points(V, F, P)
    V2, delta, rep = anchor_to_points(V, F, P, halves=halves_of(P))
    inner = (np.abs(V[:, 0] - 60) < 25) & (np.abs(V[:, 1] - 60) < 25)
    assert (np.abs(d_plain[inner]) > 0.01).mean() > 0.25  # what the check is for
    moved = np.abs(delta[inner]) > 0.01
    assert moved.mean() < 0.2 * (np.abs(d_plain[inner]) > 0.01).mean() and np.abs(delta).mean() < 0.2 * np.abs(d_plain).mean()
    hb = rep["held_back"]
    assert hb["share"] > 0.5 and set(hb["check"]) == {"a", "b"}, hb


def test_a_bias_under_lines_that_agree_is_corrected_exactly_as_before():
    """The check does not touch the job: lines that agree (0.05 mm noise), the surface 0.3 mm off: the same step to
    the last bit, and the check's numbers show both halves confirming it."""
    V, F = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    P = sweeps(np.random.default_rng(5))
    V1, d1, _ = anchor_to_points(V, F, P)
    V2, d2, rep = anchor_to_points(V, F, P, halves=halves_of(P))
    inner = (np.abs(V[:, 0] - 60) < 25) & (np.abs(V[:, 1] - 60) < 25)
    assert np.abs(d1 - d2)[inner].max() < 0.01 and np.abs(V2[inner, 2]).max() < 0.05
    assert rep["held_back"]["share"] < 0.05
    assert all(c["after_mm"] < 0.5 * c["before_mm"] for c in rep["held_back"]["check"].values())


def test_a_bias_under_lines_that_disagree_a_little_is_still_corrected():
    """0.3 mm bias, lines 0.1 mm apart from each other at random: each half confirms the other: corrected."""
    V, F = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    P = disagreeing_sweeps(np.random.default_rng(6), spread=0.1)
    V2, _, rep = anchor_to_points(V, F, P, halves=halves_of(P))
    inner = (np.abs(V[:, 0] - 60) < 25) & (np.abs(V[:, 1] - 60) < 25)
    assert rep["held_back"]["share"] < 0.1 and np.median(np.abs(V2[inner, 2])) < 0.08


def test_without_halves_the_step_is_as_before_and_says_nothing_was_checked():
    V, F = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    V2, _, rep = anchor_to_points(V, F, sweeps(np.random.default_rng(0)))
    assert rep["held_back"] == {"share": 0.0, "disagree": 0.0, "one_half": 0.0, "would_share": 0.0, "checked": None,
                                "check": None}
    V3, _, _ = anchor_to_points(V, F, sweeps(np.random.default_rng(0)), AnchorParams(agree=0.0),
                                halves=np.zeros(len(sweeps(np.random.default_rng(0))), bool))
    assert np.array_equal(V2, V3)


def test_a_thin_plate_keeps_its_other_face_when_the_lines_disagree():
    """A plate 0.4 mm thick (two faces, normals outward), lines over the top face only, 0.5 mm apart at random:
    checked by the halves, the bottom face does not move (the plain step pulls it onto lines that dip below it)."""
    rng = np.random.default_rng(7)
    Vt, Ft = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.4))
    Vb, Fb = grid(121, 121, 1.0)
    Fb = Fb[:, ::-1] + len(Vt)  # normals -z
    V, F = np.vstack([Vt, Vb]), np.vstack([Ft, Fb])
    P = disagreeing_sweeps(rng, z=0.4)
    V2, _, rep = anchor_to_points(V, F, P, halves=halves_of(P))
    assert np.array_equal(V2[len(Vt):], V[len(Vt):]), rep["held_back"]
    assert V2[: len(Vt), 2].min() > 0.05


def test_halves_of_the_wrong_length_are_a_clear_error():
    V, F = grid(41, 41, 1.0)
    P = sweeps(np.random.default_rng(0))
    with pytest.raises(ValueError, match="halves has"):
        anchor_to_points(V, F, P, halves=np.zeros(len(P) - 1, bool))


def test_with_nothing_checkable_the_step_is_as_before():
    """One parity only: nothing can be checked anywhere, so the step is the plain one and nothing is said held."""
    V, F = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    P = sweeps(np.random.default_rng(0))
    _, d0, _ = anchor_to_points(V, F, P)
    _, d, rep = anchor_to_points(V, F, P, halves=np.ones(len(P), bool))
    hb = rep["held_back"]
    assert np.array_equal(d, d0) and hb["share"] == 0.0 and hb["checked"] is False and hb["would_share"] > 0.1, hb


def _one_half_beside(left):
    """The surface 0.3 mm above the lines; on the left (x < 70) both halves' lines (``left``), on the right only the
    odd lines (one half)."""
    V, F = grid(161, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    P = np.vstack([left, sweeps(np.random.default_rng(1)) + [80.0, 0.0, 0.0]])
    P = P[(P[:, 0] > 5) & (P[:, 0] < 155)]
    h = halves_of(P)
    P = P[~(h & (P[:, 0] >= 70))]
    h = halves_of(P) & (P[:, 0] < 70)
    return V, F, P, h


def test_a_place_one_half_saw_beside_a_confirmed_one_is_corrected():
    """Cannot be checked is not no: beside lines that confirm each other, the thinly covered part takes their verdict."""
    V, F, P, h = _one_half_beside(sweeps(np.random.default_rng(2)))
    _, d0, _ = anchor_to_points(V, F, P)
    V2, d, rep = anchor_to_points(V, F, P, halves=h)
    hb = rep["held_back"]
    assert hb["share"] < 0.05 and hb["checked"] is True, hb
    right = (np.abs(V[:, 0] - 130) < 15) & (np.abs(V[:, 1] - 60) < 25)
    left = (np.abs(V[:, 0] - 35) < 15) & (np.abs(V[:, 1] - 60) < 25)
    assert np.median(np.abs(V2[right, 2])) < 0.05 and np.median(np.abs(V2[left, 2])) < 0.05
    assert np.all(np.abs(d) <= np.abs(d0) + 1e-12)  # never further than the plain step


def test_a_place_one_half_saw_beside_a_refused_one_stays_and_is_said_so():
    """Beside lines that disagree with each other, the thinly covered part is left as well, counted as ``one_half``."""
    V, F, P, h = _one_half_beside(disagreeing_sweeps(np.random.default_rng(5), z=0.3))
    V2, d, rep = anchor_to_points(V, F, P, halves=h)
    hb = rep["held_back"]
    assert hb["one_half"] > 0.2 and hb["disagree"] > 0.2, hb
    right = (np.abs(V[:, 0] - 130) < 15) & (np.abs(V[:, 1] - 60) < 25)
    assert np.median(np.abs(V2[right, 2] - 0.3)) < 0.05


def test_a_short_scan_of_few_lines_is_still_corrected():
    """Six lines (three per half), surface 0.3 mm off them: little to check, but what is checked agrees."""
    V, F = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    P = sweeps(np.random.default_rng(3))
    P = P[P[:, 1] < 52.0]
    V2, _, rep = anchor_to_points(V, F, P, halves=halves_of(P))
    inner = (np.abs(V[:, 0] - 60) < 25) & (np.abs(V[:, 1] - 41) < 8)
    assert rep["held_back"]["share"] < 0.1 and np.median(np.abs(V2[inner, 2])) < 0.06, rep["held_back"]


def test_nothing_to_gain_gives_no_full_step():
    """Noise only and no minimum: whatever moves, never more than the plain step, and no NaN."""
    V, F = grid(121, 121, 1.0)
    P = disagreeing_sweeps(np.random.default_rng(8), spread=0.0)
    _, d0, _ = anchor_to_points(V, F, P, AnchorParams(min_mm=0.0))
    _, d, rep = anchor_to_points(V, F, P, AnchorParams(min_mm=0.0), halves=halves_of(P))
    assert np.all(np.isfinite(d)) and np.all(np.abs(d) <= np.abs(d0) + 1e-12)


def test_the_order_of_the_points_does_not_matter():
    V, F = grid(121, 121, 1.0)
    P = disagreeing_sweeps(np.random.default_rng(5))
    h = halves_of(P)
    _, d1, r1 = anchor_to_points(V, F, P, halves=h)
    k = np.random.default_rng(9).permutation(len(P))
    _, d2, r2 = anchor_to_points(V, F, P[k], halves=h[k])
    assert np.abs(d1 - d2).max() < 1e-9 and r1["held_back"] == r2["held_back"]


@pytest.mark.slow
def test_the_check_costs_at_most_a_few_times_the_step_on_a_fine_mesh():
    """At 0.5 mm edges the check's wide blur once took 14 times the step (36 s); now it works on a coarse graph."""
    import time

    V, F = grid(401, 401, 0.5, z=lambda x, y: np.full_like(x, 0.3))
    rng = np.random.default_rng(1)
    ys, xs = np.arange(10.0, 190.0, 4.0), np.arange(10.0, 190.0, 0.1)
    X, Y = np.meshgrid(xs, ys)
    P = np.stack([X.ravel(), Y.ravel(), rng.normal(0, 0.05, X.size)], 1)
    h = (np.searchsorted(ys, P[:, 1]) % 2).astype(bool)
    t = time.perf_counter()
    anchor_to_points(V, F, P)
    plain = time.perf_counter() - t
    t = time.perf_counter()
    anchor_to_points(V, F, P, halves=h)
    assert time.perf_counter() - t < 4.0 * plain + 2.0


def drifting_sweep(rng, seconds=40.0, fps=30.0, sd=0.4):
    """A hand scan: one laser line per frame, sweeping back and forth over the area (a pass every 4 s), each line off
    by an error that drifts slowly in time (alike over about 1 s, independent after 3 s), the surface right (z = 0).
    Returns the points and each point's frame time."""
    from scipy.ndimage import gaussian_filter1d  # noqa: PLC0415

    n = int(seconds * fps)
    t = np.arange(n) / fps
    e = gaussian_filter1d(rng.normal(0.0, 1.0, n), sigma=0.4 * fps)
    e *= sd / e.std()
    y = 30.0 + 60.0 * np.abs(((t / 8.0) % 1.0) * 2.0 - 1.0)  # 30..90 mm and back every 8 s
    xs = np.arange(30.0, 90.0, 0.5)
    P = np.concatenate([np.c_[xs, np.full(len(xs), y[i]), e[i] + rng.normal(0.0, 0.05, len(xs))] for i in range(n)])
    return P, np.repeat(t, len(xs))


def test_lines_whose_error_drifts_in_time_are_held_by_blocks_of_time_not_by_even_and_odd_frames():
    """Even and odd frames are 33 ms apart and share the drifting error, so they confirm each other falsely; blocks of
    3 s compare different moments and see the lines disagree."""
    V, F = grid(121, 121, 1.0)
    P, t = drifting_sweep(np.random.default_rng(11))
    inner = (np.abs(V[:, 0] - 60) < 25) & (np.abs(V[:, 1] - 60) < 25)
    _, d0, _ = anchor_to_points(V, F, P)
    assert (np.abs(d0[inner]) > 0.01).mean() > 0.3  # the plain step makes bumps
    parity = (np.round(t * 30.0).astype(int) % 2) == 0
    _, d_par, r_par = anchor_to_points(V, F, P, halves=parity)
    assert r_par["held_back"]["share"] < 0.3  # what went wrong
    _, d, rep = anchor_to_points(V, F, P, halves=time_halves(t))
    assert rep["held_back"]["share"] > 0.6 and np.abs(d[inner]).mean() < 0.3 * np.abs(d0[inner]).mean(), rep["held_back"]


def test_a_bias_under_drifting_lines_is_still_corrected_by_blocks_of_time():
    """The same scan with the surface 0.3 mm off: every moment agrees on that, so it is corrected."""
    V, F = grid(121, 121, 1.0, z=lambda x, y: np.full_like(x, 0.3))
    P, t = drifting_sweep(np.random.default_rng(12), sd=0.05)
    V2, _, rep = anchor_to_points(V, F, P, halves=time_halves(t))
    inner = (np.abs(V[:, 0] - 60) < 25) & (np.abs(V[:, 1] - 60) < 25)
    assert rep["held_back"]["share"] < 0.1 and np.median(np.abs(V2[inner, 2])) < 0.06, rep["held_back"]
