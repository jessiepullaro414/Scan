"""A scan mends its own calibration from its laser lines (FEATURE_PLAN X4s).

**What goes wrong.** Both cameras see the same laser line. With a right calibration, the line seen by the left
camera and the laser's sheet say where the line must be in the right picture. On the owner's scans of 2026-12-15 and
-16 whole lines were 0.6 to 1.0 px away from that place (1 px is about 2 mm of depth at 300 mm). The printed board
shows the same without any laser: between two views of one Lasers step the angle between the cameras changed by up to
1.4 px. So the stored calibration is not the scanner's while it scans, and no better calibration step can mend that;
the scan itself can, because every picture with a laser line measures it (the line's *closure*, in px). It needs no
camera path, no mesh, no board and no marks.

**What is fitted.** Small corrections, constant over the scan: the right camera's turn (3 angles) and each measuring
sheet's shift and two tilts. First-order model (the right camera's normalised picture point ``x, y``, turn ``w``)::

    du = f (x y wx - (1 + x^2) wy + y wz),   dv = f ((1 + y^2) wx - x y wy - x wz)
    a sheet changed by (dn, dd) moves the predicted point by  sh = f B / z^2 * -(dn . P + dd) / (n . ray)
    upright line:  e = du - s dv + sh        level line:  e = dv - s (du + sh)       (s: the line's slope there)

**The ties (why this is not a free fit).** A wrong camera angle can be hidden by wrong sheets: every line then closes
and every depth is wrong. Two scans 3 minutes apart with one calibration, fitted freely, moved the depth by 3.6 mm and
0.6 mm. So every correction is tied to the calibration (:class:`SelfCalParams`, ``tie_*``), which closes the lines as
well and keeps the change to what the lines really ask for. What the lines cannot see at all (the distance between
the cameras, so the size of everything) is never touched.

**When it is used.** Fitted on every other second of the scan and judged on the seconds between: only when the lines
there close clearly better (``min_gain``, ``min_gain_px``) is the correction, fitted again on everything, given back.
Otherwise the calibration comes back as it was, with the reason in the report. The stored file is never changed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np

from ohs.geometry import so3_exp
from ohs.types import LaserPlane, ScannerCalibration, StereoCalibration

__all__ = ["SelfCalParams", "Closures", "line_closures", "fit_corrections", "apply_corrections", "self_calibrate"]

log = logging.getLogger("ohs.calib.selfcal")

Progress = Callable[[float, str], None]


@dataclass(frozen=True)
class SelfCalParams:
    """Settings of :func:`self_calibrate`."""

    #: pictures read, spread evenly over the scan
    max_frames: int = 300
    #: every n-th point of a line is used (neighbours say the same)
    point_step: int = 6
    #: how far the corrections may go from the calibration (one standard deviation): the right camera's turn across
    #: and up/down (px in the picture), its roll (px at one focal length from the middle), a sheet's shift (mm) at the
    #: middle of its points, its tilts (mrad)
    tie_turn_px: float = 0.5
    tie_roll_px: float = 1.5
    tie_shift_mm: float = 0.3
    tie_tilt_mrad: float = 2.0
    #: one line in one picture counts as one measurement this good (px), and this many lines in a row say the same
    line_sigma_px: float = 0.2
    lines_alike: float = 5.0
    #: a point further off than this (px) is not the same line
    max_error_px: float = 5.0
    #: lines needed, and the gain on the seconds kept aside for the judging: this share and this many px
    min_lines: int = 60
    min_gain: float = 0.15
    min_gain_px: float = 0.05
    #: length of the blocks of time that are fitted and judged in turn (s)
    block_s: float = 1.0
    #: measure, fit, measure again with the mended calibration (a line far off loses points the first time)
    rounds: int = 2
    workers: int = 4


@dataclass
class Closures:
    """Laser-line points in both pictures: the right camera's measurement against the left camera's plus the sheet.

    One row a point: ``frame`` (position in the recording), ``t`` (s), ``laser`` (index into ``names``), ``level``
    (a level line), ``P`` (mm, frame C, on the sheet), ``x``/``y`` (its normalised place in the right picture),
    ``slope`` (of the line there) and ``error`` (px, across the line).
    """

    names: list[str]
    f: float
    baseline: float
    frame: np.ndarray
    t: np.ndarray
    laser: np.ndarray
    level: np.ndarray
    P: np.ndarray
    x: np.ndarray
    y: np.ndarray
    slope: np.ndarray
    error: np.ndarray

    def __len__(self) -> int:
        return len(self.error)

    @property
    def lines(self) -> np.ndarray:
        """Which line of which picture each point is on."""
        return self.frame.astype(np.int64) * max(len(self.names), 1) + self.laser

    def n_lines(self) -> int:
        return int(len(np.unique(self.lines)))


def _robust(x: np.ndarray) -> float:
    return float(1.4826 * np.median(np.abs(x))) if len(x) else float("nan")


def _line_error(c: Closures, r: np.ndarray) -> float:
    """Typical offset of a whole line (px): the median along it, over the lines."""
    if not len(r):
        return float("nan")
    _, inv = np.unique(c.lines, return_inverse=True)
    order = np.argsort(inv, kind="stable")
    parts = np.split(r[order], np.flatnonzero(np.diff(inv[order])) + 1)
    return _robust(np.array([np.median(p) for p in parts]))


def line_closures(reader: Any, calib: ScannerCalibration, params: SelfCalParams | None = None,
                  cancelled: Callable[[], bool] | None = None, progress: Callable[[float], None] | None = None
                  ) -> Closures:
    """The closure of every measuring laser line in up to ``max_frames`` pictures of the recording ``reader``."""
    from ohs.track.curve_ba import _curve_lasers  # noqa: PLC0415
    from ohs.vision.laser import assign_planes, extract_laser_lines, plane_family  # noqa: PLC0415

    p = params or SelfCalParams()
    rect, lp, planes, left_out = _curve_lasers(calib)
    K, B, f = rect.K, float(rect.baseline), float(rect.K[0, 0])
    names = [n for n in planes if n not in left_out]
    families = {fam: [m for m in planes if plane_family(planes[m]) == fam] for fam in ("vertical", "horizontal")}
    lit = np.flatnonzero(~np.isin(reader.kinds(), ("dots", "dark", "mixed"))) if len(reader) else np.zeros(0, int)
    if len(lit) > p.max_frames:
        lit = lit[np.unique(np.linspace(0, len(lit) - 1, p.max_frames).round().astype(int))]
    times = np.asarray(reader.times(), dtype=np.float64)

    def one(pos: int) -> list[np.ndarray]:
        if cancelled is not None and cancelled():
            return []
        fr = reader.frame(int(pos))
        left, right = rect.rectify(fr.left, fr.right)
        ll, lr = extract_laser_lines(left, lp), extract_laser_lines(right, lp)
        rows: list[np.ndarray] = []
        for fam, members in families.items():
            uv, uv_r, seg = ll.get(fam), lr.get(fam), lr.segments(fam)
            if not members or len(uv) < 20 or len(uv_r) < 20:
                continue
            label = assign_planes(uv, [planes[m] for m in members], K, B, lp, uv_r,
                                  skip=[i for i, m in enumerate(members) if m in left_out], names=members)[1]
            along, across = (1, 0) if fam == "vertical" else (0, 1)
            for i, m in enumerate(members):
                sel = np.flatnonzero(label == i)[:: p.point_step]
                if m in left_out or len(sel) < 5:
                    continue
                q = uv[sel]
                ray = np.column_stack([(q[:, 0] - K[0, 2]) / f, (q[:, 1] - K[1, 2]) / K[1, 1], np.ones(len(q))])
                z = -planes[m].d / (ray @ planes[m].normal)
                pred = np.column_stack([q[:, 0] - f * B / z, q[:, 1]])
                for s in np.unique(seg):
                    c = uv_r[seg == s]
                    if len(c) < 25:
                        continue
                    c = c[np.argsort(c[:, along])]
                    at = pred[:, along]
                    ends = (at > c[4, along]) & (at < c[-5, along])
                    e = np.interp(at, c[:, along], c[:, across]) - pred[:, across]
                    slope = (np.interp(at + 4, c[:, along], c[:, across])
                             - np.interp(at - 4, c[:, along], c[:, across])) / 8.0
                    ok = ends & (np.abs(e) < p.max_error_px)
                    if ok.any():
                        n = int(ok.sum())
                        rows.append(np.column_stack([
                            np.full(n, pos), np.full(n, times[pos]), np.full(n, names.index(m)),
                            np.full(n, fam == "horizontal"), (ray * z[:, None])[ok],
                            (pred[ok, 0] - K[0, 2]) / f, ray[ok, 1], slope[ok], e[ok]]))
        return rows

    rows: list[np.ndarray] = []
    if names and len(lit):
        with ThreadPoolExecutor(max_workers=max(1, int(p.workers)), thread_name_prefix="ohs-selfcal") as pool:
            for done, part in enumerate(pool.map(one, lit)):
                rows += part
                if progress is not None:
                    progress((done + 1) / len(lit))
    if cancelled is not None and cancelled():
        raise InterruptedError("cancelled")
    a = np.vstack(rows) if rows else np.zeros((0, 11))
    return Closures(names, f, B, a[:, 0].astype(int), a[:, 1], a[:, 2].astype(int), a[:, 3] > 0, a[:, 4:7], a[:, 7],
                    a[:, 8], a[:, 9], a[:, 10])


@dataclass
class Corrections:
    """``turn``: rotation vector (rad) of the right camera's points; ``sheets``: laser -> (dn (3,), dd in mm)."""

    turn: np.ndarray
    sheets: dict[str, tuple[np.ndarray, float]]


def _pivots(c: Closures) -> dict[int, np.ndarray]:
    return {i: np.median(c.P[c.laser == i], axis=0) for i in np.unique(c.laser)}


def _tilt_axes(normal: np.ndarray) -> np.ndarray:
    """The two axes along which a sheet's normal may change (all but its largest part)."""
    return np.eye(3)[[k for k in range(3) if k != int(np.argmax(np.abs(normal)))]]


def _jacobian(c: Closures, planes: dict[str, LaserPlane], pivots: dict[int, np.ndarray]) -> np.ndarray:
    """(N, 3 + 3 L): px of error per rad of turn, then per laser: per unit of two tilts and per mm of shift."""
    x, y, s, f = c.x, c.y, c.slope[:, None], c.f
    du = f * np.column_stack([x * y, -(1.0 + x * x), y])
    dv = f * np.column_stack([1.0 + y * y, -x * y, -x])
    level = c.level[:, None]
    J = np.zeros((len(c), 3 + 3 * len(c.names)))
    J[:, :3] = np.where(level, dv - s * du, du - s * dv)
    for i, name in enumerate(c.names):
        q = c.laser == i
        if not q.any():
            continue
        n, z = planes[name].normal, c.P[q, 2]
        ax = _tilt_axes(n)
        along = (c.P[q] / z[:, None]) @ n
        move = -np.column_stack([(c.P[q] - pivots[i]) @ ax.T, np.ones(len(z))]) / along[:, None]
        move *= (f * c.baseline / z ** 2)[:, None]
        J[q, 3 + 3 * i: 6 + 3 * i] = np.where(level[q], -s[q] * move, move)
    return J


def _ties(c: Closures, p: SelfCalParams) -> np.ndarray:
    tilt = p.tie_tilt_mrad * 1e-3
    return np.r_[np.array([p.tie_turn_px, p.tie_turn_px, p.tie_roll_px]) / c.f,
                 np.tile([tilt, tilt, p.tie_shift_mm], len(c.names))]


def _solve(J: np.ndarray, e: np.ndarray, lines: np.ndarray, ties: np.ndarray, start: np.ndarray, p: SelfCalParams
           ) -> np.ndarray:
    """The correction to add to ``start`` (what was already applied): robust least squares, ``start`` + it tied to 0."""
    _, inv, n = np.unique(lines, return_inverse=True, return_counts=True)
    w0 = 1.0 / (n[inv] * p.lines_alike * p.line_sigma_px ** 2)  # each line of a picture counts once, however long
    prior = 1.0 / ties ** 2
    w, sol = np.ones(len(e)), np.zeros(J.shape[1])
    for _ in range(10):
        Jw = J * (w0 * w)[:, None]
        sol = np.linalg.solve(J.T @ Jw + np.diag(prior), Jw.T @ e - prior * start)
        w = 1.0 / (1.0 + ((e - J @ sol) / 0.3) ** 2)
    return sol


def fit_corrections(c: Closures, planes: dict[str, LaserPlane], params: SelfCalParams | None = None
                    ) -> tuple[np.ndarray, dict]:
    """``(correction vector, {"fitted", "judged_before_px", "judged_after_px"})`` from the closures ``c``: the vector
    (:func:`_jacobian`'s unknowns) fitted on all points, and the typical error of a whole line on the blocks of time a
    fit on the other blocks never saw, without and with that fit (both halves judged by each other)."""
    p = params or SelfCalParams()
    piv = _pivots(c)
    J, ties = _jacobian(c, planes, piv), _ties(c, p)
    zero = np.zeros(J.shape[1])
    odd = ((c.t - c.t.min()) / p.block_s).astype(int) % 2 == 1
    left = np.full(len(c), np.nan)
    for half in (odd, ~odd):
        if half.any() and (~half).any():
            left[half] = c.error[half] - J[half] @ _solve(J[~half], c.error[~half], c.lines[~half], ties, zero, p)
    ok = np.isfinite(left)
    sub = replace(c, **{k: getattr(c, k)[ok] for k in ("frame", "t", "laser", "level", "P", "x", "y", "slope", "error")})
    return _solve(J, c.error, c.lines, ties, zero, p), {
        "judged_before_px": _line_error(sub, sub.error), "judged_after_px": _line_error(sub, left[ok])}


def apply_corrections(calib: ScannerCalibration, names: Sequence[str], pivots: dict[int, np.ndarray], v: np.ndarray
                      ) -> ScannerCalibration:
    """``calib`` with the corrections ``v`` of the lasers ``names`` (the right camera's rectifying turn, the sheets)."""
    st = calib.stereo
    stereo = StereoCalibration.from_dict({**st.to_dict(), "R2": (so3_exp(v[:3]) @ np.asarray(st.R2)).tolist()})
    lasers = dict(calib.lasers)
    for i, name in enumerate(names):
        if i not in pivots:
            continue
        pl, (a, b, shift) = lasers[name], v[3 + 3 * i: 6 + 3 * i]
        dn = np.array([a, b]) @ _tilt_axes(pl.normal)
        lasers[name] = LaserPlane(pl.name, pl.normal + dn, pl.d + shift - float(dn @ pivots[i]), pl.rms, pl.n_points)
    return replace(calib, stereo=stereo, lasers=lasers)


def _summary(c: Closures, v: np.ndarray) -> dict:
    """The corrections in words a person can check: px and degrees of the camera, mm and degrees of each sheet."""
    used = set(np.unique(c.laser).tolist())
    return {"camera_turn_deg": [round(float(x), 4) for x in np.degrees(v[:3])],
            "camera_across_px": round(float(-v[1] * c.f), 2), "camera_up_down_px": round(float(v[0] * c.f), 2),
            "sheets": {n: {"shift_mm": round(float(v[5 + 3 * i]), 3),
                           "tilt_deg": round(float(np.degrees(np.hypot(*v[3 + 3 * i: 5 + 3 * i]))), 3)}
                       for i, n in enumerate(c.names) if i in used}}


def self_calibrate(reader: Any, calib: ScannerCalibration, params: SelfCalParams | None = None,
                   cancelled: Callable[[], bool] | None = None, progress: Progress | None = None
                   ) -> tuple[ScannerCalibration, dict]:
    """``(calibration to process this recording with, report)`` (module docstring).

    The calibration is ``calib`` itself (the same object) when nothing was mended: ``report["used"]`` False and
    ``report["reason"]`` says why. Otherwise ``report`` holds what the lines asked for (``corrections``) and the
    typical error of a whole line before and after (``line_error_px``), and on the time kept aside (``judged_px``).
    """
    p = params or SelfCalParams()
    rep: dict = {"used": False, "reason": None, "params": asdict(p)}

    def say(k: int) -> Callable[[float], None] | None:
        if progress is None:
            return None
        return lambda x: progress((k + x) / (p.rounds + 1), "checking the calibration against the laser lines")

    c0 = line_closures(reader, calib, p, cancelled, say(0))
    rep.update(lines=c0.n_lines(), points=len(c0), lasers=list(c0.names))
    if rep["lines"] < p.min_lines:
        rep["reason"] = f"too few laser lines seen by both cameras ({rep['lines']}, {p.min_lines} needed)"
        return calib, rep
    v, judged = fit_corrections(c0, calib.lasers, p)
    before, after = judged["judged_before_px"], judged["judged_after_px"]
    rep["judged_px"] = {"before": round(before, 3), "after": round(after, 3)}
    if not (np.isfinite(after) and before - after >= max(p.min_gain * before, p.min_gain_px)):
        rep["reason"] = f"the calibration fits this scan as well as a mended one would ({before:.2f} px, {after:.2f} px)"
        return calib, rep
    piv, names = _pivots(c0), c0.names
    out = apply_corrections(calib, names, piv, v)
    c = line_closures(reader, out, p, cancelled, say(1))
    for k in range(1, p.rounds):
        if c.names != names or not set(np.unique(c.laser)) <= set(piv) or c.n_lines() < p.min_lines:
            break
        J = _jacobian(c, out.lasers, piv)
        v = v + _solve(J, c.error, c.lines, _ties(c, p), v, p)
        out = apply_corrections(calib, names, piv, v)
        c = line_closures(reader, out, p, cancelled, say(k + 1))
    b, a = _line_error(c0, c0.error), _line_error(c, c.error)
    rep["line_error_px"] = {"before": round(b, 3), "after": round(a, 3)}
    rep["lines_after"], rep["points_after"] = c.n_lines(), len(c)
    rep["corrections"] = _summary(c0, v)
    if not (np.isfinite(a) and b - a >= max(p.min_gain * b, p.min_gain_px)):  # measured again: it must really hold
        rep["reason"] = f"the mended calibration did not close the lines better when measured again ({b:.2f} px, {a:.2f} px)"
        return calib, rep
    rep["used"] = True
    log.info("calibration mended from the scan's laser lines: %.2f -> %.2f px (%d lines), %s", b, a, rep["lines"],
             rep["corrections"])
    return out, rep
