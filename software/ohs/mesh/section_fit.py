"""A section as lines, arcs and circles, and a row of sections (FEATURE_PLAN X2a).

:func:`fit_section` takes a :class:`~ohs.mesh.section.Section` (:mod:`ohs.mesh.section`) and gives
each of its lines as **pieces**, in order along the line: straight lines, circular arcs, whole
circles (a closed line that one circle holds), and stretches **kept as measured** (the cut's own
points as they are). Stretches over filled (not measured) faces are never fitted: they stay
``not_measured`` pieces with their points. Everything is in the plane's own 2D axes (mm), like the
section; :func:`section_row` cuts a row of parallel sections.

**What is never done.** No point is dropped: every point of a line belongs to exactly one piece;
two neighbouring pieces share the point where they meet (and a *link*, below, holds only that
point). No piece is accepted whose points lie further from it than the tolerance; each fitted piece
reports its number of points and their largest and RMS distance to the piece as it is drawn (a line:
the drawn segment; an arc or circle: its circle). Thin parts: a fitted piece must run one way along
its points (a line's points may not turn back along it, an arc's not back round it, by more than the
tolerance), so the two faces of a thin plate, which run opposite ways, are never one line; and a
stretch too short to show a shape (fewer than :data:`MIN_LINE_POINTS` points for a line,
:data:`MIN_ARC_POINTS` for an arc) is kept as measured, never removed or given to a neighbour.

**The tolerance** is per line. Given (``tolerance_mm``): used as it is, between
:data:`TOL_GIVEN_MIN_MM` and :data:`TOL_GIVEN_MAX_MM`, else ValueError. Not given: from the scan's own
sigma of the line's measured points, :data:`TOL_SIGMA_FACTOR` x their median sigma, at least
:data:`TOL_FLOOR_MM` and at most :data:`TOL_CAP_MM`. Five sigma because the tolerance bounds the
*largest* distance: points scattered with a sigma reach 4 to 5 sigma among thousands, and a
smaller factor would break a straight noisy side into pieces. The cap keeps a noisy scan from
drawing over features of half a millimetre. Without sigma: :data:`TOL_FLOOR_MM`. Each line names its
tolerance, where it came from and why (``tolerance_source``, ``tolerance_text``).

**How a line is cut into pieces.**

1. Measured and not-measured stretches are taken apart (as :meth:`SectionLine.stretches` does).
2. **Corners**: where the line turns by :data:`CORNER_DEG` or more within 2 x the tolerance of path
   on each side (the sharpest point of each such place), the measured stretch is split; no piece
   holds a corner.
3. Between corners, from the start: the longest line and the longest arc that hold the points
   from here on (a doubling, then a halving search) are found; the arc is taken only when it holds
   clearly more points (1.25 x as many, + 2), so a straight stretch is a line, never an arc of huge
   radius; where neither holds the minimum number of points, the point is kept as measured.
   Then the point two fitted neighbours share is moved to where their total squared distance is
   least and both are fitted again (a line that ran a little into a fillet gives those points back,
   so they do not pull the arc's radius); neighbouring lines (arcs) that one line (arc) holds are
   joined, and a fitted piece is given to a bigger neighbour of the other kind that holds both. A
   closed line with no corner starts again at the first such break. A closed line that one circle
   holds, going round once, is a circle.
4. **Free form**: :data:`FREE_FORM_ARCS` or more arcs in a row, meeting without a corner (their
   directions differ by less than :data:`ARC_BREAK_DEG` where they meet), are a free-form curve that
   arcs only approximate (an ellipse, a spline): they are kept as measured, because their radii are
   no values of the part; so is a line between two such runs met without a corner. A slot (line,
   arc, line, arc) or a rounded corner is not affected.
5. **Joins**: two fitted neighbours meet where their shapes cross, if that crossing lies within the
   tolerance of the measured points near the join (the nearer crossing; the shared point becomes
   the measured point nearest it); a line and an arc that
   touch without crossing meet at the arc's point nearest the line, when that is within the
   tolerance of the line; a fitted piece next to a measured one ends at the foot of the shared point on
   its shape, and the measured piece's drawing gets that foot as an extra end point (its own points
   unchanged). Two fitted pieces that do not meet near the data (the opposite faces of a plate thinner
   than the tolerance, two arcs touching) get a **link**: a measured piece of the shared point alone,
   drawn from the end of one to the point and on to the start of the other. So the pieces of a line
   always join end to end, exactly.
6. Each fitted piece is checked as drawn, between its joins (a line: distance to the drawn segment;
   an arc: to its circle within its sweep, else to its nearer end, :func:`arc_distance`); one that
   no longer holds its points within the tolerance is kept as measured instead and the joins are
   made again.

**Arcs** report centre, radius, start and end angle (degrees, counter-clockwise from the drawing's
+u axis), the angle they span, ``ccw`` (the way the line runs), ``radius_gain``: how many times an
error in the arc's middle is magnified in its radius (``|dR/ds|`` with ``R = c^2/(8 s) + s/2`` for
chord ``c`` and sagitta ``s``: 0 for a half circle, 2.4 at 90 degrees, 13 at 45, 65 at 20), and
``radius_change_mm``, that gain times the one-sigma error the tolerance stands for (tolerance /
:data:`TOL_SIGMA_FACTOR`). Above a gain of :data:`SHORT_ARC_GAIN` (an arc of less than about 50
degrees) the radius is not trusted: ``radius_uncertain`` and a sentence in ``note``. The gain
depends on the span alone, because a scan's errors are not only random: a bias of a fraction of
the tolerance over the arc's middle moves the radius by the gain times that, however many points
there are. The radius is still the best fit; only its precision is in doubt.

**3D.** A 2D point ``(x, y)`` is ``plane.point + x * plane.u + y * plane.v`` in the scan's frame
(:meth:`~ohs.mesh.section.SectionPlane.to_3d`); arcs and circles lie in the plane, around its
normal; ``to_dict()`` carries the plane.

**A row of sections** (:func:`section_row`): the same plane moved along its normal by
``first_mm + k * spacing_mm``; by default over the whole mesh at the multiples of the spacing from
the plane. At most :data:`MAX_CUTS` cuts (ValueError in words beyond that). A plane that misses the
mesh is a cut with no lines, listed in ``missing``. Every cut keeps the plane's ``u`` and ``v``, so
the cuts share one 2D drawing and differ by their offset (the Z of :func:`ohs.cad.dxf.dxf_row_text`).

**Speed.** About linear in the number of points: each search fits a piece's points a few dozen
times with numpy; a cut of 200,000 points in 3,200 lines is fitted in seconds
(``tests/test_mesh_section_fit.py``).
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

import numpy as np

from ohs.mesh.section import Section, SectionLine, SectionPlane, section

__all__ = ["fit_section", "fit_line", "section_row", "fit_row", "TooManyPoints", "Piece", "FittedLine", "FittedSection", "RowCut",
           "SectionRow", "arc_distance", "FORMAT_VERSION", "TOL_FLOOR_MM", "TOL_CAP_MM", "TOL_EST_CAP_MM", "TOL_SIGMA_FACTOR", "TOL_GIVEN_MIN_MM",
           "TOL_GIVEN_MAX_MM", "MIN_LINE_POINTS", "MIN_ARC_POINTS", "MIN_FIT_POINTS", "MIN_FIT_ARC_POINTS", "MIN_CIRCLE_POINTS", "CORNER_DEG",
           "PAIR_CORNER_DEG", "ARC_BREAK_DEG", "FREE_FORM_ARCS", "FREE_FORM_RADII", "SHORT_ARC_GAIN", "SHAPE_K", "STEP_K", "ARC_MIN_BULGE", "WHOLE_CIRCLE_SLACK", "ARC_MIN_R_TOL", "DETAIL_TABLE",
           "BULGE_SIGMAS", "ESTIMATE_MIN_POINTS",
           "MAX_CUTS"]

FORMAT_VERSION = 1  # of FittedSection.to_dict() and SectionRow.to_dict()
TOL_FLOOR_MM = 0.05  # the smallest tolerance from sigma, and the tolerance without sigma
TOL_CAP_MM = 0.5  # the largest tolerance from sigma
TOL_EST_CAP_MM = 0.2  # the largest tolerance from noise estimated from the line itself
TOL_SIGMA_FACTOR = 5.0  # tolerance = this x the median sigma of the line's measured points
TOL_GIVEN_MIN_MM, TOL_GIVEN_MAX_MM = 0.001, 10.0  # a given tolerance must lie in this range
MIN_LINE_POINTS = 3  # fewer points show no line: kept as measured
MIN_ARC_POINTS = 6  # fewer points show no arc
MIN_FIT_POINTS = 12  # a fitted line of fewer points is kept as measured (a coarse outline's sides aside)
MIN_FIT_ARC_POINTS = 16  # ... and an arc (it can bend into a small groove at its end)
MIN_CIRCLE_POINTS = 8  # a closed line of fewer points is no circle
CORNER_DEG = 45.0  # a turn this sharp (within 2 x tolerance of path each side) is a corner
PAIR_CORNER_DEG = 65.0  # two corners closer than 2 x that path, turning opposite ways (a small step): both this sharp
ARC_BREAK_DEG = 30.0  # two arcs whose directions differ this much where they meet meet at a corner
FREE_FORM_ARCS = 3  # this many arcs in a row without a corner are a free-form curve
FREE_FORM_RADII = 1.25  # ... and so are this many among lines, if their largest radius is this many times the least
SHORT_ARC_GAIN = 10.0  # radius uncertain when an error in an arc's middle is magnified more than this (span < ~50 deg)
MAX_RADIUS_MM = 1e5  # no arc of a larger radius (it is a line)
MAX_CUTS = 500  # the most sections in one row
SHAPE_K = 4.5  # residual window means beyond this many of their noise standard deviations are shape, not noise
STEP_K = 4.0  # a piece's residuals before and after any point differing in mean by this many sds: a step
ARC_MIN_BULGE = 5.0  # an arc must bulge at least this many noise sigmas from its chord
WHOLE_CIRCLE_SLACK = 1.25  # a whole circle's noise test allows this many times the noise
ARC_MIN_R_TOL = 4.0  # an arc's radius must be at least this many tolerances (a whole circle's: 2)
# The detail a fit never smooths over, as tested (tests/test_mesh_section_fit.py, 20 seeds each, on a
# line and on an arc of R 30, steps and ribs and grooves 1, 2 and 4 mm wide, at the height and 1.5 x):
# (noise sigma at most, point spacing from, to, height promised, width promised), all mm. Elsewhere
# (more noise, a spacing outside the range) nothing is promised.
DETAIL_TABLE = ((0.03, 0.05, 1.0, 0.48, 1.0), (0.05, 0.05, 1.0, 0.8, 1.0), (0.1, 0.2, 1.0, 1.6, 1.0))
BULGE_SIGMAS = 10.0  # an arc bulging less than this many noise sigmas from its chord has an uncertain radius
ESTIMATE_MIN_POINTS = 10  # a line needs this many points for its noise to be estimated from its scatter
_JOIN_WINDOW = 20  # points on each side of a join that a crossing must come near
_GROW = 1.25  # an arc must hold this many times as many points as a line (+ 2) to be taken


# --------------------------------------------------------------------------- shapes
@dataclass
class _Shape:
    kind: str  # "line" or "arc"
    p: np.ndarray  # line: a point on it; arc: the centre
    d: np.ndarray | None = None  # line: unit direction, the way the points run
    r: float = 0.0  # arc: radius
    ccw: bool = True  # arc: the way the points run

    def foot(self, m) -> np.ndarray:
        """The point of the shape nearest ``m``."""
        if self.kind == "line":
            return self.p + float((m - self.p) @ self.d) * self.d
        v = m - self.p
        ln = float(np.hypot(v[0], v[1]))
        if ln == 0.0:
            return self.p + np.array([self.r, 0.0])
        return self.p + v * (self.r / ln)

    def tangent(self, m) -> np.ndarray:
        """The shape's direction of travel at (the foot of) ``m``."""
        if self.kind == "line":
            return self.d
        v = m - self.p
        t = np.array([-v[1], v[0]]) if self.ccw else np.array([v[1], -v[0]])
        return t / (np.hypot(t[0], t[1]) or 1.0)


def _scales(n: int, parts: int) -> list[int]:
    out, w = [], 4.0
    while parts * int(w) <= n:
        if not out or int(w) != out[-1]:
            out.append(int(w))
        w *= math.sqrt(2.0)
    return out


def _noise_like(r: np.ndarray, sn: float, t: np.ndarray | None = None) -> bool:
    """True when the signed distances ``r`` (in the points' order, at the positions ``t`` along the
    piece; else the point counts) look like noise of ``sn``: at no point does a step in them (fitted
    with a straight trend, which the fit itself may have taken in) stand out by more than
    :data:`STEP_K` of its standard deviation for that noise (also near a piece's end), and at
    no scale of 4, 5, 8, 11 ... points does the mean of a window differ from the window beside it or
    from the two windows on its sides (a rib, a groove, a bump) by more than :data:`SHAPE_K` of its
    standard deviation. A run of points on one side is shape."""
    n = len(r)
    if n < 6 or not sn > 0.0:
        return True
    r = r - r.mean()
    # the largest of n noisy values grows as sqrt(2 ln n): thresholds grow so beyond 300 points
    sn *= max(1.0, math.sqrt(math.log(n) / math.log(300.0)))
    s0 = sn
    for b in (4, 8):  # neighbouring points of a mesh cut share vertices, so their noise is not
        nb = n // b  # independent: take the noise from the spread of means of b points where larger
        if nb >= 8:  # (from fewer than 16 blocks at most 1.3 x: their spread is the shape as much as the noise)
            Mb = r[: b * nb].reshape(nb, b).mean(axis=1)
            est = 1.4826 * float(np.median(np.abs(np.diff(Mb)))) * math.sqrt(b / 2.0)
            sn = max(sn, est if nb >= 16 else min(est, 1.3 * s0))
    c = np.concatenate([[0.0], np.cumsum(r)])
    tt = np.arange(n, dtype=np.float64) if t is None else np.asarray(t, dtype=np.float64)
    tt = tt - tt.mean()
    ct = np.concatenate([[0.0], np.cumsum(tt)])
    k = np.arange(2, n - 1)  # a step after the first k points: h = 1 on the other m = n - k
    m = n - k
    ht = ct[n] - ct[k]
    tt2 = float(tt @ tt)
    h2 = m - m * m / n - (ht * ht / tt2 if tt2 > 0 else 0.0)  # |h| squared, mean and trend taken out
    ok = h2 > 1e-9
    num = np.abs(c[n] - c[k])[ok]  # r has no mean (and, from the fit, about no trend)
    if len(num) and float((num / np.sqrt(h2[ok])).max()) > STEP_K * sn:
        return False
    for w in _scales(n, 2):
        M = (c[w:] - c[:-w]) / w  # M[j]: mean of r[j:j+w]
        if float(np.abs(M[w:] - M[:-w]).max()) > SHAPE_K * sn * math.sqrt(2.0 / w):
            return False
        if 3 * w <= n:
            B = M[w:-w] - 0.5 * (M[: -2 * w] + M[2 * w :])
            if float(np.abs(B).max()) > SHAPE_K * sn * math.sqrt(1.5 / w):
                return False
    return True


def _line_fit(Q: np.ndarray, tol: float) -> _Shape | None:
    """The total-least-squares line of ``Q`` if every point is within ``tol`` of it, the points run
    one way along it (no turning back by more than ``tol``) and their distances to it look like
    noise (:func:`_noise_like`, noise = tol / :data:`TOL_SIGMA_FACTOR`)."""
    if len(Q) < 2:
        return None
    if len(Q) == 2:
        dv = Q[1] - Q[0]
        ln = float(np.hypot(dv[0], dv[1]))
        return _Shape("line", Q[0].copy(), dv / ln) if ln > 0.0 else None
    m = Q.mean(axis=0)
    D = Q - m
    sxx, syy, sxy = float(D[:, 0] @ D[:, 0]), float(D[:, 1] @ D[:, 1]), float(D[:, 0] @ D[:, 1])
    a = 0.5 * math.atan2(2.0 * sxy, sxx - syy)
    d = np.array([math.cos(a), math.sin(a)])
    t = D @ d
    if t[-1] < t[0]:
        d, t = -d, -t
    if t[-1] <= t[0]:
        return None
    r = D[:, 1] * d[0] - D[:, 0] * d[1]
    if float(np.abs(r).max()) > tol:
        return None
    if float((np.maximum.accumulate(t) - t).max()) > tol:
        return None
    if not _noise_like(r, tol / TOL_SIGMA_FACTOR, t):
        return None
    return _Shape("line", m, d)


def _circle(Q: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Centre and radius of the circle nearest ``Q`` (algebraic fit, then geometric Gauss-Newton)."""
    m = Q.mean(axis=0)
    D = Q - m
    sc = math.sqrt(float((D * D).sum()) / len(D))
    if not sc > 0.0:
        return None
    X = D / sc
    A = np.column_stack([X, np.ones(len(X))])
    b = -(X * X).sum(axis=1)
    try:
        sol = np.linalg.solve(A.T @ A, A.T @ b)
    except np.linalg.LinAlgError:
        return None
    c = -0.5 * sol[:2]
    R2 = float(c @ c - sol[2])
    if not (np.all(np.isfinite(c)) and math.isfinite(R2)) or R2 <= 0.0:
        return None
    R = math.sqrt(R2)
    if R * sc > MAX_RADIUS_MM:
        return None
    for _ in range(10):
        V = X - c
        rho = np.hypot(V[:, 0], V[:, 1])
        if float(rho.min()) <= 1e-12:
            return None
        U = V / rho[:, None]
        J = np.column_stack([-U, -np.ones(len(X))])
        try:
            step = np.linalg.solve(J.T @ J, -(J.T @ (rho - R)))
        except np.linalg.LinAlgError:
            break
        c = c + step[:2]
        R += float(step[2])
        if not math.isfinite(R) or R <= 0.0 or R * sc > MAX_RADIUS_MM:
            return None
        if float(np.abs(step).max()) < 1e-13 * max(1.0, R):
            break
    return c * sc + m, R * sc


def _angles(Q: np.ndarray, c: np.ndarray) -> np.ndarray:
    V = Q - c
    return np.unwrap(np.arctan2(V[:, 1], V[:, 0]))


_LINEISH = object()  # an arc search's answer where a line holds the points: look further


def _arc_fit(Q: np.ndarray, tol: float, probe: bool = False):
    """The circle nearest ``Q`` as an arc, if its radius is at least :data:`ARC_MIN_R_TOL`
    tolerances, every point is within ``tol`` of it, the points go round it one way (no turning
    back by more than ``tol``) and less than once, their distances look like noise, and a line does
    NOT hold them (its bulge from a line is shape, not noise). Else None (with ``probe``:
    :data:`_LINEISH` where only the last condition fails)."""
    if len(Q) < MIN_ARC_POINTS:
        return None
    f = _circle(Q)
    if f is None:
        return None
    c, R = f
    if R < ARC_MIN_R_TOL * tol:
        return None
    V = Q - c
    r = np.hypot(V[:, 0], V[:, 1]) - R
    if float(np.abs(r).max()) > tol:
        return None
    th = _angles(Q, c)
    ccw = bool(th[-1] >= th[0])
    s = th if ccw else -th
    if float((np.maximum.accumulate(s) - s).max()) * R > tol:
        return None
    if not 0.0 < float(s[-1] - s[0]) < 2.0 * math.pi:
        return None
    if not _noise_like(r, tol / TOL_SIGMA_FACTOR, s * R):
        return None
    if _line_fit(Q, tol) is not None:
        return _LINEISH if probe else None
    half = 0.5 * float(np.hypot(*(Q[-1] - Q[0])))
    if R - math.sqrt(max(R * R - half * half, 0.0)) < ARC_MIN_BULGE * tol / TOL_SIGMA_FACTOR:
        return _LINEISH if probe else None  # its bulge is not clearly more than the noise
    return _Shape("arc", c, r=R, ccw=ccw)


def _whole_circle(P: np.ndarray, tol: float) -> _Shape | None:
    """A circle holding the closed line ``P`` within ``tol``, the line going round it once."""
    if len(P) < MIN_CIRCLE_POINTS:
        return None
    f = _circle(P)
    if f is None:
        return None
    c, R = f
    if R < 2.0 * tol:
        return None
    V = P - c
    r = np.hypot(V[:, 0], V[:, 1]) - R
    sn = tol / TOL_SIGMA_FACTOR  # from the start, and from half way round (a feature across the start)
    sn *= WHOLE_CIRCLE_SLACK  # a whole circle is one shape all round: features show as more than this
    if float(np.abs(r).max()) > tol or not (_noise_like(r, sn) and _noise_like(np.roll(r, len(r) // 2), sn)):
        return None
    th = _angles(np.vstack([P, P[:1]]), c)
    total = float(th[-1] - th[0])
    if abs(abs(total) - 2.0 * math.pi) > 1e-6:
        return None
    s = th if total > 0 else -th
    if float((np.maximum.accumulate(s) - s).max()) * R > tol:
        return None
    return _Shape("arc", c, r=R, ccw=total > 0)


def _grow(Q: np.ndarray, i: int, end: int, fit, minpts: int) -> tuple[int, _Shape | None]:
    """The last index ``j <= end`` such that ``fit(Q[i:j+1])`` holds: doubling, then halving."""
    lo = i + minpts - 1
    if lo > end:
        return -1, None
    L = minpts
    sh = fit(Q[i : lo + 1])
    # a few noisy points may hold no shape where more of them do (try 2x and 4x), and an arc's start
    # is held by a line too: look further while that is all that is wrong
    while sh is None or sh is _LINEISH:
        if (sh is None and L >= 4 * minpts) or lo >= end:
            return -1, None
        L *= 2
        lo = min(i + L - 1, end)
        sh = fit(Q[i : lo + 1])
    good, best, bad = lo, sh, end + 1
    while good < end:
        L *= 2
        j = min(i + L - 1, end)
        sh = fit(Q[i : j + 1])
        if sh is None or sh is _LINEISH:
            bad = j
            break
        good, best = j, sh
    while bad - good > 1:
        j = (good + bad) // 2
        sh = fit(Q[i : j + 1])
        if sh is None or sh is _LINEISH:
            bad = j
        else:
            good, best = j, sh
    return good, best


def _intersections(A: _Shape, B: _Shape) -> list[np.ndarray]:
    if A.kind == "line" and B.kind == "line":
        det = float(A.d[0] * B.d[1] - A.d[1] * B.d[0])
        if abs(det) < 1e-12:
            return []
        w = B.p - A.p
        t = float(w[0] * B.d[1] - w[1] * B.d[0]) / det
        return [A.p + t * A.d]
    if A.kind == "arc" and B.kind == "line":
        return _intersections(B, A)
    if A.kind == "line":
        f = A.p - B.p
        b = float(f @ A.d)
        disc = b * b - (float(f @ f) - B.r * B.r)
        if disc < 0.0:
            return []
        q = math.sqrt(disc)
        return [A.p + (-b - q) * A.d, A.p + (-b + q) * A.d]
    w = B.p - A.p
    dd = float(np.hypot(w[0], w[1]))
    if dd == 0.0 or dd > A.r + B.r or dd < abs(A.r - B.r):
        return []
    a = (A.r * A.r - B.r * B.r + dd * dd) / (2.0 * dd)
    h = math.sqrt(max(A.r * A.r - a * a, 0.0))
    e = w / dd
    pm = A.p + a * e
    perp = np.array([-e[1], e[0]])
    return [pm + h * perp, pm - h * perp]


def _touch(A: _Shape, B: _Shape) -> np.ndarray | None:
    """Where a line and an arc that do not cross come nearest: the arc's point nearest the line."""
    if {A.kind, B.kind} != {"line", "arc"}:
        return None
    L, C = (A, B) if A.kind == "line" else (B, A)
    foot = L.foot(C.p)
    return C.foot(foot) if np.linalg.norm(foot - C.p) > 0 else None


# --------------------------------------------------------------------------- the result
@dataclass
class Piece:
    """One piece of a fitted line (module docstring).

    ``kind``: ``"line"``, ``"arc"``, ``"circle"``, ``"measured"`` (kept as measured) or
    ``"not_measured"`` (over filled faces). ``first`` and ``last`` are the indices of its first and
    last point in the section line's points (on a closed line it may run past the end and on from 0);
    ``n_points`` counts them. ``start`` and ``end`` are where it is drawn from and to (2D, mm).
    Measured and not-measured pieces carry ``points``, the polyline to draw: their own points, with
    the join to a fitted neighbour added at an end where it is not one of them. ``closed``: the piece
    is a whole closed line (a circle, or one closed polyline).
    """

    kind: str
    first: int
    last: int
    n_points: int
    start: np.ndarray
    end: np.ndarray
    closed: bool = False
    points: np.ndarray | None = None
    max_mm: float | None = None
    rms_mm: float | None = None
    center: np.ndarray | None = None
    radius_mm: float | None = None
    start_deg: float | None = None
    end_deg: float | None = None
    span_deg: float | None = None
    ccw: bool | None = None
    radius_gain: float | None = None
    radius_change_mm: float | None = None
    radius_uncertain: bool = False
    note: str = ""

    def indices(self, n: int, closed: bool) -> np.ndarray:
        """The indices of the piece's points in a line of ``n`` points, in order."""
        if self.closed:
            return (self.first + np.arange(n)) % n
        if not closed:
            return np.arange(self.first, self.last + 1)
        return (self.first + np.arange((self.last - self.first) % n + 1)) % n

    def to_dict(self) -> dict:
        d = {"kind": self.kind, "first": int(self.first), "last": int(self.last), "n_points": int(self.n_points),
             "closed": bool(self.closed), "start": _plain(self.start), "end": _plain(self.end),
             "max_mm": None if self.max_mm is None else float(self.max_mm),
             "rms_mm": None if self.rms_mm is None else float(self.rms_mm)}
        if self.kind == "line":
            d["length_mm"] = float(np.linalg.norm(self.end - self.start))
        elif self.kind in ("arc", "circle"):
            d.update({"center": [float(x) for x in self.center], "radius_mm": float(self.radius_mm),
                      "start_deg": float(self.start_deg), "end_deg": float(self.end_deg),
                      "span_deg": float(self.span_deg), "ccw": bool(self.ccw),
                      "radius_gain": float(self.radius_gain), "radius_change_mm": float(self.radius_change_mm),
                      "radius_uncertain": bool(self.radius_uncertain),
                      "note": self.note})
        else:
            d["points"] = [_plain(q) for q in np.asarray(self.points, dtype=np.float64).reshape(-1, 2)]
        return d


def _plain(q) -> list:
    """A point as JSON numbers; a coordinate that is not a finite number (bad input kept as it is) as null."""
    return [float(x) if math.isfinite(float(x)) else None for x in q]


@dataclass
class FittedLine:
    """One section line as pieces, in the line's order; the tolerance used and where it came from."""

    closed: bool
    n_points: int
    tolerance_mm: float
    tolerance_source: str  # "given", "sigma", "estimated" or "default"
    tolerance_text: str
    pieces: list[Piece]
    detail_mm: float = 0.0  # steps, ribs and grooves this high or more never hide inside a fitted line or arc ...
    detail_width_mm: float = 0.0  # ... when this wide or more (0, 0: nothing promised)
    spacing_mm: float = 0.0  # the median distance between the line's neighbouring points

    def to_dict(self) -> dict:
        return {"closed": bool(self.closed), "n_points": int(self.n_points), "tolerance_mm": float(self.tolerance_mm),
                "tolerance_source": self.tolerance_source, "tolerance_text": self.tolerance_text,
                "detail_mm": float(self.detail_mm), "detail_width_mm": float(self.detail_width_mm),
                "spacing_mm": float(self.spacing_mm), "pieces": [p.to_dict() for p in self.pieces]}


_KINDS = ("line", "arc", "circle", "measured", "not_measured")


@dataclass
class FittedSection:
    """A section's lines as pieces (:func:`fit_section`), the lines in the section's order."""

    plane: SectionPlane
    lines: list[FittedLine]

    @property
    def counts(self) -> dict:
        c = {k: 0 for k in _KINDS}
        c["uncertain_arcs"] = 0
        for fl in self.lines:
            for p in fl.pieces:
                c[p.kind] += 1
                c["uncertain_arcs"] += int(p.radius_uncertain)
        return c

    def to_dict(self) -> dict:
        """A plain JSON object (no NaN): the plane, each line's pieces, the counts."""
        return {"format_version": FORMAT_VERSION, "units": "mm", "plane": self.plane.to_dict(),
                "drawing": "2D in the plane's own axes (u right, v up); (x, y) is plane.point + x*u + y*v in 3D",
                "lines": [fl.to_dict() for fl in self.lines], "counts": self.counts,
                "n_points": int(sum(fl.n_points for fl in self.lines))}


# --------------------------------------------------------------------------- tolerance
def _given_tolerance(given) -> float:
    try:
        t = float(given)
    except (TypeError, ValueError):
        t = float("nan")
    if not (math.isfinite(t) and TOL_GIVEN_MIN_MM <= t <= TOL_GIVEN_MAX_MM):
        raise ValueError(f"the tolerance must be a number of mm from {TOL_GIVEN_MIN_MM:g} to {TOL_GIVEN_MAX_MM:g}, "
                         f"got {given!r}")
    return t


def _tolerance(line: SectionLine, given) -> tuple[float, str, str]:
    if given is not None:
        t = _given_tolerance(given)
        return t, "given", f"{t:g} mm, as given"
    vals = np.zeros(0)
    if line.sigma is not None:
        n = len(line.points)
        f = np.asarray(line.filled, dtype=bool)
        on = np.zeros(n, dtype=bool)
        k = np.flatnonzero(~f)
        on[k] = True
        on[(k + 1) % n] = True
        vals = np.asarray(line.sigma, dtype=np.float64)[on]
        vals = vals[np.isfinite(vals) & (vals > 0)]
    if len(vals) == 0:
        est = _noise_estimate(np.asarray(line.points, dtype=np.float64), bool(line.closed),
                              np.asarray(line.filled, dtype=bool))
        raw = TOL_SIGMA_FACTOR * est if est is not None else 0.0
        if raw <= TOL_FLOOR_MM:
            more = "" if est is None else f" (the noise estimated from its own scatter, {est:.2g} mm, is below it)"
            return TOL_FLOOR_MM, "default", (f"{TOL_FLOOR_MM:g} mm: the scan gives no sigma for this line, so the "
                                             f"default{more}")
        t = min(raw, TOL_EST_CAP_MM)
        text = (f"{t:.3g} mm: the scan gives no sigma for this line, so {TOL_SIGMA_FACTOR:g} x the noise estimated "
                f"from the scatter of its own points ({est:.3g} mm)")
        if raw > TOL_EST_CAP_MM:
            text += f", held at the cap of {TOL_EST_CAP_MM:g} mm for an estimate"
        sp = _spacing(np.asarray(line.points, dtype=np.float64))
        text += (f". The cut's own point-to-point scatter was taken as noise, so a fine regular profile (a thread, "
                 f"knurling) with a pitch finer than about {4.0 * sp:.2g} mm may be smoothed; the measured cut is "
                 f"in the file")
        return t, "estimated", text
    med = float(np.median(vals))
    raw = TOL_SIGMA_FACTOR * med
    t = min(max(raw, TOL_FLOOR_MM), TOL_CAP_MM)
    text = f"{t:.3g} mm: {TOL_SIGMA_FACTOR:g} x the median sigma ({med:.3g} mm) of this line's measured points"
    if raw < TOL_FLOOR_MM:
        text += f", raised to the floor of {TOL_FLOOR_MM:g} mm"
    elif raw > TOL_CAP_MM:
        text += f", held at the cap of {TOL_CAP_MM:g} mm"
    return t, "sigma", text


def _spacing(P: np.ndarray) -> float:
    """The median distance between neighbouring points of a line (mm), 0 for fewer than two."""
    if len(P) < 2:
        return 0.0
    d = np.hypot(*np.diff(P, axis=0).T)
    d = d[np.isfinite(d)]
    return float(np.median(d)) if len(d) else 0.0


def _promise(sn: float, sp: float) -> tuple[float, float]:
    """The height and width (mm) of the detail never smoothed over at noise ``sn`` and point spacing
    ``sp``, from :data:`DETAIL_TABLE`; (0, 0) where nothing is promised."""
    for noise, lo, hi, height, width in DETAIL_TABLE:
        if sn <= noise + 1e-12:
            return (height, width) if lo - 1e-12 <= sp <= hi + 1e-12 else (0.0, 0.0)
    return 0.0, 0.0


def _noise_estimate(P: np.ndarray, closed: bool, filled: np.ndarray) -> float | None:
    """The noise (mm, one sigma) of a line from its own points: the robust spread (1.4826 x median
    absolute value) of each measured point's offset across the line from its two neighbours
    (``P[i-1] - 2 P[i] + P[i+1]`` across the chord ``P[i-1] -> P[i+1]``), which for independent
    noise of sigma has a spread of sqrt(6) sigma; a corner or a bend moves only a few of them. None
    with fewer than :data:`ESTIMATE_MIN_POINTS` such points."""
    n = len(P)
    if n < 3 or not np.isfinite(P).all():
        return None
    if closed:
        A, B, C = np.roll(P, 1, axis=0), P, np.roll(P, -1, axis=0)
        ok = ~(np.roll(filled, 1) | filled) if len(filled) == n else np.ones(n, bool)
    else:
        A, B, C = P[:-2], P[1:-1], P[2:]
        ok = ~(filled[:-1] | filled[1:]) if len(filled) == n - 1 else np.ones(n - 2, bool)
    ch = C - A
    ln = np.hypot(ch[:, 0], ch[:, 1])
    ok &= ln > 0
    if int(ok.sum()) < ESTIMATE_MIN_POINTS:
        return None
    d2 = (A + C - 2.0 * B)[ok]
    u = ch[ok] / ln[ok, None]
    off = d2[:, 1] * u[:, 0] - d2[:, 0] * u[:, 1]
    return float(1.4826 * np.median(np.abs(off)) / math.sqrt(6.0))


# --------------------------------------------------------------------------- one line
def _corners(P: np.ndarray, closed: bool, s: float) -> np.ndarray:
    """Indices of the corners of a line (module docstring, step 2), sorted."""
    n = len(P)
    if n < 3:
        return np.zeros(0, dtype=np.int64)
    if closed:
        X = np.vstack([P, P, P])
        idx = np.arange(n, 2 * n)
    else:
        X = P
        idx = np.arange(1, n - 1)
    S = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(X, axis=0).T))])
    if closed and S[n] < 4.0 * s:
        return np.zeros(0, dtype=np.int64)
    b = np.minimum(np.searchsorted(S, S[idx] - s, side="right") - 1, idx - 1).clip(0)
    f = np.maximum(np.searchsorted(S, S[idx] + s, side="left"), idx + 1).clip(max=len(X) - 1)
    A, B = X[idx] - X[b], X[f] - X[idx]
    cross = A[:, 0] * B[:, 1] - A[:, 1] * B[:, 0]
    turn = np.degrees(np.arctan2(np.abs(cross), (A * B).sum(axis=1)))
    cand = turn >= CORNER_DEG
    if not closed:  # near an open line's ends there is not path enough to tell a corner from noise
        cand &= (S[idx] >= s) & (S[-1] - S[idx] >= s)
    left = cross > 0  # a turn to the left; the two corners of a small step or rib turn opposite ways
    if not cand.any():
        return np.zeros(0, dtype=np.int64)
    e = np.diff(np.concatenate([[0], cand.astype(np.int8), [0]]))
    runs = [np.arange(a, z) for a, z in zip(np.flatnonzero(e == 1), np.flatnonzero(e == -1))]
    m = len(cand)
    if closed and len(runs) > 1 and runs[0][0] == 0 and runs[-1][-1] == m - 1:
        runs[0] = np.concatenate([runs.pop(), runs[0]])
    split = []  # a run of corner points is one corner unless two of its neighbours lie far apart (a
    for r in runs:  # coarse outline: every point a corner) or turn opposite ways (a small step)
        Xr = X[idx[r]]
        cut = (np.hypot(*np.diff(Xr, axis=0).T) > 2.0 * s) | (left[r[1:]] != left[r[:-1]])
        split += np.split(r, np.flatnonzero(cut) + 1)
    runs = split
    best = sorted((r[np.argmax(turn[r])] for r in runs), key=lambda q: -turn[q])
    keep = {True: [], False: []}  # path positions of the corners kept, sorted, by the way they turn
    out: list[int] = []
    loop = S[2 * n] - S[n] if closed else math.inf
    for q in best:  # a corner within 2 s of path of a sharper one turning the same way is the same
        x = float(S[idx[q]])  # corner (noise split it); one turning the other way is not
        def far(kp: list[float]) -> bool:
            k = bisect.bisect_left(kp, x)
            near = [kp[w] for w in (k - 1, k) if 0 <= w < len(kp)]
            if closed and kp:
                near += [kp[0], kp[-1]]
            return all(min(abs(x - y), loop - abs(x - y)) >= 2.0 * s for y in near)

        kp = keep[bool(left[q])]
        if far(kp) and (turn[q] >= PAIR_CORNER_DEG or far(keep[not left[q]])):
            k = bisect.bisect_left(kp, x)
            kp.insert(k, x)
            out.append(_place_corner(X, S, int(idx[q]), s) - (n if closed else 0))
    return np.unique(np.asarray(out, dtype=np.int64))


def _sse_line(W: np.ndarray) -> float:
    """The sum of squared distances of ``W`` to its total-least-squares line."""
    if len(W) < 3:
        return 0.0
    D = W - W.mean(axis=0)
    sxx, syy, sxy = float(D[:, 0] @ D[:, 0]), float(D[:, 1] @ D[:, 1]), float(D[:, 0] @ D[:, 1])
    return 0.5 * (sxx + syy) - math.sqrt(0.25 * (sxx - syy) ** 2 + sxy * sxy)


def _place_corner(X: np.ndarray, S: np.ndarray, p: int, s: float) -> int:
    """Move a corner found at path scale ``s`` (to within ``s`` of path) to where two lines, one
    each side, fit the points within 3 s of path best."""
    lo = int(np.searchsorted(S, S[p] - s, side="left"))
    hi = int(np.searchsorted(S, S[p] + s, side="right")) - 1
    a = int(np.searchsorted(S, S[p] - 3.0 * s, side="left"))  # one window for every place tried
    b = int(np.searchsorted(S, S[p] + 3.0 * s, side="right"))
    best, where = math.inf, p
    for c in range(max(lo, a + 1, 1), min(hi, b - 2, len(X) - 2) + 1):
        e = _sse_line(X[a : c + 1]) + _sse_line(X[c:b])
        if e < best:
            best, where = e, c
    here = _sse_line(X[a : p + 1]) + _sse_line(X[p:b])
    return where if best < 0.5 * here else p  # only where two lines fit clearly better there


def _segment(Q: np.ndarray, lo: int, hi: int, tol: float) -> list[list]:
    """Pieces ``[kind, a, b, shape]`` of the corner-free measured stretch ``Q[lo..hi]`` (step 3)."""
    lf = lambda X: _line_fit(X, tol)  # noqa: E731
    af = lambda X: _arc_fit(X, tol, probe=True)  # noqa: E731
    out: list[list] = []
    i, ms = lo, None
    while i < hi:
        jl, sl = _grow(Q, i, hi, lf, MIN_LINE_POINTS)
        ja, sa = _grow(Q, i, hi, af, MIN_ARC_POINTS)
        nl = jl - i + 1 if jl >= 0 else 0
        na = ja - i + 1 if ja >= 0 else 0
        if na and na >= _GROW * nl + 2:
            pick = ["arc", i, ja, sa]
        elif nl:
            pick = ["line", i, jl, sl]
        else:
            pick = None
        if pick is None:
            if ms is None:
                ms = i
            i += 1
            continue
        if ms is not None:
            out.append(["measured", ms, i, None])
            ms = None
        out.append(pick)
        i = pick[2]
    if ms is not None:
        out.append(["measured", ms, hi, None])
    # neighbours that one shape holds together
    merged = [out[0]]
    for p in out[1:]:
        q = merged[-1]
        if p[0] == q[0] and p[0] in ("line", "arc"):
            sh = (_line_fit if p[0] == "line" else _arc_fit)(Q[q[1] : p[2] + 1], tol)
            if sh is not None:
                merged[-1] = [q[0], q[1], p[2], sh]
                continue
        merged.append(p)
    return merged


def _cut_line(Q: np.ndarray, fseg: np.ndarray, corners: set, tol: float) -> list[list]:
    """The pieces of the whole line ``Q`` (a closed line's last point repeats its first)."""
    nseg = len(fseg)
    change = np.flatnonzero(fseg[1:] != fseg[:-1]) + 1
    bounds = np.concatenate([[0], change, [nseg]])
    out: list[list] = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        a, b = int(a), int(b)
        if fseg[a]:
            out.append(["not_measured", a, b, None])
            continue
        cuts = [a]
        for c in sorted(corners):  # corners 3 points apart or less are one (noise, or a riser
            if a < c < b and (c - cuts[-1] > MIN_LINE_POINTS or float(np.hypot(*(Q[c] - Q[cuts[-1]]))) > 4.0 * tol):
                cuts.append(c)  # with no point on it); a long two-point side keeps both
        cuts.append(b)
        for x, y in zip(cuts[:-1], cuts[1:]):
            # two points alone between corners or the line's ends: a side of a coarse outline
            if (y - x == 1 and (x in corners or x == 0) and (y in corners or y == nseg)
                    and float(np.hypot(*(Q[y] - Q[x]))) > 4.0 * tol):  # longer than the corner scale (2 x 2 tol)
                sh = _line_fit(Q[x : y + 1], tol)
                if sh is not None:
                    out.append(["line", x, y, sh])
                    continue
            out += _segment(Q, x, y, tol)
    return out


class _Seq:
    """A line's points counted from ``rot``: ``at(s)`` is point ``(rot + s) mod n``. On a closed
    line ``s`` may run from ``-n`` to ``2n`` (round the line again), so pieces can cross the start."""

    def __init__(self, P: np.ndarray, rot: int, closed: bool) -> None:
        self.n, self.rot = len(P), int(rot)
        self.off = self.n if closed else 0
        self.X = P[(rot + np.arange(-self.n, 2 * self.n + 1)) % self.n] if closed else P
        self.last = self.n if closed else self.n - 1  # the last count of a first pass along the line

    def pts(self, a: int, b: int) -> np.ndarray:
        return self.X[a + self.off : b + self.off + 1]

    def at(self, s: int) -> np.ndarray:
        return self.X[s + self.off]

    def index(self, s: int) -> int:
        return (self.rot + int(s)) % self.n


def _need(sh) -> int:
    return 1 if sh is None else MIN_LINE_POINTS if sh.kind == "line" else MIN_ARC_POINTS


def _shape_like(W: np.ndarray, sh: _Shape, tol: float) -> bool:
    """The points ``W`` lie on the shape as noise does (:func:`_noise_like`), not as a shape does."""
    if sh.kind == "line":
        D = W - sh.p
        return _noise_like(D[:, 1] * sh.d[0] - D[:, 0] * sh.d[1], tol / TOL_SIGMA_FACTOR, D @ sh.d)
    V = W - sh.p
    return _noise_like(np.hypot(V[:, 0], V[:, 1]) - sh.r, tol / TOL_SIGMA_FACTOR, _angles(W, sh.p) * sh.r)


def _dist2(W: np.ndarray, sh: _Shape) -> np.ndarray:
    """Squared distance of points to a line or to an arc's circle."""
    if sh.kind == "line":
        D = W - sh.p
        r = D[:, 1] * sh.d[0] - D[:, 0] * sh.d[1]
        return r * r
    r = np.hypot(*(W - sh.p).T) - sh.r
    return r * r


def _refine(seq: _Seq, core: list[list], closed: bool, tol: float, passes: int = 2) -> None:
    """Move the point two fitted neighbours share to where their total squared distance is least,
    and fit both again (a line that ran a little into a fillet gives those points back to the arc,
    so the arc's radius is not pulled by them)."""
    k = len(core)
    for _ in range(passes):
        for i in range(k if closed else k - 1):
            j = (i + 1) % k
            A, B = core[i], core[j]
            if A[3] is None or B[3] is None or i == j:
                continue
            shift = A[2] - B[1]  # 0, or n where a closed line wraps
            lo, hi = A[1] + _need(A[3]) - 1, B[2] + shift - _need(B[3]) + 1
            if lo > hi:
                continue
            W = seq.pts(A[1], B[2] + shift)
            cA = np.cumsum(_dist2(W, A[3]))
            cB = np.cumsum(_dist2(W, B[3])[::-1])[::-1]
            r0, r1 = lo - A[1], hi - A[1]
            s = A[1] + r0 + int(np.argmin(cA[r0 : r1 + 1] + cB[r0 : r1 + 1]))
            if s == A[2]:
                continue
            fa = (_line_fit if A[0] == "line" else _arc_fit)(seq.pts(A[1], s), tol)
            fb = (_line_fit if B[0] == "line" else _arc_fit)(seq.pts(s, B[2] + shift), tol)
            if fa is not None and fb is not None:
                core[i] = [A[0], A[1], s, fa]
                core[j] = [B[0], s - shift, B[2], fb]


def _merge_same(seq: _Seq, core: list[list], closed: bool, tol: float) -> bool:
    """Join neighbouring lines (arcs) that one line (arc) holds together; True when any were."""
    done = False
    i = 0
    while len(core) > 1 and i < (len(core) if closed else len(core) - 1):
        j = (i + 1) % len(core)
        A, B = core[i], core[j]
        # a run of the same kind after A (not across a closed line's start): the most of it that one
        # shape holds, found by doubling then halving, so a long run is not fitted again and again
        e = i
        while e + 1 < len(core) and core[e + 1][0] == A[0]:
            e += 1
        if A[0] in ("line", "arc") and e - i >= 2:
            fit = _line_fit if A[0] == "line" else _arc_fit
            good, best, step = i, None, 1
            bad = e + 1
            while i + step <= e:
                sh = fit(seq.pts(A[1], core[i + step][2]), tol)
                if sh is None:
                    bad = i + step
                    break
                good, best, step = i + step, sh, step * 2
            if bad == e + 1 and good < e:
                sh = fit(seq.pts(A[1], core[e][2]), tol)
                if sh is None:
                    bad = e
                else:
                    good, best = e, sh
            while bad - good > 1:
                mid = (good + bad) // 2
                sh = fit(seq.pts(A[1], core[mid][2]), tol)
                if sh is None:
                    bad = mid
                else:
                    good, best = mid, sh
            if good > i:
                core[i] = [A[0], A[1], core[good][2], best]
                del core[i + 1 : good + 1]
                done = True
                i += 1
                continue
        if A[0] == B[0] and A[0] in ("line", "arc") and i != j:
            shift = A[2] - B[1]
            sh = (_line_fit if A[0] == "line" else _arc_fit)(seq.pts(A[1], B[2] + shift), tol)
            if sh is not None:
                if j == 0:  # across the start of a closed line: the joined piece keeps B's place
                    core[0] = [A[0], A[1] - shift, B[2], sh]
                    core.pop(i)
                else:
                    core[i] = [A[0], A[1], B[2] + shift, sh]
                    core.pop(j)
                done = True
                continue
        l = i + 2
        if (B[0] == "measured" and B[2] - B[1] <= 2 and A[0] in ("line", "arc") and l < len(core)
                and core[l][0] == A[0]):  # two of a kind with a point or two between them (noise corners)
            C = core[l]
            sh = (_line_fit if A[0] == "line" else _arc_fit)(seq.pts(A[1], C[2]), tol)
            if sh is not None:
                core[i] = [A[0], A[1], C[2], sh]
                del core[i + 1 : l + 1]
                done = True
                continue
        i += 1
    return done


def _absorb(seq: _Seq, core: list[list], closed: bool, tol: float) -> bool:
    """Give a fitted piece to a bigger fitted neighbour of the other kind when that neighbour's shape
    holds both (a few points of an arc taken as a line where the greedy search ran out of points);
    True when any was given. Measured pieces are never given away. One sweep along the pieces (an
    open line's ends have one neighbour each: it never wraps round)."""
    done = False
    i = 0
    while len(core) > 1 and i < len(core):
        k = len(core)
        P = core[i]
        moved = False
        if P[3] is not None:
            size = P[2] - P[1]
            for j in (i + 1, i - 1):
                if closed:
                    j %= k
                elif not 0 <= j < k:
                    continue
                if j == i:
                    continue
                N = core[j]
                if N[3] is None or N[0] == P[0] or N[2] - N[1] <= size:
                    continue
                fit = _line_fit if N[0] == "line" else _arc_fit
                if j == (i + 1) % k:  # P then N
                    shift = P[2] - N[1]
                    sh = fit(seq.pts(P[1], N[2] + shift), tol)
                    new = [N[0], P[1] - shift, N[2], sh] if j == 0 else [N[0], P[1], N[2] + shift, sh]
                    keep = j
                else:  # N then P
                    shift = N[2] - P[1]
                    sh = fit(seq.pts(N[1], P[2] + shift), tol)
                    new = [N[0], N[1] - shift, P[2], sh] if i == 0 else [N[0], N[1], P[2] + shift, sh]
                    keep = i if i == 0 else j
                if sh is None:
                    continue
                gone = i if keep != i else j
                core[keep] = new
                core.pop(gone)
                done = moved = True
                i = max(min(keep - (keep > gone), len(core) - 1) - 1, 0)  # look again from just before it
                break
        if not moved:
            i += 1
    return done


def _dissolve(seq: _Seq, core: list[list], closed: bool, tol: float) -> bool:
    """Share out a fitted piece between its two bigger fitted neighbours where each one's shape,
    carried on, holds its side of it (a short slanted line across a small step, or across a rib's
    side, is the two levels meeting); the split is where the total squared distance is least. True
    when any was."""
    done = False
    i = 0
    while len(core) >= 3 and i < len(core):
        k = len(core)
        h, j = i - 1, i + 1
        if closed:
            h, j = h % k, j % k
        if not closed and (h < 0 or j >= k):
            i += 1
            continue
        A, P, B = core[h], core[i], core[j]
        size = P[2] - P[1]
        if (P[3] is None or A[3] is None or B[3] is None or len({h, i, j}) < 3
                or A[2] - A[1] <= size or B[2] - B[1] <= size):
            i += 1
            continue
        sa, sb = A[2] - P[1], P[2] - B[1]  # 0, or n where a closed line wraps
        a0, p0, p1, b1 = A[1] - sa, P[1], P[2], B[2] + sb  # counted along P
        W = seq.pts(p0, p1)
        cA = np.concatenate([[0.0], np.cumsum(_dist2(W, A[3]))])
        cB = np.concatenate([np.cumsum(_dist2(W, B[3])[::-1])[::-1], [0.0]])
        cost = cA[:-1] + cB[1:]  # A takes p0..x, B takes x..p1; the point x they share counts for neither
        fa = fb = None
        for q in np.argsort(cost, kind="stable")[:3]:
            x = p0 + int(q)
            fa = (_line_fit if A[0] == "line" else _arc_fit)(seq.pts(a0, x), tol)
            fb = (_line_fit if B[0] == "line" else _arc_fit)(seq.pts(x, b1), tol) if fa is not None else None
            if fb is not None:
                break
        if fb is not None:
            core[h] = [A[0], A[1], x + sa, fa]
            core[j] = [B[0], x - sb, B[2], fb]
            core.pop(i)
            done = True
            i = max(i - 2, 0)
            continue
        i += 1
    return done


def _merge_measured(core: list[list]) -> list[list]:
    out: list[list] = []
    for p in core:
        if out and p[0] == "measured" and out[-1][0] == "measured":
            out[-1] = ["measured", out[-1][1], p[2], None]
        else:
            out.append(list(p))
    return out


def _free_form(seq: _Seq, core: list[list], corners: set, closed: bool) -> None:
    """Keep as measured (step 4): runs of FREE_FORM_ARCS or more arcs meeting without a corner; and
    runs of fitted pieces meeting without a corner (lines between arcs too) holding FREE_FORM_ARCS
    or more arcs of radii more than FREE_FORM_RADII apart (a curve that changes its bend all along,
    not a rounded outline of equal fillets)."""
    k = len(core)
    if k == 0:
        return

    def turn(i: int) -> float | None:  # the turn at the join after piece i, None at a corner
        A, B = core[i], core[(i + 1) % k]
        if A[3] is None or B[3] is None or A[2] in corners:
            return None
        m = seq.at(A[2])
        ta, tb = A[3].tangent(m), B[3].tangent(m)
        return math.degrees(math.atan2(abs(ta[0] * tb[1] - ta[1] * tb[0]), float(ta @ tb)))

    nj = k if closed else k - 1
    turns = [turn(i) for i in range(nj)]
    smooth = [turns[i] is not None and turns[i] < ARC_BREAK_DEG for i in range(nj)]

    def runs_of(ok) -> list[list[int]]:  # maximal runs of pieces joined where ok[i] (join after i)
        if closed and all(ok):
            return [list(range(k))]
        start = next(i + 1 for i in range(nj) if not ok[i]) if closed else 0
        out, run = [], []
        for q in range(k):
            i = (start + q) % k
            if run and ok[run[-1] % nj] and run[-1] < nj:
                run.append(i)
                continue
            out.append(run)
            run = [i]
        out.append(run)
        return [r for r in out if r]

    free = set()
    arc_joins = [smooth[i] and core[i][0] == "arc" and core[(i + 1) % k][0] == "arc" for i in range(nj)]
    for run in runs_of(arc_joins):
        if len(run) >= FREE_FORM_ARCS and all(core[i][0] == "arc" for i in run):
            free.update(run)
    for run in runs_of(smooth):
        radii = [core[i][3].r for i in run if core[i][0] == "arc"]
        if len(radii) >= FREE_FORM_ARCS and max(radii) > FREE_FORM_RADII * min(radii):
            free.update(run)
    for i in range(k):  # a line between two free-form runs, met without a corner, is part of the curve
        if core[i][0] == "line" and (closed or 0 < i < k - 1):
            h, j = (i - 1) % k, (i + 1) % k
            th, ti = turns[h], turns[i % nj]
            if h in free and j in free and th is not None and ti is not None and max(th, ti) < CORNER_DEG:
                free.add(i)
    for i in free:
        core[i][0], core[i][3] = "measured", None


def _short(seq: _Seq, core: list[list], corners: set, closed: bool, tol: float) -> None:
    """Keep as measured a line (arc) of fewer than :data:`MIN_FIT_POINTS` (:data:`MIN_FIT_ARC_POINTS`) points: too few for its
    noise test to tell it from a small step, rib or groove it may run across (a short slanted line
    over a rib's side). Not a side of a coarse outline: a line from corner (or line end) to corner
    (or line end), longer than twice the corner scale (8 x tolerance)."""
    for P in core:
        if P[3] is None or P[2] - P[1] + 1 >= (MIN_FIT_POINTS if P[0] == "line" else MIN_FIT_ARC_POINTS):
            continue
        ends = (P[1] in corners or (not closed and P[1] == 0)) and (P[2] in corners or (not closed and P[2] == seq.last))
        if P[0] == "line" and ends and float(np.hypot(*(seq.at(P[2]) - seq.at(P[1])))) > 8.0 * tol:
            continue
        P[0], P[3] = "measured", None


def _near(X: np.ndarray, W: np.ndarray, tol: float) -> bool:
    """``X`` lies within ``tol`` of one of the points ``W``."""
    return float(np.hypot(*(W - X).T).min()) <= tol


def arc_distance(Q, center, radius: float, start, end, ccw: bool) -> np.ndarray:
    """Distance (mm) of points ``Q`` (k,2) to the arc of ``center`` and ``radius`` drawn from
    ``start`` to ``end`` (counter-clockwise when ``ccw``): to its circle where a point lies within
    the arc's sweep, else to the nearer end."""
    Q = np.asarray(Q, dtype=np.float64).reshape(-1, 2)
    c = np.asarray(center, dtype=np.float64)
    s, e = np.asarray(start, dtype=np.float64), np.asarray(end, dtype=np.float64)
    a0 = math.atan2(s[1] - c[1], s[0] - c[0])
    sg = 1.0 if ccw else -1.0
    span = (sg * (math.atan2(e[1] - c[1], e[0] - c[0]) - a0)) % (2.0 * math.pi)
    V = Q - c
    rho = np.hypot(V[:, 0], V[:, 1])
    rel = (sg * (np.arctan2(V[:, 1], V[:, 0]) - a0)) % (2.0 * math.pi)
    ends = np.minimum(np.hypot(*(Q - s).T), np.hypot(*(Q - e).T))
    return np.where(rel <= span, np.abs(rho - radius), ends)


def _arc_numbers(p: Piece, sh: _Shape, tol: float) -> None:
    """Fill an arc piece's angles, span and radius numbers from its drawn ends."""
    c, R = sh.p, sh.r
    a0 = math.atan2(p.start[1] - c[1], p.start[0] - c[0])
    a1 = math.atan2(p.end[1] - c[1], p.end[0] - c[0])
    span = ((a1 - a0) if sh.ccw else (a0 - a1)) % (2.0 * math.pi)
    p.center, p.radius_mm, p.ccw = c.copy(), float(R), bool(sh.ccw)
    p.start_deg, p.end_deg = math.degrees(a0) % 360.0, math.degrees(a1) % 360.0
    p.span_deg = math.degrees(span)
    half = span / 2.0
    chord = 2.0 * R * math.sin(half)
    sag = R * (1.0 - math.cos(half))
    gain = min(abs(0.5 - chord * chord / (8.0 * sag * sag)), 1e9) if sag > 0 else 1e9
    one = tol / TOL_SIGMA_FACTOR  # the error of one sigma the tolerance stands for
    p.radius_gain = float(gain)
    p.radius_change_mm = float(gain * one)
    if gain > SHORT_ARC_GAIN:
        p.radius_uncertain = True
        p.note = (f"This arc spans only {p.span_deg:.0f} degrees: an error in its middle is magnified {gain:.0f} times "
                  f"in its radius ({gain * one:.2g} mm for {one:.2g} mm), so its radius ({R:.4g} mm) is uncertain.")
    elif sag < BULGE_SIGMAS * one:
        p.radius_uncertain = True
        p.note = (f"This arc bulges only {sag:.2g} mm from its chord, {sag / one:.1f} times the noise ({one:.2g} mm), so "
                  f"its radius ({R:.4g} mm) is uncertain.")


def _assemble(seq: _Seq, core: list[list], closed: bool, tol: float) -> tuple[list, list]:
    """Joins, links and the drawn pieces (steps 5 and 6): ``(pieces, indices of core pieces that fail)``.

    Piece ``i`` holds the points ``lo[i]..hi[i]`` counted from ``rot`` (on a closed line the count
    runs on past the end, so ``hi[-1] = lo[0] + n``). Where two fitted pieces meet at a crossing, the
    point they share moves to the measured point nearest that crossing, so each holds the points on
    its side of the join (a line running a little into a fillet gives those points to the arc).
    """
    k = len(core)
    pts, at, need = seq.pts, seq.at, _need
    lo, hi = [int(p[1]) for p in core], [int(p[2]) for p in core]
    shapes = [p[3] for p in core]
    starts: list[np.ndarray | None] = [None] * k
    ends: list[np.ndarray | None] = [None] * k
    links: dict[int, list[np.ndarray]] = {}  # after core piece i
    for i in range(k if closed else k - 1):
        j = (i + 1) % k
        b = hi[i]
        m = at(b).copy()
        sa, sb = shapes[i], shapes[j]
        if sa is not None and sb is not None:
            wl, wh = max(lo[i], b - _JOIN_WINDOW), min(b + hi[j] - lo[j], b + _JOIN_WINDOW)
            W = pts(wl, wh)
            X = None
            cand = sorted(_intersections(sa, sb), key=lambda x: float(np.hypot(*(x - m))))
            if cand and _near(cand[0], W, tol):
                X = cand[0]
            if X is None:
                t = _touch(sa, sb)
                if t is not None:
                    line = sa if sa.kind == "line" else sb
                    if float(np.hypot(*(line.foot(t) - t))) <= tol and _near(t, W, tol):
                        X = t
            if X is not None:
                s_lo, s_hi = max(wl, lo[i] + need(sa) - 1), min(wh, b + hi[j] - lo[j] - need(sb) + 1)
                if s_lo <= s_hi:
                    nb = s_lo + int(np.argmin(np.hypot(*(pts(s_lo, s_hi) - X).T)))
                    # the points that change piece must lie nearer their new piece's shape than their
                    # old one's, and the points either side must still look like noise
                    Wm = pts(min(nb, b), max(nb, b))
                    gain = float((_dist2(Wm, sa) - _dist2(Wm, sb)).sum()) * (1.0 if nb < b else -1.0)
                    if (abs(nb - b) <= 1 or gain >= -(abs(nb - b) + 3.0) * (tol / TOL_SIGMA_FACTOR) ** 2) and _shape_like(pts(lo[i], nb), sa, tol) \
                            and _shape_like(pts(nb, b + hi[j] - lo[j]), sb, tol):
                        hi[i] = nb
                        lo[j] += nb - b
                    else:
                        X = None  # no: join them by a link at their shared point instead
            if X is not None:
                ends[i], starts[j] = X, X
            else:
                ea, sbp = sa.foot(m), sb.foot(m)
                ends[i], starts[j] = ea, sbp
                links[i] = [ea, m, sbp]
        elif sa is not None:
            ends[i] = starts[j] = sa.foot(m)
        elif sb is not None:
            ends[i] = starts[j] = sb.foot(m)
        else:
            ends[i] = starts[j] = m
    if not closed:
        starts[0] = shapes[0].foot(at(lo[0])) if shapes[0] is not None else at(lo[0]).copy()
        ends[-1] = shapes[-1].foot(at(hi[-1])) if shapes[-1] is not None else at(hi[-1]).copy()

    pieces: list[Piece] = []
    failed: list[int] = []
    for i, (kind, _, _, sh) in enumerate(core):
        a, b = lo[i], hi[i]
        Pq = pts(a, b)
        st, en = np.asarray(starts[i], float), np.asarray(ends[i], float)
        p = Piece(kind=kind, first=seq.index(a), last=seq.index(b), n_points=b - a + 1, start=st, end=en)
        if sh is None:
            parts = [Pq]
            if not np.array_equal(st, Pq[0]):
                parts.insert(0, st[None])
            if not np.array_equal(en, Pq[-1]):
                parts.append(en[None])
            p.points = np.vstack(parts)
        elif b - a + 1 < (2 if kind == "line" else need(sh)) or np.array_equal(st, en):
            failed.append(i)
            continue
        elif kind == "line":
            dv = en - st
            t = np.clip((Pq - st) @ dv / float(dv @ dv), 0.0, 1.0)
            dist = np.hypot(*(Pq - (st + t[:, None] * dv)).T)
            p.max_mm, p.rms_mm = float(dist.max()), float(np.sqrt(np.mean(dist * dist)))
            if p.max_mm > tol or not _shape_like(Pq, sh, tol):
                failed.append(i)
                continue
        else:
            dist = arc_distance(Pq, sh.p, sh.r, st, en, sh.ccw)
            p.max_mm, p.rms_mm = float(dist.max()), float(np.sqrt(np.mean(dist * dist)))
            if p.max_mm > tol or not _shape_like(Pq, sh, tol):
                failed.append(i)
                continue
            _arc_numbers(p, sh, tol)
        pieces.append(p)
        if i in links:
            parts = [links[i][0]]
            for x in links[i][1:]:
                if not np.array_equal(x, parts[-1]):
                    parts.append(x)
            pieces.append(Piece(kind="measured", first=seq.index(b), last=seq.index(b), n_points=1,
                                start=links[i][0], end=links[i][2], points=np.vstack(parts)))
    return pieces, failed


def fit_line(line: SectionLine, *, tolerance_mm: float | None = None) -> FittedLine:
    """One section line as pieces (module docstring). ``tolerance_mm``: else from the line's sigma."""
    P = np.asarray(line.points, dtype=np.float64).reshape(-1, 2)
    n = len(P)
    closed = bool(line.closed)
    f = np.asarray(line.filled, dtype=bool).reshape(-1)
    bad = n < 2 or not np.isfinite(P).all() or len(f) != (n if closed else n - 1)
    if bad and tolerance_mm is None:
        tol, src, text = TOL_FLOOR_MM, "default", f"{TOL_FLOOR_MM:g} mm: the default (this line is not fitted)"
    else:
        tol, src, text = _tolerance(line, tolerance_mm)
    sn = tol / TOL_SIGMA_FACTOR
    sp = 0.0 if bad else _spacing(P)
    detail, width = _promise(sn, sp)
    if "held at the cap" in text:  # the noise may be more than the tolerance stands for: no promise
        detail, width = 0.0, 0.0
    if bad:
        pass
    elif detail > 0.0:
        text += (f". Steps, ribs and grooves at least {detail:.2g} mm high and {width:.2g} mm wide (here "
                 f"{max(int(math.ceil(width / sp - 1e-9)), 1)} points at {sp:.2g} mm spacing) are never smoothed into a "
                 f"fitted line or arc; smaller detail may be")
    else:
        text += (f". At this noise ({sn:.2g} mm) and point spacing ({sp:.2g} mm) nothing is promised: a step, rib or "
                 f"groove of any size may be smoothed into a fitted line or arc")

    def result(pieces):
        return FittedLine(closed=closed, n_points=n, tolerance_mm=tol, tolerance_source=src, tolerance_text=text,
                          pieces=pieces, detail_mm=detail, detail_width_mm=width, spacing_mm=sp)

    if n == 0:
        return result([])
    if bad:  # one point, or a point that is not a number: kept as it is, never fitted
        return result([Piece(kind="measured", first=0, last=n - 1, n_points=n, start=P[0].copy(), end=P[-1].copy(),
                             closed=closed and n > 1, points=P.copy(),
                             note="kept as it is: a line of one point, or with a point that is not a number")])
    if closed and (f.all() or not f.any()):
        kind = "not_measured" if f.all() else "measured"
        if kind == "measured":
            circ = _whole_circle(P, tol)
            if circ is not None:
                dist = np.abs(np.hypot(*(P - circ.p).T) - circ.r)
                e = circ.p + np.array([circ.r, 0.0])
                return result([Piece(kind="circle", first=0, last=0, n_points=n, start=e, end=e.copy(), closed=True,
                                     max_mm=float(dist.max()), rms_mm=float(np.sqrt(np.mean(dist * dist))),
                                     center=circ.p.copy(), radius_mm=float(circ.r), start_deg=0.0, end_deg=360.0,
                                     span_deg=360.0, ccw=bool(circ.ccw), radius_gain=0.0,
                                     radius_change_mm=0.0)])
        if kind == "not_measured":
            return result([Piece(kind=kind, first=0, last=0, n_points=n, start=P[0].copy(), end=P[0].copy(),
                                 closed=True, points=P.copy())])
    corner_idx = _corners(P, closed, 2.0 * tol)
    if closed:
        if f.any():
            rot = int(np.flatnonzero(f != np.roll(f, 1))[0])
        else:
            rot = int(corner_idx[0]) if len(corner_idx) else 0
    else:
        rot = 0

    def build(rot: int):
        seq = _Seq(P, rot, closed)
        fseg = f[(rot + np.arange(n if closed else n - 1)) % n]
        corners = {int((c - rot) % n) for c in corner_idx} if closed else {int(c) for c in corner_idx}
        if closed and 0 in corners:
            corners.add(n)
        return seq, fseg, corners

    seq, fseg, corners = build(rot)
    core = _cut_line(seq.pts(0, seq.last), fseg, corners, tol)
    if closed and not f.any() and not len(corner_idx) and len(core) > 1:
        # no corner to start from: start again where the first piece ends, once that end has been
        # moved to the best place between the two shapes (a natural break, not a point inside one)
        _refine(seq, core, closed, tol)
        seq, fseg, corners = build(seq.index(core[0][2]))
        core = _cut_line(seq.pts(0, seq.last), fseg, corners, tol)
    _refine(seq, core, closed, tol)
    if _merge_same(seq, core, closed, tol) | _absorb(seq, core, closed, tol) | _dissolve(seq, core, closed, tol):
        _refine(seq, core, closed, tol)
    _free_form(seq, core, corners, closed)
    _short(seq, core, corners, closed, tol)
    core = _merge_measured(core)
    while True:  # each round keeps at least one more piece as measured, so this ends
        if closed and len(core) == 1:  # all of a closed line kept as measured: one closed polyline
            a = core[0][1]
            return result([Piece(kind="measured", first=seq.index(a), last=seq.index(a), n_points=n,
                                 start=seq.at(a).copy(), end=seq.at(a).copy(), closed=True,
                                 points=seq.pts(a, a + n - 1).copy())])
        pieces, failed = _assemble(seq, core, closed, tol)
        if not failed:
            return result(pieces)
        for i in failed:
            core[i] = ["measured", core[i][1], core[i][2], None]
        core = _merge_measured(core)


def fit_section(sec: Section, *, tolerance_mm: float | None = None) -> FittedSection:
    """Every line of ``sec`` as pieces (module docstring). ``tolerance_mm``: used for every line as
    it is (ValueError outside :data:`TOL_GIVEN_MIN_MM`..:data:`TOL_GIVEN_MAX_MM`); else each line's
    own from its sigma."""
    if tolerance_mm is not None:
        _given_tolerance(tolerance_mm)
    return FittedSection(plane=sec.plane, lines=[fit_line(ln, tolerance_mm=tolerance_mm) for ln in sec.lines])


# --------------------------------------------------------------------------- a row of sections
@dataclass
class RowCut:
    """One cut of a row: the plane moved ``offset_mm`` along its normal, and the section there."""

    offset_mm: float
    section: Section

    @property
    def missing(self) -> bool:
        """The plane misses the mesh (the cut has no lines)."""
        return not self.section.lines

    def to_dict(self) -> dict:
        return {"offset_mm": float(self.offset_mm), "missing": self.missing, "section": self.section.to_dict()}


@dataclass
class SectionRow:
    """Sections of one mesh by parallel planes at a spacing (:func:`section_row`)."""

    plane: SectionPlane
    spacing_mm: float
    first_mm: float
    last_mm: float  # the last cut's offset: a whole number of spacings from first_mm (rounded down from the asked end)
    cuts: list[RowCut]
    last_mm_asked: float | None = None  # the last distance given, or the mesh's far end when none was

    @property
    def missing(self) -> list[float]:
        """The offsets (mm) of the planes that miss the mesh."""
        return [float(c.offset_mm) for c in self.cuts if c.missing]

    def to_dict(self) -> dict:
        return {"format_version": FORMAT_VERSION, "units": "mm", "plane": self.plane.to_dict(),
                "spacing_mm": float(self.spacing_mm), "first_mm": float(self.first_mm), "last_mm": float(self.last_mm),
                "last_mm_asked": None if self.last_mm_asked is None else float(self.last_mm_asked),
                "note": ("the cuts are first_mm + k x spacing_mm: last_mm is the last such multiple not past "
                         "last_mm_asked, so it can fall short of it by up to one spacing"),
                "n_cuts": len(self.cuts), "missing_mm": self.missing, "cuts": [c.to_dict() for c in self.cuts]}


def _finite(x, what: str) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        v = float("nan")
    if not math.isfinite(v):
        raise ValueError(f"the {what} must be a finite number of mm, got {x!r}")
    return v


class TooManyPoints(ValueError):
    """A row stopped at its points ceiling (:func:`section_row`, ``max_points``): its words, and
    ``max_points``, ``points`` (the running total when it stopped) and ``cuts_done`` of ``cuts``."""

    def __init__(self, message: str, *, max_points: int, points: int, cuts_done: int, cuts: int) -> None:
        super().__init__(message)
        self.max_points, self.points, self.cuts_done, self.cuts = int(max_points), int(points), int(cuts_done), int(cuts)


def _too_many_cuts(what: str, max_cuts: int) -> ValueError:
    return ValueError(f"{what} are too many: at most {int(max_cuts)} in one row. Choose a larger spacing or a "
                      "shorter range.")


def section_row(V, F, plane: SectionPlane, spacing_mm: float, *, first_mm: float | None = None,
                last_mm: float | None = None, sigma=None, filled=None, max_cuts: int = MAX_CUTS,
                max_points: int | None = None) -> SectionRow:
    """Cut ``(V, F)`` with ``plane`` moved along its normal to ``first_mm, first_mm + spacing_mm,
    ...`` up to ``last_mm`` (module docstring). Without ``first_mm`` / ``last_mm``: the first / last
    multiple of the spacing (from the plane) within the mesh. The cuts are ``first + k x spacing``,
    so the last one is rounded DOWN to such a multiple: it can fall short of ``last_mm`` (or of the
    mesh's end) by up to one spacing; the row keeps both (``last_mm`` and ``last_mm_asked``).
    Offsets are rounded to 1e-9 mm (0.9, not 0.8999999999999999). ``sigma`` and ``filled`` as for
    :func:`~ohs.mesh.section.section`. ValueError for a spacing that is not a positive number, a
    range that runs backwards, or more than ``max_cuts`` cuts (also where the count of cuts would not
    even be a number: a spacing of 1e-320, a range of +-1e308; checked before any such arithmetic).
    ``max_points``: the row stops as soon as the points of its cuts so far pass it, cut by cut, and
    raises :class:`TooManyPoints` (a ValueError in words)."""
    sp = _finite(spacing_mm, "spacing")
    if sp <= 0.0:
        raise ValueError(f"the spacing must be more than 0 mm, got {spacing_mm!r}")
    Va = np.asarray(V, dtype=np.float64).reshape(-1, 3)
    Fa = np.asarray(F).reshape(-1, 3)
    if first_mm is None or last_mm is None:
        used = np.unique(Fa) if len(Fa) else np.zeros(0, dtype=np.int64)
        if len(used) == 0:
            raise ValueError("the mesh has no faces, so there is nothing to cut")
        d = plane.distance(Va[used])
        lo_d, hi_d = float(d.min()), float(d.max())
    first = _finite(first_mm, "first distance") if first_mm is not None else None
    last = _finite(last_mm, "last distance") if last_mm is not None else None
    # the range in spacings, before any floor, ceil or int of it (which overflow on infinity)
    lo_q = first / sp if first is not None else lo_d / sp
    hi_q = last / sp if last is not None else hi_d / sp
    span = hi_q - lo_q
    # (the rounding below drops less than one spacing at each end: beyond max_cuts + 2 it is too many anyway)
    if not (math.isfinite(lo_q) and math.isfinite(hi_q) and math.isfinite(span)) or span > float(max_cuts) + 2.0:
        if not (first is not None and last is not None and last < first):
            a = f"{first:g}" if first is not None else "the part's one end"
            b = f"{last:g} mm" if last is not None else "its other end"
            raise _too_many_cuts(f"Sections {sp:g} mm apart from {a} to {b}", max_cuts)
    if first is None:
        first = math.ceil(lo_q - 1e-9) * sp
    if last is None:
        last = math.floor(hi_q + 1e-9) * sp
    if last < first:
        if first_mm is not None and last_mm is not None:
            raise ValueError(f"the last distance ({last:g} mm) comes before the first ({first:g} mm)")
        raise ValueError(f"no plane {sp:g} mm apart from the given one crosses the part between {first:g} and "
                         f"{last:g} mm: give a smaller spacing, or the first and last distance")
    q = (last - first) / sp
    if not math.isfinite(q):
        raise _too_many_cuts(f"Sections {sp:g} mm apart from {first:g} to {last:g} mm", max_cuts)
    count = int(math.floor(q + 1e-9)) + 1
    if count > int(max_cuts):
        raise ValueError(f"{count} sections {sp:g} mm apart from {first:g} to {last:g} mm are too many: at most "
                         f"{int(max_cuts)} in one row. Choose a larger spacing or a shorter range.")
    cuts = []
    total = 0
    for k in range(count):
        off = _clean(first + k * sp)
        pl = SectionPlane(point=plane.point + off * plane.normal, normal=plane.normal.copy(), u=plane.u.copy(),
                          v=plane.v.copy(), description=f"{plane.description}, moved {off:+g} mm along its normal",
                          in_part_frame=plane.in_part_frame)
        cuts.append(RowCut(offset_mm=float(off), section=section(Va, Fa, pl, sigma=sigma, filled=filled)))
        total += cuts[-1].section.n_points
        if max_points is not None and total > int(max_points):
            raise TooManyPoints(f"these {count} sections hold more than {int(max_points):,} points (after {k + 1} of "
                                f"them); choose a larger spacing or a shorter range", max_points=int(max_points),
                                points=total, cuts_done=k + 1, cuts=count)
    return SectionRow(plane=plane, spacing_mm=sp, first_mm=_clean(first), last_mm=_clean(first + (count - 1) * sp),
                      cuts=cuts, last_mm_asked=_clean(last if last_mm is not None else hi_d))


def _clean(x: float) -> float:
    """``x`` rounded to 1e-9 mm, so a row's offsets read as the numbers they stand for."""
    return float(round(float(x), 9)) + 0.0


def fit_row(row: SectionRow, *, tolerance_mm: float | None = None) -> list[FittedSection]:
    """Every cut of ``row`` fitted (:func:`fit_section`), in the row's order; a missing cut gives a
    fitted section with no lines."""
    return [fit_section(c.section, tolerance_mm=tolerance_mm) for c in row.cuts]
