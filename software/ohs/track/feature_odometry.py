"""Feature odometry: the scanner's pose from the pictures' own detail, for when the dense depth is too sparse for ICP.

Made for scans without the dot pattern (ENGINE_PLAN X4h; the no-dots study of 2026-12-13/14, work folder
``D:/OpenHandScan-work/scratch/nodots``). With no projected pattern in a dim room the stereo matcher's filtered
depth, which :class:`ohs.track.markerless.MarkerlessTracker` registers, covered 0.14 to 1.2 % of the picture on the
real scans, too little for ICP; the pictures themselves still hold corners and edges (cables, box edges, print,
wood grain) that can be followed. This module follows them. It does not fuse anything and keeps no depth model:
the caller decides what a pose is used for.

**Method** (:meth:`FeatureOdometry.process`, per frame, rectified pair):

1. Both pictures are evened out with CLAHE (on the real scans it raised the corners with a stereo depth from 6-94 to
   47-115 a frame and the frame-to-frame KLT survival 2.5 to 7.6 times).
2. A mask of where no feature may sit: the caller's laser pixels (dilated), the odometry's own bright thin ridges
   (white top-hat; laser light moves with the scanner, so a feature on it would pull the pose towards no motion),
   the picture's border and the black outside of the rectified picture. Without it 23 to 94 % of the corners sat on
   laser light on the real scans. Tracks that move onto the mask are dropped.
3. The tracks of the last frame are followed into this one with pyramidal Lucas-Kanade (started where the
   predicted pose puts their landmarks), with a forward-backward check.
4. The pose: PnP with RANSAC (fixed seed) against the tracks' landmarks (world points), from the predicted pose
   (the gyro rotation if one is given, the last step's translation), refined on its inliers (Levenberg-Marquardt).
   With a gyro increment the rotation is then taken mostly from the gyro chain (``rot_alpha`` of the PnP's
   rotation, 0.1, a complementary filter) and the translation solved again with that rotation (linear least
   squares). Without a gyro the rotation is PnP's. Outliers are dropped.
5. Gates: at least ``min_inliers`` inliers, and a step from the prediction under ``max_jump_mm`` / ``max_jump_deg``.
6. Fewer than ``refill_below`` tracks: new corners (Shi-Tomasi) off the mask get a depth by normalised
   cross-correlation along the same row of the right picture (sub-pixel, with a uniqueness test, depth within
   ``depth_min_mm`` .. ``depth_max_mm``) and become landmarks in the world at this frame's pose.
7. A keyframe (a reduced picture, its tracks' positions and landmarks, its pose) is kept when the pose has moved
   ``keyframe_move_mm`` or turned ``keyframe_turn_deg`` from every kept one.

**After a loss** (any gate failing, or a picture with nothing to follow) the frame is reported lost with its reason
and **no pose**: the odometry never holds a pose or invents one. Every following frame, and the failing frame itself,
tries to **relocalise**: first against the last frame followed before the loss, then against the stored keyframes,
ranked by how close their orientation is to the gyro-propagated orientation (with a gyro; the rotation since the
last good pose is chained through the loss) and by how alike a small thumbnail of the picture is. For each of these
references (``reloc_tries`` keyframes) the reference's tracks are followed from its picture into this one
(Lucas-Kanade over ``reloc_levels`` pyramid levels, started where its landmarks fall at the reference's position
turned by the gyro orientation, forward-backward check) and PnP with RANSAC is run against its landmarks. The frame is placed only when that proves the pose: a finite pose, at least
``reloc_min_inliers`` inliers, an inlier share of ``reloc_min_ratio``, and with a gyro orientation a rotation within
``reloc_max_gyro_deg`` of it. Without one (no gyro, more than ``reloc_max_gyro_gap`` frames without it during the
loss, or a loss that began with ``gyro_disagrees``) nothing checks the rotation, so the proof must be stronger in the
same frame: twice the inliers (``reloc_nogyro_factor``) spread over at least 3 of the picture's 4 quadrants. (This
was chosen over "unverified until N frames confirm" because a repeated texture would also confirm itself frame after
frame, while a wrong match on a repeated patch is usually local in the picture, and because the caller then gets a
plain yes or no.) Otherwise it stays lost. On the hand-held recordings the losses
came where the scanner was lifted out of range (no laser points, 3-5 % depth); the phase-1 prototype's "hold the
pose and re-seed" smeared the box top of 220744 into layers there, which this rule replaces.

**Hand-over** (the caller's pose is authoritative): :meth:`start` makes the next frame the first, at a given pose;
:meth:`set_pose` says where the frame last processed was. When following, the landmarks and keyframes are moved
rigidly with the correction, so the odometry and the caller keep one world; when lost, the landmarks are seeded
from that frame at that pose and the keyframes, whose relation to the caller's world is unknown, are dropped.
Poses given are checked (finite, rigid). :meth:`reset` forgets the start pose too.

**Conventions.** Poses are ``T_wc`` (4x4, mm): camera frame C (the rectified left camera, x right, y down, z
forward) to world, ``X_w = T_wc @ X_c``, as :class:`~ohs.track.markerless.MarkerlessTracker` (whose world is the
first frame's camera; here the same unless :meth:`start` gives another). The gyro increment ``R_gyro`` is the
tracker's ``R_prior``: the rotation from the previous processed frame's camera to this one's, ``v_prev = R @ v_cur``
(:meth:`ohs.track.imu_prior.GyroPredictor.relative_rotation`).

**Sizes and cost.** Any size; pixel settings are given for a 1280 px wide picture and scaled with the width
(``OdometryParams.at_width``). Keyframe pictures are kept at half size above 640 px (about 256 kB each at 1280 x
800, at most ``max_keyframes``). Measured on this mini PC's processor (Ryzen 7 7735U, CPU, 2026-12-14), the odometry
alone, a frame of 220726: about 85 ms (median; p95 99 ms) at 1280 x 800, about 34 ms (p95 43 ms) at 640 x 400 (before
the review fixes); a lost frame costs less. Most of it is the stereo matching of new corners (one NCC search per corner in
Python, done every frame because the real scans never reach ``refill_below`` tracks with a depth).

**Measured** (real recordings of 2026-12-13, 1280 x 800, every frame at 60 fps, gyro-weighted, the engine's laser
lines as ``laser_mask``; the laser points placed at the odometry's poses, no ground truth; after the review fixes of
2026-12-14). 220726: 641 of 770 frames followed (2 relocalisations, one after a 30-frame loss at 191; the last 99
frames lost: fast motion, never proven again), inliers median 97 (p10 50); desk points within 1.16 mm of one plane
(median; p95 5.5 mm), per-frame desk offset spread 2.2 mm (std), box top 67.1 mm above the desk and 0.8 deg from
parallel. 220744: 282 of 732 (lost at 282 where the scanner was lifted out of range, and not relocalised in the 450
frames after: no keyframe matched), desk 1.21 / p95 6.4 mm, spread 1.7 mm, box top 66.6 mm and 0.5 deg. Before the
fixes (ridge mask grown by 6 px, not 11): 668 and 282 frames, desk 1.22 / 5.4 and 1.21 / 6.4 mm, spread 2.4 and 2.1
mm. 220801 (plain desk, before the fixes): 84 of 410 (inliers median 44). The phase-1
prototype ("hold and re-seed") had followed more frames (755, 656) but with worse spreads (desk p95 9.7 / 6.6 mm,
spread 3.5 / 4.4 mm) and a box top of 220744 smeared to 38.8 mm. Pure PnP rotation (no gyro, prototype) was worse:
desk median 2.17 mm, box top 4.9 deg off.

**Limits.** No ground truth on the real scans (the desk and box numbers are consistency only); the gyro calibration
was "Poor" (0.72 deg), and the rotation leans on it; a plain desk gave only 47 to 62 corners with a depth a frame
(220801, 220813), close to what PnP needs (220801 lost after 84 frames); there is no loop closure or bundle
adjustment, so the pose drifts slowly; the stereo depth of a landmark comes from one frame. The relocaliser follows
patches by optical flow: it finds only places a keyframe saw from a similar distance and direction (on 220744 it did
not find the desk again after the scanner had been lifted away); a caller that knows the pose (ICP) can re-anchor
with :meth:`set_pose`, or start a new world with :meth:`start`. A finely speckled bright texture can be taken for
ridges by the bright-ridge mask and lose its corners; the ridge mask is grown by half the KLT window + 1, so that
no laser light sits in a track's window, which costs corners near bright detail. With a gyro, PnP may differ from
it by ``max_gyro_dev_deg`` per frame at most: a badly calibrated gyro shows as ``gyro_disagrees``.

Deterministic, but not separate from the caller's OpenCV state: OpenCV's PnP-RANSAC draws from the calling thread's
cv2 generator, which can't be saved and restored from Python, so it is seeded before each RANSAC (a caller using cv2
randomness in the same thread sees it reset).

Deterministic: fixed RANSAC seed, no threads of its own, no global state of its own.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from ohs.geometry import invert_se3, rotation_angle_deg, so3_exp, so3_log

__all__ = ["FeatureOdometry", "OdometryParams", "OdometryResult"]

NOMINAL_WIDTH = 1280.0


@dataclass
class OdometryParams:
    """Settings of :class:`FeatureOdometry`. Pixel quantities (``*_px``) are for a 1280 px wide picture and scaled
    with the width (:meth:`at_width`)."""

    clahe_clip: float = 3.0
    clahe_tiles: int = 8
    max_tracks: int = 600
    refill_below: int = 250
    min_distance_px: float = 10.0  # between corners
    gftt_quality: float = 0.01
    gftt_block: int = 7
    klt_win_px: float = 21.0
    klt_levels: int = 3
    fb_max_px: float = 1.0  # forward-backward disagreement of a track
    ncc_half_px: float = 5.0  # half size of the stereo matching window
    ncc_min: float = 0.8
    ncc_unique: float = 0.9  # the second best match (3 px or more away) must stay below this share of the best
    depth_min_mm: float = 120.0
    depth_max_mm: float = 600.0
    laser_dilate_px: float = 14.0  # the caller's laser mask grows by this much
    ridge_kernel_px: float = 15.0  # own bright-ridge mask: white top-hat of this size ...
    ridge_threshold: float = 25.0  # ... above this (DN) ...
    ridge_dilate_px: float = 11.0  # ... grown by this much (at least half the KLT window + 1 at any size)
    border_px: float = 16.0
    min_inliers: int = 20
    reproj_px: float = 2.0  # RANSAC inlier threshold
    ransac_iterations: int = 200
    rot_alpha: float = 0.1  # share of the PnP rotation kept when a gyro increment is given (1: pure PnP)
    max_jump_mm: float = 30.0  # from the prediction, per frame
    max_jump_deg: float = 10.0
    max_gyro_dev_deg: float = 3.0  # PnP's rotation versus the gyro's, per frame, before the blend
    keyframe_move_mm: float = 15.0
    keyframe_turn_deg: float = 5.0
    max_keyframes: int = 120
    keyframe_min_tracks: int = 40
    reloc_tries: int = 3
    reloc_min_inliers: int = 40
    reloc_min_ratio: float = 0.4
    reloc_levels: int = 5
    reloc_max_gyro_deg: float = 5.0  # the relocalised rotation must agree with the gyro-propagated one this well
    reloc_max_angle_deg: float = 30.0  # keyframes turned further than this from the gyro-propagated one are not tried
    reloc_max_gyro_gap: int = 5  # frames without a gyro during a loss before the gyro orientation counts as unknown
    # without a gyro orientation a relocalisation needs this many times reloc_min_inliers, spread over at least
    # reloc_min_quadrants of the picture's four quadrants with reloc_quadrant_min inliers each
    reloc_nogyro_factor: float = 2.0
    reloc_min_quadrants: int = 3
    reloc_quadrant_min: int = 5
    thumb_width: int = 64
    seed: int = 0

    def __post_init__(self) -> None:
        if not 0.0 <= float(self.rot_alpha) <= 1.0:
            raise ValueError(f"rot_alpha must be in [0, 1], got {self.rot_alpha!r}")
        if int(self.min_inliers) < 6 or int(self.reloc_min_inliers) < 6:
            raise ValueError("min_inliers and reloc_min_inliers must be at least 6")
        if not 0.0 < float(self.depth_min_mm) < float(self.depth_max_mm):
            raise ValueError("need 0 < depth_min_mm < depth_max_mm")
        if int(self.max_tracks) < int(self.refill_below) or int(self.max_keyframes) < 1:
            raise ValueError("max_tracks must be >= refill_below, max_keyframes >= 1")

    def at_width(self, width: int) -> dict[str, float]:
        """The pixel settings for a picture ``width`` px wide."""
        s = float(width) / NOMINAL_WIDTH
        odd = lambda v, lo: max(lo, int(round(v * s)) | 1)  # noqa: E731
        klt = odd(self.klt_win_px, 9)
        # no laser light may sit inside a track's window: half the window, +1 for the part of a line the threshold
        # of the ridge mask leaves out (with half the window alone a feature sat in reach of a test line)
        win = klt // 2 + 1
        return {"min_distance": max(3.0, self.min_distance_px * s), "klt_win": klt,
                "fb_max": max(0.5, self.fb_max_px * s), "ncc_half": max(3, int(round(self.ncc_half_px * s))),
                "laser_dilate": max(win, int(round(self.laser_dilate_px * s))),
                "ridge_kernel": odd(self.ridge_kernel_px, 7), "ridge_dilate": max(win, int(round(self.ridge_dilate_px * s))),
                "border": max(4, int(round(self.border_px * s))), "reproj": max(1.0, self.reproj_px * s)}


@dataclass
class OdometryResult:
    """One frame's outcome.

    ``status``: ``"first_frame"`` (the world is set here), ``"tracked"``, ``"relocalised"`` (placed against a
    keyframe after a loss) or ``"lost"`` (``T_wc`` is None, ``reason`` says why: ``"no_tracks"``,
    ``"few_inliers"``, ``"jump"``, ``"gyro_disagrees"`` (PnP's rotation more than ``max_gyro_dev_deg`` from the
    gyro's; the angle is ``info["gyro_dev_deg"]``), ``"not_relocalised"``, ``"no_landmarks"`` (the first frame
    had too little to follow; the odometry stays unstarted)). A frame where following failed but relocalisation
    succeeded at once has ``info["failed"]`` set to the following's reason. ``quality`` in [0, 1] is a number to
    judge trust by: ``min(1, n_inliers / 100) * inlier_ratio``; 0 when lost and for the first frame (the given pose,
    nothing proven). ``reproj_px`` is the inliers' median reprojection error at the picture's size.
    ``info["gyro_rejected"]``: the gyro increment had NaN/inf or was not a rotation and was ignored."""

    ok: bool
    T_wc: np.ndarray | None
    status: str
    reason: str | None = None
    n_inliers: int = 0
    n_tracks: int = 0
    inlier_ratio: float = 0.0
    reproj_px: float | None = None
    quality: float = 0.0
    info: dict = field(default_factory=dict)


def _checked_pose(T_wc: np.ndarray) -> np.ndarray:
    T = np.asarray(T_wc, dtype=np.float64).reshape(4, 4).copy()
    if not (np.isfinite(T).all() and _is_rotation(T[:3, :3]) and np.allclose(T[3], [0, 0, 0, 1])):
        raise ValueError("T_wc must be a finite rigid transform (4x4)")
    return T


def _is_rotation(R: np.ndarray) -> bool:
    """Finite, orthonormal, determinant +1 (to 1e-3)."""
    if not np.isfinite(R).all():
        return False
    return bool(np.abs(R @ R.T - np.eye(3)).max() < 1e-3 and abs(np.linalg.det(R) - 1.0) < 1e-3)


@dataclass
class _Keyframe:
    T_wc: np.ndarray
    img: np.ndarray  # CLAHE left picture, reduced by _Keyframe scale
    uv: np.ndarray  # (N,2) track positions in img
    X: np.ndarray  # (N,3) their landmarks (world)
    thumb: np.ndarray | None
    frame: int
    scale: float = 1.0  # img is the CLAHE picture resized by this


class FeatureOdometry:
    """Stereo feature odometry with keyframe relocalisation (module docstring).

    ``K`` (3x3) and ``baseline_mm`` of the rectified pair at the size the pictures come in; ``image_size = (w, h)``.
    """

    def __init__(self, K: np.ndarray, baseline_mm: float, image_size: tuple[int, int],
                 params: OdometryParams | None = None) -> None:
        self.params = p = params if params is not None else OdometryParams()
        self.K = np.asarray(K, dtype=np.float64).reshape(3, 3).copy()
        self.baseline = float(baseline_mm)
        self.image_size = (int(image_size[0]), int(image_size[1]))
        self._px = p.at_width(self.image_size[0])
        self._clahe = cv2.createCLAHE(clipLimit=float(p.clahe_clip), tileGridSize=(int(p.clahe_tiles),) * 2)
        self._kf_scale = 0.5 if self.image_size[0] > 640 else 1.0
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self) -> None:
        """Forget everything, the start pose too: the next frame is the first, at the identity."""
        self._start_T = np.eye(4)
        self._T: np.ndarray | None = None  # pose of the last processed frame (None: lost or not started)
        self._gyro_gap = 0
        self._started = False
        self._v = np.zeros(3)  # last step's translation (world)
        self._R_dead: np.ndarray | None = None  # gyro-propagated orientation while lost (None: unknown)
        self._prev: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None  # (A, B, mask) of the last frame
        self._uv = np.zeros((0, 2), np.float32)
        self._X = np.zeros((0, 3))
        self._keyframes: list[_Keyframe] = []
        self._lost_ref: _Keyframe | None = None  # the last frame followed before a loss
        self._last_pnp: dict = {}
        self._frame = -1

    def start(self, T_wc: np.ndarray) -> None:
        """Start over: the next frame processed is the first, at ``T_wc`` (a hand-over from the tracker). If that
        frame has too little to follow, the next one that has is the first, at ``T_wc``."""
        T = _checked_pose(T_wc)
        self.reset()
        self._start_T = T

    def set_pose(self, T_wc: np.ndarray) -> None:
        """The pose of the frame last processed, from outside (ICP tracks again). Following: the landmarks and
        keyframes move rigidly so that this frame lands at ``T_wc`` (one world with the caller). Lost: the frame's
        landmarks are seeded at ``T_wc`` and the odometry follows from there; the keyframes, whose world is unknown
        relative to the caller's, are dropped. Before any frame: as :meth:`start`."""
        T_new = _checked_pose(T_wc)
        if self._prev is None or not self._started:
            self.start(T_new)
            return
        if self._T is not None:
            C = T_new @ invert_se3(self._T)
            self._X = self._X @ C[:3, :3].T + C[:3, 3]
            for kf in self._keyframes:
                kf.T_wc = C @ kf.T_wc
                kf.X = kf.X @ C[:3, :3].T + C[:3, 3]
            self._v = C[:3, :3] @ self._v
            self._T = T_new
            return
        A, B, mask = self._prev
        self._T = T_new
        self._R_dead = None
        self._lost_ref = None
        self._keyframes = []  # in the old world: no known transform to the caller's
        self._v = np.zeros(3)
        self._uv, self._X = np.zeros((0, 2), np.float32), np.zeros((0, 3))
        self._refill(A, B, mask)
        self._maybe_keyframe(A, mask, force=True)

    @property
    def track_uv(self) -> np.ndarray:
        """(N,2) positions of the tracks in the last frame (left picture, px)."""
        return self._uv.copy()

    @property
    def n_keyframes(self) -> int:
        return len(self._keyframes)

    @property
    def is_lost(self) -> bool:
        return self._started and self._T is None

    # ------------------------------------------------------------------ per frame
    def process(self, left: np.ndarray, right: np.ndarray, t: float | None = None, R_gyro: np.ndarray | None = None,
                laser_mask: np.ndarray | None = None) -> OdometryResult:
        """Follow one rectified pair (gray, ``image_size``). ``R_gyro``: the gyro rotation since the previous
        processed frame (module docstring, "Conventions"), or None. ``laser_mask``: nonzero where laser light is
        (left picture), or None. ``t`` is kept in ``info`` only."""
        w, h = self.image_size
        L, R = np.asarray(left), np.asarray(right)
        if L.ndim != 2 or R.ndim != 2:
            raise ValueError(f"gray pictures (2-D) needed, got shapes {L.shape} / {R.shape}")
        if L.shape != (h, w) or R.shape != (h, w):
            raise ValueError(f"pictures of {L.shape} / {R.shape}, expected {(h, w)}")
        if L.dtype != np.uint8 or R.dtype != np.uint8:
            L = np.clip(np.nan_to_num(L.astype(np.float64)), 0, 255).astype(np.uint8)
            R = np.clip(np.nan_to_num(R.astype(np.float64)), 0, 255).astype(np.uint8)
        Rg = None if R_gyro is None else np.asarray(R_gyro, dtype=np.float64).reshape(3, 3)
        rejected = Rg is not None and not _is_rotation(Rg)
        if rejected:
            Rg = None  # a gyro sample with NaN/inf or not a rotation: as no gyro
        self._frame += 1
        A, B = self._clahe.apply(L), self._clahe.apply(R)
        mask = self._feature_mask(L, laser_mask)
        info: dict = {"frame": self._frame, "t": t, "gyro": Rg is not None, "gyro_rejected": rejected}
        try:
            if not self._started:
                self._T = self._start_T.copy()
                self._uv, self._X = np.zeros((0, 2), np.float32), np.zeros((0, 3))
                self._refill(A, B, mask)
                if len(self._uv) < self.params.min_inliers:
                    # nothing to follow yet: stay unstarted, the next frame with enough landmarks seeds the world
                    self._T = None
                    self._uv, self._X = np.zeros((0, 2), np.float32), np.zeros((0, 3))
                    return self._lost("no_landmarks", info)
                self._started = True
                self._maybe_keyframe(A, mask, force=True)
                # the first frame is the given pose: nothing is proven, so its quality is 0
                return OdometryResult(True, self._T.copy(), "first_frame", None, len(self._uv), len(self._uv), 1.0,
                                      None, 0.0, info)
            if self._T is None:
                if self._R_dead is not None:
                    if Rg is not None:
                        self._R_dead = self._R_dead @ Rg
                    else:
                        # a frame without a gyro during a loss: the chain misses this frame's turn; a few such
                        # frames are borne (the relocalisation check allows reloc_max_gyro_deg), more drop the chain
                        self._gyro_gap += 1
                        info["gyro_gap"] = self._gyro_gap
                        if self._gyro_gap > self.params.reloc_max_gyro_gap:
                            self._R_dead = None
                return self._relocalise_or_lost(A, B, mask, "not_relocalised", info)
            return self._follow(A, B, mask, Rg, info)
        finally:
            self._prev = (A, B, mask)

    # ------------------------------------------------------------------ following
    def _follow(self, A, B, mask, Rg, info) -> OdometryResult:
        p, px = self.params, self._px
        prevA = self._prev[0]
        T_pred = self._T.copy()
        if Rg is not None:
            T_pred[:3, :3] = self._T[:3, :3] @ Rg
        T_pred[:3, 3] = self._T[:3, 3] + self._v
        R_lost = T_pred[:3, :3].copy() if Rg is not None else None
        n0 = len(self._uv)
        if n0 < p.min_inliers:
            return self._fail("no_tracks", A, B, mask, R_lost, info)
        p0 = self._uv.reshape(-1, 1, 2).astype(np.float32)
        guess = p0.copy()
        Tcw = invert_se3(T_pred)
        Xc = self._X @ Tcw[:3, :3].T + Tcw[:3, 3]
        front = Xc[:, 2] > 1.0
        q = Xc[front] @ self.K.T
        guess[front, 0, :] = (q[:, :2] / q[:, 2:3]).astype(np.float32)
        lk = dict(winSize=(px["klt_win"],) * 2, maxLevel=int(p.klt_levels),
                  criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
        p1, st, _ = cv2.calcOpticalFlowPyrLK(prevA, A, p0, guess, flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
        pb, st2, _ = cv2.calcOpticalFlowPyrLK(A, prevA, p1, None, **lk)
        keep = self._good_tracks(p0, p1, pb, st, st2, mask, px["fb_max"])
        uv, X = p1.reshape(-1, 2)[keep], self._X[keep]
        info["klt_kept"] = int(keep.sum())
        if len(uv) < p.min_inliers:
            return self._fail("no_tracks", A, B, mask, R_lost, info)
        sol = self._pnp(X, uv, T_pred, Rg)
        info["pnp"] = dict(self._last_pnp)
        if "gyro_dev_deg" in self._last_pnp:
            info["gyro_dev_deg"] = self._last_pnp["gyro_dev_deg"]
        if sol is None:
            if self._last_pnp.get("reason") == "gyro_disagrees":
                # PnP and the gyro disagree: which one is wrong is unknown, so the loss keeps no gyro orientation
                return self._fail("gyro_disagrees", A, B, mask, None, info)
            return self._fail("few_inliers", A, B, mask, R_lost, info)
        T_new, inl, err = sol
        D = invert_se3(T_pred) @ T_new
        jump_mm, jump_deg = float(np.linalg.norm(D[:3, 3])), rotation_angle_deg(D[:3, :3])
        info.update(jump_mm=jump_mm, jump_deg=jump_deg)
        if not (jump_mm <= p.max_jump_mm and jump_deg <= p.max_jump_deg):  # NaN fails too
            return self._fail("jump", A, B, mask, R_lost, info)
        self._v = 0.5 * self._v + 0.5 * (T_new[:3, 3] - self._T[:3, 3])
        self._T = T_new
        self._uv, self._X = uv[inl].astype(np.float32), X[inl]
        res = self._ok("tracked", len(inl), len(uv), err, info)
        self._refill(A, B, mask)
        self._maybe_keyframe(A, mask)
        return res

    def _good_tracks(self, p0, p1, pb, st, st2, mask, fb_max) -> np.ndarray:
        h, w = mask.shape
        fb = np.linalg.norm((p0 - pb).reshape(-1, 2), axis=1)
        q = p1.reshape(-1, 2)
        keep = (st.ravel() == 1) & (st2.ravel() == 1) & (fb < fb_max)
        keep &= np.all(np.isfinite(q), axis=1) & (q[:, 0] >= 0) & (q[:, 0] <= w - 1) & (q[:, 1] >= 0) & (q[:, 1] <= h - 1)
        i = np.flatnonzero(keep)
        ui, vi = np.round(q[i, 0]).astype(int), np.round(q[i, 1]).astype(int)
        keep[i[mask[vi, ui] == 0]] = False  # a track that moved onto laser light or the border
        return keep

    def _pnp(self, X, uv, T_guess, Rg, iterations=None, min_inliers=None):
        """PnP-RANSAC from ``T_guess`` (None: no guess), LM on the inliers, gyro-weighted rotation when ``Rg`` is
        given. Returns ``(T_wc, inlier indices, median reprojection px)`` or None."""
        p, px = self.params, self._px
        X = np.ascontiguousarray(X, dtype=np.float64)
        uv = np.ascontiguousarray(uv, dtype=np.float64)
        self._last_pnp = {"ransac_inliers": 0}
        need = int(min_inliers or p.min_inliers)
        if len(X) < need or not (np.isfinite(X).all() and np.isfinite(uv).all()):
            return None
        if T_guess is not None and not np.isfinite(T_guess).all():
            T_guess = None
        dist = np.zeros(5)
        # OpenCV's RANSAC draws from the calling thread's cv2 generator, which can't be saved and restored from
        # Python: it is seeded here before each RANSAC (a caller using cv2 randomness in this thread sees it reset)
        cv2.setRNGSeed(int(p.seed))
        kw = dict(iterationsCount=int(iterations or p.ransac_iterations), reprojectionError=float(px["reproj"]),
                  confidence=0.999, flags=cv2.SOLVEPNP_ITERATIVE)
        try:
            if T_guess is not None:
                Tcw = invert_se3(T_guess)
                rv0, _ = cv2.Rodrigues(Tcw[:3, :3])
                ok, rv, tv, inl = cv2.solvePnPRansac(X, uv, self.K, dist, rv0.copy(),
                                                     Tcw[:3, 3].reshape(3, 1).copy(), useExtrinsicGuess=True, **kw)
            else:
                ok, rv, tv, inl = cv2.solvePnPRansac(X, uv, self.K, dist, **kw)
            if not ok or inl is None or len(inl) < need:
                self._last_pnp = {"ransac_inliers": 0 if inl is None else int(len(inl))}
                return None
            inl = inl.ravel()
            rv, tv = cv2.solvePnPRefineLM(X[inl], uv[inl], self.K, dist, rv, tv)
            Rcw, _ = cv2.Rodrigues(rv)
        except cv2.error:
            return None  # degenerate points: a normal failure, nothing changed
        T_new = invert_se3(np.vstack([np.hstack([Rcw, np.asarray(tv).reshape(3, 1)]), [0, 0, 0, 1]]))
        if not np.isfinite(T_new).all():
            return None
        self._last_pnp = {"ransac_inliers": int(len(inl))}
        if Rg is not None and T_guess is not None:
            Rp = T_guess[:3, :3]
            dev = so3_log(Rp.T @ T_new[:3, :3])  # PnP versus the gyro, before any blend
            dev_deg = float(np.degrees(np.linalg.norm(dev)))
            self._last_pnp["gyro_dev_deg"] = dev_deg
            if not dev_deg <= p.max_gyro_dev_deg:
                self._last_pnp["reason"] = "gyro_disagrees"
                return None
            if p.rot_alpha < 1.0:
                R_wc = Rp @ so3_exp(float(p.rot_alpha) * dev)
                T_new = self._translation_for(R_wc, X[inl], uv[inl])
                Rcw = R_wc.T
                tv = invert_se3(T_new)[:3, 3]
                rv, _ = cv2.Rodrigues(Rcw)
        try:
            proj, _ = cv2.projectPoints(X[inl], rv, np.asarray(tv, dtype=np.float64).reshape(3, 1), self.K, dist)
        except cv2.error:
            return None
        err = np.linalg.norm(proj.reshape(-1, 2) - uv[inl], axis=1)
        # with the rotation held the inliers are counted again (the gyro-weighted pose must still explain them)
        good = err < px["reproj"] * 2.0
        self._last_pnp["kept_after_gyro"] = int(good.sum())
        if good.sum() < need or not np.isfinite(T_new).all():
            return None
        return T_new, inl[good], float(np.median(err[good]))

    def _translation_for(self, R_wc: np.ndarray, X: np.ndarray, uv: np.ndarray) -> np.ndarray:
        """Camera position for a given rotation, from the points' projections (linear least squares)."""
        Rcw = R_wc.T
        Xc = X @ Rcw.T
        xn = (uv[:, 0] - self.K[0, 2] - self.K[0, 1] * (uv[:, 1] - self.K[1, 2]) / self.K[1, 1]) / self.K[0, 0]
        yn = (uv[:, 1] - self.K[1, 2]) / self.K[1, 1]
        n = len(xn)
        M = np.zeros((2 * n, 3))
        b = np.zeros(2 * n)
        M[0::2, 0], M[0::2, 2], b[0::2] = 1.0, -xn, xn * Xc[:, 2] - Xc[:, 0]
        M[1::2, 1], M[1::2, 2], b[1::2] = 1.0, -yn, yn * Xc[:, 2] - Xc[:, 1]
        tcw = np.linalg.lstsq(M, b, rcond=None)[0]
        # (algebraic, depth-weighted residual; two passes re-weighted to the reprojection error were measured on
        # 220726 on 2026-12-14 and were worse: desk median 1.81 vs 1.16 mm, per-frame spread 2.9 vs 2.2 mm)
        Tcw = np.eye(4)
        Tcw[:3, :3], Tcw[:3, 3] = Rcw, tcw
        return invert_se3(Tcw)

    def _ok(self, status, n_inl, n_tracks, err, info) -> OdometryResult:
        ratio = float(n_inl) / max(1, n_tracks)
        q = min(1.0, n_inl / 100.0) * ratio
        return OdometryResult(True, self._T.copy(), status, None, int(n_inl), int(n_tracks), ratio, err, q, info)

    def _lost(self, reason, info) -> OdometryResult:
        return OdometryResult(False, None, "lost", reason, 0, len(self._uv), 0.0, None, 0.0, info)

    def _fail(self, reason, A, B, mask, R_lost, info) -> OdometryResult:
        """A gate failed while following: the frame tries the keyframes at once, else it is lost."""
        if len(self._uv) >= self.params.reloc_min_inliers:
            # the last frame followed, with its tracks and landmarks, is the first place relocalisation tries
            self._lost_ref = _Keyframe(self._T.copy(), self._prev[0], self._uv.copy(), self._X.copy(), None,
                                       self._frame - 1, 1.0)
        self._T = None
        self._v = np.zeros(3)
        self._R_dead = R_lost
        self._gyro_gap = 0
        self._uv, self._X = np.zeros((0, 2), np.float32), np.zeros((0, 3))
        info["failed"] = reason
        return self._relocalise_or_lost(A, B, mask, reason, info)

    # ------------------------------------------------------------------ landmarks and keyframes
    def _feature_mask(self, L: np.ndarray, laser_mask: np.ndarray | None) -> np.ndarray:
        px = self._px
        h, w = L.shape
        m = np.full((h, w), 255, np.uint8)
        bad = np.zeros((h, w), np.uint8)
        if laser_mask is not None:
            lm = (np.asarray(laser_mask).reshape(h, w) != 0).astype(np.uint8)
            r = px["laser_dilate"]
            bad |= cv2.dilate(lm, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
        k = px["ridge_kernel"]
        th = cv2.morphologyEx(L, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
        ridge = (th > self.params.ridge_threshold).astype(np.uint8)
        r = px["ridge_dilate"]
        bad |= cv2.dilate(ridge, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
        m[bad > 0] = 0
        b = px["border"]
        m[:b], m[-b:], m[:, :b], m[:, -b:] = 0, 0, 0, 0
        m[cv2.erode((L > 0).astype(np.uint8), np.ones((9, 9), np.uint8)) == 0] = 0
        return m

    def _refill(self, A, B, mask) -> None:
        p, px = self.params, self._px
        if len(self._uv) >= p.refill_below or self._T is None:
            return
        m = mask.copy()
        r = int(round(px["min_distance"]))
        for u, v in self._uv:
            cv2.circle(m, (int(round(u)), int(round(v))), r, 0, -1)
        c = cv2.goodFeaturesToTrack(A, maxCorners=int(p.max_tracks - len(self._uv)), qualityLevel=float(p.gftt_quality),
                                    minDistance=float(px["min_distance"]), mask=m, blockSize=int(p.gftt_block))
        if c is None:
            return
        c = np.round(c.reshape(-1, 2))  # whole pixels (the stereo template is cut there)
        Z, ok = self._stereo_depth(A, B, c)
        c, Z = c[ok], Z[ok]
        if not len(c):
            return
        x = (c[:, 0] - self.K[0, 2]) / self.K[0, 0]
        y = (c[:, 1] - self.K[1, 2]) / self.K[1, 1]
        Xc = np.stack([x * Z, y * Z, Z], axis=1)
        Xw = Xc @ self._T[:3, :3].T + self._T[:3, 3]
        self._uv = np.vstack([self._uv, c.astype(np.float32)])
        self._X = np.vstack([self._X, Xw])

    def _stereo_depth(self, A, B, pts) -> tuple[np.ndarray, np.ndarray]:
        """Depth (mm) of left points by NCC along the row of the right picture; (Z, ok)."""
        p, px = self.params, self._px
        h, w = A.shape
        fb = self.K[0, 0] * self.baseline
        dmin, dmax = fb / p.depth_max_mm, fb / p.depth_min_mm
        half = px["ncc_half"]
        Af, Bf = A.astype(np.float32), B.astype(np.float32)
        Z = np.zeros(len(pts))
        ok = np.zeros(len(pts), bool)
        for i, (u, v) in enumerate(pts):
            ui, vi = int(round(u)), int(round(v))
            if vi - half < 0 or vi + half >= h or ui - half < 0 or ui + half >= w:
                continue
            tpl = Af[vi - half:vi + half + 1, ui - half:ui + half + 1]
            if float(tpl.std()) < 2.0:
                continue
            lo = max(0, int(np.floor(ui - dmax)) - half)
            hi = min(w, int(np.ceil(ui - dmin)) + half + 1)
            if hi - lo < 2 * half + 4:
                continue
            r = cv2.matchTemplate(Bf[vi - half:vi + half + 1, lo:hi], tpl, cv2.TM_CCOEFF_NORMED)[0]
            j = int(np.argmax(r))
            best = float(r[j])
            if not np.isfinite(best) or not best >= p.ncc_min or j == 0 or j == len(r) - 1:
                continue
            r2 = r.copy()
            r2[max(0, j - 3):j + 4] = -1.0
            if not float(np.nanmax(r2)) <= p.ncc_unique * best:
                continue
            a, b, c = float(r[j - 1]), best, float(r[j + 1])
            den = a - 2.0 * b + c
            sub = 0.5 * (a - c) / den if (np.isfinite(den) and den < 0) else 0.0
            d = ui - (lo + half + j + sub)  # at the pixel the template was cut at
            if dmin <= d <= dmax:
                # the landmark sits at the pixel it was matched at (back-projected from the rounded corner)
                Z[i], ok[i] = fb / d, True
        return Z, ok

    def _thumb(self, A: np.ndarray, mask: np.ndarray) -> np.ndarray:
        tw = int(self.params.thumb_width)
        th = max(8, int(round(tw * A.shape[0] / A.shape[1])))
        img = A.astype(np.float32)
        img[mask == 0] = float(np.median(img[mask > 0])) if (mask > 0).any() else float(img.mean())
        t = cv2.resize(img, (tw, th), interpolation=cv2.INTER_AREA)
        t -= t.mean()
        n = float(np.linalg.norm(t))
        return t / n if n > 0 else t

    def _maybe_keyframe(self, A, mask, force: bool = False) -> None:
        p = self.params
        if self._T is None or len(self._uv) < p.keyframe_min_tracks:
            return
        if not force and self._keyframes:
            for kf in self._keyframes:
                D = invert_se3(kf.T_wc) @ self._T
                if np.linalg.norm(D[:3, 3]) < p.keyframe_move_mm and rotation_angle_deg(D[:3, :3]) < p.keyframe_turn_deg:
                    return
        s = self._kf_scale
        img = A if s == 1.0 else cv2.resize(A, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        thumb = self._thumb(A, mask)
        self._keyframes.append(_Keyframe(self._T.copy(), img, (self._uv * s).astype(np.float32), self._X.copy(),
                                         thumb, self._frame, s))
        if len(self._keyframes) > p.max_keyframes:
            # thin the oldest half: every other one goes (old places stay covered, more coarsely)
            old = self._keyframes[: len(self._keyframes) // 2]
            self._keyframes = old[::2] + self._keyframes[len(self._keyframes) // 2:]

    # ------------------------------------------------------------------ relocalisation
    def _relocalise_or_lost(self, A, B, mask, reason, info) -> OdometryResult:
        p, px = self.params, self._px
        refs: list[_Keyframe] = []
        if self._lost_ref is not None:
            refs.append(self._lost_ref)  # the last frame followed: the likeliest place, the loss being short
        if self._keyframes:
            thumb = self._thumb(A, mask)
            cands = []
            for i, kf in enumerate(self._keyframes):
                ang = None
                if self._R_dead is not None:
                    ang = rotation_angle_deg(self._R_dead.T @ kf.T_wc[:3, :3])
                    if ang > p.reloc_max_angle_deg:
                        continue
                sim = float((thumb * kf.thumb).sum())
                cands.append((-sim + (0.0 if ang is None else ang / p.reloc_max_angle_deg), i))
            cands.sort()
            refs += [self._keyframes[i] for _, i in cands[: int(p.reloc_tries)]]
        if not refs:
            return self._lost(reason, info)
        scaled = {}
        tried = []
        for kf in refs:
            s = kf.scale
            if s not in scaled:
                scaled[s] = A if s == 1.0 else cv2.resize(A, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            A_s = scaled[s]
            lk = dict(winSize=(max(9, int(px["klt_win"] * s) | 1),) * 2, maxLevel=int(p.reloc_levels),
                      criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 40, 0.01))
            p0 = kf.uv.reshape(-1, 1, 2)
            # the flow starts where the reference's landmarks fall at the gyro-turned reference pose (a start for
            # the search only: the pose itself must still be proven below)
            guess = p0.copy()
            if self._R_dead is not None:
                Tg = kf.T_wc.copy()
                Tg[:3, :3] = self._R_dead
                Tcw = invert_se3(Tg)
                Xc = kf.X @ Tcw[:3, :3].T + Tcw[:3, 3]
                fr = Xc[:, 2] > 1.0
                q = Xc[fr] @ self.K.T
                guess[fr, 0, :] = (q[:, :2] / q[:, 2:3] * s).astype(np.float32)
            p1, st, _ = cv2.calcOpticalFlowPyrLK(kf.img, A_s, p0, guess, flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
            pb, st2, _ = cv2.calcOpticalFlowPyrLK(A_s, kf.img, p1, None, **lk)
            fb = np.linalg.norm((p0 - pb).reshape(-1, 2), axis=1)
            keep = (st.ravel() == 1) & (st2.ravel() == 1) & (fb < max(0.5, px["fb_max"] * s))
            uv = p1.reshape(-1, 2) / s
            h, w = mask.shape
            keep &= np.all(np.isfinite(uv), axis=1) & (uv[:, 0] >= 0) & (uv[:, 0] <= w - 1) & (uv[:, 1] >= 0) & (uv[:, 1] <= h - 1)
            ki = np.flatnonzero(keep)
            keep[ki[mask[np.round(uv[ki, 1]).astype(int), np.round(uv[ki, 0]).astype(int)] == 0]] = False
            n = int(keep.sum())
            entry = {"keyframe": kf.frame, "followed": n}
            tried.append(entry)
            # without a gyro orientation nothing checks the rotation: twice the inliers, spread over the picture
            need = p.reloc_min_inliers if self._R_dead is not None else int(np.ceil(p.reloc_min_inliers
                                                                                    * p.reloc_nogyro_factor))
            if n < need:
                continue
            T0 = kf.T_wc.copy()
            if self._R_dead is not None:
                T0[:3, :3] = self._R_dead
            sol = self._pnp(kf.X[keep], uv[keep], T0, None, iterations=500, min_inliers=need)
            if sol is None:
                entry["pnp"] = "failed"
                continue
            T_new, inl, err = sol
            entry.update(inliers=int(len(inl)), ratio=round(len(inl) / n, 3))
            if not (np.isfinite(T_new).all() and len(inl) / n >= p.reloc_min_ratio):
                continue
            if self._R_dead is None:
                q_uv = uv[keep][inl]
                quad = (q_uv[:, 0] >= w / 2).astype(int) + 2 * (q_uv[:, 1] >= h / 2).astype(int)
                filled = int((np.bincount(quad, minlength=4) >= p.reloc_quadrant_min).sum())
                entry["quadrants"] = filled
                if filled < p.reloc_min_quadrants:
                    continue
            else:
                g = rotation_angle_deg(self._R_dead.T @ T_new[:3, :3])
                entry["gyro_deg"] = round(g, 3)
                if not g <= p.reloc_max_gyro_deg:
                    continue
            # proven: follow from here
            self._T = T_new
            self._R_dead = None
            self._lost_ref = None
            self._gyro_gap = 0
            self._v = np.zeros(3)
            self._uv = uv[keep][inl].astype(np.float32)
            self._X = kf.X[keep][inl]
            info["reloc"] = tried
            res = self._ok("relocalised", len(inl), n, err, info)
            self._refill(A, B, mask)
            return res
        info["reloc"] = tried
        return self._lost(reason, info)
