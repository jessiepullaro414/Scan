"""The accelerometer as a judge of a re-lock (and, as an option, of every tracked step).

:class:`AccelJudge` buffers the IMU (gyro and accelerometer), the times of the frames the tracker saw and the poses it
accepted, and answers one question: does the pose a frame registered at lie where the IMU carries the last two
accepted poses? It never moves a pose; it only votes.

**The measure.** With the last accepted pose ``P1`` at ``t1`` and an earlier one ``P0`` at ``t0`` (``t1 - t0`` in
``[base_min_s, base_max_s]``), a new pose ``P`` at ``t`` implies the velocity change
``dv_path = (P - P1)/(t - t1) - (P1 - P0)/(t1 - t0)``. The IMU gives the same quantity as the hat-weighted integral of
the camera centre's acceleration over ``[t0, t]`` (peak 1 at ``t1``): the specific force turned into the world by the
gyro's attitude (anchored at ``P1``'s rotation), the gravity and the accelerometer bias estimated from the accepted
poses of the last ``fit_window_s`` (the same identity on pose triples, robust least squares), and the lever arm
(``imu_position_mm``: the angular acceleration and the centripetal term at the camera centre). Velocity is never
needed. The mismatch ``|dv_path - dv_imu| * (t - t1)`` is how far (mm) the new pose lies from where the IMU and the two
poses put it.

**The limit** (measured on the owner's scans 10 and 14, 2026-12-17, ``scratch/accjudge``): ``limit_mm +
limit_mm_per_s * max(0, gap - limit_knee_s)`` with ``gap = t - t1``: 15 mm + 50 mm/s past 0.2 s. On 16371 poses of
stretches known to be right 9 were above it (quick hand moves, gyro 1.5-2.4 rad/s); the wrong re-locks of scan 10
lay 67 and 101 mm off (limits 36 and 33 mm), the right ones 11 and 35 mm (limits 29 and 44 mm). The IMU alone carries
a position to 1.3-1.5 mm (median) after 0.1 s, 9-15 mm after 0.5 s and no better than standing still after 1 s: past
``max_gap_s`` (1 s) the judge has no vote.

**Two bases.** A loss often begins with a slide: the last accepted poses already moved a few mm the IMU did not, and
the prediction from them (amplified by gap / base) would refuse the right place. So a re-lock the last two poses refuse
is refused only when the prediction from a base ending ``early_s`` (0.2 s) before the last accepted pose refuses it as
well (its gap up to ``max_gap_s + early_s``); when that base cannot be had there is no vote.

**No vote** (``verdict["vote"] is None``, ``verdict["why"]`` says why) when: no accelerometer samples; no time; no
accepted pose before, or the gap is longer than ``max_gap_s``; no base pose; a break (no frame seen for more than
``break_s``, 0.75 s: a pause, a rewind, a cut, processing switched off; :meth:`cut` makes one explicitly); the gravity not yet
known (fewer than ``fit_min_rows`` triples over ``fit_min_span_s``, or a magnitude off 9.81 by more than 0.8 m/s^2);
the IMU not covering ``[t0, t]`` or a hole in it longer than ``imu_max_gap_s``; a knock (a sample further than
``knock_g`` from the median of its neighbours, or above ``max_g``), a saturated reading (the same value three times
in a row above ``sat_g``) or a reading no hand gives (median magnitude outside 0.6-1.6 g). A frame with no vote is
judged by the tracker as without the judge.

**The lever arm.** ``imu_position_mm`` is the IMU's position in the camera frame (mm, as
``ohs.sim.imu.ImuSimParams.lever_arm_mm``). The calibration has none (``ImuCalibration`` has no such field); when a
calibration carries ``imu_position_mm`` it is used, otherwise the default measured on this housing from scans 10 and
14 (60, 4, -29 mm: the IMU behind the right camera; the two scans gave (61, 6, -26) and (59, 2, -32)). It is not
estimated during a scan.

Conventions as :mod:`ohs.track.imu_prior`: camera time = IMU host time + ``time_offset``; ``v_c = R_ci @ v_i``; poses
``T_wc`` in mm.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np

from ohs.types import ImuCalibration, ImuSample

__all__ = ["AccelJudge", "AccelJudgeParams", "DEFAULT_IMU_POSITION_MM"]

log = logging.getLogger(__name__)

G0 = 9.80665
#: the IMU's position in the camera frame (mm) on the scanner's housing, measured from the owner's scans 10 and 14
DEFAULT_IMU_POSITION_MM = (60.0, 4.0, -29.0)


@dataclass(frozen=True)
class AccelJudgeParams:
    """Settings of :class:`AccelJudge` (module docstring)."""

    limit_mm: float = 15.0
    limit_mm_per_s: float = 50.0
    limit_knee_s: float = 0.2
    max_gap_s: float = 1.0
    base_min_s: float = 0.08
    base_max_s: float = 0.2
    break_s: float = 0.75  # live processing stalls up to ~0.6 s between frames (scan 10's replay); a pause is longer
    imu_max_gap_s: float = 0.03
    imu_tol_s: float = 0.003
    knock_g: float = 0.5
    max_g: float = 3.0
    sat_g: float = 2.0
    fit_window_s: float = 20.0
    fit_min_rows: int = 25
    fit_min_span_s: float = 3.0
    fit_bias_sigma: float = 0.3  # m/s^2, the prior on the accelerometer bias (it is near zero; see the fit)
    gravity_tol: float = 0.8  # m/s^2 off 9.81: the fit is not gravity
    imu_position_mm: tuple[float, float, float] | None = None  # None: the calibration's, else the housing default
    buffer_s: float = 25.0
    early_s: float = 0.2  # a refusal is confirmed from a base ending this long before the loss ("Two bases")

    def __post_init__(self) -> None:
        for k in ("limit_mm", "limit_mm_per_s", "max_gap_s", "base_min_s", "base_max_s", "break_s", "imu_max_gap_s",
                  "knock_g", "max_g", "sat_g", "fit_window_s", "fit_min_span_s", "fit_bias_sigma", "buffer_s", "early_s"):
            v = getattr(self, k)
            if not (isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(v) and v > 0):
                raise ValueError(f"AccelJudgeParams.{k} must be a number above 0, not {v!r}")
        if self.base_min_s >= self.base_max_s:
            raise ValueError("AccelJudgeParams.base_min_s must be below base_max_s")

    def limit(self, gap_s: float) -> float:
        """The largest mismatch (mm) a pose ``gap_s`` after the last accepted one may have."""
        return float(self.limit_mm + self.limit_mm_per_s * max(0.0, float(gap_s) - self.limit_knee_s))


def _skew(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64).reshape(-1, 3)
    z = np.zeros(len(v))
    return np.stack([np.stack([z, -v[:, 2], v[:, 1]], -1), np.stack([v[:, 2], z, -v[:, 0]], -1),
                     np.stack([-v[:, 1], v[:, 0], z], -1)], 1)


def _exp_batch(w: np.ndarray) -> np.ndarray:
    th = np.linalg.norm(w, axis=1)
    W = _skew(w)
    W2 = W @ W
    small = th < 1e-8
    a = np.where(small, 1.0, np.sin(th) / np.where(small, 1.0, th))
    b = np.where(small, 0.5, (1.0 - np.cos(th)) / np.where(small, 1.0, th) ** 2)
    return np.eye(3)[None] + a[:, None, None] * W + b[:, None, None] * W2


class AccelJudge:
    """Votes on a pose with the IMU (module docstring)."""

    def __init__(self, imu_calib: ImuCalibration | None = None, params: AccelJudgeParams | None = None) -> None:
        cal = imu_calib if imu_calib is not None else ImuCalibration()
        self.params = params if params is not None else AccelJudgeParams()
        self.R_ci = np.asarray(cal.R_ci, dtype=np.float64).reshape(3, 3)
        self.time_offset = float(cal.time_offset)
        self.gyro_bias = np.asarray(cal.gyro_bias, dtype=np.float64).reshape(3)
        pos = self.params.imu_position_mm
        self.lever_source = "params"
        if pos is None:
            pos = getattr(cal, "imu_position_mm", None)
            self.lever_source = "calibration"
        if pos is None:
            pos, self.lever_source = DEFAULT_IMU_POSITION_MM, "housing default"
        self.imu_position_mm = np.asarray(pos, dtype=np.float64).reshape(3)
        self._r = -self.imu_position_mm / 1000.0  # IMU -> camera centre, camera axes (m)
        self._t = np.zeros(0)
        self._w = np.zeros((0, 3))
        self._f = np.zeros((0, 3))
        self.cut()

    # ------------------------------------------------------------------ input
    def handover(self) -> None:
        """Another tracker goes on (the pipeline's hand-over to the raw depth, the start's window rule): its poses are
        its own, so the accepted poses and frames seen are forgotten; the gravity's rows (same world) and the IMU stay."""
        rows = self._rows
        self.cut()
        self._rows = rows

    def cut(self) -> None:
        """A break: forget the accepted poses, the frames seen and the gravity's rows (the IMU samples stay)."""
        self._pt: list[float] = []
        self._pT: list[np.ndarray] = []
        self._seen: list[float] = []
        self._rows: dict[tuple[float, float, float], tuple[np.ndarray, np.ndarray]] = {}
        self._todo: list[tuple[int, int, int]] = []
        self._t_row = -np.inf  # the newest fit triple's time

    def add(self, samples: Iterable[ImuSample]) -> None:
        """IMU samples (``t_host`` s, ``gyro`` rad/s, ``accel`` m/s^2, IMU frame); samples without accel are skipped."""
        s = [x for x in samples if getattr(x, "accel", None) is not None]
        if not s:
            return
        self.add_arrays(np.array([x.t_host for x in s], dtype=np.float64),
                        np.array([np.asarray(x.gyro, dtype=np.float64).reshape(3) for x in s]),
                        np.array([np.asarray(x.accel, dtype=np.float64).reshape(3) for x in s]))

    def add_arrays(self, t_host: np.ndarray, gyro: np.ndarray, accel: np.ndarray | None) -> None:
        """Arrays as :meth:`ohs.io.recording.RecordingReader.imu_arrays` gives them; ``accel`` None: nothing."""
        if accel is None:
            return
        t = np.asarray(t_host, dtype=np.float64).reshape(-1) + self.time_offset
        g = np.asarray(gyro, dtype=np.float64).reshape(-1, 3)
        a = np.asarray(accel, dtype=np.float64).reshape(-1, 3)
        if not (t.size == g.shape[0] == a.shape[0]) or t.size == 0:
            return
        ok = np.isfinite(t) & np.all(np.isfinite(g), axis=1) & np.all(np.isfinite(a), axis=1)
        t, g, a = t[ok], g[ok], a[ok]
        if t.size == 0:
            return
        w = (g - self.gyro_bias) @ self.R_ci.T
        f = a @ self.R_ci.T
        t_all = np.concatenate([self._t, t])
        w_all = np.concatenate([self._w, w])
        f_all = np.concatenate([self._f, f])
        if not (np.all(np.diff(t) > 0) and (self._t.size == 0 or t[0] > self._t[-1])):
            o = np.argsort(t_all, kind="stable")
            t_all, w_all, f_all = t_all[o], w_all[o], f_all[o]
            keep = np.concatenate([[True], np.diff(t_all) > 0])
            t_all, w_all, f_all = t_all[keep], w_all[keep], f_all[keep]
        self._t, self._w, self._f = t_all, w_all, f_all
        self._trim()

    def _trim(self) -> None:
        """Forget the samples buffer_s behind the newest sample (also while no frame comes: a pause, an idle preview).
        The samples are to be added as they come (process.py: up to 0.25 s ahead of the frame)."""
        if not self._t.size:
            return
        lo = self._t[-1] - self.params.buffer_s
        start = int(np.searchsorted(self._t, lo, side="left"))
        if start:
            self._t, self._w, self._f = self._t[start:], self._w[start:], self._f[start:]

    def saw(self, t: float | None) -> None:
        """The tracker saw a frame at camera time ``t`` (tracked or not)."""
        if t is None or not np.isfinite(t):
            return
        t = float(t)
        if self._seen and t <= self._seen[-1]:  # time went back (a new scan, a rewind): a break
            self.cut()
        self._seen.append(t)
        lo = t - self.params.buffer_s
        if self._seen[0] < lo:
            self._seen = [x for x in self._seen if x >= lo]

    def confirm(self, t: float | None, T_wc: np.ndarray) -> None:
        """The tracker accepted the pose ``T_wc`` (mm) of the frame at ``t``."""
        if t is None or not np.isfinite(t):
            return
        t = float(t)
        if self._pt and t <= self._pt[-1]:
            self.cut()
        self._pt.append(t)
        self._pT.append(np.asarray(T_wc, dtype=np.float64).reshape(4, 4).copy())
        lo = t - self.params.buffer_s
        if self._pt[0] < lo:
            n = int(np.searchsorted(self._pt, lo))
            self._pt, self._pT = self._pt[n:], self._pT[n:]
            self._todo = [(a - n, b - n, c - n) for a, b, c in self._todo if a - n >= 0]
        # a triple for the gravity's fit, at most one every 50 ms
        k2 = len(self._pt) - 1
        k1 = self._base(k2, self._pt[k2])
        if k1 is None:
            return
        k0 = self._base(k1, self._pt[k1])
        if k0 is None or not self._unbroken(self._pt[k0], t):
            return
        if t - self._t_row < 0.05:
            return
        self._t_row = t
        self._todo.append((k0, k1, k2))
        self._fill_rows(t)

    # ------------------------------------------------------------------ the vote
    def judge(self, T_wc: np.ndarray, t: float | None) -> dict[str, Any]:
        """``{"vote": "agrees" | "refuses" | None, ...}`` for the pose ``T_wc`` of the frame at ``t`` (module
        docstring, "Two bases"); with numbers also ``mismatch_mm``, ``limit_mm`` and ``gap_s`` (from the last two
        accepted poses) and, when those refuse, ``early_mismatch_mm``, ``early_limit_mm``, ``early_gap_s`` (from a base
        ending ``early_s`` before the loss); without a vote ``why``."""
        p = self.params
        if self._t.size < 2:
            return {"vote": None, "why": "no accelerometer"}
        if t is None or not np.isfinite(t) or not self._pt:
            return {"vote": None, "why": "no accepted pose" if t is not None else "no time"}
        t = float(t)
        P = np.asarray(T_wc, dtype=np.float64)[:3, 3]
        k1 = len(self._pt) - 1
        late = self._miss(P, t, k1, p.max_gap_s)
        if "why" in late:
            return {"vote": None, "why": late["why"]}
        out = {"mismatch_mm": late["mismatch_mm"], "limit_mm": late["limit_mm"], "gap_s": late["gap_s"]}
        if late["mismatch_mm"] <= late["limit_mm"]:
            return {"vote": "agrees", **out}
        # the last poses may have slid before the loss (a slide is how a loss often begins): refused only when a base
        # ending early_s before the loss disagrees as well
        ke = int(np.searchsorted(self._pt, self._pt[k1] - p.early_s, side="right")) - 1
        early = self._miss(P, t, ke, p.max_gap_s + p.early_s) if ke >= 1 else {"why": "no pose before"}
        if "why" in early:
            return {"vote": None, "why": "the poses before the loss cannot confirm it: " + early["why"], **out}
        out.update(early_mismatch_mm=early["mismatch_mm"], early_limit_mm=early["limit_mm"], early_gap_s=early["gap_s"])
        return {"vote": "refuses" if early["mismatch_mm"] > early["limit_mm"] else "agrees", **out}

    def _miss(self, P: np.ndarray, t: float, k1: int, max_gap: float) -> dict[str, Any]:
        """The mismatch (mm) of a pose at ``P`` (mm), ``t`` from where the IMU carries accepted poses ``k1`` and its
        base, with its limit and gap; or ``{"why": ...}``."""
        p = self.params
        t1 = self._pt[k1]
        gap = t - t1
        if gap <= 0:
            return {"why": "no accepted pose before"}
        if gap > max_gap:
            return {"why": f"past what the IMU knows: a gap of {gap:.2f} s, {max_gap:g} s at most"}
        k0 = self._base(k1, t1)
        if k0 is None:
            return {"why": "no base pose"}
        t0 = self._pt[k0]
        if not self._unbroken(t0, t):
            return {"why": "a break (pause, rewind, cut or no frames)"}
        g_b, why = self._gravity(t)
        if g_b is None:
            return {"why": why}
        terms, why = self._terms(t0, t1, t, self._pT[k1][:3, :3])
        if terms is None:
            return {"why": why}
        Kf, KR, K1 = terms
        P0, P1 = self._pT[k0][:3, 3], self._pT[k1][:3, 3]
        dv_path = ((P - P1) / gap - (P1 - P0) / (t1 - t0)) / 1000.0
        dv_imu = Kf - KR @ g_b[1] + K1 * g_b[0]
        mismatch = float(np.linalg.norm(dv_path - dv_imu) * gap * 1000.0)
        return {"mismatch_mm": round(mismatch, 2), "limit_mm": round(p.limit(gap), 2), "gap_s": round(gap, 4)}

    # ------------------------------------------------------------------ helpers
    def _base(self, k: int, tk: float) -> int | None:
        """The latest accepted pose before pose ``k`` that is base_min_s to base_max_s older."""
        p = self.params
        j = k - 1
        while j >= 0 and tk - self._pt[j] < p.base_min_s:
            j -= 1
        if j < 0 or tk - self._pt[j] > p.base_max_s:
            return None
        return j

    def _unbroken(self, ta: float, tb: float) -> bool:
        """Frames were seen all along ``[ta, tb]`` (no hole longer than break_s)."""
        s = [x for x in self._seen if ta - 1e-9 <= x <= tb + 1e-9]
        if not s or s[0] > ta + 1e-6:
            s = [ta] + s
        if s[-1] < tb - 1e-6:
            s = s + [tb]
        return bool(np.max(np.diff(s)) <= self.params.break_s) if len(s) > 1 else True

    def _fill_rows(self, now: float) -> None:
        keep = []
        for k0, k1, k2 in self._todo:
            key = (self._pt[k0], self._pt[k1], self._pt[k2])
            if key in self._rows:
                continue
            if self._t.size and self._t[-1] < key[2] + self.params.imu_tol_s:
                keep.append((k0, k1, k2))  # the IMU has not reached it yet
                continue
            terms, _ = self._terms(*key, self._pT[k1][:3, :3])
            if terms is not None:
                Kf, KR, K1 = terms
                d1, d2 = key[1] - key[0], key[2] - key[1]
                dv = ((self._pT[k2][:3, 3] - self._pT[k1][:3, 3]) / d2
                      - (self._pT[k1][:3, 3] - self._pT[k0][:3, 3]) / d1) / 1000.0
                self._rows[key] = (np.hstack([np.eye(3) * K1, -KR]), dv - Kf)
        self._todo = keep[-200:]
        lo = now - self.params.fit_window_s
        if len(self._rows) > 4 * self.params.fit_window_s / 0.05:
            self._rows = {k: v for k, v in self._rows.items() if k[2] >= lo}

    def _gravity(self, t: float) -> tuple[tuple[np.ndarray, np.ndarray] | None, str]:
        """(gravity term (world), accelerometer bias (camera axes)) from the triples of the last fit_window_s."""
        p = self.params
        self._fill_rows(t)
        keys = [k for k in self._rows if t - p.fit_window_s <= k[2] <= t]
        if len(keys) < p.fit_min_rows or (keys and max(k[2] for k in keys) - min(k[0] for k in keys) < p.fit_min_span_s):
            return None, "gravity not yet known"
        A = np.concatenate([self._rows[k][0] for k in keys])
        y = np.concatenate([self._rows[k][1] for k in keys])
        w_prior = 0.05 / p.fit_bias_sigma
        Ap = np.hstack([np.zeros((3, 3)), np.eye(3) * w_prior])
        keep = np.ones(len(y), bool)
        x = np.zeros(6)
        for _ in range(4):
            x, *_ = np.linalg.lstsq(np.vstack([A[keep], Ap]), np.concatenate([y[keep], np.zeros(3)]), rcond=None)
            r = np.abs(y - A @ x)
            keep = r <= 4 * 1.4826 * np.median(r[keep]) + 1e-6
        g = x[:3]
        if not np.isfinite(x).all() or abs(float(np.linalg.norm(g)) - G0) > p.gravity_tol:
            return None, "gravity not yet known"
        return (g, x[3:]), ""

    def _terms(self, t0: float, t1: float, t2: float, R1: np.ndarray) -> tuple[tuple | None, str]:
        """Hat-weighted integrals over ``[t0, t2]`` (peak at ``t1``): (Kf, KR, K1) with
        ``dv_imu = Kf - KR @ bias + K1 * gravity`` (m/s), or (None, why)."""
        p = self.params
        ts = self._t
        tol = p.imu_tol_s
        if ts.size < 2 or ts[0] > t0 + tol or ts[-1] < t2 - tol:
            return None, "the IMU does not cover the interval"
        i0 = max(int(np.searchsorted(ts, t0, side="right")) - 1, 0)
        i1 = min(int(np.searchsorted(ts, t2, side="left")) + 1, ts.size)
        tw, ww, fw = ts[i0:i1], self._w[i0:i1], self._f[i0:i1]
        if tw.size < 2 or float(np.max(np.diff(tw))) > p.imu_max_gap_s:
            return None, "a hole in the IMU"
        why = self._accel_trouble(ts, self._f, i0, i1)
        if why:
            return None, why
        s = np.unique(np.concatenate([[t0, t1, t2], tw[(tw > t0) & (tw < t2)]]))
        w = np.column_stack([np.interp(s, tw, ww[:, j]) for j in range(3)])
        f = np.column_stack([np.interp(s, tw, fw[:, j]) for j in range(3)])
        dt = np.diff(s)
        inc = _exp_batch(0.5 * (w[:-1] + w[1:]) * dt[:, None])
        Q = np.empty((len(s), 3, 3))
        Q[0] = np.eye(3)
        for j in range(1, len(s)):
            Q[j] = Q[j - 1] @ inc[j - 1]
        c = int(np.searchsorted(s, t1))
        Rw = np.einsum("ij,njk->nik", R1 @ Q[c].T, Q)
        # the angular acceleration on the samples' own times (smoothed over 5 samples, ~13 ms), then at s
        lo, hi = max(i0 - 3, 0), min(i1 + 3, ts.size)
        tx, wx = ts[lo:hi], self._w[lo:hi]
        wp = np.concatenate([wx[:1].repeat(2, 0), wx, wx[-1:].repeat(2, 0)])
        ws = np.column_stack([np.convolve(wp[:, j], np.ones(5) / 5, "valid") for j in range(3)])
        alpha_x = np.gradient(ws, tx, axis=0) if len(tx) > 2 else np.zeros_like(ws)
        alpha = np.column_stack([np.interp(s, tx, alpha_x[:, j]) for j in range(3)])
        Wx = _skew(w)
        M = _skew(alpha) + Wx @ Wx
        acc = f + np.einsum("nij,j->ni", M, self._r)
        K = np.where(s <= t1, (s - t0) / (t1 - t0), (t2 - s) / (t2 - t1))
        q = np.zeros(len(s))  # trapezoid weights
        q[:-1] += 0.5 * dt
        q[1:] += 0.5 * dt
        wk = K * q
        Kf = np.einsum("n,nij,nj->i", wk, Rw, acc)
        KR = np.einsum("n,nij->ij", wk, Rw)
        return (Kf, KR, float(wk.sum())), ""

    def _accel_trouble(self, ts: np.ndarray, f: np.ndarray, i0: int, i1: int) -> str:
        """Why the accelerometer cannot be trusted on samples ``i0:i1`` ("" when it can)."""
        p = self.params
        fw = f[i0:i1]
        mag = np.linalg.norm(fw, axis=1)
        if np.any(mag > p.max_g * G0):
            return "a knock (above %g g)" % p.max_g
        med = float(np.median(mag))
        if not (0.6 * G0 <= med <= 1.6 * G0):
            return "an accelerometer that reads no hand's motion"
        lo, hi = max(i0 - 4, 0), min(i1 + 4, len(f))
        fx = f[lo:hi]
        if len(fx) >= 9:
            win = np.lib.stride_tricks.sliding_window_view(fx, 9, axis=0)  # (n-8, 3, 9)
            medf = np.median(win, axis=2)
            dev = np.linalg.norm(fx[4:-4] - medf, axis=1)
            if np.any(dev > p.knock_g * G0):
                return "a knock (a spike of %.1f g)" % (float(dev.max()) / G0)
        same = (fw[1:] == fw[:-1]) & (np.abs(fw[1:]) > p.sat_g * G0)
        run = same[1:] & same[:-1]
        if np.any(run):
            return "a saturated accelerometer"
        return ""
