"""Picture start: a start pose for the live tracker, found from the pictures beside the depth stage.

**Why.** Live tracking follows only some of the camera's pictures (about 11 a second of 60 on the development PC,
about 4 on a slow one). Between two followed pictures the hand moves 20-40 mm; the tracker's own prediction (constant
velocity, the gyro's rotation) was about 10 mm off on the owner's recordings, 35-60 mm while it tried to re-lock, and
ICP then failed and the scan stayed lost for most of a minute. A start found by following corners from the last
accepted picture into the new one was about 0.5 mm from where ICP then settled, and the time lost dropped from 91 % to
about 3 % on the slowed PC and from about 27 % to about 2 % on another real scan at normal speed (replays of
2026-12-19). ICP, its gates and the relocalisation rules still decide every pose: this only moves where ICP starts.

**The step** (:class:`PictureStart`, pure numpy / OpenCV; :meth:`PictureStart.run`). The reference is a picture the
tracker placed (the rectified left picture at the live scale, the matcher's depth map of it in mm and its pose
``T_wc``). For a new rectified left picture and the tracker's predicted relative motion ``X_pred`` (reference camera
-> new camera as a ``T_wc`` step, ``T_new = T_ref @ X``; its rotation the gyro's when the tracker has one):

1. up to ``n_corners`` Shi-Tomasi corners in the reference picture evened out with CLAHE, off the bright-ridge mask of
   :meth:`ohs.track.feature_odometry.FeatureOdometry._feature_mask` (laser lines and other bright thin ridges move
   with the scanner; the picture's border) and only where the reference's depth is valid; their 3D points from it;
2. pyramidal Lucas-Kanade into the new picture (window ``lk_win`` px, ``lk_levels`` levels), started where ``X_pred``
   puts the points, with a forward-backward check (``fb_max_px``); tracks landing on the new picture's ridge mask
   are dropped, and so are tracks that stayed put (under ``static_px``) where ``X_pred`` moves them by more than
   ``static_pred_px``: light fixed to the scanner (the dots, its own highlights on metal, dirt on the lens). When
   more than ``static_max_share`` of the kept tracks are such, the step is refused (``static_light``);
3. the pose: with a gyro rotation (``mode`` "gyro") the rotation is held at ``X_pred``'s and the translation found
   by a 2-point RANSAC plus reweighted least squares; without one PnP with RANSAC from ``X_pred``, refined
   (Levenberg-Marquardt) on its inliers;
4. gates: at least ``min_inliers`` inliers (reprojection under ``inlier_px``) and their RMS under ``max_rms_px``.

It returns ``X_rel`` (so that the start is ``T_ref @ X_rel``) or a reason: ``no_reference``, ``no_picture``,
``no_depth``, ``size_mismatch``, ``few_corners``, ``few_tracks``, ``static_light``, ``pose_failed``, ``few_inliers``,
``rms``.

**Beside the depth** (:class:`PictureStartRunner`, used by :class:`ohs.app.pipeline.FramePipeline` when a live
session switches it on, ``[live] picture_start``): the step needs the new picture's rectified left image and the
reference only, not the new picture's depth, so it runs on one worker thread from the moment the picture is
rectified while the matcher makes the depth, and is collected just before the tracker runs. A step not done within
``wait_ms`` of that moment, a failure or an error gives today's start (counted; an error logs one line per scan).
At most one step is in flight: while the last one still runs, the frame gets none (``busy``), and the end of a scan
never waits for one. The reference is the last picture the tracker accepted, at its accepted pose; its corners are
made on the worker right after it was accepted, from the CLAHE picture and mask its own step made. **Tracked state:**
a start further from the tracker's own prediction than ``max(far_mm, far_mm_s x`` the time since the reference
picture), or turned from it by more than ``far_deg_gyro`` (gyro mode) / ``far_deg_pnp`` (PnP), is not used
(``far_from_prediction``). **Weak views:** where the tracker's weak-view gate is consulted, it measures the move
from the start only when the step's evidence is strong (``weak_min_inliers`` inliers, RMS at most
``weak_max_rms_px``, inliers spanning at least ``weak_min_spread`` of the picture); otherwise from today's
prediction, exactly as without the start. **Carry while lost** (``carry``): while the tracker is lost, a followed picture whose step
passed the gates becomes the reference at its carried pose (unverified: only ICP's acceptance verifies a pose), so
that a loss longer than the reference stays in view can still be bridged. A step from a carried picture starts with
no translation and the gyro's rotation between the two pictures (each reference keeps the gyro rotation accumulated
since the last accepted pose; without one: no motion, PnP). After ``carry_max_fails`` failed steps in a row, or
``carry_max_s`` (4 s: until 2026-12-19 the time the free-space rule judged a re-lock) after the last accepted
picture, it goes back to the last accepted picture. Any accepted picture becomes the reference at its accepted pose.

**Limits.** The step follows what the pictures show. Light that moves with the scanner (the laser lines, the DOE
dot pattern, its own highlights) pulls it towards "no motion": the ridge mask removes the lines, and the static-light
guard (step 2) the rest where the prediction moves the picture by more than ``static_pred_px``. Measured on the
simulator (tests/test_track_picture_start.py, true depth, 4 pictures a second): with the dots lit in a dim room
(ambient 40) the step without the guard passed with starts 10-25 mm off ("no motion"); with it every such step is
refused (``static_light``; on the review's sphere 48-71 % of the tracks stayed put, in every honest picture 0 %) and
the scan is tracked as without the start; in a lit room (ambient 120) the starts were 0.4-2 mm off and the pose error
0.17 against 0.31 mm without. The guard cannot act where the prediction itself moves the picture by under
``static_pred_px`` (3 px; lost without a turn, or a hand at rest): it cannot tell the dots from a still scene, and the
step then proposes about the prediction, today's own start. In a carried chain the prediction is "no translation from
the carried picture", so where the dots dominate a chain can go on at a stale carried pose until ``carry_max_s``; the
free-space rule still judges every re-lock in that time.
A "no motion" start within the tracked state's distance limit (``far_*``: 75 mm after 0.25 s) is caught by the guard
only, not by the limit. On a picture without texture the step finds too few corners and today's start is used.

Poses are ``T_wc`` (frame C -> world, mm); the gyro rotation convention is the tracker's
(:meth:`ohs.track.markerless.MarkerlessTracker.track`).
"""
from __future__ import annotations

import collections
import logging
import queue
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from typing import Any, Callable

import cv2
import numpy as np

from ohs.geometry import invert_se3, make_se3, rotation_angle_deg

__all__ = ["PictureStartParams", "PictureStart", "Reference", "StepResult", "PictureStartRunner", "REASONS"]

log = logging.getLogger(__name__)

#: the reasons a step gives no start (StepResult.why), and the runner's own
REASONS = ("no_reference", "no_picture", "no_depth", "size_mismatch", "few_corners", "few_tracks", "static_light",
           "pose_failed", "few_inliers", "rms")
#: how many step times the runner keeps for its median and 90th percentile
COST_SAMPLES = 512


@dataclass(frozen=True)
class PictureStartParams:
    """Settings of the picture start (the module docstring). Pixel sizes are for the live picture (640 px wide);
    the defaults are those the replays of 2026-12-19 ended with."""

    n_corners: int = 200
    corner_quality: float = 0.01
    corner_block: int = 7
    lk_win: int = 15  # px; FeatureOdometry's 60 fps window (11 px, 3 levels) kept too few tracks over 250 ms
    lk_levels: int = 4
    lk_iterations: int = 30
    lk_eps: float = 0.01
    fb_max_px: float = 1.0  # forward-backward disagreement of a track
    inlier_px: float = 3.0  # RANSAC and the final count; above max_rms_px on purpose, or the RMS gate means nothing
    ransac_iterations: int = 100
    min_inliers: int = 30
    max_rms_px: float = 2.0
    mode: str = "gyro"  # "gyro": rotation held when the tracker has a gyro rotation (else PnP); "pnp": PnP always
    # light fixed to the scanner (the dots, its own highlights, lens dirt): a kept track that moved under static_px
    # where the predicted motion moves it more than static_pred_px is dropped; over static_max_share of them: refused
    # ("static_light"). The review's sphere with the dots lit: 48 %; every honest case: 0
    static_px: float = 0.5
    static_pred_px: float = 3.0
    static_max_share: float = 0.10
    # tracked state only: a start further from the tracker's own prediction than max(far_mm, far_mm_s x the time since
    # the reference picture), or turned from it by more than far_deg_gyro / far_deg_pnp, is not used
    # ("far_from_prediction"). On the owner's scans the start left the prediction by at most 25 mm (48 mm on the slowed
    # PC; 150-230 mm/s at most) and, without a gyro, by up to 13 degrees
    far_mm: float = 30.0
    far_mm_s: float = 300.0
    far_deg_gyro: float = 3.0
    far_deg_pnp: float = 20.0
    # on a weak view (the tracker's weak-view gate) the start is trusted only when the step's evidence is strong: at
    # least weak_min_inliers inliers, RMS at most weak_max_rms_px, and the inliers' bounding box at least
    # weak_min_spread of the picture; otherwise the gate measures from today's prediction, as without the start
    weak_min_inliers: int = 60
    weak_max_rms_px: float = 1.0
    weak_min_spread: float = 0.25
    wait_ms: float = 40.0  # longest wait for the step when the tracker is about to run; past it: today's start
    carry: bool = True
    carry_max_fails: int = 5
    carry_max_s: float = 4.0  # until 2026-12-19 the free-space rule judged re-locks in the first 4 s of a loss only
    seed: int = 0

    def __post_init__(self) -> None:
        if self.mode not in ("gyro", "pnp"):
            raise ValueError(f"mode must be 'gyro' or 'pnp', got {self.mode!r}")
        if int(self.min_inliers) < 6 or int(self.n_corners) < int(self.min_inliers):
            raise ValueError("need 6 <= min_inliers <= n_corners")
        if not (self.max_rms_px > 0 and self.inlier_px > 0 and self.fb_max_px > 0):
            raise ValueError("max_rms_px, inlier_px and fb_max_px must be positive")
        if int(self.lk_win) < 3 or int(self.lk_levels) < 0:
            raise ValueError("lk_win must be at least 3 and lk_levels at least 0")
        if not (self.wait_ms >= 0 and self.carry_max_s > 0 and int(self.carry_max_fails) >= 1):
            raise ValueError("need wait_ms >= 0, carry_max_s > 0 and carry_max_fails >= 1")
        if not (self.static_px >= 0 and self.static_pred_px >= 0 and 0 <= self.static_max_share <= 1):
            raise ValueError("need static_px >= 0, static_pred_px >= 0 and 0 <= static_max_share <= 1")
        if not (self.far_mm > 0 and self.far_mm_s >= 0 and self.far_deg_gyro > 0 and self.far_deg_pnp > 0):
            raise ValueError("need far_mm > 0, far_mm_s >= 0, far_deg_gyro > 0 and far_deg_pnp > 0")
        if not (int(self.weak_min_inliers) >= 1 and self.weak_max_rms_px > 0 and 0 <= self.weak_min_spread <= 1):
            raise ValueError("need weak_min_inliers >= 1, weak_max_rms_px > 0 and 0 <= weak_min_spread <= 1")


@dataclass
class Reference:
    """A picture the step follows from: rectified left picture (uint8), the matcher's depth of it (mm, 0 / NaN
    invalid), its pose ``T_wc`` and time. ``carried``: a pose carried by the step while lost (not verified)."""

    L: np.ndarray
    depth: np.ndarray | None
    T_wc: np.ndarray
    t: float | None = None
    carried: bool = False
    #: the gyro rotation accumulated from the tracker's last accepted pose to this picture (its prediction's
    #: rotation; identity for an accepted picture), None when there was none. A carried step starts from the
    #: difference to the new picture's (module docstring, "Carry")
    R_acc: np.ndarray | None = None
    _prep: Any = field(default=None, repr=False, compare=False)  # the step's corners of it (made once, by the step)
    _seen: Any = field(default=None, repr=False, compare=False)  # (CLAHE picture, ridge mask) made when it was new


@dataclass
class StepResult:
    """One step's outcome: ``X_rel`` (reference camera -> new camera, ``T_new = T_ref @ X_rel``) or None, and why
    not (``""`` when it passed). ``seen``: the new picture's CLAHE picture and ridge mask, kept for when it becomes
    a reference."""

    X_rel: np.ndarray | None
    why: str
    mode: str = ""
    info: dict = field(default_factory=dict)
    seen: Any = field(default=None, repr=False, compare=False)

    @property
    def ok(self) -> bool:
        return self.X_rel is not None


def _u8(L: np.ndarray) -> np.ndarray:
    L = np.asarray(L)
    if L.dtype == np.uint8:
        return L
    return np.clip(np.nan_to_num(L.astype(np.float64)), 0, 255).astype(np.uint8)


class PictureStart:
    """The step (module docstring). ``K`` the rectified left camera at the picture's size, ``image_size`` (w, h)."""

    def __init__(self, K: np.ndarray, image_size: tuple[int, int], params: PictureStartParams | None = None) -> None:
        from ohs.track.feature_odometry import FeatureOdometry

        self.params = p = params if params is not None else PictureStartParams()
        self.K = np.asarray(K, dtype=np.float64).reshape(3, 3).copy()
        self.w, self.h = int(image_size[0]), int(image_size[1])
        # one odometry object for its bright-ridge mask, its corner spacing and its CLAHE (nothing else of it is used)
        self._fo = FeatureOdometry(self.K, 1.0, (self.w, self.h))
        self._min_distance = float(self._fo._px["min_distance"])
        self._clahe = self._fo._clahe
        self._lk = dict(winSize=(int(p.lk_win), int(p.lk_win)), maxLevel=int(p.lk_levels),
                        criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, int(p.lk_iterations),
                                  float(p.lk_eps)))

    def mask(self, L: np.ndarray) -> np.ndarray:
        """Where a corner may sit (255) in a picture: off bright thin ridges and the border."""
        return self._fo._feature_mask(_u8(L), None)

    def _project(self, Xc: np.ndarray) -> np.ndarray:
        z = np.maximum(Xc[:, 2], 1e-6)
        return np.stack([self.K[0, 0] * Xc[:, 0] / z + self.K[0, 2], self.K[1, 1] * Xc[:, 1] / z + self.K[1, 2]], 1)

    def _prepare(self, ref: Reference) -> tuple:
        """``(why, CLAHE picture, corners (N, 2) float32, points (N, 3) mm, info)`` of a reference, made once."""
        if ref._prep is not None:
            return ref._prep
        p = self.params
        info: dict = {}
        Lk = _u8(ref.L)
        D = np.asarray(ref.depth, dtype=np.float32)
        if D.shape != (self.h, self.w):
            D = cv2.resize(D, (self.w, self.h), interpolation=cv2.INTER_NEAREST)
        dv = np.isfinite(D) & (D > 0)
        if not dv.any():
            ref._prep = ("no_depth", None, None, None, info)
            return ref._prep
        if ref._seen is not None:  # made by the step that followed it as the new picture
            A, m0 = ref._seen
        else:
            A, m0 = self._clahe.apply(Lk), self.mask(Lk)
        m = np.where(dv, m0, 0).astype(np.uint8)
        c = cv2.goodFeaturesToTrack(A, maxCorners=int(p.n_corners), qualityLevel=float(p.corner_quality),
                                    minDistance=self._min_distance, mask=m, blockSize=int(p.corner_block))
        info["n_corners"] = 0 if c is None else len(c)
        if c is None or len(c) < int(p.min_inliers):
            ref._prep = ("few_corners", A, None, None, info)
            return ref._prep
        uv0 = c.reshape(-1, 2).astype(np.float32)
        ui = np.round(uv0[:, 0]).astype(int).clip(0, self.w - 1)
        vi = np.round(uv0[:, 1]).astype(int).clip(0, self.h - 1)
        Z = D[vi, ui].astype(np.float64)
        X = np.stack([(uv0[:, 0] - self.K[0, 2]) / self.K[0, 0] * Z, (uv0[:, 1] - self.K[1, 2]) / self.K[1, 1] * Z,
                      Z], 1)
        ref._prep = ("", A, uv0, X, info)
        return ref._prep

    def _solve_t(self, R: np.ndarray, X: np.ndarray, uv: np.ndarray) -> tuple[np.ndarray | None, np.ndarray]:
        """Translation with the rotation ``R`` (reference -> new camera) held: 2-point RANSAC, then reweighted least
        squares (three rounds)."""
        p = self.params
        rng = np.random.default_rng(int(p.seed))  # per call: the same pair gives the same start
        Y = X @ R.T
        x = (uv[:, 0] - self.K[0, 2]) / self.K[0, 0]
        y = (uv[:, 1] - self.K[1, 2]) / self.K[1, 1]
        n = len(X)
        A = np.zeros((2 * n, 3))
        A[0::2, 0], A[0::2, 2] = 1.0, -x
        A[1::2, 1], A[1::2, 2] = 1.0, -y
        b = np.empty(2 * n)
        b[0::2], b[1::2] = x * Y[:, 2] - Y[:, 0], y * Y[:, 2] - Y[:, 1]
        thr = float(p.inlier_px)

        def res(t: np.ndarray) -> np.ndarray:
            return np.linalg.norm(self._project(Y + t) - uv, axis=1)

        def lsq(idx: np.ndarray, t: np.ndarray) -> np.ndarray:
            rows = np.stack([2 * idx, 2 * idx + 1], 1).ravel()
            wts = np.repeat(1.0 / np.maximum(Y[idx, 2] + t[2], 1e-3), 2)
            sol, *_ = np.linalg.lstsq(A[rows] * wts[:, None], b[rows] * wts, rcond=None)
            return sol

        k = max(1, int(p.ransac_iterations))
        S = np.stack([rng.choice(n, 2, replace=False) for _ in range(k)])
        rows = np.stack([2 * S[:, 0], 2 * S[:, 0] + 1, 2 * S[:, 1], 2 * S[:, 1] + 1], 1)
        As, bs = A[rows], b[rows]
        M = np.einsum("kri,krj->kij", As, As) + 1e-9 * np.eye(3)
        v = np.einsum("kri,kr->ki", As, bs)
        Ts = np.linalg.solve(M, v[..., None])[..., 0]
        P = Y[None, :, :] + Ts[:, None, :]
        z = np.maximum(P[..., 2], 1e-6)
        e = np.hypot(self.K[0, 0] * P[..., 0] / z + self.K[0, 2] - uv[None, :, 0],
                     self.K[1, 1] * P[..., 1] / z + self.K[1, 2] - uv[None, :, 1])
        best = int(np.argmax((e < thr).sum(1)))
        inl = e[best] < thr
        if inl.sum() < 3:
            return None, inl
        t = Ts[best]
        for _ in range(3):
            t = lsq(np.flatnonzero(inl), t)
            inl = res(t) < thr
            if inl.sum() < 3:
                return None, inl
        return t, inl

    def run(self, ref: Reference | None, L_new: np.ndarray | None, X_pred: np.ndarray, have_gyro: bool) -> StepResult:
        """The step from ``ref`` to the picture ``L_new``, its flow started at ``X_pred`` (module docstring)."""
        p = self.params
        mode = "gyro" if (p.mode == "gyro" and have_gyro) else "pnp"
        t0 = time.perf_counter()
        if ref is None:
            return StepResult(None, "no_reference", mode)
        if L_new is None or ref.L is None:
            return StepResult(None, "no_picture", mode)
        if ref.depth is None:
            return StepResult(None, "no_depth", mode)
        if np.shape(L_new)[:2] != (self.h, self.w) or np.shape(ref.L)[:2] != (self.h, self.w):
            return StepResult(None, "size_mismatch", mode)
        why, A, uv0, X, pinfo = self._prepare(ref)
        info: dict = dict(pinfo)
        if why:
            return StepResult(None, why, mode, info)
        X_pred = np.asarray(X_pred, dtype=np.float64).reshape(4, 4)
        Tnk0 = invert_se3(X_pred)  # reference camera -> new camera, as points: X_new = R X + t
        Xn = X @ Tnk0[:3, :3].T + Tnk0[:3, 3]
        p_init = self._project(Xn).astype(np.float32)
        bad = (Xn[:, 2] < 1.0) | ~np.isfinite(p_init).all(1)
        p_init[bad] = uv0[bad]
        Ln = _u8(L_new)
        B = self._clahe.apply(Ln)
        mn = self.mask(Ln)
        seen = (B, mn)
        p1, st, _ = cv2.calcOpticalFlowPyrLK(A, B, uv0.reshape(-1, 1, 2), p_init.reshape(-1, 1, 2).copy(),
                                             flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **self._lk)
        pb, st2, _ = cv2.calcOpticalFlowPyrLK(B, A, p1, uv0.reshape(-1, 1, 2).copy(),
                                              flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **self._lk)
        p1, pb = p1.reshape(-1, 2), pb.reshape(-1, 2)
        fb = np.linalg.norm(pb - uv0, axis=1)
        inside = (p1[:, 0] >= 0) & (p1[:, 0] < self.w - 1) & (p1[:, 1] >= 0) & (p1[:, 1] < self.h - 1)
        keep = (st.ravel() == 1) & (st2.ravel() == 1) & (fb < float(p.fb_max_px)) & inside
        ki = np.flatnonzero(keep)
        keep[ki[mn[p1[ki, 1].astype(int), p1[ki, 0].astype(int)] == 0]] = False  # onto the new picture's ridges
        # light fixed to the scanner: tracks that stayed put where the predicted motion moves them
        static = keep & (np.linalg.norm(p1 - uv0, axis=1) < float(p.static_px)) & (
            np.linalg.norm(p_init - uv0, axis=1) > float(p.static_pred_px))
        n_keep = int(keep.sum())
        info["static_share"] = round(float(static.sum()) / n_keep, 4) if n_keep else 0.0
        if n_keep and info["static_share"] > float(p.static_max_share):
            info["n_tracks"] = n_keep
            info["ms"] = 1e3 * (time.perf_counter() - t0)
            return StepResult(None, "static_light", mode, info, seen)
        keep &= ~static
        info["n_tracks"] = int(keep.sum())
        if keep.sum() < int(p.min_inliers):
            info["ms"] = 1e3 * (time.perf_counter() - t0)
            return StepResult(None, "few_tracks", mode, info, seen)
        Xk, uv = X[keep], p1[keep].astype(np.float64)
        R = t = None
        if mode == "gyro":
            R = Tnk0[:3, :3]
            t, inl = self._solve_t(R, Xk, uv)
        else:
            rv0, _ = cv2.Rodrigues(Tnk0[:3, :3])
            ok, rv, tv, idx = cv2.solvePnPRansac(Xk, uv, self.K, None, rv0.copy(), Tnk0[:3, 3].reshape(3, 1).copy(),
                                                 useExtrinsicGuess=True, iterationsCount=int(p.ransac_iterations),
                                                 reprojectionError=float(p.inlier_px), flags=cv2.SOLVEPNP_ITERATIVE)
            inl = np.zeros(len(Xk), bool)
            if ok and idx is not None and len(idx) >= 6:
                inl[idx.ravel()] = True
                rv, tv = cv2.solvePnPRefineLM(Xk[inl], uv[inl], self.K, None, rv, tv)
                R, t = cv2.Rodrigues(rv)[0], tv.ravel()
        if t is None or not (np.all(np.isfinite(t)) and np.all(np.isfinite(R))):
            info["n_inliers"] = int(np.count_nonzero(inl))
            info["ms"] = 1e3 * (time.perf_counter() - t0)
            return StepResult(None, "pose_failed", mode, info, seen)
        r = np.linalg.norm(self._project(Xk @ R.T + t) - uv, axis=1)
        inl = r < float(p.inlier_px)
        info["n_inliers"] = int(inl.sum())
        info["rms_px"] = float(np.sqrt(np.mean(r[inl] ** 2))) if inl.any() else None
        if inl.any():  # how much of the picture the inliers span (their bounding box's share of it)
            span = uv[inl].max(0) - uv[inl].min(0)
            info["spread"] = round(float(span[0] * span[1]) / float(self.w * self.h), 4)
        info["ms"] = 1e3 * (time.perf_counter() - t0)
        if inl.sum() < int(p.min_inliers):
            return StepResult(None, "few_inliers", mode, info, seen)
        if not info["rms_px"] < float(p.max_rms_px):
            return StepResult(None, "rms", mode, info, seen)
        Tnk = np.eye(4)
        Tnk[:3, :3], Tnk[:3, 3] = R, t
        return StepResult(invert_se3(Tnk), "", mode, info, seen)


@dataclass
class _Job:
    """One frame's step: what it started from, and how it ended."""

    tracker: Any
    frame: int
    lost: bool
    ref: Reference | None
    carried: bool
    L: np.ndarray
    t: float | None
    why: str = ""  # a reason found before or instead of using the step (no reference, busy, late, far ...)
    future: Future | None = None
    collected: bool = False
    step: StepResult | None = None  # the step's result, once collected in time
    T_start: np.ndarray | None = None  # given to the tracker
    counted: bool = True  # False: the tracker's first frame (no attempt; its picture may become the reference)
    T_pred: np.ndarray | None = None  # the tracker's own prediction for this frame (world)
    R_acc: np.ndarray | None = None  # the gyro rotation from the last accepted pose to this picture (lost state)


class _Worker:
    """One daemon thread that runs the submitted calls in order. (A ThreadPoolExecutor's threads are not daemons and
    are joined when the program ends: a hung step would hold up its end.)"""

    def __init__(self, name: str) -> None:
        self._q: queue.SimpleQueue = queue.SimpleQueue()
        self.thread = threading.Thread(target=self._loop, name=name, daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            fut, fn, args = item
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(*args))
            except BaseException as e:  # noqa: BLE001 - handed to whoever collects the future
                fut.set_exception(e)

    def submit(self, fn: Callable, *args: Any) -> Future:
        fut: Future = Future()
        self._q.put((fut, fn, args))
        return fut

    def pending(self) -> int:
        """Calls submitted and not yet started."""
        return self._q.qsize()

    def shutdown(self, wait: bool = True) -> None:
        """Drop the calls not yet started and end the thread (after the call in flight; ``wait``: wait for that)."""
        while True:
            try:
                item = self._q.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                item[0].cancel()
        self._q.put(None)
        if wait:
            self.thread.join()


def _stat(values: Any) -> dict:
    v = list(values)
    return {"median": round(float(np.median(v)), 2) if v else None,
            "p90": round(float(np.percentile(v, 90)), 2) if v else None, "samples": len(v)}


class PictureStartRunner:
    """The step beside the depth stage, its reference, the carry while lost and its numbers (module docstring).

    Per frame, in this order, from the pipeline's thread: :meth:`begin` (as soon as the left picture is rectified),
    :meth:`collect` (just before the tracker runs; the start pose or None), :meth:`after_frame` (after the tracker).
    The tracker must have ``predict_motion(t, R_prior)`` and ``picture_start_state()``
    (:class:`ohs.track.markerless.MarkerlessTracker`). Nothing here raises: an error gives today's start. At most one
    step is in flight: while the last one still runs, a frame gets none ("busy")."""

    def __init__(self, K: np.ndarray, image_size: tuple[int, int], params: PictureStartParams | None = None,
                 step: Callable[[Reference, np.ndarray, np.ndarray, bool], StepResult] | None = None) -> None:
        self.params = params if params is not None else PictureStartParams()
        self.step = PictureStart(K, image_size, self.params)
        self._run_step = step if step is not None else self.step.run  # tests put a slow or failing step here
        self._pool: _Worker | None = None
        self._step_fut: Future | None = None  # the last step submitted (at most one in flight)
        self._prep_fut: Future | None = None  # the last reference preparation submitted
        self.ref: Reference | None = None  # the last accepted picture
        self.carry: Reference | None = None  # while lost: the carried reference (None: none)
        self._carry_fails = 0
        self._carry_n = 0
        self._t_anchor: float | None = None
        self._job: _Job | None = None
        self._logged = False
        self._cost: collections.deque = collections.deque(maxlen=COST_SAMPLES)
        self._prep_cost: collections.deque = collections.deque(maxlen=COST_SAMPLES)
        self._waits: collections.deque = collections.deque(maxlen=COST_SAMPLES)
        self._last_wait: float | None = None
        self.last_start_strong: bool = False  # the last start given by collect: its step's evidence was strong
        self.counts: dict[str, Any] = {
            "attempts": 0, "used": 0, "not_used": {}, "late": 0, "errors": 0,
            "lost_state": {"attempts": 0, "used": 0},
            "carried": {"ok": 0, "failed": 0},
            "chains": {"started": 0, "gave_up_fails": 0, "gave_up_time": 0, "ended_accepted": 0},
            "relocks_from_carried": 0,
            "weak_view": {"trusted": 0, "not_trusted": 0},
        }

    # ------------------------------------------------------------------ counting
    def _not_used(self, why: str) -> None:
        d = self.counts["not_used"]
        d[why] = d.get(why, 0) + 1

    def _error(self, where: str, e: BaseException, count: bool = True) -> None:
        if count:
            self.counts["errors"] += 1
        if not self._logged:
            self._logged = True
            log.warning("the picture start failed (%s: %s: %s): today's start is used for that frame", where,
                        type(e).__name__, e)

    def stats(self) -> dict:
        """The numbers (cheap: running counters and bounded samples of times)."""
        c = self.counts
        return {"on": True, "attempts": int(c["attempts"]), "used": int(c["used"]), "not_used": dict(c["not_used"]),
                "late": int(c["late"]), "errors": int(c["errors"]),
                "cost_ms": _stat(self._cost), "prepare_ms": _stat(self._prep_cost), "waited_ms": _stat(self._waits),
                "wait_limit_ms": float(self.params.wait_ms),
                "lost_state": dict(c["lost_state"]), "carried": dict(c["carried"]), "chains": dict(c["chains"]),
                "relocks_from_carried": int(c["relocks_from_carried"]), "weak_view": dict(c["weak_view"])}

    def take_wait(self) -> float | None:
        """How long the last :meth:`collect` waited for its step (ms; None: it had no step to wait for), once."""
        w, self._last_wait = self._last_wait, None
        return w

    # ------------------------------------------------------------------ the worker
    def _submit(self, fn: Callable, *args: Any) -> Future:
        if self._pool is None:
            self._pool = _Worker("ohs-picstart-0")
        return self._pool.submit(fn, *args)

    def _worker_busy(self) -> bool:
        return any(f is not None and not f.done() for f in (self._step_fut, self._prep_fut))

    def _timed_step(self, ref: Reference, L: np.ndarray, X_pred: np.ndarray, have: bool) -> StepResult:
        t0 = time.perf_counter()
        try:
            return self._run_step(ref, L, X_pred, have)
        finally:
            self._cost.append(1e3 * (time.perf_counter() - t0))  # deque.append: safe from the worker thread

    def _timed_prepare(self, ref: Reference) -> None:
        t0 = time.perf_counter()
        try:
            self.step._prepare(ref)
        except Exception:  # noqa: BLE001 - the step makes it again, and reports, when it needs it
            ref._prep = None
        finally:
            self._prep_cost.append(1e3 * (time.perf_counter() - t0))

    def _prepare_soon(self, ref: Reference) -> None:
        """The reference's corners and their depth, made on the worker between frames (not in the next step). Not
        while the worker is still busy (a slow or hung step): nothing piles up, and the step makes them itself."""
        if self._worker_busy():
            return
        self._prep_fut = self._submit(self._timed_prepare, ref)

    def _end_chain(self, why: str) -> None:
        if self.carry is not None:
            self.counts["chains"][why] += 1
        self.carry = None
        self._carry_fails = self._carry_n = 0

    # ------------------------------------------------------------------ per frame
    def begin_failed(self, tracker: Any, e: BaseException) -> None:
        """This frame's step could not even be begun (its gyro rotation failed): today's start, counted."""
        if self._job is not None and self._job.counted and not self._job.collected:
            self._not_used("dropped")
        self._job = None
        try:
            counted = bool(tracker.picture_start_state()["initialized"])
        except Exception:  # noqa: BLE001
            counted = True
        if counted:
            self.counts["attempts"] += 1
        self._error("begin", e, count=counted)

    def begin(self, tracker: Any, L: np.ndarray, t: float | None, R_prior: np.ndarray | None) -> None:
        """Start the step for this frame (or note why there is none). A frame the tracker will register as its first
        is no attempt."""
        if self._job is not None and self._job.counted and not self._job.collected:  # the frame before ended early
            self._not_used("dropped")
        self._job = None
        attempted = False
        try:
            st = tracker.predict_motion(t, R_prior)
            L = np.array(L, dtype=np.uint8, copy=True)  # the worker's own copy (and the next reference's)
            if st is None:  # the tracker's first frame: no attempt, but its picture may become the reference
                self._job = _Job(tracker, -1, False, None, False, L, t, counted=False)
                return
            lost = int(st["lost"]) > 0
            self.counts["attempts"] += 1
            attempted = True
            if lost:
                self.counts["lost_state"]["attempts"] += 1
            ref, carried, why = None, False, ""
            if not lost and self.carry is not None:  # tracked again without an accepted picture seen: not expected
                self._end_chain("ended_accepted")
            if lost and self.carry is not None:
                if t is not None and self._t_anchor is not None and float(t) - self._t_anchor > self.params.carry_max_s:
                    self._end_chain("gave_up_time")  # back to the last accepted picture
                else:
                    ref, carried = self.carry, True
            T_last = np.asarray(st["T_last"], dtype=np.float64)
            if ref is None:
                ref = self.ref
                if ref is None or not np.array_equal(ref.T_wc, T_last):
                    ref, why = None, "no_reference"  # none yet, or the tracker's last pose is not the reference's
            have = bool(st["have_gyro"])
            X_now = np.asarray(st["X_pred"], dtype=np.float64).reshape(4, 4)
            X_pred = X_now
            if carried:
                # from the carried picture: no translation, and the gyro's rotation between it and this picture (the
                # tracker's own prediction is from its last accepted pose, where the scan was lost); without a gyro
                # rotation for both: no motion, PnP
                if have and ref.R_acc is not None:
                    X_pred = make_se3(np.asarray(ref.R_acc).T @ X_now[:3, :3])
                else:
                    X_pred, have = np.eye(4), False
            job = _Job(tracker, int(st["frame"]), lost, ref, carried, L, t, why, T_pred=T_last @ X_now,
                       R_acc=X_now[:3, :3].copy() if (lost and bool(st["have_gyro"])) else None)
            self._job = job
            if why:
                return
            if self._step_fut is not None and not self._step_fut.done():
                job.why = "busy"  # the last step still runs: never more than one in flight
                return
            job.future = self._step_fut = self._submit(self._timed_step, ref, L, X_pred, have)
        except Exception as e:  # noqa: BLE001 - never the reason a frame fails
            self._job = None
            if not attempted:
                self.counts["attempts"] += 1
            self._error("begin", e)

    def strong(self, step: StepResult) -> bool:
        """The step's own evidence is strong enough to trust its start on a weak view (params ``weak_*``)."""
        p, i = self.params, step.info
        try:
            return (int(i.get("n_inliers", 0)) >= int(p.weak_min_inliers) and i.get("rms_px") is not None
                    and float(i["rms_px"]) <= float(p.weak_max_rms_px)
                    and float(i.get("spread", 0.0)) >= float(p.weak_min_spread))
        except (TypeError, ValueError):
            return False

    def _far(self, job: _Job, step: StepResult, T: np.ndarray) -> bool:
        """Tracked state: the start is further from the tracker's own prediction than the limits (params)."""
        p = self.params
        D = invert_se3(job.T_pred) @ T
        mm, deg = float(np.linalg.norm(D[:3, 3])), float(rotation_angle_deg(D[:3, :3]))
        dt = 0.0
        if job.t is not None and job.ref is not None and job.ref.t is not None:
            dt = max(0.0, float(job.t) - float(job.ref.t))
        lim_mm = max(float(p.far_mm), float(p.far_mm_s) * dt)
        lim_deg = float(p.far_deg_gyro) if step.mode == "gyro" else float(p.far_deg_pnp)
        step.info["from_prediction"] = {"mm": round(mm, 2), "deg": round(deg, 3), "limit_mm": round(lim_mm, 1)}
        return not (mm <= lim_mm and deg <= lim_deg)

    def collect(self, tracker: Any) -> np.ndarray | None:
        """The start pose for the tracker about to run (``T_wc``), or None: today's start."""
        job = self._job
        self.last_start_strong = False
        if job is None or job.collected:
            return None
        job.collected = True
        if not job.counted:
            return None
        try:
            if job.why:
                self._not_used(job.why)
                return None
            if tracker is not job.tracker or int(tracker.picture_start_state()["frame"]) != job.frame:
                job.why = "state_changed"
                self._not_used(job.why)
                return None
            t0 = time.perf_counter()
            try:
                step = job.future.result(timeout=max(0.0, float(self.params.wait_ms)) / 1e3)
            except FutureTimeoutError:
                job.why = "late"
                self.counts["late"] += 1
                return None
            finally:
                self._last_wait = 1e3 * (time.perf_counter() - t0)
                self._waits.append(self._last_wait)
            job.step = step
            if not step.ok:
                self._not_used(step.why or "pose_failed")
                return None
            T = job.ref.T_wc @ step.X_rel
            if not np.all(np.isfinite(T)):
                job.why = "pose_failed"
                self._not_used(job.why)
                return None
            if not job.lost and self._far(job, step, T):
                job.why = "far_from_prediction"
                self._not_used(job.why)
                return None
            job.T_start = T
            self.last_start_strong = self.strong(step)
            return T.copy()
        except Exception as e:  # noqa: BLE001
            job.why = "error"
            self._error("collect", e)
            return None

    def after_frame(self, tracker: Any, res: Any, depth: np.ndarray | None, t: float | None) -> str | None:
        """After the tracker: the reference and the carry follow what it did. ``res`` is the frame's result;
        ``depth`` the matcher's depth map of the frame. Returns why the frame had no picture start (None: it had)."""
        job, self._job = self._job, None
        why = None
        # this frame's outcome is counted here (not yet in collect): an error before that counts as its outcome
        pending = job is not None and job.counted and (not job.collected or job.T_start is not None)
        try:
            if job is not None and not job.counted:
                pass
            elif job is not None and not job.collected:  # the tracker never asked (an early end): not used
                job.collected = True
                self._not_used("not_asked")
                pending = False
                why = "not_asked"
            used = False
            if job is not None and job.T_start is not None:
                lr = getattr(job.tracker, "last_result", None)
                used = lr is not None and (lr.info or {}).get("start") == "picture"
                if used:
                    self.counts["used"] += 1
                    if job.lost:
                        self.counts["lost_state"]["used"] += 1
                    w = (lr.info or {}).get("picture_start_weak")
                    if w in self.counts["weak_view"]:
                        self.counts["weak_view"][w] += 1
                else:
                    self._not_used("tracker_no_start")  # the tracker ended before it formed a start (no depth ...)
                pending = False
            if job is not None and job.counted and why is None and not used:
                why = job.why or (job.step.why if job.step is not None and not job.step.ok else None) or "tracker_no_start"
            if job is not None and job.carried and job.step is not None:
                self.counts["carried"]["ok" if job.step.ok else "failed"] += 1
            st = tracker.picture_start_state()
            accepted = (res is not None and res is getattr(tracker, "last_result", None) and bool(res.ok)
                        and st.get("initialized", True) and int(st["lost"]) == 0
                        and np.array_equal(np.asarray(st["T_last"]), np.asarray(res.T_wc)))
            seen = job.step.seen if (job is not None and job.step is not None) else None
            if accepted:
                if job is not None and used and job.carried:
                    self.counts["relocks_from_carried"] += 1
                self._end_chain("ended_accepted")
                L = job.L if job is not None else None
                if L is not None and depth is not None:
                    self.ref = Reference(L, np.array(depth, dtype=np.float32, copy=True),
                                         np.array(st["T_last"], dtype=np.float64, copy=True), t, R_acc=np.eye(3),
                                         _seen=seen)
                    self._prepare_soon(self.ref)
                else:
                    self.ref = None  # its picture or depth is not known: no start until the next accepted one
                return why
            if job is None or not job.lost or not self.params.carry:
                return why
            if job.step is not None and job.step.ok and job.T_start is not None and depth is not None:
                # this picture becomes the reference, at its carried (unverified) pose
                if self.carry is None:
                    self.counts["chains"]["started"] += 1
                    self._t_anchor = None if self.ref is None else self.ref.t
                    self._carry_n = 0
                self.carry = Reference(job.L, np.array(depth, dtype=np.float32, copy=True), job.T_start.copy(), t,
                                       carried=True, R_acc=job.R_acc, _seen=seen)
                self._prepare_soon(self.carry)
                self._carry_n += 1
                self._carry_fails = 0
                if self._t_anchor is None:
                    self._t_anchor = t
            elif job.carried and job.step is not None and not job.step.ok:
                self._carry_fails += 1  # the reference stays; after N failed steps in a row: the accepted one
                if self._carry_fails >= int(self.params.carry_max_fails):
                    self._end_chain("gave_up_fails")
        except Exception as e:  # noqa: BLE001
            self._error("after_frame", e, count=pending)
        return why

    # ------------------------------------------------------------------ lifecycle
    def reset_reference(self) -> None:
        """Forget the reference and the carry (a new scan, a rewind); the numbers stay."""
        if self._job is not None and self._job.counted and not self._job.collected:
            self._not_used("dropped")
        self._job = None
        self.ref = None
        self.carry = None
        self._carry_fails = self._carry_n = 0
        self._t_anchor = None

    def close(self) -> None:
        """End the worker thread. A step still in flight is not waited for (it reads only its own copies): a hung
        step never holds up the end of a scan."""
        pool, self._pool = self._pool, None
        if pool is not None:
            busy = self._step_fut is not None and not self._step_fut.done()
            pool.shutdown(wait=not busy)

    @property
    def worker_alive(self) -> bool:
        return self._pool is not None
