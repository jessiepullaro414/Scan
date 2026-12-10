"""``ohs.mesh.section_fit`` (FEATURE_PLAN X2a): a section's lines as lines, arcs and circles, and a
row of sections.

Known prisms are cut across, clean and with noise of a scan's sigma (0.03 to 0.1 mm on every
vertex): a box gives four lines meeting at its corners, a cylinder one circle of its radius, a slot
two lines and two half circles, a rounded corner line, arc, line with its radius; a 0.5 mm plate
and 0.5 mm walls keep their thickness; an ellipse and a free-form curve stay as measured. On every
result: every point belongs to one piece, the pieces join end to end, no fitted piece lies further
from its points than the tolerance, not-measured stretches are not fitted.
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mesh_shapes import icosphere  # noqa: E402
from test_mesh_section import cylinder, plate_with_hole, torus  # noqa: E402

from ohs.mesh import section as sec  # noqa: E402
from ohs.mesh import section_fit as sf  # noqa: E402

H = 10.0  # prism height; the cut is at H / 2


# --------------------------------------------------------------------------- shapes (2D outlines)
def _walk(corners, step: float) -> np.ndarray:
    """A closed polygon through ``corners`` with points every ``step`` mm or less (corners kept)."""
    out = []
    C = np.asarray(corners, float)
    for a, b in zip(C, np.roll(C, -1, axis=0)):
        k = max(1, int(math.ceil(np.linalg.norm(b - a) / step - 1e-9)))
        out.append(a + (b - a) * (np.arange(k)[:, None] / k))
    return np.vstack(out)


def square_loop(w: float = 20.0, h: float = 20.0, step: float = 0.5) -> np.ndarray:
    return _walk([(0, 0), (w, 0), (w, h), (0, h)], step)


def circle_loop(r: float = 10.0, n: int = 512, c=(0.0, 0.0)) -> np.ndarray:
    t = 2 * np.pi * np.arange(n) / n
    return np.stack([c[0] + r * np.cos(t), c[1] + r * np.sin(t)], 1)


def _arc_pts(c, r, a0, a1, step):
    k = max(2, int(math.ceil(abs(a1 - a0) * r / step)))
    t = np.linspace(a0, a1, k + 1)[:-1]
    return np.stack([c[0] + r * np.cos(t), c[1] + r * np.sin(t)], 1)


def slot_loop(length: float = 20.0, r: float = 5.0, step: float = 0.2) -> np.ndarray:
    """Two straight sides ``length`` long and two half circles of radius ``r``, counter-clockwise."""
    bottom = _walk([(0, -r), (length, -r)], step)[: int(math.ceil(length / step))]
    right = _arc_pts((length, 0), r, -np.pi / 2, np.pi / 2, step)
    top = _walk([(length, r), (0, r)], step)[: int(math.ceil(length / step))]
    left = _arc_pts((0, 0), r, np.pi / 2, 3 * np.pi / 2, step)
    return np.vstack([bottom, right, top, left])


def rounded_loop(w: float = 30.0, h: float = 20.0, r: float = 6.0, step: float = 0.25) -> np.ndarray:
    """A w x h rectangle whose top-right corner is rounded with radius ``r``; the others sharp."""
    P = []
    for a, b in (((0, 0), (w, 0)), ((w, 0), (w, h - r))):
        k = max(1, int(math.ceil(math.dist(a, b) / step)))
        P.append(np.asarray(a, float) + (np.asarray(b, float) - a) * (np.arange(k)[:, None] / k))
    P.append(_arc_pts((w - r, h - r), r, 0.0, np.pi / 2, step))
    for a, b in (((w - r, h), (0, h)), ((0, h), (0, 0))):
        k = max(1, int(math.ceil(math.dist(a, b) / step)))
        P.append(np.asarray(a, float) + (np.asarray(b, float) - a) * (np.arange(k)[:, None] / k))
    return np.vstack(P)


def short_arc_loop(R: float = 40.0, span_deg: float = 20.0, step: float = 0.25) -> np.ndarray:
    """A block whose top is an arc of radius ``R`` spanning ``span_deg`` (a shallow bulge)."""
    half = math.radians(span_deg) / 2
    c = R * math.sin(half)
    cy = -R * math.cos(half)
    P = []
    for a, b in (((-c, -10), (c, -10)), ((c, -10), (c, 0))):
        k = max(1, int(math.ceil(math.dist(a, b) / step)))
        P.append(np.asarray(a, float) + (np.asarray(b, float) - a) * (np.arange(k)[:, None] / k))
    P.append(_arc_pts((0, cy), R, np.pi / 2 - half, np.pi / 2 + half, step))
    k = int(math.ceil(10 / step))
    P.append(np.asarray((-c, 0.0)) + np.asarray((0.0, -10.0)) * (np.arange(k)[:, None] / k))
    return np.vstack(P)


def freeform_loop(n: int = 900) -> np.ndarray:
    t = 2 * np.pi * np.arange(n) / n
    r = 15 + 3 * np.sin(3 * t) + 1.5 * np.cos(5 * t + 0.4)
    return np.stack([r * np.cos(t), r * np.sin(t)], 1)


# --------------------------------------------------------------------------- the cut
def prism(loops, h: float = H, closed: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """The walls of a prism over 2D outlines (counter-clockwise outlines, clockwise holes), z 0..h,
    outward normals, no caps (the cut at mid-height only meets the walls). ``closed=False``: each
    outline is an open polyline (a bent sheet)."""
    Vs, Fs, base = [], [], 0
    for L in loops:
        L = np.asarray(L, float)
        n = len(L)
        Vs.append(np.column_stack([L, np.zeros(n)]))
        Vs.append(np.column_stack([L, np.full(n, h)]))
        i = np.arange(n if closed else n - 1)
        a, b = base + i, base + (i + 1) % n
        c, d = a + n, b + n
        Fs += [np.stack([a, b, d], 1), np.stack([a, d, c], 1)]
        base += 2 * n
    return np.vstack(Vs), np.concatenate(Fs)


def cut(loops, sigma: float | None = None, seed: int = 0, closed: bool = True, filled_if=None) -> sec.Section:
    """The prism cut at mid-height (plane z = H/2, drawn in x, y), its vertices moved by Gaussian
    noise of ``sigma`` mm (and carrying that sigma) when given."""
    V, F = prism(loops, closed=closed)
    sig = None
    if sigma is not None:
        V = V + np.random.default_rng(seed).normal(0.0, sigma, V.shape)
        sig = np.full(len(V), float(sigma))
    filled = None if filled_if is None else filled_if(V[F].mean(axis=1))
    return sec.section(V, F, sec.plane_from_point_normal([0, 0, H / 2], [0, 0, 1]), sigma=sig, filled=filled)


def kinds(fl) -> list[str]:
    return [p.kind for p in fl.pieces]


# --------------------------------------------------------------------------- invariants
def check_fit(fs: sf.FittedSection, s: sec.Section) -> None:
    """Every point in one piece (ends shared), pieces in order and end to end, fitted pieces within
    the tolerance, not-measured stretches as they are, numbers JSON-safe."""
    assert len(fs.lines) == len(s.lines)
    for fl, ln in zip(fs.lines, s.lines):
        n = len(ln.points)
        assert fl.closed == ln.closed and fl.n_points == n
        assert fl.tolerance_mm > 0 and fl.tolerance_source in ("given", "sigma", "estimated", "default") and fl.tolerance_text
        ps = fl.pieces
        assert ps
        if len(ps) == 1 and ps[0].closed:  # a whole closed line: one circle or one closed polyline
            assert ps[0].n_points == n and ps[0].kind in ("circle", "measured", "not_measured")
        else:
            for a, b in zip(ps[:-1], ps[1:]):
                assert a.last == b.first, "pieces must follow each other"
                assert np.array_equal(a.end, b.start), "pieces must join end to end"
            if ln.closed:
                assert ps[-1].last == ps[0].first and np.array_equal(ps[-1].end, ps[0].start)
                assert sum(p.n_points for p in ps) - len(ps) == n
            else:
                assert ps[0].first == 0 and ps[-1].last == n - 1
                assert sum(p.n_points for p in ps) - (len(ps) - 1) == n
        for p in ps:
            idx = p.indices(n, ln.closed)
            assert len(idx) == p.n_points
            Q = ln.points[idx]
            if p.kind in ("line", "arc", "circle"):
                assert p.max_mm <= fl.tolerance_mm + 1e-12 and 0 <= p.rms_mm <= p.max_mm + 1e-12
                # the reported distances are the points' distances to the drawn piece
                ring = None if p.kind == "line" else np.abs(np.linalg.norm(Q - p.center, axis=1) - p.radius_mm)
                if p.kind == "line":
                    d = _seg_dist(Q, p.start, p.end)
                elif p.kind == "arc":
                    d = sf.arc_distance(Q, p.center, p.radius_mm, p.start, p.end, p.ccw)
                    assert np.all(d >= ring - 1e-12)
                else:
                    d = ring
                assert abs(d.max() - p.max_mm) < 1e-9
                if p.kind == "line":  # two points only for a side between corners or line ends (review 2)
                    assert p.n_points >= sf.MIN_LINE_POINTS or p.n_points == 2
                else:
                    assert p.n_points >= sf.MIN_ARC_POINTS
                    for e in (p.start, p.end):
                        assert abs(np.linalg.norm(e - p.center) - p.radius_mm) < 1e-9
                    assert not ln.filled[_segs(idx, n, ln.closed)].any()
            else:
                # kept as they are: the measured points in order, at most a joint added at each end
                D = p.points
                assert len(D) >= p.n_points
                k0 = 0 if np.array_equal(D[0], Q[0]) else 1
                assert np.array_equal(D[k0 : k0 + len(Q)], Q)
                want = p.kind == "not_measured"
                segs = _segs(idx, n, ln.closed)
                if len(segs):
                    assert np.all(ln.filled[segs] == want)
    json.dumps(fs.to_dict(), allow_nan=False)


def _segs(idx: np.ndarray, n: int, closed: bool) -> np.ndarray:
    """The segments between consecutive points of a piece (segment i runs from point i)."""
    if len(idx) < 2:
        return np.zeros(0, int)
    return idx[:-1]


def _seg_dist(Q, a, b) -> np.ndarray:
    d = b - a
    t = np.clip((Q - a) @ d / (d @ d), 0.0, 1.0)
    return np.linalg.norm(Q - (a + t[:, None] * d), axis=1)


def fitted(loops, **kw) -> tuple[sf.FittedSection, sec.Section]:
    tol = kw.pop("tolerance_mm", None)
    s = cut(loops, **kw)
    fs = sf.fit_section(s, tolerance_mm=tol)
    check_fit(fs, s)
    return fs, s


# --------------------------------------------------------------------------- clean shapes
def test_box_gives_four_lines_meeting_at_the_corners():
    fs, s = fitted([square_loop(20, 20)])
    (fl,) = fs.lines
    assert kinds(fl) == ["line"] * 4
    assert fl.tolerance_source == "default" and fl.tolerance_mm == sf.TOL_FLOOR_MM
    ends = np.array([p.start for p in fl.pieces])
    want = np.array([(0, 0), (20, 0), (20, 20), (0, 20)], float)
    for w in want:
        assert np.linalg.norm(ends - w, axis=1).min() < 1e-6
    for p in fl.pieces:
        assert abs(np.linalg.norm(p.end - p.start) - 20.0) < 1e-6 and p.max_mm < 1e-9


def test_cylinder_cut_square_is_one_circle_of_its_radius():
    V, F = cylinder(r=10.0, n=512)
    s = sec.section(V, F, sec.plane_from_point_normal([0, 0, 50.3], [0, 0, 1]))
    fs = sf.fit_section(s)
    check_fit(fs, s)
    (fl,) = fs.lines
    assert kinds(fl) == ["circle"]
    c = fl.pieces[0]
    assert abs(c.radius_mm - 10.0) < 1e-3 and np.linalg.norm(c.center) < 1e-6
    assert c.span_deg == 360.0 and not c.radius_uncertain


def test_cylinder_at_an_angle_is_an_ellipse_kept_as_measured():
    """A cylinder cut 30 degrees off square is an ellipse (semi-axes 10 and 11.5 mm). No circle
    holds it, and a chain of arcs that each hold a part of it is not drawn geometry (its radii are
    no design values): it stays as measured, every point as it is."""
    V, F = cylinder(r=10.0, n=512)
    n = [0, math.sin(math.radians(30)), math.cos(math.radians(30))]
    s = sec.section(V, F, sec.plane_from_point_normal([0, 0, 50], n))
    fs = sf.fit_section(s)
    check_fit(fs, s)
    (fl,) = fs.lines
    assert kinds(fl) == ["measured"] and fl.pieces[0].closed
    assert np.array_equal(fl.pieces[0].points, s.lines[0].points[fl.pieces[0].indices(len(s.lines[0].points), True)])


def test_slot_gives_two_lines_and_two_half_circles():
    fs, _ = fitted([slot_loop(20, 5)])
    (fl,) = fs.lines
    assert sorted(kinds(fl)) == ["arc", "arc", "line", "line"]
    for p in fl.pieces:
        if p.kind == "arc":
            assert abs(p.radius_mm - 5.0) < 0.01 and abs(p.span_deg - 180.0) < 3.0 and p.ccw
            assert not p.radius_uncertain
        else:
            assert abs(np.linalg.norm(p.end - p.start) - 20.0) < 0.1


def test_rounded_corner_gives_line_arc_line_with_its_radius():
    fs, _ = fitted([rounded_loop(30, 20, 6)])
    (fl,) = fs.lines
    k = kinds(fl)
    assert sorted(k) == ["arc", "line", "line", "line", "line"]
    i = k.index("arc")
    assert k[i - 1] == "line" and k[(i + 1) % len(k)] == "line"
    arc = fl.pieces[i]
    assert abs(arc.radius_mm - 6.0) < 0.02 and np.linalg.norm(arc.center - [24, 14]) < 0.02
    assert abs(arc.span_deg - 90.0) < 3.0


def test_open_bent_sheet_gives_an_open_line_of_two_lines():
    L = np.vstack([np.stack([np.arange(0, 20, 0.5), np.zeros(40)], 1), np.stack([np.full(21, 20.0), np.arange(0, 10.5, 0.5)], 1)])
    fs, s = fitted([L], closed=False)
    (fl,) = fs.lines
    assert not fl.closed and kinds(fl) == ["line", "line"]
    assert np.allclose(fl.pieces[0].end, [20, 0], atol=1e-6)


# --------------------------------------------------------------------------- thin parts
def _two_faces(fl):
    """The two long lines of a plate's outline and their distance apart (mm)."""
    lines = sorted((p for p in fl.pieces if p.kind == "line"), key=lambda p: -np.linalg.norm(p.end - p.start))
    a, b = lines[0], lines[1]
    d = (a.end - a.start) / np.linalg.norm(a.end - a.start)
    nrm = np.array([-d[1], d[0]])
    return a, b, abs(float((0.5 * (b.start + b.end) - a.start) @ nrm))


@pytest.mark.parametrize("sigma", [None, 0.03, 0.1])
@pytest.mark.parametrize("step", [0.25, 1.0])
def test_half_millimetre_plate_keeps_its_two_faces(sigma, step):
    """A plate 20 mm wide and 0.5 mm thick cut across: its two faces stay two lines 0.5 mm apart,
    running opposite ways, and the short ends (two or three points) are kept, never merged away.
    Drawn every 1 mm the cut has a point every 0.5 mm, as a real scan mesh gives (review 3)."""
    fs, s = fitted([square_loop(20, 0.5, step)], sigma=sigma, seed=3)
    (fl,) = fs.lines
    a, b, gap = _two_faces(fl)
    assert np.linalg.norm(a.end - a.start) > 19.0 and np.linalg.norm(b.end - b.start) > 19.0
    assert (a.end - a.start) @ (b.end - b.start) < 0
    allowed = 1e-6 if sigma is None else 2 * sigma
    assert abs(gap - 0.5) < allowed, gap
    assert sum(p.n_points for p in fl.pieces) - len(fl.pieces) == len(s.lines[0].points)


@pytest.mark.parametrize("sigma", [None, 0.03])
def test_half_millimetre_walls_keep_their_thickness(sigma):
    """A square tube 10 mm across with 0.5 mm walls: the outside and the hole are four lines each,
    and each wall is 0.5 mm thick (the distance between its two lines)."""
    outer = square_loop(10, 10, 0.25)
    inner = (square_loop(9, 9, 0.25) + 0.5)[::-1]
    fs, s = fitted([outer, inner], sigma=sigma, seed=5)
    assert len(fs.lines) == 2
    for fl in fs.lines:
        assert kinds(fl) == ["line"] * 4
    out_lines, in_lines = fs.lines[0].pieces, fs.lines[1].pieces
    allowed = 1e-6 if sigma is None else 2 * sigma
    for p in out_lines:
        d = (p.end - p.start) / np.linalg.norm(p.end - p.start)
        nrm = np.array([-d[1], d[0]])
        mid = 0.5 * (p.start + p.end)
        near = min(in_lines, key=lambda q: np.linalg.norm(0.5 * (q.start + q.end) - mid))
        assert abs(abs(float((0.5 * (near.start + near.end) - p.start) @ nrm)) - 0.5) < allowed


def test_a_short_stretch_is_kept_not_removed():
    """A step of 0.3 mm in a long side (a riser of three points): the riser's points are kept in a
    piece, and the two levels stay two lines 0.3 mm apart, not one."""
    corners = [(0, 0), (30, 0), (30, 10), (15, 10), (15, 10.3), (0, 10.3)]
    fs, s = fitted([_walk(corners, 0.5)])
    (fl,) = fs.lines
    ln = s.lines[0]
    n = len(ln.points)
    riser = [i for i in range(n) if abs(ln.points[i, 0] - 15) < 1e-9 and ln.points[i, 1] > 9.9]
    assert len(riser) >= 2
    owners = {i: [p.kind for p in fl.pieces if i in set(p.indices(n, True).tolist())] for i in riser}
    assert all(owners.values())
    tops = [p for p in fl.pieces if p.kind == "line" and abs(p.start[1] - p.end[1]) < 1e-6 and p.start[1] > 9]
    assert sorted(round(float(p.start[1]), 6) for p in tops) == [10.0, 10.3]


# --------------------------------------------------------------------------- free form, noise
def test_free_form_curve_stays_as_measured():
    fs, s = fitted([freeform_loop()])
    (fl,) = fs.lines
    assert not any(k in ("arc", "circle") for k in kinds(fl))
    kept = sum(p.n_points for p in fl.pieces if p.kind == "measured")
    assert kept >= 0.9 * len(s.lines[0].points)


@pytest.mark.parametrize("sigma", [0.03, 0.05, 0.1])
@pytest.mark.parametrize("coarse", [False, True])
def test_noisy_shapes_are_found(sigma, coarse):
    """With noise of the scan's sigma on every vertex the same pieces are found, the tolerance comes
    from that sigma, and the radii are right to a fraction of it. ``coarse``: the loops drawn every
    1 mm, so the cut has a point every 0.5 mm, as a real scan mesh gives (review 3)."""
    st = 1.0 if coarse else None
    # box
    fs, _ = fitted([square_loop(20, 20, st or 0.5)], sigma=sigma, seed=1)
    fl = fs.lines[0]
    assert kinds(fl) == ["line"] * 4 and fl.tolerance_source == "sigma"
    assert fl.tolerance_mm == pytest.approx(min(max(sf.TOL_SIGMA_FACTOR * sigma, sf.TOL_FLOOR_MM), sf.TOL_CAP_MM))
    # cylinder
    loop = circle_loop(10.0, 63 if coarse else 512)
    ref = fitted([loop])[0].lines[0].pieces[0].radius_mm if coarse else 10.0  # a 63-gon's cut: 9.992 mm
    fs, _ = fitted([loop], sigma=sigma, seed=2)
    (c,) = fs.lines[0].pieces
    assert c.kind == "circle" and abs(c.radius_mm - ref) < 0.2 * sigma
    # slot
    fs, _ = fitted([slot_loop(20, 5, st or 0.2)], sigma=sigma, seed=3)
    fl = fs.lines[0]
    assert sorted(kinds(fl)) == ["arc", "arc", "line", "line"]
    for p in fl.pieces:
        if p.kind == "arc":
            assert abs(p.radius_mm - 5.0) < sigma
    # rounded corner
    fs, _ = fitted([rounded_loop(30, 20, 6, st or 0.25)], sigma=sigma, seed=4)
    fl = fs.lines[0]
    assert sorted(kinds(fl)) == ["arc", "line", "line", "line", "line"]
    (arc,) = [p for p in fl.pieces if p.kind == "arc"]
    assert abs(arc.radius_mm - 6.0) < 2 * sigma


def test_noisy_long_straight_side_is_one_line():
    fs, _ = fitted([square_loop(200, 20, 0.25)], sigma=0.1, seed=7)
    assert kinds(fs.lines[0]) == ["line"] * 4


def test_short_arc_says_its_radius_is_uncertain():
    fs, _ = fitted([short_arc_loop(40.0, 20.0)])
    (arc,) = [p for p in fs.lines[0].pieces if p.kind == "arc"]
    assert abs(arc.span_deg - 20.0) < 2.0 and abs(arc.radius_mm - 40.0) < 0.5
    # an error in the middle of a 20 degree arc is magnified about 65 times in its radius
    assert arc.radius_uncertain and "radius" in arc.note and 50 < arc.radius_gain < 80
    assert arc.radius_change_mm == pytest.approx(arc.radius_gain * sf.TOL_FLOOR_MM / sf.TOL_SIGMA_FACTOR)
    fs, _ = fitted([rounded_loop(30, 20, 6)])
    (arc,) = [p for p in fs.lines[0].pieces if p.kind == "arc"]
    assert not arc.radius_uncertain and arc.note == "" and 2.0 < arc.radius_gain < 3.0


# --------------------------------------------------------------------------- not measured, tolerance
def test_not_measured_stretches_are_not_fitted():
    """The right half of a slot was filled in (not measured): it stays as the cut's own points on
    its own pieces; the measured half is still fitted."""
    fs, s = fitted([slot_loop(20, 5)], filled_if=lambda C: C[:, 0] > 10.0)
    fl = fs.lines[0]
    nm = [p for p in fl.pieces if p.kind == "not_measured"]
    assert len(nm) == 1
    want = [P for P, f, _ in s.lines[0].stretches() if f]
    assert len(want) == 1 and np.array_equal(nm[0].points, want[0])
    assert "arc" in kinds(fl) and "line" in kinds(fl)


def test_tolerance_given_from_sigma_or_default():
    s = cut([square_loop(20, 20)], sigma=0.04, seed=1)
    fs = sf.fit_section(s, tolerance_mm=0.3)
    assert fs.lines[0].tolerance_mm == 0.3 and fs.lines[0].tolerance_source == "given"
    assert "0.3" in fs.lines[0].tolerance_text
    fs = sf.fit_section(s)
    assert fs.lines[0].tolerance_source == "sigma" and fs.lines[0].tolerance_mm == pytest.approx(0.2)
    assert "sigma" in fs.lines[0].tolerance_text
    for bad in (0.0, -1.0, float("nan"), float("inf"), 100.0, "x"):
        with pytest.raises(ValueError):
            sf.fit_section(s, tolerance_mm=bad)
    small = cut([square_loop(20, 20)], sigma=0.001, seed=1)
    assert sf.fit_section(small).lines[0].tolerance_mm == sf.TOL_FLOOR_MM
    big = cut([square_loop(20, 20)], sigma=0.3, seed=1)
    fl = sf.fit_section(big).lines[0]
    assert fl.tolerance_mm == sf.TOL_CAP_MM and "cap" in fl.tolerance_text


def test_to_dict_is_plain_json():
    fs, _ = fitted([slot_loop(20, 5)], sigma=0.05)
    d = json.loads(json.dumps(fs.to_dict(), allow_nan=False))
    assert d["format_version"] == sf.FORMAT_VERSION and d["units"] == "mm"
    assert set(d["plane"]) >= {"point", "normal", "u", "v"}
    (ln,) = d["lines"]
    assert {"closed", "n_points", "tolerance_mm", "tolerance_source", "tolerance_text", "pieces"} <= set(ln)
    arcs = [p for p in ln["pieces"] if p["kind"] == "arc"]
    assert len(arcs) == 2
    for p in arcs:
        assert {"center", "radius_mm", "start_deg", "end_deg", "span_deg", "ccw", "radius_uncertain", "note",
                "max_mm", "rms_mm", "n_points", "first", "last", "start", "end"} <= set(p)
    assert d["counts"]["arc"] == 2 and d["counts"]["line"] == 2


def test_other_cuts_keep_every_rule():
    """Torus, sphere, a plate with a hole half filled, a coarse box, a random triangle soup, cut at
    odd planes, clean and with noise: whatever the pieces, every rule of the result holds."""
    rng = np.random.default_rng(4)
    meshes = [torus(), icosphere(20.0, 3), plate_with_hole(), prism([square_loop(10, 10, 10)])]
    P = rng.uniform(0, 10, (300, 3))
    meshes.append((P, rng.integers(0, 300, (400, 3))))
    for V, F in meshes:
        V = np.asarray(V, float)
        filled = V[F].mean(axis=1)[:, 0] > V[:, 0].mean()
        for k in range(4):
            n = rng.normal(size=3)
            point = V.mean(axis=0) + rng.normal(0, 1.0, 3)
            for sigma in (None, 0.05):
                W = V if sigma is None else V + rng.normal(0, sigma, V.shape)
                sig = None if sigma is None else np.full(len(V), sigma)
                s = sec.section(W, F, sec.plane_from_point_normal(point, n), sigma=sig, filled=filled if k % 2 else None)
                check_fit(sf.fit_section(s), s)


# --------------------------------------------------------------------------- a row of sections
def test_row_of_sections_lists_the_planes_that_miss():
    V, F = cylinder(r=10.0, h=100.0, n=256)
    plane = sec.plane_from_point_normal([0, 0, 0], [0, 0, 1])
    row = sf.section_row(V, F, plane, 10.0)
    assert [c.offset_mm for c in row.cuts] == pytest.approx(list(np.arange(0, 101, 10.0)))
    assert row.missing == []
    row = sf.section_row(V, F, plane, 10.0, first_mm=-20.0, last_mm=25.0)
    assert [c.offset_mm for c in row.cuts] == pytest.approx([-20, -10, 0, 10, 20])
    assert row.missing == pytest.approx([-20.0, -10.0])
    for c in row.cuts:
        assert np.allclose(c.section.plane.u, plane.u) and np.allclose(c.section.plane.v, plane.v)
        assert abs(float((c.section.plane.point - plane.point) @ plane.normal) - c.offset_mm) < 1e-9
    fits = sf.fit_row(row)
    assert len(fits) == 5 and all(f is not None for f in fits)
    for c, f in zip(row.cuts, fits):
        if c.offset_mm > 0:
            assert kinds(f.lines[0]) == ["circle"] and abs(f.lines[0].pieces[0].radius_mm - 10) < 1e-3
        else:
            assert f.lines == [] if c.missing else True
    d = json.loads(json.dumps(row.to_dict(), allow_nan=False))
    assert d["missing_mm"] == pytest.approx([-20.0, -10.0]) and len(d["cuts"]) == 5


def test_row_refuses_too_many_cuts_and_bad_spacing():
    V, F = cylinder(r=10.0, h=100.0, n=64)
    plane = sec.plane_from_point_normal([0, 0, 0], [0, 0, 1])
    with pytest.raises(ValueError, match="at most"):
        sf.section_row(V, F, plane, 0.01)
    for bad in (0.0, -1.0, float("nan")):
        with pytest.raises(ValueError):
            sf.section_row(V, F, plane, bad)
    with pytest.raises(ValueError):
        sf.section_row(V, F, plane, 1.0, first_mm=10.0, last_mm=5.0)


def test_row_refuses_extreme_numbers_in_words():
    """Numbers whose count of cuts overflows (a spacing of 1e-320, a range of +-1e308) are refused as
    too many cuts, a ValueError in words, not an OverflowError."""
    V, F = cylinder(r=10.0, h=100.0, n=64)
    plane = sec.plane_from_point_normal([0, 0, 0], [0, 0, 1])
    for kw in ({"spacing_mm": 1e-320}, {"spacing_mm": 1e-320, "first_mm": 0.0, "last_mm": 10.0},
               {"spacing_mm": 1.0, "first_mm": -1e308, "last_mm": 1e308},
               {"spacing_mm": 1e-300, "first_mm": -1e308, "last_mm": 1e308}):
        with pytest.raises(ValueError, match="too many") as e:
            sf.section_row(V, F, plane, **kw)
        assert type(e.value) is ValueError and "at most 500" in str(e.value)


def test_row_stops_at_its_points_ceiling(monkeypatch):
    """With ``max_points`` the row stops cutting as soon as its running total passes it (cut by cut)
    and refuses in words (:class:`~ohs.mesh.section_fit.TooManyPoints`, a ValueError); under the
    ceiling the row is the same as without one."""
    V, F = cylinder(r=10.0, h=100.0, n=256)
    plane = sec.plane_from_point_normal([0, 0, 0], [0, 0, 1])
    free = sf.section_row(V, F, plane, 10.0)
    per_cut = free.cuts[1].section.n_points
    calls = []
    real = sf.section

    def counting(*a, **kw):
        calls.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(sf, "section", counting)
    with pytest.raises(sf.TooManyPoints, match="more than") as e:
        sf.section_row(V, F, plane, 10.0, max_points=2 * per_cut + 1)
    assert isinstance(e.value, ValueError) and len(calls) <= 4 and e.value.max_points == 2 * per_cut + 1
    calls.clear()
    same = sf.section_row(V, F, plane, 10.0, max_points=10 ** 9)
    assert len(calls) == len(free.cuts)
    assert json.dumps(same.to_dict()) == json.dumps(free.to_dict())


# --------------------------------------------------------------------------- speed
def test_two_hundred_thousand_points_in_reasonable_time():
    """A cut of about 200,000 points in about 3,200 lines (circles, small polygons, small squares,
    with noise), like a real cut's 211,086 points in 3,218 lines; the time is printed."""
    rng = np.random.default_rng(11)
    loops = []
    for k in range(200):
        loops.append(circle_loop(4.0, 256, c=(k % 20 * 10.0, k // 20 * 10.0)))
    for k in range(2700):
        loops.append(circle_loop(1.0, 16, c=(250 + k % 50 * 3.0, k // 50 * 3.0)))
    for k in range(300):
        loops.append(square_loop(2, 2, 0.25) + [k % 40 * 3.0, 250 + k // 40 * 3.0])
    V, F = prism(loops)
    V = V + rng.normal(0, 0.03, V.shape)
    s = sec.section(V, F, sec.plane_from_point_normal([0, 0, H / 2], [0, 0, 1]), sigma=np.full(len(V), 0.03))
    assert 190_000 < s.n_points < 210_000 and len(s.lines) == 3200
    t0 = time.perf_counter()
    fs = sf.fit_section(s)
    dt = time.perf_counter() - t0
    print(f"\nfit of {s.n_points} points in {len(s.lines)} lines: {dt:.2f} s; counts {fs.counts}")
    assert fs.counts["circle"] == 2900 and fs.counts["line"] == 1200
    assert dt < 60.0


# --------------------------------------------------------------------------- review round 2
_PLANE = sec.SectionPlane(point=np.zeros(3), normal=np.array([0, 0, 1.0]), u=np.array([1.0, 0, 0]),
                          v=np.array([0, 1.0, 0]), description="test plane")


def raw_section(lines) -> sec.Section:
    """A section made directly from 2D lines ``[(points, closed, sigma)]`` (no mesh)."""
    out = []
    for P, closed, sigma in lines:
        P = np.asarray(P, float).reshape(-1, 2)
        n = len(P)
        ns = n if closed else max(n - 1, 0)
        sg = None if sigma is None else np.full(n, float(sigma))
        out.append(sec.SectionLine(points=P, points3d=np.column_stack([P, np.zeros(n)]), closed=closed, sigma=sg,
                                   filled=np.zeros(ns, bool), faces=np.zeros(ns, int)))
    return sec.Section(_PLANE, out)


def poly(pts, step=0.1, closed=False) -> np.ndarray:
    """A polyline through ``pts`` with a point every ``step`` mm or less."""
    pts = np.asarray(pts, float)
    if closed:
        pts = np.vstack([pts, pts[:1]])
    out = []
    for a, b in zip(pts[:-1], pts[1:]):
        k = max(int(math.ceil(np.hypot(*(b - a)) / step - 1e-9)), 1)
        out.append(a + (np.arange(k) / k)[:, None] * (b - a))
    out = np.vstack(out)
    return out if closed else np.vstack([out, pts[-1]])


def fit_raw(P, closed=False, sigma=None, tol=None):
    s = raw_section([(P, closed, sigma)])
    fs = sf.fit_section(s, tolerance_mm=tol)
    check_fit(fs, s)
    return fs.lines[0], s.lines[0]


def test_noisy_arcs_and_outlines_never_raise():
    """Review 2, item 1: noisy open arcs once crashed (an open line's last piece taken as wrapping to
    its first). Hundreds of noisy open arcs and closed circles and rectangles: no exception, every
    rule of the result holds."""
    for R, span in ((15, 120), (5, 90), (40, 60)):
        for sig in (0.02, 0.03, 0.05):
            for seed in range(25):
                n = max(int(np.radians(span) * R / 0.1), 8)
                th = np.radians(300 + np.linspace(0, span, n))
                P = np.column_stack([R * np.cos(th), R * np.sin(th)])
                fit_raw(P + np.random.default_rng(seed).normal(0, sig, P.shape), False, sig)
    circle = np.column_stack([8 * np.cos(np.linspace(0, 2 * np.pi, 300, endpoint=False)),
                              8 * np.sin(np.linspace(0, 2 * np.pi, 300, endpoint=False))])
    rect = poly([[0, 0], [20, 0], [20, 10], [0, 10]], 0.1, closed=True)
    for sig in (0.02, 0.05):
        for seed in range(20):
            for P in (circle, rect):
                fit_raw(P + np.random.default_rng(seed).normal(0, sig, P.shape), True, sig)


def _labels_ok(fl, labels) -> bool:
    """No fitted line or arc holds points of two different levels (its two end points aside)."""
    n = len(labels)
    for p in fl.pieces:
        if p.kind in ("line", "arc", "circle"):
            idx = p.indices(n, False)[2:-2]
            lv = set(labels[idx].tolist()) - {-1}
            if len(lv) > 1:
                return False
    return True


FEATURES = {  # name: (outline, level of each original corner-to-corner leg)
    "step 0.2": [[0, 0], [15, 0], [15, 0.2], [30, 0.2]],
    "step 0.3": [[0, 0], [15, 0], [15, 0.3], [30, 0.3]],
    "step 0.4": [[0, 0], [15, 0], [15, 0.4], [30, 0.4]],
    "rib 1 x 0.3": [[0, 0], [14.5, 0], [14.5, 0.3], [15.5, 0.3], [15.5, 0], [30, 0]],
    "groove 1 x 0.3": [[0, 0], [14.5, 0], [14.5, -0.3], [15.5, -0.3], [15.5, 0], [30, 0]],
}


def _feature_points(outline, step=0.1):
    """Points every ``step`` mm along the outline and the level of each: 0 on the first level, 1 on
    the other (the top of a step, rib or groove), -1 on a riser."""
    P = poly(outline, step)
    y0 = outline[0][1]
    on_riser = np.zeros(len(P), bool)
    for a, b in zip(outline[:-1], outline[1:]):
        if a[0] == b[0]:
            on_riser |= (np.abs(P[:, 0] - a[0]) < 1e-9) & (P[:, 1] > min(a[1], b[1]) + 1e-9) & (P[:, 1] < max(a[1], b[1]) - 1e-9)
    lab = np.where(np.abs(P[:, 1] - y0) < 1e-9, 0, 1)
    lab[on_riser] = -1
    return P, lab


def feature_scene(kind: str, h: float, w: float, sp: float, base: str):
    """Points every ``sp`` mm along a 30 mm line, or a quarter circle of radius 30, with a step at its
    middle or a rib or groove ``w`` wide there, ``h`` high (no points on the sides: a cut through a
    coarse mesh); and a label for each point, 1 on the feature."""
    if base == "line":
        x = np.arange(0, 30 + 1e-9, sp)
        lab = (x >= 15) if kind == "step" else (np.abs(x - 15) < w / 2)
        y = np.where(lab, -h if kind == "groove" else h, 0.0)
        return np.column_stack([x, y]), lab.astype(int)
    th = np.arange(0, np.pi / 2 + 1e-9, sp / 30.0)
    lab = (th >= np.pi / 4) if kind == "step" else (np.abs(th - np.pi / 4) < w / 2 / 30.0)
    r = 30.0 + np.where(lab, -h if kind == "groove" else h, 0.0)
    return np.column_stack([r * np.cos(th), r * np.sin(th)]), lab.astype(int)


SPACINGS = (0.05, 0.1, 0.2, 0.5, 1.0)


@pytest.mark.slow
@pytest.mark.parametrize("sigma", [0.03, 0.05, 0.1])
def test_small_features_never_hide_inside_a_fitted_piece(sigma):
    """Review 2 item 2, review 3 item A: a step, rib or groove at least the size the line promises
    (``detail_mm`` high, ``detail_width_mm`` wide, from its noise and its own point spacing) is never
    inside a fitted line or arc: at spacings 0.05 to 1 mm, on a line and on an arc of radius 30, at
    the promised height and 1.5 x, 1, 2 and 4 x the width, 20 seeds each. Where nothing is promised
    the line says so."""
    bad, tried = [], 0
    for sp in SPACINGS:
        for base in ("line", "arc"):
            P0, _ = feature_scene("step", 0.0, 0.0, sp, base)
            fl0, _ = fit_raw(P0, False, sigma)
            H, W = fl0.detail_mm, fl0.detail_width_mm
            if H == 0.0:
                assert "nothing is promised" in fl0.tolerance_text
                continue
            assert f"{H:.2g} mm high" in fl0.tolerance_text and (H, W) == sf._promise(sigma, sp)
            for kind, w in [("step", 0.0)] + [(k, m * W) for k in ("rib", "groove") for m in (1, 2, 4)]:
                for h in (H, 1.5 * H):
                    P0, lab = feature_scene(kind, h, w, sp, base)
                    for seed in range(20):
                        P = P0 + np.random.default_rng(seed).normal(0, sigma, P0.shape)
                        fl, _ = fit_raw(P, False, sigma)
                        tried += 1
                        if not _labels_ok(fl, lab):
                            bad.append((sp, base, kind, w, h, seed))
    assert not bad, bad[:5]
    assert tried > 0


def plain_scenes(sp: float | None) -> dict:
    """A 30 mm line, a circle of radius 8 and a slot (20 mm sides, radius 5): as review 2 drew them
    (300 points on the line and on the circle, 0.3 mm on the slot) or with points every ``sp`` mm."""
    nl = 300 if sp is None else int(round(30 / sp))
    nc = 300 if sp is None else int(round(2 * np.pi * 8 / sp))
    ss = 0.3 if sp is None else sp
    th = np.linspace(0, 2 * np.pi, nc, endpoint=False)
    t1 = np.linspace(-np.pi / 2, np.pi / 2, 50 if sp is None else int(round(np.pi * 5 / sp)) + 1)
    t2 = t1 + np.pi
    slot = np.vstack([poly([[0, -5], [20, -5]], ss)[:-1], np.column_stack([20 + 5 * np.cos(t1), 5 * np.sin(t1)])[1:-1],
                      poly([[20, 5], [0, 5]], ss)[:-1], np.column_stack([5 * np.cos(t2), 5 * np.sin(t2)])[1:-1]])
    return {"line": (np.column_stack([np.linspace(0, 30, nl), np.zeros(nl)]), False),
            "circle": (np.column_stack([8 * np.cos(th), 8 * np.sin(th)]), True), "slot": (slot, True)}


@pytest.mark.slow
@pytest.mark.parametrize("sigma", [0.03, 0.05, 0.1])
def test_plain_shapes_fit_at_fine_and_coarse_spacing(sigma):
    """Review 3, item A: a plain noisy line, circle and slot are fitted (at most a tenth of their
    points kept as measured) in 50 of 50 seeds, as review 2 drew them and with points every 0.5 mm
    (a real cut of a scan mesh)."""
    for sp in (None, 0.5):
        for name, (P, closed) in plain_scenes(sp).items():
            for seed in range(50):
                fl, _ = fit_raw(P + np.random.default_rng(seed).normal(0, sigma, P.shape), closed, sigma)
                kept = sum(p.n_points for p in fl.pieces if p.kind == "measured" and p.n_points > 1)
                assert kept <= 0.1 * len(P), (sp, name, seed, kinds(fl))


def test_tolerance_text_says_what_detail_may_be_smoothed():
    fl, _ = fit_raw(poly([[0, 0], [30, 0]], 0.1) + np.random.default_rng(1).normal(0, 0.05, (301, 2)), False, 0.05)
    assert fl.detail_mm > 0 and f"{fl.detail_mm:.2g} mm" in fl.tolerance_text and "smooth" in fl.tolerance_text


def test_without_sigma_the_noise_is_estimated_from_the_line():
    """Review 2, item 3: without sigma a noisy line got the 0.05 mm floor and broke into dozens of
    pieces. The noise is now estimated from the line's own point-to-point scatter."""
    P0 = poly([[0, 0], [60, 0], [60, 30]], 0.1)
    for seed in range(5):
        P = P0 + np.random.default_rng(seed).normal(0, 0.03, P0.shape)
        fl, _ = fit_raw(P, False, None)
        assert fl.tolerance_source == "estimated" and "estimated" in fl.tolerance_text
        assert 0.10 < fl.tolerance_mm < 0.20  # 5 x 0.03, from the scatter
        assert kinds(fl) == ["line", "line"]
    # real shape is not taken for noise: a clean circle and a clean box keep the floor
    fl, _ = fit_raw(circle_loop(10.0, 512), True, None)
    assert fl.tolerance_mm == sf.TOL_FLOOR_MM and kinds(fl) == ["circle"]


@pytest.mark.parametrize("t", [0.2, 0.3, 0.5])
def test_no_fake_arcs_on_plates(t):
    """Review 2, item 4: a straight 20 mm plate face came out as an arc of radius 2,901 mm and plate
    corners as arcs of 0.2 to 0.5 mm from six points. A plate's outline holds no arc."""
    P0 = poly([[0, 0], [20, 0], [20, t], [0, t]], 0.1, closed=True)
    for sig in (None, 0.03, 0.05, 0.1):
        for seed in range(3):
            P = P0 if sig is None else P0 + np.random.default_rng(seed).normal(0, sig, P0.shape)
            fl, _ = fit_raw(P, True, sig)
            assert not [p for p in fl.pieces if p.kind in ("arc", "circle")], (sig, seed, kinds(fl))
            assert sum(p.kind == "line" and p.n_points > 150 for p in fl.pieces) == 2


def test_small_bulge_against_the_noise_makes_the_radius_uncertain():
    """A quarter circle of 1.5 mm radius with noise of 0.06 mm: its span is fine, but one sigma in
    its middle moves its radius by about 10 %: the radius is uncertain (not judged by span alone)."""
    th = np.radians(np.linspace(0, 90, 48))
    P = np.column_stack([1.5 * np.cos(th), 1.5 * np.sin(th)])
    fl, _ = fit_raw(P + np.random.default_rng(0).normal(0, 0.03, P.shape), False, None, tol=0.3)
    (arc,) = [p for p in fl.pieces if p.kind == "arc"]
    assert arc.span_deg > 80 and arc.radius_gain < 3 and arc.radius_uncertain and "radius" in arc.note


def _fragmenting(n):
    return poly([[0, 0], [n * 0.05, 0]], 0.05)[:n] + np.random.default_rng(1).normal(0, 0.03, (n, 2))


def test_fragmenting_line_time_is_near_linear():
    """Review 2, item 5: a noisy line that breaks into many pieces (a given tolerance far below its
    noise) took 6.5 s at 20k points and 76 s at 80k. Now about linear."""
    times = []
    for n in (20000, 80000):
        P = _fragmenting(n)
        t0 = time.perf_counter()
        fit_raw(P, False, None, tol=0.05)
        times.append(time.perf_counter() - t0)
    print(f"\nfragmenting line: 20k {times[0]:.2f} s, 80k {times[1]:.2f} s")
    assert times[1] < 6.0 * times[0] + 0.5, times


def test_two_point_sides_are_lines():
    """Review 2, item 6: a stretch of just two points between corners (a coarse mesh) is a line."""
    fl, _ = fit_raw([[0, 0], [10, 0], [10, 10], [0, 10]], True, None)
    assert kinds(fl) == ["line"] * 4
    fl, _ = fit_raw([[0, 0], [10, 0]], False, None)
    assert kinds(fl) == ["line"]
    fl, _ = fit_raw([[0, 0], [10, 0], [10, 5]], False, None)
    assert kinds(fl) == ["line", "line"]
    hexagon = [[5 * math.cos(a), 5 * math.sin(a)] for a in np.radians(np.arange(0, 360, 60))]
    fl, _ = fit_raw(hexagon, True, None)
    assert kinds(fl) == ["line"] * 6
    # a polygon of many sides standing for a circle is still that circle, not a ring of lines
    fl, _ = fit_raw(circle_loop(10.0, 48), True, None)
    assert kinds(fl) == ["circle"]


def test_bad_input_never_raises():
    """Review 2, item 7: empty lines, a single point, a point that is not a number: no exception;
    such lines are kept as they are, never fitted; the result stays plain JSON."""
    s = raw_section([(np.zeros((0, 2)), False, None), (np.zeros((0, 2)), True, None), ([[1.0, 2.0]], False, None),
                     ([[0, 0], [1, 0], [np.nan, 0], [3, 0], [4, 0]], False, None),
                     ([[0, 0], [1, 0], [2, np.inf], [3, 0], [4, 1]], True, None)])
    fs = sf.fit_section(s)
    assert [kinds(fl) for fl in fs.lines] == [[], [], ["measured"], ["measured"], ["measured"]]
    json.dumps(fs.to_dict(), allow_nan=False)


def test_row_offsets_are_clean_numbers():
    V, F = cylinder(r=10.0, h=10.0, n=64)
    row = sf.section_row(V, F, sec.plane_from_point_normal([0, 0, 0], [0, 0, 1]), 0.3, first_mm=0.0, last_mm=1.0)
    assert [c.offset_mm for c in row.cuts] == [0.0, 0.3, 0.6, 0.9]
    d = row.to_dict()
    assert d["last_mm"] == 0.9 and d["last_mm_asked"] == 1.0 and "multiple" in d["note"]


# --------------------------------------------------------------------------- review round 3
def test_an_estimated_noise_is_capped_and_says_a_fine_profile_may_be_smoothed():
    """Review 3, item B: a sawtooth of 0.3 mm pitch and height every 0.1 mm (a thread) was taken for
    noise: estimated tolerance 0.43 to 0.5 mm and one straight line. An estimate is capped at 0.2 mm,
    says plainly what it may smooth, and promises nothing."""
    x = np.arange(0, 30, 0.1)
    ph = (x / 0.3) % 1
    fl, _ = fit_raw(np.column_stack([x, 0.3 * (1 - abs(2 * ph - 1))]), False, None)
    assert fl.tolerance_source == "estimated" and fl.tolerance_mm <= 0.2 == sf.TOL_EST_CAP_MM
    assert "thread" in fl.tolerance_text and "measured cut is in the file" in fl.tolerance_text
    assert fl.detail_mm == 0.0 and "nothing is promised" in fl.tolerance_text


def _noisy_long_line(n: int, sigma: float) -> np.ndarray:
    x = np.arange(n) * 0.05
    return np.column_stack([x, np.zeros(n)]) + np.random.default_rng(1).normal(0, sigma, (n, 2))


@pytest.mark.slow
def test_long_noisy_lines_take_near_linear_time():
    """Review 3, item C: a noisy line (noise 0.03, no sigma) took 1.4 s at 20k points and 50 s at
    160k; one with sigma 0.02, 17 s at 200k. The time at 160k is under 12 x the time at 20k."""
    for sigma, given in ((0.03, None), (0.02, 0.02)):
        times = []
        for n in (20000, 160000):
            P = _noisy_long_line(n, sigma)
            t0 = time.perf_counter()
            fit_raw(P, False, given)
            times.append(time.perf_counter() - t0)
        print(f"\nnoisy line sigma {sigma} ({'given' if given else 'estimated'}): 20k {times[0]:.2f} s, "
              f"160k {times[1]:.2f} s")
        assert times[1] < 12.0 * times[0], times
