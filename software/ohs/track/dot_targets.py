"""Round retro-reflective targets: stereo points, a target map, the camera's pose and one joint solve (ENGINE_PLAN X23, task 3).

The targets are plain dots, all alike (``ohs/vision/targets.py`` finds them in one image and gives the contract
``uv``, ``axes``, ``angle``, ``sigma_px``, ``saturated``). Rectified images, the ideal pinhole ``K`` shared by both,
``x_right = x_left - baseline`` (as :mod:`ohs.track.markers`). Units mm, px, radians.

**1. Stereo points** (:func:`triangulate_dots`). A left and a right detection pair up when their rows agree
within ``row_tol_px`` (the rectification's own error) plus ``row_k`` times the two centres' sigmas, the disparity
is positive, the depth lies in ``[min_depth_mm, max_depth_mm]`` and their major axes are within ``size_ratio_max``.
A detection with one such partner, itself with one, is a match; with several, the best is kept only when its cost
(the row difference in sigmas, squared, and the size ratio) is better than the next by ``ambiguity_gap`` on both
sides; the rest are dropped and counted (``n_ambiguous``). Each match gives a point in the left camera's frame and
its 3 x 3 covariance from the centres' sigmas (depth is the weak direction: ``sqrt(2) z^2 sigma / (f B)``, 0.1 mm at
250 mm, 60 mm and 0.05 px).

**The perspective bias** (an ellipse's centre is not the image of the circle's centre: ``ellipse_centre_bias``).
It needs the target's normal and depth in each eye's frame. The normal comes from the ellipses themselves: the cone
through an ellipse and the eye cuts a circle in two planes (:func:`ellipse_normals`, two solutions); the two eyes
see the same plane, so of the four pairings the two normals that agree are kept and averaged. The depth comes from
the first triangulation; each eye's centres are corrected with ``correct_centre_bias`` in that eye's own frame and
the point triangulated again. The map keeps every target's mean normal in the world; the pose and the joint solve
use it (rotated into each frame) and model the bias as part of the projection (the measured ellipse centre is
compared with the projected centre plus its bias), so they use the detector's centres as they are. ``bias`` off
(``DotParams.bias_correction``) uses the ellipse centres as the circles' centres.

**2. Matching to the map** (:func:`match_to_map`). Every fit to pairs is *trimmed*: Kabsch on the pairs, the worst
pair left out while any lies beyond ``match_chi2`` of the two points' covariances (plus ``match_floor_mm``), so one
or two bad pairs among many (a target knocked out of place, a wrong pairing) are left out and returned
(``MapMatch.rejected``, handed to the "moved" counting) instead of lifting every residual and losing the frame.

*With a predicted pose* (the last frame's, moved on by the last step) each frame point goes to the nearest map
target within ``predict_gate_mm`` and the trimmed fit decides. That answer is taken as it is only when it holds more
than ``check_rivals_below`` targets and the layout is not regular (:func:`_regular`: under the prediction, many
points within reach of two map targets; or the matched targets' nearest-neighbour distances alike, as on a grid);
otherwise the search below checks it for rivals.

*The search* (no prediction, a failed one, or the check): pairs of map targets within the frame's extent are found
by a k-d tree and sorted by distance (no m x m table: built for each search, which only frames without a usable
prediction run); triangles of the frame's points (the best-shaped first, each point in a few, then the rest) are
looked up among them, each congruent map triangle gives a pose, every pose a trimmed fit on all the frame's points.
Rivals: poses that hold as many pairs, fit as well (a wrong but nearly congruent triangle leaves residuals far
above the points' noise) and differ by more than ``distinct_deg`` / ``distinct_mm``. With rivals the answer is
"ambiguous", unless a prediction chooses: only when the pose it chooses is within its reach (distance plus
``tie_mm_per_deg`` times the angle under ``predict_gate_mm``) and every rival is ``tie_ratio`` times farther; the
answer then says so (``resolved_by_prediction``; ``ambiguous_resolved`` in the tracker's info). Physically
indistinguishable cases (a symmetric grid turned by its own symmetry) are then answered as the prediction says,
and flagged. **The tracker refuses such an answer** (``DotParams.prediction_breaks_ties`` off; reason "ambiguous",
``ambiguous_resolved`` in its info): the frame neither grows the map nor moves the prediction on.

*A layout that repeats exactly* (x23g: a printed sheet, a ruled grid, a ring, placed to better than about 0.15 mm).
A view of it fits the map as well a pitch further on, and the map's edge lets the wrong placing hold *more* pairs
than the true one (the view laid back onto the part of the pattern already mapped while the true placing looks past
the map's edge: 44 pairs against 42 on the review's grid; on a ring the true placing held 3 and the wrong one 4).
Before x23g a rival had to hold as many pairs as the best, the search stopped once a placing held 80 % of the frame
(so the true one was often never tried), the evidence's ``chance`` (made for targets placed at random) said 1e-176,
and frames of up to twelve worlds, 100 to 490 mm apart, were given as good. No test of rivals can be complete there:
a frame that looks past the map's edge always has a placing in the unmapped part of the pattern that nothing
contradicts. So the answer comes from what the pattern cannot imitate, *the targets off it*:
:func:`find_pattern` finds the map's own repeats (rigid motions that carry ``pattern_min_support`` or more map
targets onto others to ``pattern_rms_mm``, from targets with alike nearest-neighbour distances), and the targets on
the pattern (a repeat or its inverse carries them onto another target within three times the repeat's RMS, at least
0.3 mm; a target stuck off it by a millimetre or more is off). A placing whose pairs hold ``min_targets`` or more
targets on the pattern stands only when the frame matched to the targets *off* the pattern alone (the same search,
with its evidence and no prediction, the frame's points paired with pattern targets left out) gives the same pose
within ``cert_agree_mm`` / ``cert_agree_deg``; otherwise no pose, reason "repeating_layout". A wrong placing cannot
pair targets off the pattern (their repeats land on nothing, so its residuals there are a millimetre or more), so
that match is one on targets placed at random, with the evidence that holds for hand-stuck targets. Measured why
scatter matters (a 50 mm grid, the true pose against one a pitch off, this module's trimmed fit): with 0.05 mm of
scatter per axis the wrong placing keeps 36 of 36 pairs at 0.095 mm RMS against 0.034; 0.1 mm 27 at 0.13; 0.2 mm 11
at 0.13; 0.5 mm 5. A layout with 0.2 mm or more is not a pattern by ``pattern_rms_mm`` and is matched as before.

*The evidence* (a search's answer without a prediction near it): the expected number of equally good matches that
chance would give, ``chance = E_tri * C(n - 3, k - 3) * p ** (k - 3)``: ``E_tri`` the expected number of map
triangles congruent by accident with the triangles looked up (from the map's own distribution of pair distances:
for each, the map pairs matching one edge times (m - 2) times the shares of map pairs at the other two edges'
lengths), ``n`` the frame's points, ``k`` the pairs held, ``p`` the chance that one more frame point lands within
the inlier radius of a map target (the map's targets per area times the radius' disc). It grows with the map's
size and with the frame's unexplained points. Above ``max_chance`` (0.01), or when fewer than ``min_seen_share`` of
the map targets that should be in both images at that pose have a stereo point near them, the answer is
"not_enough_evidence", never a pose. Measured (the reviewer's cases, 0.03 mm points, no prediction): a frame sharing
3 targets with a map of 60 or 200 and showing 5 points that are not in it is always refused; 4 + 4: 57 of 60 found
(map of 60), 56 of 60 (map of 200); 5 + 3: 60 and 56 of 60; never a wrong pairing.

Three targets not in a line fix a pose (``min_targets``; a triangle lower than ``min_triangle_height_mm`` counts as
a line): fewer, or three in a line, give ``ok=False`` with the reason ``not_enough_targets`` / ``targets_in_a_line``.

**3. The pose** (:func:`refine_pose`). Kabsch on the 3D matches (weighted by the inverse of each point's
covariance's trace) starts it; Gauss-Newton on the reprojection errors in both images refines it, each detection
weighed by its ``sigma_px`` (raised for detections that :func:`distrust` names: a laser line along the edge or across
the target, a tilt beyond ``distrust_tilt_deg``, a saturated dot under ``distrust_sat_diameter_px``; never below
``SIGMA_MIN_PX``), the
map target's own covariance folded into the observation's, map targets seen in one image only included (found by
projecting the map with the Kabsch pose). Huber weights, targets beyond ``outlier_k`` robust sigmas dropped and
counted. Out: the 6 x 6 covariance of ``delta`` in ``T_wc_true = T_wc @ Exp(delta)`` (rotation first, in the
camera's frame; ``Exp`` = :func:`ohs.geometry.so3_exp` and a translation), scaled up by the reduced chi-square when
that is above 1. Folding the map's covariance in makes the pose's covariance cover the map's uncertainty to first
order, target by target; the map's errors shared between targets (a growing map's drift) are not held, so the
covariance of a frame tracked against a growing map is optimistic (on the panel stretch 45 % of frames inside the
95 % bound); after :meth:`DotTracker.solve` the poses' covariances are the joint solve's and honest. Figures of
about 0.010 mm for 8 targets are against an exact map and for targets spread over the view; against a map built
from one frame the error is 0.026 to 0.14 mm (honestly covered by the covariance).

**4. The map** (:class:`DotTracker`). The first frame with ``min_init_targets`` stereo points starts it: that
camera frame is the world. A stereo point that matches no map target becomes a tentative one; it enters the map
after it has been seen within ``tentative_gate_mm`` in ``confirm_frames`` frames (its earlier views are then
attached to their frames); one that lands within ``merge_mm`` of a map target is that target (a duplicate,
merged). A map target is *seen off its place* in a frame when the trimmed fit left its pair out, when the pose left
it out, or when an unmatched stereo point lies within ``merge_mm`` of it; after ``moved_frames`` (3) such frames in
a row it is marked moved and leaves the map, and its new place enters as a new target. Tentatives next to a target
under suspicion wait, so the old place is never averaged with the new one. Measured (synthetic sweeps, one target
knocked mid-sweep): at 0.015 px a move of 0.1 to 5 mm is noticed in every trial, on the third frame after it (0.05
mm in 7 of 10); at 0.05 px from 0.2 mm (8 of 10; every trial from 0.5 mm); meanwhile the frame's pose leaves the
target out (no frame more than 0.1 mm off, none lost) and nothing is merged into the old place; no unmoved target
was marked moved in 30 sweeps of 40 frames (0.015 to 0.05 px). While tracking, a target's place is the
information-weighted mean of its views in the world, and its covariance is that of one view (the frames' errors
share the chain of poses: averaging them would claim too much); the joint solve replaces both.

*A view cut in one eye is not a move* (x23e). On the walls and panel recordings at 50 mm spacing (1280 x 800) the eight
targets marked moved had not moved: a wall's edge cut the target in one eye only (its centre 0.2 to 1.1 px off there, the other eye's
within 0.04 px: the detector's ``hidden`` gate saw arcs of 4 to 9.4 px, under its 10), or a laser line lay on the disc
near its edge in both eyes (0.05 to 0.19 px; the line's points end at the ring, so ``near_edge`` did not see it: now
:func:`distrust`), or the place had been made from views cut in one eye (0.27 mm off). So a target seen off its place
is tested eye by eye against the map's place (:meth:`DotTracker._eye_m2`: the detection's sigma, the place's and the
pose's covariances): one eye within ``eye_fit_chi2`` and the other beyond ``eye_off_chi2`` is a view cut in one eye
(``info["one_eye_off"]``, :attr:`DotTracker.one_eye_off`): left out of the pose, the map and the new targets, and its
run of frames off its place neither grows nor ends. A moved target is off in both images, except when it moved
along one eye's line of sight: then the frames off its place agree on one other place, and after twice
``moved_frames`` of them (or ``moved_frames`` when the views its place was made from disagree with each other) every
one counts as off its place. Measured: moves of 0.5 to 2 mm straight along the left line of sight are marked by the
sixth frame (an ordinary move by the third). A target marked so whose own views disagree is *replaced* instead
(:attr:`DotTracker.replaced`, state ``replaced``): it leaves the map as a moved one does, but its place, not the
target, was wrong.

*A view off the same way for many frames is not a move either* (x23h, the ball bar). Such a run looks like a move
along one eye's line of sight, so the rule above takes it for one. Two such views, now not taken and counted
(:meth:`DotTracker.track`, ``info["views_not_taken"]``): a laser line on the film of an unsaturated dot, which the
film sends back to the camera beside the laser, clipped there (0.7 to 0.85 px off in that eye for up to 40 frames at
150 mm camera spacing; ``ohs.vision.targets``, gate ``bright_line``), and a small far target coming out from behind a
ball in one eye (0.3 to 2.8 px off, its ring lit along 4.6 to 8 px): the detector's gate ``hidden`` where the ball
covers the ring, else here (:func:`lit_unexplained`): a ring lit along more than ``lit_min_px`` and ``lit_frac`` of the
perimeter with no laser point near is something in front (a laser line across the ring lights it too, harmlessly).
A real move is not seen while the moved target's view in one eye is refused in every frame: one eye alone never shows
it off its place in both images (the x23h review: caught three frames later when refused every second frame).

**5. The joint solve** (:func:`bundle_adjust`). All keyframe poses and all target positions on the reprojection
errors of every detection, one sparse least-squares problem solved by Levenberg-Marquardt with the targets
eliminated (Schur complement: a 3 x 3 block each), the first pose fixed (gauge), Huber weights and outliers
dropped. Without a known length the scale is the camera spacing's alone (the baseline in the right eye's
projection). Optional known lengths between two targets (:class:`ScaleBar`: a bar, its length and uncertainty) are
extra residuals, their targets kept in the reduced system, and with them the camera spacing becomes an unknown
too (one factor on the baseline, :attr:`BundleResult.baseline_scale` and its sigma): a fixed spacing would let the
bar bend the map near its two targets instead of scaling it. Out: poses, targets, their covariances (also between
two targets: :meth:`BundleResult.distance`), and per bar the length the cameras alone give (a first solve without
the bars), its sigma, the length with the bar, the scale change, and a warning when the cameras' length and the
bar's disagree by more than ``scale_warn_sigma`` combined sigmas (a calibration warning, logged and in
``warnings``; the bar is still used, with its weight: nothing is blended silently). :meth:`DotTracker.solve` then
tracks on with the camera spacing the bars gave (:attr:`DotTracker.baseline`; the calibration's stays in
:attr:`DotTracker.baseline_calibration`, every result's ``info["baseline_mm"]`` says which one its pose used, and
:meth:`DotTracker.reset` goes back to the calibration's). A target the views do not fix (one ray, or a covariance
trace above ``weak_cov_mm2``) is flagged in :attr:`BundleResult.weak`, with a warning.

**6. The tracker** (:class:`DotTracker`): ``track(left_rect, right_rect, t)`` -> :class:`ohs.types.TrackResult`
like :class:`ohs.track.markers.MarkerTracker`'s (``T_wc``, ``ok``, ``info`` with ``reason`` on failure, ``n_targets``,
``reproj_px``, ``cov``...); :meth:`DotTracker.track_detections` for detections made elsewhere; :meth:`DotTracker.solve`
runs the joint solve on the keyframes and places every frame again. With ``roi_search`` (off by default) and a pose,
the detector runs only in windows round the map targets' predicted places (:func:`detect_near`: one call on a
mosaic of the windows), the whole image every ``full_every`` frames and whenever the windows find too few (new
targets enter only from whole-image frames). Measured on 1280 x 800 laser frames of the sphere scene (about 20
targets in view, this PC's processor, busy): the detector on both whole images 200-215 ms a frame, in the windows
123-142 ms (about a third less; the detector's cost is mostly per target, the fitting, not per pixel); the rest of
the tracker (stereo, matching, pose, map) 8-12 ms.

For a second pass over a finished recording (:mod:`ohs.app.dot_pass`): :attr:`DotTracker.last_detections`,
:meth:`DotTracker.track_detections_from` (a frame tracked with the prediction of given neighbouring poses, in either
direction of time: the same matching, evidence and pose), :meth:`DotTracker.join_match` (another tracker's map
segment matched to this map by the search with its evidence, no prediction; refused on a regular layout, where a
grid lays onto itself turned or shifted with more shared targets than the true placing) and :meth:`DotTracker.absorb`
(a joined segment's targets, frames, and moved / replaced targets and views cut in one eye brought into this map).
The last two serve the map segments, which are off by default and not validated (``ohs/app/dot_pass.py``, 1b).
:func:`view_sigma_mm` says how sure a pose is where the work is (points 250 mm in front of the camera across the
view, from the pose's covariance); each stored frame keeps the tracker's covariance (``cov_track``) and its number of
targets. Measured on the review's cases (frames on 3 targets): the tracker's and the joint solve's covariances are
honest (error within about two sigmas) when the targets are where the map says, the joint solve's not when one of the
three moved 0.3 mm (0.5 to 0.7 mm off at 0.02 to 0.03 mm sigma; the tracker's 0.12 to 7 mm).

:func:`simulate_detections` projects true targets through the rectified pair as the detector would see them
(the exact ellipse of each circle, its centre with or without the perspective bias, Gaussian noise of ``sigma_px``).
"""
from __future__ import annotations

import dataclasses
import itertools
import logging
import math
import time
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np
import scipy.linalg
from scipy.spatial import cKDTree

from ohs.geometry import invert_se3, kabsch, make_se3, so3_exp, so3_log
from ohs.types import TrackResult
from ohs.vision.targets import (
    TargetDetections,
    TargetParams,
    correct_centre_bias,
    detect_targets,
    ellipse_centre_bias,
    near_edge,
)

#: the smallest centre sigma used (px): a detection claiming less (or zero) is taken at this
SIGMA_MIN_PX = 1e-3
#: the detector's refusals that are views of targets left out (``TrackResult.info["views_not_taken"]`` of
#: :meth:`DotTracker.track`): a target partly hidden, a line brighter than the film on its dot (``ohs.vision.targets``)
NOT_TAKEN = ("hidden", "bright_line", "lit_no_laser")  # the last: the tracker's own (lit_unexplained)

__all__ = [
    "DotParams",
    "StereoDots",
    "MapMatch",
    "PoseFit",
    "ScaleBar",
    "BundleResult",
    "DotTracker",
    "triangulate_dots",
    "ellipse_normals",
    "distrust",
    "lit_unexplained",
    "match_to_map",
    "pose_from_points",
    "refine_pose",
    "bundle_adjust",
    "detect_near",
    "simulate_detections",
    "pose_delta",
    "view_sigma_mm",
    "Pattern",
    "find_pattern",
]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DotParams:
    """Settings of the dot-target tracking (module docstring). Lengths in mm, image quantities in px."""

    diameters_mm: tuple[float, ...] = (6.0, 3.0)  # the dot sizes in use; each detection is given the nearest
    # 1. stereo
    min_depth_mm: float = 80.0
    max_depth_mm: float = 1000.0
    row_tol_px: float = 0.3  # the rectification's own row error, allowed on top of ...
    row_k: float = 4.0  # ... this many sigmas of the two centres
    size_ratio_max: float = 1.6  # the two images' major axes within this ratio
    ambiguity_gap: float = 9.0  # a best candidate must beat the next by this much cost (3 sigma squared)
    max_normal_spread_deg: float = 8.0  # the two eyes' ellipse normals agree within this (round dots: under 2)
    size_tol_ratio: float = 1.35  # the size the stereo pair measures within this ratio of a size in use
    bias_correction: bool = True
    sigma_extra_px: float = 0.0  # added in quadrature to every centre's sigma (what the detector does not hold)
    sigma_distrust_px: float = 0.05  # ... and this for a distrusted detection (distrust())
    distrust_tilt_deg: float = 60.0
    distrust_sat_diameter_px: float = 6.0
    near_edge_margin_px: float = 3.0
    distrust_ring_ratio: float = 5.0 / 3.0  # a laser point within this times the major half axis (plus the margin
    # above) of the centre: a line across the target, whose points the extractor loses on the film and the ring
    # (the ring's outer diameter over the dot's: 10 / 6 and 5 / 3 mm). 0: off
    lit_min_px: float = 2.0  # a view whose ring is lit along more than this and than lit_frac of the perimeter, with
    lit_frac: float = 0.10  # no laser point in the ring zone, is left out: something in front (lit_unexplained; 0: off)
    # 2. matching
    min_targets: int = 3
    min_triangle_height_mm: float = 8.0
    dist_tol_mm: float = 0.3  # pair distances agree within this plus dist_k sigmas (a map's local distances hold
    # to hundredths: a wide tolerance only makes accidental triangles likelier, module docstring 2)
    dist_k: float = 4.0
    predict_gate_mm: float = 15.0
    verify_gate_mm: float = 3.0
    inlier_gate_mm: float = 1.5  # after the refit ...
    match_chi2: float = 16.0  # ... and within this (3 dof) of the two points' covariances ...
    match_floor_mm: float = 0.05  # ... plus this much, isotropic
    max_base_triangles: int = 40  # the first, diverse set of the frame's triangles looked up ...
    max_search_triangles: int = 1500  # ... and at most this many in all (when the first find nothing good)
    distinct_deg: float = 2.0
    distinct_mm: float = 10.0
    check_rivals_below: int = 5  # a predicted match of this many targets or fewer is checked for rivals ...
    regular_tol_mm: float = 0.5  # ... and one whose targets look alike (nearest neighbours within this) too ...
    tie_mm_per_deg: float = 5.0  # ... and poses that fit as well are told apart by distance + this x angle ...
    tie_ratio: float = 3.0  # ... the prediction choosing only when all others are this many times farther
    weak_cov_mm2: float = 1.0  # joint solve: a target whose covariance's trace exceeds this is flagged weak
    max_chance: float = 0.01  # a search's match: at most this many as good expected by accident in this map ...
    min_seen_share: float = 0.3  # ... and at least this share of the map targets it should see, seen
    max_search_hypotheses: int = 500  # a search that has tested this many placings stops: no pose ("search_limit");
    # about 4 s on this PC where a placing costs 7 ms (a 50 mm grid with 0.1 mm of scatter: 4000 took 30 s a frame)
    # a layout that repeats exactly (x23g, module docstring 2): the map's own repeats (find_pattern) ...
    repeat_guard: bool = True
    pattern_assoc_mm: float = 1.0  # ... a repeat carries a target onto another within this ...
    pattern_rms_mm: float = 0.3  # ... and over the whole map to this RMS (0.1 mm of scatter: about 0.2; 0.2 mm: 0.4)
    pattern_min_support: int = 6  # ... for this many targets at least
    pattern_small_map: int = 12  # a map of fewer targets cannot show a repeat: there, matched targets that look alike
    # (_alike) give no pose
    pattern_twins: int = 8  # twins (nearest-neighbour distances alike) tried per target to find a repeat
    cert_agree_mm: float = 0.5  # a placing that leans on the pattern needs one from the targets off it, this close ...
    cert_agree_deg: float = 0.1  # ... and turned by no more than this
    prediction_breaks_ties: bool = False  # the tracker takes a pose the prediction chose among placings that fit as
    # well (``ambiguous_resolved``; before x23g: True). Off: such a frame is refused ("ambiguous") and neither grows the
    # map nor moves the prediction on, so a stale prediction can never carry the scan into another world
    # 3. pose
    huber_k: float = 3.0
    outlier_k: float = 5.0
    mono_gate_px: float = 3.0
    max_reproj_px: float = 1.0
    pose_iterations: int = 10
    # 4. map
    min_init_targets: int = 4
    confirm_frames: int = 3
    tentative_gate_mm: float = 2.0
    tentative_expire_frames: int = 30
    merge_mm: float = 3.0
    moved_frames: int = 3
    max_view_sigma_mm: float = 0.1  # a pose less sure than this at view_depth_mm across the view gives no pose
    # (ohs.app.dot_pass: view_sigma_mm, after the joint solve; math.inf: off). Thin walls need about 0.05; at 0.05 the
    # 640 x 400 recordings lose most frames (their sigma 0.047 to 0.072): x23e NOTES, the coordinator to decide
    view_depth_mm: float = 250.0
    view_share: float = 0.8  # ... at the centre and the corners of this share of the view
    refuse_three_targets: bool = True  # a pose on exactly three targets gives no pose (it cannot check itself: a target
    # among them moved out of their plane tilts it unseen, 0.2 to 0.35 mm for 0.3 mm; ohs.app.dot_pass, 1c)
    eye_fit_chi2: float = 9.0  # a target seen off its place whose one eye fits the map's place within this (2 dof) ...
    eye_off_chi2: float = 25.0  # ... and the other is off by more than this: a view cut in one eye, not a move
    keyframe_mm: float = 15.0
    keyframe_deg: float = 5.0
    # 5. joint solve
    ba_iterations: int = 20
    scale_warn_sigma: float = 3.0
    # 6. search near predicted places
    roi_search: bool = False  # off by default: saves about a third of the detector's time (module docstring, 6)
    roi_margin_px: float = 30.0
    full_every: int = 10
    roi_min_found: float = 0.6  # windows must find this share of the targets predicted in view

    def __post_init__(self) -> None:
        if self.min_targets < 3:
            raise ValueError("min_targets must be at least 3 (three targets not in a line fix a pose)")


# --------------------------------------------------------------------------- small helpers
def _skew_batch(P: np.ndarray) -> np.ndarray:
    S = np.zeros(P.shape[:-1] + (3, 3))
    S[..., 0, 1], S[..., 0, 2] = -P[..., 2], P[..., 1]
    S[..., 1, 0], S[..., 1, 2] = P[..., 2], -P[..., 0]
    S[..., 2, 0], S[..., 2, 1] = -P[..., 1], P[..., 0]
    return S


def _exp6(xi: np.ndarray) -> np.ndarray:
    return make_se3(so3_exp(xi[:3]), xi[3:])


def view_sigma_mm(cov6: np.ndarray | None, K: np.ndarray, image_size: tuple[int, int], depth_mm: float = 250.0,
                  share: float = 0.8) -> float:
    """How sure a pose is where the work is: the largest 1 sigma (mm, the covariance's largest axis) of the place of a
    point ``depth_mm`` in front of the camera, at the image's centre and at its four corners shrunk to ``share`` of the
    view, from the pose's covariance ``cov6`` (of :func:`pose_delta`: rotation first, camera frame). A rotation about
    a line through the view (three targets nearly in a line) moves the corners: the centre alone would not see it.
    ``inf`` for no covariance or one not finite."""
    if cov6 is None:
        return math.inf
    cov6 = np.asarray(cov6, np.float64)
    if cov6.shape != (6, 6) or not np.isfinite(cov6).all():
        return math.inf
    K = np.asarray(K, np.float64)
    w, h = image_size
    hx, hy = share * (w / 2.0) / K[0, 0], share * (h / 2.0) / K[1, 1]
    out = 0.0
    for u, v in ((0.0, 0.0), (-hx, -hy), (hx, -hy), (-hx, hy), (hx, hy)):
        p = depth_mm * np.array([u, v, 1.0])
        J = np.concatenate([-_skew_batch(p[None])[0], np.eye(3)], axis=1)
        lam = np.linalg.eigvalsh(J @ cov6 @ J.T)
        out = max(out, math.sqrt(max(float(lam[-1]), 0.0)))
    return out


def pose_delta(T_est: np.ndarray, T_true: np.ndarray) -> np.ndarray:
    """(6,) ``delta`` with ``T_true = T_est @ Exp(delta)`` (rotation vector, then translation; camera frame of
    ``T_est``): the error the covariances of :class:`PoseFit` and :class:`BundleResult` describe."""
    D = invert_se3(np.asarray(T_est, np.float64)) @ np.asarray(T_true, np.float64)
    return np.concatenate([so3_log(D[:3, :3]), D[:3, 3]])


def _project(P: np.ndarray, K: np.ndarray) -> np.ndarray:
    z = P[:, 2]
    return np.stack([K[0, 0] * P[:, 0] / z + K[0, 2], K[1, 1] * P[:, 1] / z + K[1, 2]], axis=1)


def _ellipse_conics(uv: np.ndarray, axes: np.ndarray, angle: np.ndarray) -> np.ndarray:
    """(N,3,3) the conics ``p^T C p = 0`` of ellipses (centre, half axes major/minor, angle of the major axis)."""
    c, s = np.cos(angle), np.sin(angle)
    ia, ib = 1.0 / np.maximum(axes[:, 0], 1e-9) ** 2, 1.0 / np.maximum(axes[:, 1], 1e-9) ** 2
    m11, m22, m12 = c * c * ia + s * s * ib, s * s * ia + c * c * ib, c * s * (ia - ib)
    u, v = uv[:, 0], uv[:, 1]
    C = np.zeros((len(uv), 3, 3))
    C[:, 0, 0], C[:, 1, 1], C[:, 0, 1], C[:, 1, 0] = m11, m22, m12, m12
    C[:, 0, 2] = C[:, 2, 0] = -(m11 * u + m12 * v)
    C[:, 1, 2] = C[:, 2, 1] = -(m12 * u + m22 * v)
    C[:, 2, 2] = m11 * u * u + 2 * m12 * u * v + m22 * v * v - 1.0
    return C


def ellipse_normals(uv: np.ndarray, axes: np.ndarray, angle: np.ndarray, K: np.ndarray) -> np.ndarray:
    """(N,2,3) the two plane normals (unit, facing the camera) of a circle that images as each ellipse.

    The cone through the ellipse and the eye, ``x^T K^T C K x = 0``, with eigenvalues ``l1 >= l2 > 0 > l3``
    (eigenvectors ``e1, e2, e3``) is cut in circles by the planes with normals
    ``sqrt((l1 - l2) / (l1 - l3)) e1 +- sqrt((l2 - l3) / (l1 - l3)) e3``. The two coincide for a circle facing the
    camera; in between, one image does not tell them apart (the other eye does: :func:`triangulate_dots`)."""
    uv = np.atleast_2d(np.asarray(uv, np.float64))
    if len(uv) == 0:
        return np.zeros((0, 2, 3))
    K = np.asarray(K, np.float64)
    Q = np.einsum("ji,njk,kl->nil", K, _ellipse_conics(uv, np.atleast_2d(axes), np.atleast_1d(angle)), K)
    lam, V = np.linalg.eigh(Q)  # ascending
    npos = (lam > 0).sum(axis=1)
    flip = npos == 1
    lam = np.where(flip[:, None], -lam[:, ::-1], lam)
    V = np.where(flip[:, None, None], V[:, :, ::-1], V)
    # now ascending lam with (normally) one negative: l3 = lam[0] < 0 < l2 = lam[1] <= l1 = lam[2]
    l3, l2, l1 = lam[:, 0], lam[:, 1], lam[:, 2]
    e3, e1 = V[:, :, 0], V[:, :, 2]
    den = np.maximum(l1 - l3, 1e-300)
    a = np.sqrt(np.clip((l1 - l2) / den, 0.0, 1.0))
    b = np.sqrt(np.clip((l2 - l3) / den, 0.0, 1.0))
    n = np.stack([a[:, None] * e1 + b[:, None] * e3, a[:, None] * e1 - b[:, None] * e3], axis=1)
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    ray = np.c_[uv, np.ones(len(uv))] @ np.linalg.inv(K).T
    s = np.sign(np.einsum("nkj,nj->nk", n, ray))
    return -np.where(s == 0, 1.0, s)[:, :, None] * n


def _pick_normals(nl: np.ndarray, nr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The left and right pairs of ellipse normals (N,2,3): the two that agree, averaged; and their angle (rad)."""
    if len(nl) == 0:
        return np.zeros((0, 3)), np.zeros(0)
    d = np.einsum("nid,njd->nij", nl, nr)  # (N,2,2)
    k = np.argmax(d.reshape(len(nl), 4), axis=1)
    i, j = k // 2, k % 2
    ar = np.arange(len(nl))
    n = nl[ar, i] + nr[ar, j]
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    return n, np.arccos(np.clip(d[ar, i, j], -1.0, 1.0))


def distrust(det: TargetDetections, K: np.ndarray, params: DotParams | None = None,
             laser_uv: np.ndarray | None = None) -> np.ndarray:
    """(N,) bool: detections whose centre is worse than their ``sigma_px`` says (the detector's own advice,
    ``ohs/vision/targets.py``): a laser line along the edge (``near_edge``, given the frame's laser points),
    a tilt beyond ``distrust_tilt_deg`` (axis ratio), a saturated dot under ``distrust_sat_diameter_px`` across.

    And a laser line across the target: the extractor finds no line on the film or on the black ring, so such a
    line shows only as two pieces ending at the ring; a laser point within ``distrust_ring_ratio`` times the major
    half axis plus ``near_edge_margin_px`` of the centre names it. Measured on the walls and panel recordings at
    1280 x 800 (x23e): of 2989 such detections 18.8 % lay more than 0.1 px from the truth (95th percentile 0.17
    px), against 0.7 % of 47597 with no laser point that near (0.059 px); ``near_edge`` alone found 8."""
    p = params or DotParams()
    n = len(det)
    out = np.zeros(n, bool)
    if n == 0:
        return out
    ratio = det.axes[:, 1] / np.maximum(det.axes[:, 0], 1e-9)
    out |= ratio < math.cos(math.radians(p.distrust_tilt_deg))
    out |= np.asarray(det.saturated, bool) & (2 * det.axes[:, 0] < p.distrust_sat_diameter_px)
    if laser_uv is not None and len(laser_uv):
        out |= near_edge(det, laser_uv, p.near_edge_margin_px)
        if p.distrust_ring_ratio > 0:
            d, _ = cKDTree(np.asarray(laser_uv, np.float64).reshape(-1, 2)).query(det.uv, k=1)
            out |= d < p.distrust_ring_ratio * det.axes[:, 0] + p.near_edge_margin_px
    return out


def lit_unexplained(det: TargetDetections, params: DotParams | None = None,
                    laser_uv: np.ndarray | None = None) -> np.ndarray:
    """(N,) bool: views whose ring something lights (``TargetDetections.lit_px``, the detector's longest lit arc) along
    more than ``lit_min_px`` and ``lit_frac`` of the disc's perimeter with no laser point within the ring zone
    (``distrust_ring_ratio`` times the major half axis plus ``near_edge_margin_px``): something in front of the target
    in that eye, a ball or an edge (x23h; a laser line across the ring lights such an arc too, and is harmless). A
    detection without ``lit_px`` (made elsewhere) is never one. Measured over the 31 recordings of x23h (detections
    the detector kept): with no laser point near, 104 views of the ball bar over the limits, every one more than 0.1
    px off (median 0.52), 152 of the walls and the panel, 91 % more than 0.1 px off (median 0.26)."""
    p = params or DotParams()
    n = len(det)
    lit = np.asarray(getattr(det, "lit_px", np.zeros(0)), np.float64)
    if n == 0 or p.lit_frac <= 0 or len(lit) != n:
        return np.zeros(n, bool)
    a, b = det.axes[:, 0], det.axes[:, 1]
    h = ((a - b) / np.maximum(a + b, 1e-9)) ** 2
    perim = math.pi * (a + b) * (1 + 3 * h / (10 + np.sqrt(4 - 3 * h)))  # Ramanujan, as the detector's
    out = lit > np.maximum(p.lit_min_px, p.lit_frac * perim)
    if laser_uv is not None and len(laser_uv) and out.any():
        d, _ = cKDTree(np.asarray(laser_uv, np.float64).reshape(-1, 2)).query(det.uv, k=1)
        out &= ~(d < p.distrust_ring_ratio * a + p.near_edge_margin_px)
    return out


def _keep(det: TargetDetections, m: np.ndarray) -> TargetDetections:
    """The detections ``m`` of ``det`` (its per-detection arrays cut alike, the rest as it was)."""
    if m.all():
        return det
    n = len(det)
    kw = {f.name: (v[m] if isinstance(v, np.ndarray) and v.ndim >= 1 and len(v) == n and f.name not in
                   ("candidates_uv", "candidates_fate") else v)
          for f in dataclasses.fields(det) for v in (getattr(det, f.name),)}
    return dataclasses.replace(det, **kw)


def _sigma_eff(det: TargetDetections, p: DotParams, flag: np.ndarray | None) -> np.ndarray:
    s2 = np.asarray(det.sigma_px, np.float64) ** 2 + p.sigma_extra_px ** 2
    if flag is not None:
        s2 = s2 + np.where(flag, p.sigma_distrust_px ** 2, 0.0)
    return np.sqrt(np.maximum(s2, SIGMA_MIN_PX ** 2))


# --------------------------------------------------------------------------- 1. stereo points
@dataclass
class StereoDots:
    """Stereo points of one frame (left camera frame, mm). All arrays have the same length N.

    ``X`` (N,3), ``cov`` (N,3,3), ``il`` / ``ir`` (N,) the left and right detections' indices, ``normal`` (N,3)
    from the ellipses (facing the camera), ``normal_spread`` (N,) the angle between the two eyes' normals (rad),
    ``diameter`` (N,) mm (the nearest of ``diameters_mm``), ``uv_l`` / ``uv_r`` (N,2) the centres used (corrected
    for the bias when that is on), ``sigma_l`` / ``sigma_r`` (N,) their sigmas; ``n_ambiguous`` detections dropped
    for having two or more partners, ``n_unmatched`` = (left, right) detections without one."""

    X: np.ndarray
    cov: np.ndarray
    il: np.ndarray
    ir: np.ndarray
    normal: np.ndarray
    normal_spread: np.ndarray
    diameter: np.ndarray
    uv_l: np.ndarray
    uv_r: np.ndarray
    sigma_l: np.ndarray
    sigma_r: np.ndarray
    n_ambiguous: int = 0
    n_unmatched: tuple[int, int] = (0, 0)
    n_not_round: int = 0  # matched pairs dropped: the eyes' normals disagree or the size is none in use

    def __len__(self) -> int:
        return int(len(self.X))

    def subset(self, keep: np.ndarray) -> "StereoDots":
        k = np.asarray(keep)
        return StereoDots(self.X[k], self.cov[k], self.il[k], self.ir[k], self.normal[k], self.normal_spread[k],
                          self.diameter[k], self.uv_l[k], self.uv_r[k], self.sigma_l[k], self.sigma_r[k],
                          self.n_ambiguous, self.n_unmatched, self.n_not_round)


def _triangulate(uv_l, uv_r, sl, sr, K, B):
    fx, fy, cx, cy = K[0, 0], K[1, 1], K[0, 2], K[1, 2]
    d = uv_l[:, 0] - uv_r[:, 0]
    Z = fx * B / d
    wl, wr = 1.0 / sl ** 2, 1.0 / sr ** 2
    vb = (wl * uv_l[:, 1] + wr * uv_r[:, 1]) / (wl + wr)
    X = (uv_l[:, 0] - cx) * Z / fx
    Y = (vb - cy) * Z / fy
    P = np.stack([X, Y, Z], axis=1)
    dZl, dZr = -Z / d, Z / d
    J = np.zeros((len(d), 3, 3))  # columns: u_l, u_r, v-bar
    J[:, 0, 0] = Z / fx + (uv_l[:, 0] - cx) / fx * dZl
    J[:, 0, 1] = (uv_l[:, 0] - cx) / fx * dZr
    J[:, 1, 0] = (vb - cy) / fy * dZl
    J[:, 1, 1] = (vb - cy) / fy * dZr
    J[:, 1, 2] = Z / fy
    J[:, 2, 0], J[:, 2, 1] = dZl, dZr
    var = np.stack([sl ** 2, sr ** 2, 1.0 / (wl + wr)], axis=1)
    cov = np.einsum("nij,nj,nkj->nik", J, var, J)
    return P, cov


def triangulate_dots(det_l: TargetDetections, det_r: TargetDetections, K: np.ndarray, baseline_mm: float,
                     params: DotParams | None = None, distrust_l: np.ndarray | None = None,
                     distrust_r: np.ndarray | None = None) -> StereoDots:
    """Stereo points from the targets detected in a rectified pair (module docstring, 1)."""
    p = params or DotParams()
    K = np.asarray(K, np.float64)
    B = float(baseline_mm)
    nl, nr = len(det_l), len(det_r)
    sl_all = _sigma_eff(det_l, p, distrust_l)
    sr_all = _sigma_eff(det_r, p, distrust_r)
    empty = StereoDots(np.zeros((0, 3)), np.zeros((0, 3, 3)), np.zeros(0, int), np.zeros(0, int), np.zeros((0, 3)),
                       np.zeros(0), np.zeros(0), np.zeros((0, 2)), np.zeros((0, 2)), np.zeros(0), np.zeros(0), 0, (nl, nr))
    if nl == 0 or nr == 0:
        return empty
    ul, ur = det_l.uv, det_r.uv
    dv = ul[:, None, 1] - ur[None, :, 1]
    sc = np.hypot(sl_all[:, None], sr_all[None, :])
    disp = ul[:, None, 0] - ur[None, :, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        Z = np.where(disp > 0, K[0, 0] * B / np.where(disp > 0, disp, 1.0), np.inf)
        ratio = np.abs(np.log(det_l.axes[:, None, 0] / det_r.axes[None, :, 0]))
    cand = ((np.abs(dv) <= p.row_tol_px + p.row_k * sc) & (disp > 0) & (Z >= p.min_depth_mm) & (Z <= p.max_depth_mm)
            & (ratio <= math.log(p.size_ratio_max)))
    cost = np.where(cand, (dv / np.maximum(sc, 1e-9)) ** 2 + (ratio / 0.1) ** 2, np.inf)
    pairs = []
    n_amb = 0
    for i in range(nl):
        js = np.flatnonzero(cand[i])
        if len(js) == 0:
            continue
        c = cost[i, js]
        o = np.argsort(c)
        j = int(js[o[0]])
        if len(js) > 1 and c[o[1]] - c[o[0]] < p.ambiguity_gap:
            n_amb += 1
            continue
        col = cost[:, j]
        oc = np.argsort(col)
        if int(oc[0]) != i or (np.isfinite(col[oc[1]]) if nl > 1 else False) and col[oc[1]] - col[oc[0]] < p.ambiguity_gap:
            n_amb += 1
            continue
        pairs.append((i, j))
    if not pairs:
        empty.n_ambiguous = n_amb
        return empty
    il = np.array([a for a, _ in pairs])
    ir = np.array([b for _, b in pairs])
    uv_l, uv_r = ul[il].copy(), ur[ir].copy()
    sl, sr = sl_all[il], sr_all[ir]
    X, cov = _triangulate(uv_l, uv_r, sl, sr, K, B)
    nL = ellipse_normals(uv_l, det_l.axes[il], det_l.angle[il], K)
    nR = ellipse_normals(uv_r, det_r.axes[ir], det_r.angle[ir], K)
    normal, spread = _pick_normals(nL, nR)
    # each dot's size: the circle of that place and normal whose exact image's major axis is nearest the left
    # ellipse's (the image of a 1 mm radius, scaled: the axes grow in proportion to the radius to first order)
    a_unit = _circle_images(X, normal, np.ones(len(X)), K)[1][:, 0]
    d_est = 2.0 * det_l.axes[il, 0] / np.maximum(a_unit, 1e-9)
    sizes = np.asarray(p.diameters_mm, np.float64)
    diam = sizes[np.argmin(np.abs(np.log(d_est[:, None] / sizes[None, :])), axis=1)]
    if p.bias_correction:
        for _ in range(2):
            z = X[:, 2]
            uv_l = correct_centre_bias(ul[il], normal, z, diam / 2.0, K)
            uv_r = correct_centre_bias(ur[ir], normal, z, diam / 2.0, K)
            X, cov = _triangulate(uv_l, uv_r, sl, sr, K, B)
    good = np.isfinite(X).all(axis=1) & (X[:, 2] >= p.min_depth_mm) & (X[:, 2] <= p.max_depth_mm)
    # not a round dot of a size in use: the two eyes' ellipses disagree on the plane (a square, a blob), or its
    # size is none of the sizes (white cells of a printed tag, a projector dot on film)
    shape_bad = good & ((np.degrees(spread) > p.max_normal_spread_deg)
                        | (np.abs(np.log(d_est / diam)) > math.log(p.size_tol_ratio)))
    good &= ~shape_bad
    out = StereoDots(X, cov, il, ir, normal, spread, diam, uv_l, uv_r, sl, sr, n_amb, (nl - len(il), nr - len(ir)),
                     int(shape_bad.sum()))
    return out.subset(np.flatnonzero(good)) if not good.all() else out


# --------------------------------------------------------------------------- 2. matching to the map
@dataclass
class MapMatch:
    """A frame's points matched to the map: ``pairs`` (k,2) (frame index, map index), ``T_wc`` the rigid fit,
    ``ok``, ``method`` ("predicted" or "search"), ``reason`` when not ok, ``n_hypotheses`` poses verified,
    ``ambiguous`` (another pose fits as well), ``rms_mm`` of the fit; ``rejected`` (j,2) pairs the robust fit left
    out (a map target seen off its place, or a wrong pairing); ``chance`` the expected number of matches as good
    as this one that a map of this size would give by accident (the evidence, module docstring 2); ``n_rivals``
    poses that fit as well; ``resolved_by_prediction`` the prediction chose among them; ``n_missing`` map targets
    that should be in both images at this pose and have no stereo point near them."""

    pairs: np.ndarray
    T_wc: np.ndarray
    ok: bool
    method: str = ""
    reason: str | None = None
    n_hypotheses: int = 0
    ambiguous: bool = False
    rms_mm: float = float("nan")
    rejected: np.ndarray = field(default_factory=lambda: np.zeros((0, 2), int))
    chance: float = float("nan")
    n_rivals: int = 0
    resolved_by_prediction: bool = False
    n_missing: int = 0
    n_pattern: int = 0  # pairs whose map target lies on a pattern the map repeats (x23g)
    certified_by: int = 0  # ... and the pairs off it that gave the same pose (0: not needed, or refused)
    cert_reason: str | None = None  # why the targets off the pattern did not give it ("repeating_layout")


def _agree(views: Sequence[tuple], chi2: float) -> bool:
    """Whether world points with covariances ``(X, C, ...)`` are one point: each within ``chi2`` (3 dof) of their
    information-weighted mean. Views that cannot be judged (a singular or not finite covariance) do not agree."""
    try:
        L = [np.linalg.inv(v[1]) for v in views]
        Xm = np.linalg.solve(sum(L), sum(Li @ v[0] for Li, v in zip(L, views)))
        m2 = [float((v[0] - Xm) @ Li @ (v[0] - Xm)) for Li, v in zip(L, views)]
    except (np.linalg.LinAlgError, ValueError):
        return False
    return bool(np.all(np.isfinite(m2))) and all(x <= chi2 for x in m2)


def _min_height(A: np.ndarray) -> float:
    """The smallest height (mm) of the best-spread triangle among points (k,3): 0 for points in a line."""
    if len(A) < 3:
        return 0.0
    if len(A) > 12:
        c = A.mean(0)
        _, s, _ = np.linalg.svd(A - c)
        return float(s[1] / math.sqrt(len(A)) * 2.0)  # spread across the main direction
    idx = np.array(list(itertools.combinations(range(len(A)), 3)))
    return float(_tri_heights(A[idx[:, 0]], A[idx[:, 1]], A[idx[:, 2]]).max())


def _tri_heights(a, b, c) -> np.ndarray:
    """Smallest heights (mm) of triangles (n,3) x 3: twice the area over the longest edge."""
    e = np.maximum.reduce([np.linalg.norm(b - a, axis=-1), np.linalg.norm(c - b, axis=-1), np.linalg.norm(a - c, axis=-1)])
    return np.linalg.norm(np.cross(b - a, c - a), axis=-1) / np.maximum(e, 1e-9)


def _fit(P, M, w=None) -> np.ndarray:
    R, t = kabsch(P, M, w)
    return make_se3(R, t)


def _verify(T, P, tree: cKDTree, gate: float):
    Q = P @ T[:3, :3].T + T[:3, 3]
    d, j = tree.query(Q, k=1, distance_upper_bound=gate)
    ok = np.isfinite(d)
    # one map target for one frame point: the nearer wins
    pairs = np.stack([np.flatnonzero(ok), j[ok]], axis=1)
    if len(pairs):
        o = np.argsort(d[ok])
        _, first = np.unique(pairs[o, 1], return_index=True)
        pairs = pairs[o[first]]
    return pairs


class _PairIndex:
    """The map's target pairs closer than ``d_max``, sorted by their distance (built by a k-d tree: no m x m table,
    so maps of thousands of targets are fine; built for each search, which only frames without a usable
    prediction run)."""

    def __init__(self, M: np.ndarray, d_max: float):
        self.M = M
        pr = cKDTree(M).query_pairs(d_max, output_type="ndarray") if len(M) > 1 else np.zeros((0, 2), int)
        d = np.linalg.norm(M[pr[:, 0]] - M[pr[:, 1]], axis=1) if len(pr) else np.zeros(0)
        o = np.argsort(d)
        self.i, self.j, self.d = pr[o, 0], pr[o, 1], d[o]
        self.d_max = d_max
        self.n_total = max(len(M) * (len(M) - 1) // 2, 1)

    def pairs_near(self, d: float, tol: float) -> tuple[np.ndarray, np.ndarray]:
        lo, hi = np.searchsorted(self.d, [d - tol, d + tol])
        a, b = self.i[lo:hi], self.j[lo:hi]
        return np.concatenate([a, b]), np.concatenate([b, a])  # both orders

    def share_near(self, d: float, tol: float) -> float:
        """The share of all the map's pairs whose distance lies within ``tol`` of ``d``."""
        lo, hi = np.searchsorted(self.d, [d - tol, d + tol])
        return float(hi - lo) / self.n_total


def _base_triangles(P: np.ndarray, p: DotParams, rng: np.random.Generator) -> list[tuple[int, int, int]]:
    n = len(P)
    if n < 3:
        return []
    combos = np.array(list(itertools.combinations(range(n), 3))) if n <= 26 else \
        np.sort(np.array([rng.choice(n, 3, replace=False) for _ in range(3000)]), axis=1)
    h = _tri_heights(P[combos[:, 0]], P[combos[:, 1]], P[combos[:, 2]])
    order = np.argsort(-h)
    combos = [tuple(int(x) for x in c) for c in combos]
    # first a diverse set (the best-shaped, each point in a few), then every other one by its shape: when few of
    # the frame's points are in the map (two views that share a few targets) the search goes on through them
    out, rest, use = [], [], np.zeros(n, int)
    cap = max(3, int(math.ceil(3 * p.max_base_triangles / n)))
    for k in order:
        if h[k] < p.min_triangle_height_mm:
            break
        tri = combos[k]
        if len(out) < p.max_base_triangles and not any(use[v] >= cap for v in tri):
            out.append(tri)
            for v in tri:
                use[v] += 1
        else:
            rest.append(tri)
    return (out + rest)[:p.max_search_triangles]


def _pose_distance(T1, T2) -> tuple[float, float]:
    D = invert_se3(T1) @ T2
    return math.degrees(float(np.linalg.norm(so3_log(D[:3, :3])))), float(np.linalg.norm(T1[:3, 3] - T2[:3, 3]))


def match_to_map(P: np.ndarray, cov_P: np.ndarray | None, M: np.ndarray, T_pred: np.ndarray | None = None,
                 params: DotParams | None = None, index: _PairIndex | None = None, seed: int = 0,
                 cov_M: np.ndarray | None = None, K: np.ndarray | None = None, baseline_mm: float | None = None,
                 image_size: tuple[int, int] | None = None, pattern: "Pattern | None" = None) -> MapMatch:
    """Match a frame's stereo points ``P`` (k,3, camera frame) to the map's targets ``M`` (m,3, world) by the
    distances between them (module docstring, 2). ``cov_M`` (m,3,3) the map's covariances (a pair is an inlier
    only when its residual is within ``match_chi2`` of the two covariances and ``match_floor_mm``); with ``K``,
    ``baseline_mm`` and ``image_size`` the map targets that should be in view and are not seen count against a
    pose. ``index``: a :class:`_PairIndex` of ``M`` (built here when not given or too short). On a map that repeats
    (``pattern``, :func:`find_pattern` of ``M`` when not given) a placing that leans on the pattern needs the targets
    off it to agree (module docstring 2, x23g), else reason "repeating_layout"."""
    p = params or DotParams()
    res = _match(P, cov_P, M, T_pred, p, index, seed, cov_M, K, baseline_mm, image_size)
    if not (res.ok and p.repeat_guard) or res.resolved_by_prediction:
        return res  # (a pose only the prediction chose is flagged; the tracker refuses it, "ambiguous")
    M = np.asarray(M, np.float64).reshape(-1, 3)
    pat = pattern if pattern is not None else find_pattern(M, p)
    if not pat.repeats:
        if len(M) < p.pattern_small_map and _alike(M, res.pairs[:, 1], 0.3, share=0.5):
            # too few targets to show a repeat (a 100 mm grid seen 4 to 6 at a time): one that looks regular is
            # refused, since its repeat cannot be ruled out (x23g)
            return MapMatch(np.zeros((0, 2), int), np.eye(4), False, res.method, "repeating_layout", res.n_hypotheses,
                            True, chance=res.chance, cert_reason="small_regular_map")
        return res
    on = pat.on[res.pairs[:, 1]]
    res.n_pattern = int(on.sum())
    if res.n_pattern < p.min_targets:
        return res  # the placing does not lean on the pattern
    refused = MapMatch(np.zeros((0, 2), int), np.eye(4), False, res.method, "repeating_layout", res.n_hypotheses, True,
                       chance=res.chance, n_rivals=res.n_rivals, n_pattern=res.n_pattern)
    off = np.flatnonzero(~pat.on)
    if len(off) < p.min_targets:
        return refused
    P = np.asarray(P, np.float64).reshape(-1, 3)
    keep = np.setdiff1d(np.arange(len(P)), res.pairs[on, 0])
    if len(keep) < p.min_targets:
        return refused
    sub = _match(P[keep], None if cov_P is None else np.asarray(cov_P)[keep], M[off], None, p, None, seed,
                 None if cov_M is None else np.asarray(cov_M)[off], K, baseline_mm, image_size)
    if not sub.ok:
        refused.cert_reason = sub.reason
        return refused
    deg, mm = _pose_distance(res.T_wc, sub.T_wc)
    if deg > p.cert_agree_deg or mm > p.cert_agree_mm:
        refused.cert_reason = "disagrees"
        return refused
    res.certified_by = int(len(sub.pairs))
    return res


def _match(P, cov_P, M, T_pred, p: DotParams, index, seed, cov_M, K, baseline_mm, image_size) -> MapMatch:
    """:func:`match_to_map` without the pattern's test."""
    P = np.asarray(P, np.float64).reshape(-1, 3)
    M = np.asarray(M, np.float64).reshape(-1, 3)
    none = np.zeros((0, 2), int)
    if len(P) < p.min_targets or len(M) < p.min_targets:
        return MapMatch(none, np.eye(4), False, reason="not_enough_targets")
    tree = cKDTree(M)
    sig = np.sqrt(np.trace(cov_P, axis1=1, axis2=2)) if cov_P is not None else np.full(len(P), 0.2)
    w = 1.0 / np.maximum(sig, 1e-3) ** 2
    CP = cov_P if cov_P is not None else np.repeat(np.diag([0.01, 0.01, 0.04])[None], len(P), axis=0)
    floor = p.match_floor_mm ** 2 * np.eye(3)
    strict_gate = p.inlier_gate_mm + 2 * float(np.median(sig))

    def m2_of(T, pairs):
        R = T[:3, :3]
        r = P[pairs[:, 0]] @ R.T + T[:3, 3] - M[pairs[:, 1]]
        C = np.einsum("ij,njk,lk->nil", R, CP[pairs[:, 0]], R) + floor
        if cov_M is not None:
            C = C + cov_M[pairs[:, 1]]
        return np.einsum("ni,ni->n", r, np.linalg.solve(C, r[..., None])[..., 0])

    def trimmed(pairs):
        """Kabsch on the pairs, the worst pair left out while any lies beyond ``match_chi2``: one or two bad pairs
        among many (a target moved, a wrong pairing) are left out instead of lifting every residual."""
        out = []
        while len(pairs) >= 3:
            T = _fit(P[pairs[:, 0]], M[pairs[:, 1]], w[pairs[:, 0]])
            m2 = m2_of(T, pairs)
            k = int(np.argmax(m2))
            if m2[k] <= p.match_chi2:
                return T, pairs, np.array(out, int).reshape(-1, 2)
            out.append(pairs[k])
            pairs = np.delete(pairs, k, axis=0)
        return None, pairs, np.array(out, int).reshape(-1, 2)

    def robust(T0, gate):
        """Pairs within ``gate`` of ``T0``, a trimmed fit, then once more the pairs within the strict gate of that
        fit (points the first gate missed come back), trimmed again. Returns (T or None, pairs, left out)."""
        pairs = _verify(T0, P, tree, gate)
        T, kept, out = trimmed(pairs)
        if T is None:
            return None, kept, out
        T2, kept2, out2 = trimmed(_verify(T, P, tree, strict_gate))
        if T2 is None or len(kept2) < len(kept):
            return T, kept, out
        # left out: the trimmed pairs whose frame point and map target the final fit pairs with nothing else
        cand = np.vstack([out, out2])
        keep = ~np.isin(cand[:, 0], kept2[:, 0]) & ~np.isin(cand[:, 1], kept2[:, 1])
        lost = np.unique(cand[keep], axis=0) if keep.any() else np.zeros((0, 2), int)
        return T2, kept2, lost

    def n_missing(T, kept):
        if K is None or baseline_mm is None:
            return 0
        Kk = np.asarray(K, np.float64)
        wd, ht = image_size if image_size is not None else (int(2 * Kk[0, 2] + 1), int(2 * Kk[1, 2] + 1))
        T_cw = invert_se3(T)
        Pc = M @ T_cw[:3, :3].T + T_cw[:3, 3]
        vis = (Pc[:, 2] > p.min_depth_mm) & (Pc[:, 2] < p.max_depth_mm)
        for e in (0, 1):
            q = Pc - e * np.array([float(baseline_mm), 0.0, 0.0])
            uv = _project(np.where(vis[:, None], q, [0.0, 0.0, 1.0]), Kk)
            vis &= (uv[:, 0] > 20) & (uv[:, 0] < wd - 21) & (uv[:, 1] > 20) & (uv[:, 1] < ht - 21)
        vis[kept[:, 1]] = False
        if not vis.any():
            return 0
        Q = P @ T[:3, :3].T + T[:3, 3]
        d, _ = cKDTree(Q).query(M[vis], k=1)
        return int(np.sum(d > p.verify_gate_mm))

    def result(T, kept, lost, method, n_hyp, **kw):
        if _min_height(M[kept[:, 1]]) < p.min_triangle_height_mm:
            return MapMatch(kept, T, False, method, "targets_in_a_line", n_hyp, rejected=lost, **kw)
        r = P[kept[:, 0]] @ T[:3, :3].T + T[:3, 3] - M[kept[:, 1]]
        return MapMatch(kept, T, True, method, None, n_hyp, rms_mm=float(np.sqrt(np.mean(np.sum(r * r, 1)))),
                        rejected=lost, n_missing=n_missing(T, kept), **kw)

    pred = None
    if T_pred is not None:
        T, kept, lost = robust(np.asarray(T_pred, np.float64), p.predict_gate_mm)
        if T is not None and len(kept) >= p.min_targets:
            pred = result(T, kept, lost, "predicted", 1)
            if pred.ok and len(kept) > p.check_rivals_below and not _regular(P, M, tree, kept, T_pred, p):
                return pred
    srch = _search(P, M, T_pred, p, index, seed, tree, sig, w, robust, result, n_missing)
    if pred is None or not pred.ok:
        return srch
    # the predicted match was checked by the search (a small set, or a regular patch)
    if srch.ok:
        same = all(x <= y for x, y in zip(_pose_distance(pred.T_wc, srch.T_wc), (p.distinct_deg, p.distinct_mm)))
        if same:
            pred.n_hypotheses = 1 + srch.n_hypotheses
            pred.chance, pred.n_rivals = srch.chance, srch.n_rivals
            pred.ambiguous, pred.resolved_by_prediction = srch.ambiguous, srch.resolved_by_prediction
            return pred
        if len(srch.pairs) > len(pred.pairs):
            return srch  # the search found a pose that explains more of the frame
        return _tie(pred, [srch], T_pred, p)
    if srch.reason in ("ambiguous", "search_limit"):
        return srch  # the search's own tie rule, with the prediction, decided: no (or it was cut short: no pose)
    pred.chance = srch.chance
    return pred  # the search found no other pose: the prediction is the evidence


def _regular(P, M, tree: cKDTree, kept, T_pred, p: DotParams) -> bool:
    """Whether a predicted match needs the search's check for rivals although it holds many targets: the
    prediction puts many points within reach of two map targets (it could have taken either), or the matched map
    targets look alike (their two nearest neighbours at the same distances within ``regular_tol_mm``: a grid, a
    ring, a regular pattern that fits itself after a shift or a turn)."""
    if len(M) < 3:
        return True
    Q = P[kept[:, 0]] @ T_pred[:3, :3].T + T_pred[:3, 3]
    d, _ = tree.query(Q, k=2)
    if np.mean(d[:, 1] < p.predict_gate_mm) > 1.0 / 3.0:
        return True
    return _alike(M, kept[:, 1], p.regular_tol_mm)


def _alike(M: np.ndarray, idx: np.ndarray, tol: float, share: float = 1.0 / 3.0) -> bool:
    """Whether the targets ``M[idx]`` look alike (as :func:`_regular`'s second test): more than a third of them have
    their two nearest neighbours in ``M`` at the same distances within ``tol`` as another of them (a grid, a ring)."""
    if len(M) < 3 or len(idx) < 2:
        return False
    nn, _ = cKDTree(M).query(M[idx], k=3)
    a = nn[:, 1:3]
    same = (np.abs(a[:, None, 0] - a[None, :, 0]) < tol) & (np.abs(a[:, None, 1] - a[None, :, 1]) < tol)
    np.fill_diagonal(same, False)
    return bool(np.mean(same.any(axis=1)) > share)


@dataclass
class Pattern:
    """A map's own repeats (x23g, module docstring 2): ``repeats`` (4,4) rigid motions that carry the map onto itself,
    each with its ``rms`` (mm) and ``support`` (targets carried); ``on`` (m,) the targets on the pattern."""

    repeats: list = field(default_factory=list)
    rms: list = field(default_factory=list)
    support: list = field(default_factory=list)
    on: np.ndarray = field(default_factory=lambda: np.zeros(0, bool))


def _carry(S: np.ndarray, M: np.ndarray, tree: cKDTree, which: bool = False):
    """(m,) the distance from each target, carried by ``S``, to the nearest *other* target (and that target)."""
    Q = M @ S[:3, :3].T + S[:3, 3]
    d, j = tree.query(Q, k=2)
    own = j[:, 0] == np.arange(len(M))
    dd = np.where(own, d[:, 1], d[:, 0])
    return (dd, np.where(own, j[:, 1], j[:, 0])) if which else dd


def _on_radius(q: float) -> float:
    """How near a repeat must carry a target to another for it to be on the pattern: three times the repeat's RMS,
    at least 0.3 mm (a pair a wrong placing could hold lies within the match's gate, about 0.2 to 0.3 mm)."""
    return max(0.3, 3.0 * q)


def find_pattern(M: np.ndarray, params: DotParams | None = None, try_idx=None, known: Pattern | None = None) -> Pattern:
    """The map's own repeats and the targets on them (x23g, module docstring 2). For each target not yet carried by a
    known repeat (``try_idx``: only these are tried, ``known``: repeats found before), its two nearest neighbours not in
    a line make a triangle; a congruent one round a twin (a target whose two nearest-neighbour distances are the same
    within ``pattern_assoc_mm``, the nearest ``pattern_twins`` of them) gives a rigid motion, kept as a repeat when it
    carries ``pattern_min_support`` or more map targets onto others within ``pattern_assoc_mm`` at an RMS of at most
    ``pattern_rms_mm``. A target is on the pattern when a repeat or its inverse carries it onto another target within
    :func:`_on_radius`. Targets placed at random have no repeats: the motion of one triangle onto a congruent one
    carries nothing else."""
    p = params or DotParams()
    M = np.asarray(M, np.float64).reshape(-1, 3)
    m = len(M)
    reps = list(zip(known.repeats, known.rms, known.support)) if known is not None else []
    if m < max(p.pattern_min_support, 4):
        return Pattern([r[0] for r in reps], [r[1] for r in reps], [r[2] for r in reps], np.zeros(m, bool))
    tol = p.pattern_assoc_mm
    tree = cKDTree(M)
    nd, ni = tree.query(M, k=min(m, 9))
    sig = nd[:, 1:3]
    stree = cKDTree(sig)
    ctr = M.mean(axis=0)

    def carried(i: int) -> bool:
        for S, q, _ in reps:
            for T in (S, invert_se3(S)):
                d, j = tree.query(T[:3, :3] @ M[i] + T[:3, 3], k=2)
                if (d[1] if j[0] == i else d[0]) <= _on_radius(q):
                    return True
        return False

    def known_already(S: np.ndarray) -> bool:
        for R, _, _ in reps:
            deg, mm = _pose_distance(R, S)
            if deg < 0.5 and float(np.linalg.norm(R[:3, :3] @ ctr + R[:3, 3] - S[:3, :3] @ ctr - S[:3, 3])) < 1.0:
                return True
        return False

    n_eval = 0
    for i in (range(m) if try_idx is None else try_idx):
        i = int(i)
        if len(reps) >= 32 or n_eval >= 400:
            break
        if reps and carried(i):
            continue
        a = int(ni[i, 1])
        va = M[a] - M[i]
        c = None
        for q in ni[i, 2:]:
            vc = M[int(q)] - M[i]
            if np.linalg.norm(np.cross(va, vc)) > 0.3 * np.linalg.norm(va) * np.linalg.norm(vc):
                c = int(q)
                break
        if c is None:
            continue
        da, dc, dac = np.linalg.norm(va), np.linalg.norm(M[c] - M[i]), np.linalg.norm(M[c] - M[a])
        twins = [int(j) for j in stree.query_ball_point(sig[i], tol * math.sqrt(2.0))
                 if int(j) != i and np.all(np.abs(sig[int(j)] - sig[i]) <= tol)]
        twins.sort(key=lambda j: float(np.linalg.norm(M[j] - M[i])))
        rest = [int(q) for q in ni[i, 1:] if int(q) not in (a, c)]
        found = False
        for j in twins[:p.pattern_twins]:
            nb = [int(x) for x in ni[j, 1:]]
            for b in nb:
                if abs(np.linalg.norm(M[b] - M[j]) - da) > tol:
                    continue
                for d in nb:
                    if d == b or abs(np.linalg.norm(M[d] - M[j]) - dc) > tol or abs(np.linalg.norm(M[d] - M[b]) - dac) > tol:
                        continue
                    S = _fit(M[[i, a, c]], M[[j, b, d]])
                    if rest:  # the triangle's other neighbours first (cheap): two carried, or the motion is no repeat
                        dq, _ = tree.query(M[rest] @ S[:3, :3].T + S[:3, 3])
                        if int(np.sum(dq < tol)) < min(2, len(rest)):
                            continue
                    n_eval += 1
                    dd, jj = _carry(S, M, tree, which=True)
                    sup = dd < 3.0 * tol  # every target carried near another counts in the RMS: a motion that carries
                    # a few of a scattered grid's targets well and the rest 0.5 mm off is no repeat (measured, x23g)
                    for _ in range(2):  # the motion fitted to all it carries (one triangle's is turned by its scatter)
                        if int(sup.sum()) < 3:
                            break
                        S = _fit(M[sup], M[jj[sup]])
                        dd, jj = _carry(S, M, tree, which=True)
                        sup = dd < 3.0 * tol
                    if int(sup.sum()) < max(p.pattern_min_support, min(20.0, 0.2 * m)):  # a share of a large map: a
                        # motion that carries six of a scattered grid's 221 by chance is no repeat (measured, x23g)
                        continue
                    q = float(np.sqrt(np.mean(dd[sup] ** 2)))
                    if q > p.pattern_rms_mm:
                        continue
                    if not known_already(S):
                        reps.append((S, q, int(sup.sum())))
                    found = True
                    break
                if found:
                    break
            if found:
                break
    on = np.zeros(m, bool)
    for S, q, _ in reps:
        for T in (S, invert_se3(S)):
            on |= _carry(T, M, tree) <= _on_radius(q)
    return Pattern([r[0] for r in reps], [r[1] for r in reps], [r[2] for r in reps], on)


def _tie(chosen: MapMatch, others: list, T_pred, p: DotParams) -> MapMatch:
    """Poses that fit as well: the prediction may choose among them only when the one it chooses is within its
    reach and every other is at least three times farther; the answer then says so. Otherwise: ambiguous."""
    def dist(T):
        a, t = _pose_distance(np.asarray(T_pred), T)
        return t + p.tie_mm_per_deg * a
    cands = [chosen] + list(others)
    d = np.array([dist(c.T_wc) for c in cands])
    k = int(np.argmin(d))
    rest = np.delete(d, k)
    if d[k] <= p.predict_gate_mm and np.all(rest >= p.tie_ratio * max(d[k], 1.0)):
        c = cands[k]
        c.ambiguous, c.resolved_by_prediction, c.n_rivals = True, True, len(cands) - 1
        return c
    return MapMatch(np.zeros((0, 2), int), np.eye(4), False, chosen.method, "ambiguous", chosen.n_hypotheses, True,
                    n_rivals=len(cands) - 1)


def _search(P, M, T_pred, p: DotParams, index, seed, tree, sig, w, robust, result, n_missing) -> MapMatch:
    """The search by distances (module docstring, 2), with its evidence."""
    none = np.zeros((0, 2), int)
    m, n = len(M), len(P)
    ext = float(np.max(np.linalg.norm(P[:, None] - P[None, :], axis=2)))
    tol_base = p.dist_tol_mm + p.dist_k * 2.0 * float(np.median(sig))
    if index is None or index.d_max < ext + tol_base:
        index = _PairIndex(M, ext + tol_base + 1.0)
    rng = np.random.default_rng(seed)
    hyps: list[tuple[int, float, np.ndarray, np.ndarray, np.ndarray]] = []
    tested: set = set()
    bases = _base_triangles(P, p, rng)
    if not bases:
        return MapMatch(none, np.eye(4), False, "search", "targets_in_a_line", 0)
    chance_tri = 0.0  # the expected number of map triangles congruent by accident with the triangles looked up
    first_hit = None
    for n_tri, (a, b, c) in enumerate(bases):
        if hyps and first_hit is None:
            first_hit = n_tri
        if (first_hit is not None and n_tri >= p.max_base_triangles and n_tri - first_hit > 100
                and max(h[0] for h in hyps) > p.min_targets):
            break  # past the first set, a pose held by four or more found, and a hundred more looked at since
        dab, dac, dbc = (float(np.linalg.norm(P[x] - P[y])) for x, y in ((a, b), (a, c), (b, c)))
        t = p.dist_tol_mm + p.dist_k * float(np.sqrt(sig[a] ** 2 + sig[b] ** 2 + sig[c] ** 2) / math.sqrt(1.5))
        A, Bm = index.pairs_near(dab, t)
        chance_tri += len(A) * max(m - 2, 0) * index.share_near(dac, t) * index.share_near(dbc, t)
        if len(A) == 0:
            continue
        DA = np.linalg.norm(M[A][:, None, :] - M[None, :, :], axis=2)
        DB = np.linalg.norm(M[Bm][:, None, :] - M[None, :, :], axis=2)
        ia, ic = np.nonzero((np.abs(DA - dac) < t) & (np.abs(DB - dbc) < t))
        for k, cc in zip(ia, ic):
            key = (a, b, c, int(A[k]), int(Bm[k]), int(cc))
            if key in tested or cc == A[k] or cc == Bm[k]:
                continue
            if len(tested) >= p.max_search_hypotheses:  # a bound on the work per frame (x23g): no pose, counted
                return MapMatch(none, np.eye(4), False, "search", "search_limit", len(tested))
            tested.add(key)
            T0 = _fit(P[[a, b, c]], M[[A[k], Bm[k], cc]])
            T, kept, lost = robust(T0, p.verify_gate_mm)
            if T is None:
                continue
            r = P[kept[:, 0]] @ T[:3, :3].T + T[:3, 3] - M[kept[:, 1]]
            hyps.append((len(kept), float(np.sqrt(np.mean(np.sum(r * r, 1)))), T, kept, lost))
        if hyps and max(h[0] for h in hyps) >= max(6, int(0.8 * n)) and len(tested) > 4:
            break
    if not hyps:
        return MapMatch(none, np.eye(4), False, "search", "no_match", len(tested))
    hyps.sort(key=lambda h: (-h[0], h[1]))
    # one hypothesis per distinct pose
    uniq: list = []
    for h in hyps:
        if all(any(x > y for x, y in zip(_pose_distance(h[2], u[2]), (p.distinct_deg, p.distinct_mm))) for u in uniq):
            uniq.append(h)
    best = uniq[0]
    k_best = best[0]
    # the evidence: how many matches as good would chance give? (the triangles looked up, times the ways the
    # frame's other points could each land on a map target within the inlier radius)
    r_in = math.sqrt(p.match_chi2) * math.sqrt(float(np.median(sig)) ** 2 / 3.0 + p.match_floor_mm ** 2)
    if m >= 3:
        _, sv, Vt = np.linalg.svd(M - M.mean(0), full_matrices=False)
        proj2 = (M - M.mean(0)) @ Vt[:2].T
        area = float(np.prod(proj2.max(0) - proj2.min(0) + 20.0))
    else:
        area = 1.0
    p_pt = min(1.0, m / area * math.pi * r_in ** 2)
    chance = chance_tri * math.comb(n - 3, k_best - 3) * p_pt ** (k_best - 3)
    # a rival: another pose with as many inliers that fits about as well (a regular patch fits itself equally
    # well; a near-congruent but wrong triangle leaves residuals far above the points' noise)
    rms_ok = max(1.5 * best[1], best[1] + float(np.median(sig)))
    rivals = [h for h in uniq[1:] if h[0] >= k_best and h[1] <= rms_ok]
    if rivals:
        if T_pred is None:
            return MapMatch(none, np.eye(4), False, "search", "ambiguous", len(tested), True, chance=chance,
                            n_rivals=len(rivals))
        cands = []
        for h in [best] + rivals:
            r = result(h[2], h[3], h[4], "search", len(tested), chance=chance)
            if r.ok:
                cands.append(r)
        if not cands:
            return MapMatch(none, np.eye(4), False, "search", "targets_in_a_line", len(tested), chance=chance)
        return _tie(cands[0], cands[1:], T_pred, p) if len(cands) > 1 else cands[0]
    res = result(best[2], best[3], best[4], "search", len(tested), chance=chance)
    if not res.ok:
        return res
    near_pred = T_pred is not None and _pose_distance(np.asarray(T_pred), res.T_wc)[1] <= p.predict_gate_mm
    seen_share = k_best / max(k_best + res.n_missing, 1)
    if not near_pred and (chance > p.max_chance or seen_share < p.min_seen_share):
        return MapMatch(none, np.eye(4), False, "search", "not_enough_evidence", len(tested), chance=chance,
                        n_missing=res.n_missing)
    return res


def pose_from_points(P: np.ndarray, cov_P: np.ndarray, M: np.ndarray) -> np.ndarray:
    """``T_wc`` by weighted Kabsch: matched frame points ``P`` (k,3) onto map points ``M`` (k,3), each
    weighed by the inverse of its covariance's trace."""
    w = 1.0 / np.maximum(np.trace(cov_P, axis1=1, axis2=2), 1e-9)
    return _fit(np.asarray(P, np.float64), np.asarray(M, np.float64), w)


# --------------------------------------------------------------------------- 3. the pose on both images
@dataclass
class PoseFit:
    """The pose refined on the reprojection errors: ``T_wc``, ``cov`` (6,6) of ``pose_delta`` (rotation, then
    translation, camera frame), ``chi2_red`` the reduced chi-square of the weighted residuals, ``rms_px`` their
    RMS in pixels, ``n_obs`` detections used, ``targets`` the map targets used, ``outliers`` the ones left out,
    ``ok`` and ``reason``."""

    T_wc: np.ndarray
    cov: np.ndarray
    chi2_red: float
    rms_px: float
    n_obs: int
    targets: np.ndarray
    outliers: np.ndarray
    ok: bool = True
    reason: str | None = None


def _bias_px(P_e: np.ndarray, n_c: np.ndarray, radius: np.ndarray, K: np.ndarray) -> np.ndarray:
    return ellipse_centre_bias(P_e, n_c, radius, K)


def refine_pose(T_wc: np.ndarray, X_w: np.ndarray, uv: np.ndarray, sigma: np.ndarray, eye: np.ndarray,
                tid: np.ndarray, K: np.ndarray, baseline_mm: float, params: DotParams | None = None,
                cov_X: np.ndarray | None = None, normals_w: np.ndarray | None = None,
                radius_mm: np.ndarray | None = None) -> PoseFit:
    """Gauss-Newton on the reprojection errors in both rectified images (module docstring, 3).

    One row per detection: ``X_w`` (n,3) its map target's place, ``uv`` (n,2) the detected ellipse centre,
    ``sigma`` (n,) its 1 sigma, ``eye`` (n,) 0 left / 1 right, ``tid`` (n,) the map target (groups the left and
    right views of one target and its covariance ``cov_X`` (n,3,3), optional). With ``normals_w`` and
    ``radius_mm`` (n,) and ``bias_correction`` on, the model is the projected centre plus its perspective bias."""
    p = params or DotParams()
    K = np.asarray(K, np.float64)
    B = float(baseline_mm)
    X_w = np.asarray(X_w, np.float64).reshape(-1, 3)
    uv = np.asarray(uv, np.float64).reshape(-1, 2)
    sigma = np.maximum(np.asarray(sigma, np.float64).ravel(), SIGMA_MIN_PX)
    eye = np.asarray(eye).ravel().astype(int)
    tid = np.asarray(tid).ravel()
    use_bias = p.bias_correction and normals_w is not None and radius_mm is not None
    T_cw = invert_se3(np.asarray(T_wc, np.float64))
    R, t = T_cw[:3, :3].copy(), T_cw[:3, 3].copy()
    groups = [np.flatnonzero(tid == g) for g in np.unique(tid)]
    gid = np.unique(tid)
    active = np.ones(len(groups), bool)
    fx, fy = K[0, 0], K[1, 1]
    bvec = np.array([B, 0.0, 0.0])
    s_rob = 1.0

    def linearise(R, t):
        Pc = X_w @ R.T + t
        Pe = Pc - eye[:, None] * bvec
        z = Pe[:, 2]
        pred = _project(Pe, K)
        if use_bias:
            pred = pred + _bias_px(Pe, np.asarray(normals_w) @ R.T, np.asarray(radius_mm), K)
        r = pred - uv
        Ju = np.zeros((len(z), 2, 3))
        Ju[:, 0, 0], Ju[:, 0, 2] = fx / z, -fx * Pe[:, 0] / z ** 2
        Ju[:, 1, 1], Ju[:, 1, 2] = fy / z, -fy * Pe[:, 1] / z ** 2
        Jp = np.concatenate([np.cross(Pc[:, None, :], Ju), Ju], axis=2)  # (n,2,6): d/d(omega, v)
        Jx = Ju @ R  # (n,2,3)
        return r, Jp, Jx, z

    sizes = np.array([len(g) for g in groups])

    def whiten(r, Jp, Jx):
        """Residuals and Jacobians whitened per target (its views' noise plus its map place's covariance seen
        through the views): batched by the number of views."""
        rw, Jw, gw = [], [], []
        for m in np.unique(sizes):
            gs = np.flatnonzero((sizes == m) & active)
            if len(gs) == 0:
                continue
            idx = np.array([groups[g] for g in gs])  # (G,m)
            rr = r[idx].reshape(len(gs), 2 * m)
            JJ = Jp[idx].reshape(len(gs), 2 * m, 6)
            C = np.zeros((len(gs), 2 * m, 2 * m))
            C[:, np.arange(2 * m), np.arange(2 * m)] = np.repeat(sigma[idx] ** 2, 2, axis=1)
            if cov_X is not None:
                Jg = Jx[idx].reshape(len(gs), 2 * m, 3)
                C = C + Jg @ cov_X[idx[:, 0]] @ Jg.transpose(0, 2, 1)
            L = np.linalg.cholesky(C + 1e-18 * np.eye(2 * m))
            rw.append(np.linalg.solve(L, rr[..., None])[..., 0].ravel())
            Jw.append(np.linalg.solve(L, JJ).reshape(-1, 6))
            gw.append(np.repeat(gs, 2 * m))
        if not rw:
            return np.zeros(0), np.zeros((0, 6)), np.zeros(0, int)
        return np.concatenate(rw), np.concatenate(Jw), np.concatenate(gw)

    T_fail = np.asarray(T_wc, np.float64)
    n_out = []
    for it in range(p.pose_iterations):
        r, Jp, Jx, z = linearise(R, t)
        if np.any(z <= 1.0):
            return PoseFit(T_fail, np.full((6, 6), np.nan), float("nan"), float("nan"), 0, gid, np.zeros(0, gid.dtype),
                           False, "behind_camera")
        rw, Jw, gw = whiten(r, Jp, Jx)
        if it in (3, 6) and len(rw):
            s_rob = max(1.0, 1.4826 * float(np.median(np.abs(rw))))
            worst = np.zeros(len(groups))
            np.maximum.at(worst, gw, np.abs(rw))
            bad = active & (worst > p.outlier_k * s_rob)
            if bad.any() and (active.sum() - bad.sum()) >= p.min_targets:
                active &= ~bad
                n_out.extend(int(g) for g in np.flatnonzero(bad))
                rw, Jw, gw = whiten(r, Jp, Jx)
        if active.sum() < p.min_targets or len(rw) < 6:
            return PoseFit(T_fail, np.full((6, 6), np.nan), float("nan"), float("nan"), int(len(rw) // 2), gid[active],
                           gid[~active], False, "not_enough_targets")
        a = np.abs(rw)
        wh = np.where(a <= p.huber_k * s_rob, 1.0, p.huber_k * s_rob / np.maximum(a, 1e-12))
        H = (Jw * wh[:, None]).T @ Jw
        g = (Jw * wh[:, None]).T @ rw
        xi = -np.linalg.solve(H + 1e-12 * np.trace(H) * np.eye(6), g)
        dR = so3_exp(xi[:3])
        R, t = dR @ R, dR @ t + xi[3:]
        if np.linalg.norm(xi[:3]) < 1e-10 and np.linalg.norm(xi[3:]) < 1e-8 and it >= 6:
            break
    r, Jp, Jx, _ = linearise(R, t)
    rw, Jw, gw = whiten(r, Jp, Jx)
    H = Jw.T @ Jw
    dof = max(len(rw) - 6, 1)
    chi2 = float(rw @ rw) / dof
    try:
        cov = np.linalg.inv(H) * max(1.0, chi2)
    except np.linalg.LinAlgError:
        cov = np.full((6, 6), np.nan)
    used = np.concatenate([groups[g] for g in np.flatnonzero(active)])
    rms = float(np.sqrt(np.mean(np.sum(r[used] ** 2, axis=1))))
    T_new = invert_se3(make_se3(R, t))
    ok = rms <= p.max_reproj_px
    return PoseFit(T_new, cov, chi2, rms, int(len(used)), gid[active], gid[~active], ok,
                   None if ok else "high_reprojection")


# --------------------------------------------------------------------------- 5. the joint solve
@dataclass
class ScaleBar:
    """A known length between two map targets ``a`` and ``b`` (map indices): ``length_mm`` and its 1 sigma."""

    a: int
    b: int
    length_mm: float
    sigma_mm: float = 0.01
    name: str = "scale_bar"


@dataclass
class BundleResult:
    """The joint solve's answer: ``T_wc`` (K,4,4) the frames' poses, ``X`` (m,3) the targets, ``cov_X`` (m,3,3),
    ``cov_T`` (K,6,6) (of ``pose_delta``; zeros for fixed poses), ``chi2_red``, ``rms_px``, ``n_obs``, ``outliers``
    (n_obs,) bool, ``iterations``, ``bars`` (per scale bar: the length from the cameras alone, its sigma, the
    known length, the length after, the scale change in ppm, the disagreement in sigmas and whether it warns),
    ``warnings`` (text), ``seconds``."""

    T_wc: np.ndarray
    X: np.ndarray
    cov_X: np.ndarray
    cov_T: np.ndarray
    chi2_red: float
    rms_px: float
    n_obs: int
    outliers: np.ndarray
    iterations: int
    bars: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    seconds: float = 0.0
    _cov_info: dict = field(default_factory=dict, repr=False)
    baseline_scale: float = 1.0  # with scale bars: the camera spacing the solve found, as a share of the given one
    baseline_scale_sigma: float = 0.0
    frames: list = field(default_factory=list)  # DotTracker.solve: the frames solved (indices into its frames)
    targets: list = field(default_factory=list)  # DotTracker.solve: the map targets solved, in the order of X
    weak: np.ndarray = field(default_factory=lambda: np.zeros(0, bool))  # (m,) targets the views do not fix

    def distance(self, i: int, j: int) -> tuple[float, float]:
        """The distance between targets ``i`` and ``j`` and its 1 sigma (their covariances and the one between them)."""
        d = self.X[j] - self.X[i]
        L = float(np.linalg.norm(d))
        u = d / max(L, 1e-12)
        ci = self._cov_info
        Cij = _target_cross_cov(ci, i, j) if ci else np.zeros((3, 3))
        var = float(u @ (self.cov_X[i] + self.cov_X[j] - Cij - Cij.T) @ u)
        return L, math.sqrt(max(var, 0.0))


def _target_cross_cov(ci: dict, i: int, j: int) -> np.ndarray:
    """cov(X_i, X_j) for two different targets from the Schur pieces kept by the solve."""
    if i == j:
        return ci["cov_X"][i]
    Sinv = ci["Sinv"]

    def G(k):  # X_k = G_k dS + noise of its own: a kept target is its slot, an eliminated one -H_kk^-1 H_kS
        M = np.zeros((3, Sinv.shape[0]))
        if ci["slot_t"][k] >= 0:
            s = ci["slot_t"][k]
            M[:, s:s + 3] = np.eye(3)
            return M
        for slot, Bk in ci["blocks"].get(k, []):
            M[:, slot:slot + 6] -= ci["Hinv"][k] @ Bk.T
        return M

    return ci["scale"] * (G(i) @ Sinv @ G(j).T)


def bundle_adjust(T_wc: np.ndarray, X: np.ndarray, obs_frame: np.ndarray, obs_target: np.ndarray, obs_eye: np.ndarray,
                  obs_uv: np.ndarray, obs_sigma: np.ndarray, K: np.ndarray, baseline_mm: float,
                  normals: np.ndarray | None = None, radius_mm: np.ndarray | None = None,
                  scale_bars: Sequence[ScaleBar] = (), fixed: Sequence[int] = (0,), params: DotParams | None = None
                  ) -> BundleResult:
    """One least-squares solve of all poses ``T_wc`` (K,4,4) and targets ``X`` (m,3) on the reprojection errors of
    every detection (module docstring, 5). Observations: ``obs_frame``, ``obs_target``, ``obs_eye`` (0/1),
    ``obs_uv`` (n,2), ``obs_sigma`` (n,). ``fixed``: poses held (the first fixes the gauge)."""
    t0 = time.perf_counter()
    p = params or DotParams()
    bars = list(scale_bars)
    if bars:
        free = _bundle(T_wc, X, obs_frame, obs_target, obs_eye, obs_uv, obs_sigma, K, baseline_mm, normals, radius_mm,
                       (), fixed, p)
        res = _bundle(free.T_wc, free.X, obs_frame, obs_target, obs_eye, obs_uv, obs_sigma, K, baseline_mm, normals,
                      radius_mm, bars, fixed, p, free_scale=True)
        for b in bars:
            Lf, sf = free.distance(b.a, b.b)
            La, sa = res.distance(b.a, b.b)
            z = (Lf - b.length_mm) / math.sqrt(sf * sf + b.sigma_mm ** 2)
            warn = abs(z) > p.scale_warn_sigma
            res.bars.append({"name": b.name, "a": b.a, "b": b.b, "known_mm": b.length_mm, "known_sigma_mm": b.sigma_mm,
                             "cameras_mm": Lf, "cameras_sigma_mm": sf, "after_mm": La, "after_sigma_mm": sa,
                             "scale_change_ppm": 1e6 * (La / Lf - 1.0), "disagreement_sigma": z, "warning": bool(warn),
                             "baseline_scale": res.baseline_scale, "baseline_scale_sigma": res.baseline_scale_sigma})
            if warn:
                msg = (f"{b.name}: the cameras measure {Lf:.3f} +- {sf:.3f} mm, the bar is {b.length_mm:.3f} +- "
                       f"{b.sigma_mm:.3f} mm ({z:+.1f} sigma): check the calibration (the camera spacing) or the bar")
                res.warnings.append(msg)
                log.warning("dot targets: %s", msg)
        res.seconds = time.perf_counter() - t0
        return res
    res = _bundle(T_wc, X, obs_frame, obs_target, obs_eye, obs_uv, obs_sigma, K, baseline_mm, normals, radius_mm, (),
                  fixed, p)
    res.seconds = time.perf_counter() - t0
    return res


def _spd_solve(A: np.ndarray, b: np.ndarray) -> np.ndarray:
    """``A^-1 b`` for a symmetric positive (semi)definite ``A`` by Cholesky (SciPy's: far faster here than NumPy's
    general solver on a busy processor); least squares when it is singular."""
    try:
        return scipy.linalg.cho_solve(scipy.linalg.cho_factor(A + 1e-12 * np.trace(A) / len(A) * np.eye(len(A))), b)
    except (np.linalg.LinAlgError, scipy.linalg.LinAlgError):
        return scipy.linalg.lstsq(A, b)[0]


def _bundle(T_wc, X, of, ot, oe, ouv, osig, K, B, normals, radius, bars, fixed, p: DotParams,
            free_scale: bool = False) -> BundleResult:
    K = np.asarray(K, np.float64)
    T_wc = np.asarray(T_wc, np.float64).copy()
    X = np.asarray(X, np.float64).copy()
    of, ot, oe = (np.asarray(a).astype(int).ravel() for a in (of, ot, oe))
    ouv = np.asarray(ouv, np.float64).reshape(-1, 2)
    osig = np.maximum(np.asarray(osig, np.float64).ravel(), SIGMA_MIN_PX)
    nK, nX, nO = len(T_wc), len(X), len(of)
    use_bias = p.bias_correction and normals is not None and radius is not None
    nrm = np.asarray(normals, np.float64) if normals is not None else None
    rad = np.asarray(radius, np.float64) if radius is not None else None
    # the reduced unknowns S: free poses (6 each), the bars' targets (3 each), the scale of the camera spacing (1)
    fixed_set = set(int(k) for k in fixed)
    slot_p = -np.ones(nK, int)
    s = 0
    for k in range(nK):
        if k not in fixed_set:
            slot_p[k] = s
            s += 6
    bar_t = sorted({b.a for b in bars} | {b.b for b in bars})
    slot_t = -np.ones(nX, int)
    for j in bar_t:
        slot_t[j] = s
        s += 3
    slot_s = -1
    if free_scale:
        slot_s = s
        s += 1
    nS = s
    T_cw = np.stack([invert_se3(T) for T in T_wc])
    log_s = 0.0  # the camera spacing is B exp(log_s)
    fx, fy = K[0, 0], K[1, 1]
    xhat = np.array([1.0, 0.0, 0.0])
    active = np.ones(nO, bool)
    s_rob = 1.0
    eye3 = np.eye(3)

    def residuals(T_cw, X, log_s):
        R = T_cw[of, :3, :3]
        Pc = np.einsum("nij,nj->ni", R, X[ot]) + T_cw[of, :3, 3]
        Pe = Pc - (oe * B * math.exp(log_s))[:, None] * xhat
        pred = _project(Pe, K)
        if use_bias:
            pred = pred + _bias_px(Pe, np.einsum("nij,nj->ni", R, nrm[ot]), rad[ot], K)
        return (pred - ouv) / osig[:, None], Pc, Pe, R

    def bar_res(X):
        out = []
        for b in bars:
            d = X[b.b] - X[b.a]
            L = np.linalg.norm(d)
            out.append(((L - b.length_mm) / b.sigma_mm, d / max(L, 1e-12) / b.sigma_mm))
        return out

    def cost(T_cw, X, log_s, wts):
        r = residuals(T_cw, X, log_s)[0]
        return float(np.sum(wts[:, None] * r * r)) + sum(float(v * v) for v, _ in bar_res(X))

    def huber_w(r):
        a = np.linalg.norm(r, axis=1) / math.sqrt(2.0)
        w = np.where(a <= p.huber_k * s_rob, 1.0, p.huber_k * s_rob / np.maximum(a, 1e-12))
        return np.where(active, w, 0.0)

    def build(T_cw, X, log_s, wts):
        """S (reduced, dense), gS, the eliminated targets' blocks HE, gE and their couplings to S per target."""
        r, Pc, Pe, R = residuals(T_cw, X, log_s)
        z = Pe[:, 2]
        Ju = np.zeros((nO, 2, 3))
        Ju[:, 0, 0], Ju[:, 0, 2] = fx / z, -fx * Pe[:, 0] / z ** 2
        Ju[:, 1, 1], Ju[:, 1, 2] = fy / z, -fy * Pe[:, 1] / z ** 2
        Ju /= osig[:, None, None]
        # columns of the reduced unknowns each observation touches: its pose (6), its target if kept (3), the scale
        Jp = np.concatenate([np.cross(Pc[:, None, :], Ju), Ju], axis=2)  # (n,2,6)
        Jx = Ju @ R  # (n,2,3)
        rw = r * wts[:, None]
        S = np.zeros((nS, nS))
        gS = np.zeros(nS)
        sp, st = slot_p[of], slot_t[ot]
        Jfull = np.zeros((nO, 2, 10))  # pose 6, kept target 3, scale 1 (zeros where not used)
        Jfull[:, :, :6] = Jp * (sp >= 0)[:, None, None]
        Jfull[:, :, 6:9] = Jx * (st >= 0)[:, None, None]
        if slot_s >= 0:
            Jfull[:, :, 9] = -(oe * B * math.exp(log_s))[:, None] * Ju[:, :, 0]
        idx = np.full((nO, 10), -1)
        idx[:, :6] = np.where(sp[:, None] >= 0, sp[:, None] + np.arange(6), -1)
        idx[:, 6:9] = np.where(st[:, None] >= 0, st[:, None] + np.arange(3), -1)
        idx[:, 9] = slot_s
        Hf = np.einsum("nki,nkj->nij", Jfull, Jfull * wts[:, None, None])  # (n,10,10)
        gf = np.einsum("nki,nk->ni", Jfull, rw)
        # scatter into S by the observation's column pattern (few distinct patterns: by pose and kept target)
        key = np.where(sp >= 0, sp, -1) * (nS + 1) + np.where(st >= 0, st, -1)
        for kk in np.unique(key):
            m = key == kk
            ix = idx[np.argmax(m)]
            ok = ix >= 0
            ixo = ix[ok]
            S[np.ix_(ixo, ixo)] += Hf[m][:, ok][:, :, ok].sum(0)
            gS[ixo] += gf[m][:, ok].sum(0)
        for b, (v, u) in zip(bars, bar_res(X)):
            for j1, J1 in ((b.a, -u), (b.b, u)):
                s1 = slot_t[j1]
                gS[s1:s1 + 3] += J1 * v
                for j2, J2 in ((b.a, -u), (b.b, u)):
                    s2 = slot_t[j2]
                    S[s1:s1 + 3, s2:s2 + 3] += np.outer(J1, J2)
        # eliminated targets: their own blocks and their couplings (pose blocks per frame, the scale)
        Em = st < 0
        HE = np.zeros((nX, 3, 3))
        gE = np.zeros((nX, 3))
        np.add.at(HE, ot[Em], np.einsum("nki,nkj->nij", Jx, Jx * wts[:, None, None])[Em])
        np.add.at(gE, ot[Em], np.einsum("nki,nk->ni", Jx, rw)[Em])
        Hpx = np.einsum("nki,nkj->nij", Jp, Jx * wts[:, None, None])
        mE = Em & (sp >= 0)
        key2 = of[mE] * nX + ot[mE]
        uk, inv = np.unique(key2, return_inverse=True)
        Bpx = np.zeros((len(uk), 6, 3))
        np.add.at(Bpx, inv, Hpx[mE])
        couple: dict[int, list] = {}
        for (k, j), Bq in zip(zip(uk // nX, uk % nX), Bpx):
            couple.setdefault(int(j), []).append((int(slot_p[k]), Bq))
        if slot_s >= 0:
            Hsx = np.zeros((nX, 1, 3))
            np.add.at(Hsx, ot[Em], np.einsum("nk,nkj->nj", Jfull[:, :, 9], Jx * wts[:, None, None])[Em][:, None, :])
            for j in np.unique(ot[Em]):
                couple.setdefault(int(j), []).append((slot_s, Hsx[j]))
        return S, gS, HE, gE, couple, r

    def schur(S, gS, HE, gE, couple, lam):
        Hd = HE + lam * np.einsum("nii->ni", HE)[:, :, None] * eye3 + 1e-12 * eye3
        Hinv = np.linalg.inv(Hd)
        Sd = S + lam * np.diag(np.diag(S))
        g = gS.copy()
        for j, rows in couple.items():
            ix = np.concatenate([np.arange(q, q + len(Bq)) for q, Bq in rows])
            Bj = np.concatenate([Bq for _, Bq in rows], axis=0)
            Y = Bj @ Hinv[j]
            Sd[np.ix_(ix, ix)] -= Y @ Bj.T
            g[ix] -= Y @ gE[j]
        return Sd, g, Hinv

    lam = 1e-4
    wts = huber_w(residuals(T_cw, X, log_s)[0])
    c_now = cost(T_cw, X, log_s, wts)
    it = 0
    for it in range(1, p.ba_iterations + 1):
        if it in (3, 6):
            r = residuals(T_cw, X, log_s)[0]
            a = np.linalg.norm(r, axis=1) / math.sqrt(2.0)
            s_rob = max(1.0, 1.4826 * float(np.median(a[active])))
            active &= a <= p.outlier_k * s_rob
            wts = huber_w(r)
            c_now = cost(T_cw, X, log_s, wts)
        S, gS, HE, gE, couple, _ = build(T_cw, X, log_s, wts)
        Sd, gred, Hinv = schur(S, gS, HE, gE, couple, lam)
        dS = -_spd_solve(Sd, gred) if nS else np.zeros(0)
        rhsE = -gE.copy()
        for j, rows in couple.items():
            for q, Bq in rows:
                rhsE[j] -= Bq.T @ dS[q:q + len(Bq)]
        dX = np.einsum("nij,nj->ni", Hinv, rhsE)
        T_new = T_cw.copy()
        for k in range(nK):
            q = slot_p[k]
            if q >= 0:
                xi = dS[q:q + 6]
                dR = so3_exp(xi[:3])
                T_new[k, :3, :3] = dR @ T_cw[k, :3, :3]
                T_new[k, :3, 3] = dR @ T_cw[k, :3, 3] + xi[3:]
        X_new = X + dX
        for j in bar_t:
            X_new[j] = X[j] + dS[slot_t[j]:slot_t[j] + 3]
        ls_new = log_s + (float(dS[slot_s]) if slot_s >= 0 else 0.0)
        c_new = cost(T_new, X_new, ls_new, wts)
        if c_new <= c_now:
            gain = c_now - c_new
            T_cw, X, log_s, c_now = T_new, X_new, ls_new, c_new
            lam = max(lam / 10.0, 1e-9)
            if gain <= 1e-9 * max(c_now, 1.0) and it >= 7:
                break
        else:
            lam *= 10.0
            if lam > 1e8:
                break
    # covariances at the solution (no damping)
    r = residuals(T_cw, X, log_s)[0]
    wts = huber_w(r)
    S, gS, HE, gE, couple, _ = build(T_cw, X, log_s, wts)
    n_res = 2 * int(active.sum()) + len(bars)
    dof = max(n_res - nS - 3 * int((slot_t < 0).sum()), 1)
    chi2 = (float(np.sum(wts[:, None] * r * r)) + sum(float(v * v) for v, _ in bar_res(X))) / dof
    scale = max(1.0, chi2)
    Sred, _, Hinv = schur(S, gS, HE, gE, couple, 0.0)
    Sinv = _spd_solve(Sred, np.eye(nS)) if nS else np.zeros((0, 0))
    cov_X = np.zeros((nX, 3, 3))
    for j in range(nX):
        if slot_t[j] >= 0:
            q = slot_t[j]
            cov_X[j] = Sinv[q:q + 3, q:q + 3] * scale
            continue
        M = np.zeros((3, nS))
        for q, Bq in couple.get(j, []):
            M[:, q:q + len(Bq)] += Hinv[j] @ Bq.T
        cov_X[j] = (Hinv[j] + M @ Sinv @ M.T) * scale
    cov_T = np.zeros((nK, 6, 6))
    for k in range(nK):
        q = slot_p[k]
        if q >= 0:
            cov_T[k] = Sinv[q:q + 6, q:q + 6] * scale
    ok = r[active]
    rms_px = float(np.sqrt(np.mean(np.sum((ok * osig[active, None]) ** 2, axis=1)))) if active.any() else float("nan")
    info = {"Sinv": Sinv, "Hinv": Hinv, "blocks": couple, "slot_t": slot_t, "scale": scale, "cov_X": cov_X}
    T_out = np.stack([invert_se3(T) for T in T_cw])
    res = BundleResult(T_out, X, cov_X, cov_T, chi2, rms_px, nO, ~active, it, [], [], 0.0, info)
    # a target the views do not fix (seen in one eye of one frame, or along nearly one ray): flagged, its
    # covariance is not to be used
    n_rays = np.array([len({(int(f), int(e)) for f, e in zip(of[(ot == j) & active], oe[(ot == j) & active])})
                       for j in range(nX)])
    res.weak = (n_rays < 2) | ~np.isfinite(cov_X).all(axis=(1, 2)) | (np.trace(cov_X, axis1=1, axis2=2) > p.weak_cov_mm2)
    if res.weak.any():
        res.warnings.append(f"{int(res.weak.sum())} target(s) the views do not fix (one ray, or nearly): see weak")
    res.baseline_scale = math.exp(log_s)
    res.baseline_scale_sigma = math.sqrt(max(float(Sinv[slot_s, slot_s]) * scale, 0.0)) if slot_s >= 0 else 0.0
    return res


# --------------------------------------------------------------------------- 6. searching near predicted places
def _boxes(uv_pred: np.ndarray, r: np.ndarray, w: int, h: int) -> list[list[int]]:
    """Square windows round predicted centres, cut to the image, overlapping ones merged into their bounding box."""
    inside = np.isfinite(uv_pred).all(1) & (uv_pred[:, 0] > -r) & (uv_pred[:, 0] < w + r) & (uv_pred[:, 1] > -r) \
        & (uv_pred[:, 1] < h + r)
    boxes = [[max(0, int(u - q)), max(0, int(v - q)), min(w, int(u + q) + 1), min(h, int(v + q) + 1)]
             for (u, v), q in zip(uv_pred[inside], r[inside])]
    merged = True
    while merged and len(boxes) > 1:
        merged = False
        out: list[list[int]] = []
        while boxes:
            b = boxes.pop()
            for o in out:
                if b[0] <= o[2] and o[0] <= b[2] and b[1] <= o[3] and o[1] <= b[3]:
                    o[0], o[1], o[2], o[3] = min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3])
                    merged = True
                    break
            else:
                out.append(b)
        boxes = out
    return [b for b in boxes if b[2] - b[0] >= 8 and b[3] - b[1] >= 8]


def detect_near(image: np.ndarray, uv_pred: np.ndarray, radius_px: np.ndarray | float,
                params: TargetParams | None = None, gap_px: int = 16) -> TargetDetections:
    """The detector run only in square windows round predicted centres ``uv_pred`` (k,2), half size ``radius_px``
    (k,): the windows (overlapping ones merged) are copied side by side into one small picture, ``gap_px`` of
    black between them, and the detector runs once on it (its cost is mostly per candidate, so one call over
    the windows saves what lies outside them: laser lines, glints, the rest of the image). A detection whose
    ellipse and ring reach a window's edge is dropped (a target cut by the window). Centres are in the image's
    pixels; ``candidates_uv`` / ``candidates_fate`` are left empty."""
    img = np.asarray(image)
    h, w = img.shape[:2]
    uv_pred = np.asarray(uv_pred, np.float64).reshape(-1, 2)
    r = np.broadcast_to(np.asarray(radius_px, np.float64), (len(uv_pred),)).astype(np.float64)
    boxes = _boxes(uv_pred, r, w, h)
    if not boxes:
        return TargetDetections.empty()
    # shelf packing, tallest first; every window is padded with copies of its own edge pixels (``gap_px`` each
    # side, more than half the detector's local-background square), so each pixel of a window sees only its own
    # window: the detector's local background and gradients are as in the whole image
    import cv2  # noqa: PLC0415

    pad = int(gap_px)
    boxes.sort(key=lambda b: -(b[3] - b[1]))
    width = max(1024, max(b[2] - b[0] for b in boxes) + 2 * pad)
    rows: list[list[tuple[list[int], np.ndarray]]] = [[]]
    x = 0
    for b in boxes:
        bw = b[2] - b[0] + 2 * pad
        if x + bw > width and rows[-1]:
            rows.append([])
            x = 0
        rows[-1].append((b, img[b[1]:b[3], b[0]:b[2]]))
        x += bw
    strips, place, y = [], [], 0
    for row in rows:
        sh = max(t.shape[0] for _, t in row) + 2 * pad
        tiles, x = [], 0
        for b, t in row:
            tt = cv2.copyMakeBorder(np.ascontiguousarray(t), pad, sh - t.shape[0] - pad, pad, pad, cv2.BORDER_REPLICATE)
            place.append((x + pad, y + pad))
            tiles.append(tt)
            x += tt.shape[1]
        strip = np.hstack(tiles)
        if strip.shape[1] < width:
            strip = cv2.copyMakeBorder(strip, 0, 0, 0, width - strip.shape[1], cv2.BORDER_REPLICATE)
        strips.append(strip)
        y += sh
    boxes = [b for row in rows for b, _ in row]
    mosaic = np.vstack(strips)
    det = detect_targets(mosaic, params)
    n = len(det)
    keep = np.zeros(n, bool)
    uv = det.uv.copy()
    for k in range(n):
        u, v = det.uv[k]
        reach = det.axes[k, 0] + 1.5 + max(1.5, 0.4 * det.axes[k, 0]) + 2.0
        for (x0, y0), b in zip(place, boxes):
            bw, bh = b[2] - b[0], b[3] - b[1]
            if x0 <= u < x0 + bw and y0 <= v < y0 + bh:
                # a window's edge that is the image's own edge is the detector's border gate's business
                lo_u = 0.0 if b[0] == 0 else reach
                lo_v = 0.0 if b[1] == 0 else reach
                hi_u = 0.0 if b[2] == w else reach
                hi_v = 0.0 if b[3] == h else reach
                keep[k] = (u - x0 >= lo_u and x0 + bw - 1 - u >= hi_u and v - y0 >= lo_v and y0 + bh - 1 - v >= hi_v)
                uv[k] = (u - x0 + b[0], v - y0 + b[1])
                break
    idx = np.flatnonzero(keep)
    kw: dict = {}
    for f in dataclasses.fields(TargetDetections):
        val = getattr(det, f.name)
        if f.name == "uv":
            kw[f.name] = uv[idx]
        elif f.name == "candidates_uv":
            kw[f.name] = np.zeros((0, 2))
        elif f.name == "candidates_fate":
            kw[f.name] = np.zeros(0, dtype=str)
        elif isinstance(val, np.ndarray) and len(val) == n:
            kw[f.name] = val[idx]
        else:
            kw[f.name] = val
    return TargetDetections(**kw)


# --------------------------------------------------------------------------- the simulated detector
def _circle_images(C: np.ndarray, n: np.ndarray, radius: np.ndarray, K: np.ndarray):
    """The exact image ellipses (centre, half axes, angle) of circles (camera frame)."""
    N = len(C)
    a = np.where(np.abs(n[:, 0:1]) < 0.9, [[1.0, 0.0, 0.0]], [[0.0, 1.0, 0.0]])
    u = np.cross(n, a)
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    v = np.cross(n, u)
    H = np.einsum("ij,njk->nik", K, np.stack([u, v, C], axis=2))
    D = np.zeros((N, 3, 3))
    D[:, 0, 0] = D[:, 1, 1] = 1.0
    D[:, 2, 2] = -radius ** 2
    Hi = np.linalg.inv(H)
    Cimg = np.einsum("nji,njk,nkl->nil", Hi, D, Hi)
    M = Cimg[:, :2, :2]
    d = Cimg[:, :2, 2]
    c = -np.linalg.solve(M, d[..., None])[..., 0]
    k = -(Cimg[:, 2, 2] + np.einsum("ni,ni->n", d, c))
    Mn = M / k[:, None, None]
    lam, V = np.linalg.eigh(Mn)  # ascending: the smaller eigenvalue is the major axis
    axes = 1.0 / np.sqrt(np.maximum(lam, 1e-300))  # (major, minor)
    major = V[:, :, 0]
    ang = np.arctan2(major[:, 1], major[:, 0])
    ang = np.where(ang <= -np.pi / 2, ang + np.pi, ang)
    ang = np.where(ang > np.pi / 2, ang - np.pi, ang)
    return c, axes, ang


def simulate_detections(centers_w: np.ndarray, normals_w: np.ndarray, diameters_mm: np.ndarray | float,
                        T_wc: np.ndarray, K: np.ndarray, baseline_mm: float, image_size: tuple[int, int] = (1280, 800),
                        sigma_px: float | np.ndarray = 0.015, rng: np.random.Generator | None = None, bias: bool = True,
                        margin_px: float = 12.0, max_entrance_deg: float = 60.0, axes_sigma_px: float = 0.03,
                        saturated: bool = False) -> tuple[TargetDetections, TargetDetections, np.ndarray, np.ndarray]:
    """What the detector would give for true targets seen from ``T_wc`` (rectified pair, module docstring):
    returns ``(left, right, ids_left, ids_right)`` (the ids: indices into ``centers_w``). Each eye shows the
    targets whose centre lies in its image by ``margin_px`` and whose normal is within ``max_entrance_deg`` of the
    direction to that eye. The centre is the exact ellipse's (``bias``) or the centre's image (not ``bias``), plus
    Gaussian noise of ``sigma_px`` per axis; the half axes get ``axes_sigma_px`` of noise. No occlusion."""
    rng = rng if rng is not None else np.random.default_rng(0)
    K = np.asarray(K, np.float64)
    Cw = np.asarray(centers_w, np.float64).reshape(-1, 3)
    Nw = np.asarray(normals_w, np.float64).reshape(-1, 3)
    Nw = Nw / np.linalg.norm(Nw, axis=1, keepdims=True)
    rad = np.broadcast_to(np.asarray(diameters_mm, np.float64), (len(Cw),)) / 2.0
    sig = np.broadcast_to(np.asarray(sigma_px, np.float64), (len(Cw),))
    T_cw = invert_se3(np.asarray(T_wc, np.float64))
    Pc = Cw @ T_cw[:3, :3].T + T_cw[:3, 3]
    Nc = Nw @ T_cw[:3, :3].T
    w, h = image_size
    out = []
    for e in (0, 1):
        Pe = Pc - e * np.array([baseline_mm, 0.0, 0.0])
        vis = Pe[:, 2] > 1.0
        cosb = -np.einsum("ij,ij->i", Nc, Pe) / np.maximum(np.linalg.norm(Pe, axis=1), 1e-9)
        vis &= cosb > math.cos(math.radians(max_entrance_deg))
        idx = np.flatnonzero(vis)
        if len(idx) == 0:
            out.append((TargetDetections.empty(), idx))
            continue
        c, axes, ang = _circle_images(Pe[idx], Nc[idx], rad[idx], K)
        if not bias:
            c = _project(Pe[idx], K)
        ok = (c[:, 0] >= margin_px) & (c[:, 0] <= w - 1 - margin_px) & (c[:, 1] >= margin_px) & (c[:, 1] <= h - 1 - margin_px)
        idx, c, axes, ang = idx[ok], c[ok], axes[ok], ang[ok]
        c = c + rng.normal(0.0, 1.0, c.shape) * sig[idx, None]
        axes = axes + rng.normal(0.0, axes_sigma_px, axes.shape)
        n = len(idx)
        det = TargetDetections(c, np.abs(axes), ang, sig[idx].copy(), np.full(n, 255.0 if saturated else 200.0),
                               np.full(n, bool(saturated)), np.zeros(n), np.zeros(n))
        out.append((det, idx))
    return out[0][0], out[1][0], out[0][1], out[1][1]


# --------------------------------------------------------------------------- 4 and 6. the map and the tracker
class DotTracker:
    """Pose of the rectified left camera from plain round targets, with a target map grown as the scan goes
    (world = the first frame with ``min_init_targets`` stereo points). Same public shape as
    :class:`ohs.track.markers.MarkerTracker`: ``track(left_rect, right_rect, t)`` -> ``TrackResult``,
    :attr:`map`, :attr:`trajectory`, :meth:`reset`; plus :meth:`track_detections` and :meth:`solve`."""

    def __init__(self, K: np.ndarray, baseline_mm: float, params: DotParams | None = None,
                 target_params: TargetParams | None = None, image_size: tuple[int, int] | None = None) -> None:
        self.params = params if params is not None else DotParams()
        self.target_params = target_params
        self.K = np.asarray(K, np.float64).reshape(3, 3).copy()
        self.baseline_calibration = float(baseline_mm)  # the calibration's camera spacing
        if self.baseline_calibration <= 0:
            raise ValueError("baseline_mm must be positive")
        self.baseline = self.baseline_calibration  # the one in use (a solve with scale bars may change it)
        self.image_size = image_size
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self) -> None:
        """Forget the map, the frames and the trajectory."""
        self._X: list[np.ndarray] = []  # targets: world place
        self._info: list[np.ndarray] = []  # sum of the views' information (3,3)
        self._infox: list[np.ndarray] = []  # sum of information @ place
        self._cov1: list[np.ndarray] = []  # mean covariance of one view
        self._nsum: list[np.ndarray] = []  # sum of world normals
        self._diam: list[float] = []
        self._seen: list[int] = []
        self._outrun: list[int] = []  # frames in a row the pose left the target out
        self._state: list[str] = []  # "active" | "moved" | "replaced" | "merged"
        self._views: list[list] = []  # per target the views its place was made from (world point, covariance)
        self._tent: list[dict] = []
        self._frames: list[dict] = []
        self.baseline = self.baseline_calibration
        self.trajectory: list[tuple[float, np.ndarray, bool]] = []
        self._T_last = np.eye(4)
        self._T_prev: np.ndarray | None = None
        self._initialized = False
        self._since_full = 10 ** 9
        self.last_result: TrackResult | None = None
        self.last_detections: tuple[TargetDetections, TargetDetections] | None = None
        self.moved: list[int] = []
        self.merged: list[tuple[int, int]] = []
        self.one_eye_off: list[tuple[int, int, int]] = []  # (frame in frames, target, eye 0/1): views cut in one eye
        self.replaced: list[int] = []  # left the map like a moved target, but its place was wrong (module docstring, 4)
        self._suspect: dict[int, list] = {}  # target -> its last views off its place (world point, covariance, one eye)
        self._pat = Pattern()  # the map's repeats (find_pattern), for the active targets ``_pat_key``
        self._pat_key: tuple | None = None
        self._pat_tried: set = set()  # targets a repeat was looked for from

    @property
    def initialized(self) -> bool:
        return self._initialized

    @property
    def map(self) -> dict[int, np.ndarray]:
        """Target id -> (3,) world place (mm) of the active targets."""
        return {i: self._X[i].copy() for i in range(len(self._X)) if self._state[i] == "active"}

    @property
    def map_cov(self) -> dict[int, np.ndarray]:
        return {i: self._cov(i) for i in range(len(self._X)) if self._state[i] == "active"}

    @property
    def map_normals(self) -> dict[int, np.ndarray]:
        return {i: self._normal(i) for i in range(len(self._X)) if self._state[i] == "active"}

    @property
    def n_observations(self) -> dict[int, int]:
        return {i: self._seen[i] for i in range(len(self._X)) if self._state[i] == "active"}

    @property
    def frames(self) -> list[dict]:
        """Per frame: ``t``, ``T_wc``, ``ok``, ``keyframe``, ``obs`` (target id, eye, uv, sigma rows)."""
        return self._frames

    def _cov(self, i: int) -> np.ndarray:
        return self._cov1[i].copy()

    def _normal(self, i: int) -> np.ndarray:
        n = self._nsum[i]
        return n / max(np.linalg.norm(n), 1e-12)

    def _active_ids(self) -> np.ndarray:
        return np.array([i for i in range(len(self._X)) if self._state[i] == "active"], int)

    def _pattern(self, ids: np.ndarray, M: np.ndarray) -> Pattern | None:
        """The map's repeats and the targets on them (:func:`find_pattern`), the active targets ``ids`` at ``M``: a
        repeat is looked for from each target once (when it enters), the targets on the pattern found again whenever
        the active set changes. None when ``repeat_guard`` is off."""
        if not self.params.repeat_guard:
            return None
        key = tuple(int(i) for i in ids)
        if key != self._pat_key:
            new = [k for k, i in enumerate(key) if i not in self._pat_tried]
            self._pat = find_pattern(M, self.params, try_idx=new, known=self._pat)
            self._pat_tried.update(key)
            self._pat_key = key
        return self._pat

    # ------------------------------------------------------------------ map bookkeeping
    def _new_target(self, X_w, cov_w, n_w, diam) -> int:
        L = np.linalg.inv(cov_w)
        self._X.append(np.asarray(X_w, np.float64).copy())
        self._info.append(L)
        self._infox.append(L @ X_w)
        self._cov1.append(np.asarray(cov_w, np.float64).copy())
        self._nsum.append(np.asarray(n_w, np.float64).copy())
        self._diam.append(float(diam))
        self._seen.append(1)
        self._outrun.append(0)
        self._state.append("active")
        self._views.append([(np.asarray(X_w, np.float64).copy(), np.asarray(cov_w, np.float64).copy())])
        return len(self._X) - 1

    def _add_view(self, i: int, X_w, cov_w, n_w) -> None:
        self._views[i].append((np.asarray(X_w, np.float64).copy(), np.asarray(cov_w, np.float64).copy()))
        L = np.linalg.inv(cov_w)
        self._info[i] = self._info[i] + L
        self._infox[i] = self._infox[i] + L @ X_w
        self._X[i] = np.linalg.solve(self._info[i], self._infox[i])
        k = self._seen[i]
        self._cov1[i] = (self._cov1[i] * k + cov_w) / (k + 1)
        if np.dot(n_w, self._nsum[i]) < 0:
            n_w = -n_w
        self._nsum[i] = self._nsum[i] + n_w
        self._seen[i] = k + 1

    def _world_views(self, T_wc, cov6, st: StereoDots):
        R, t = T_wc[:3, :3], T_wc[:3, 3]
        Xw = st.X @ R.T + t
        cw = np.einsum("ij,njk,lk->nil", R, st.cov, R)
        if cov6 is not None and np.isfinite(cov6).all():
            G = np.concatenate([-_skew_batch(st.X), np.broadcast_to(np.eye(3), (len(st), 3, 3))], axis=2)  # (n,3,6)
            G = np.einsum("ij,njk->nik", R, G)
            cw = cw + np.einsum("nij,jk,nlk->nil", G, cov6, G)
        nw = st.normal @ R.T
        return Xw, cw, nw

    # ------------------------------------------------------------------ detection
    @staticmethod
    def _gray(img: np.ndarray) -> np.ndarray:
        g = np.asarray(img)
        if g.ndim == 3:
            import cv2  # noqa: PLC0415

            g = cv2.cvtColor(g, cv2.COLOR_BGR2GRAY)
        return g

    def _predicted_uv(self, T_wc: np.ndarray):
        ids = self._active_ids()
        X = np.array([self._X[i] for i in ids]).reshape(-1, 3)
        if len(self._tent):
            X = np.vstack([X, np.array([tt["X"] for tt in self._tent])])
        T_cw = invert_se3(T_wc)
        Pc = X @ T_cw[:3, :3].T + T_cw[:3, 3]
        out = []
        for e in (0, 1):
            Pe = Pc - e * np.array([self.baseline, 0.0, 0.0])
            front = Pe[:, 2] > 10.0
            uv = np.full((len(Pe), 2), np.nan)
            uv[front] = _project(Pe[front], self.K)
            rpx = np.full(len(Pe), 0.0)
            diam = np.array([self._diam[i] for i in ids] + [tt["diam"] for tt in self._tent])
            rpx[front] = self.K[0, 0] * diam[front] / 2.0 / Pe[front, 2]
            out.append((uv, rpx))
        return out

    def detect(self, left_r: np.ndarray, right_r: np.ndarray, T_pred: np.ndarray | None = None):
        """Detections in both images: in windows round the predicted places when ``T_pred`` is given and the
        search near predictions is on and due, else in the whole images. Returns ``(left, right, how)``."""
        p = self.params
        L, R = self._gray(left_r), self._gray(right_r)
        h, w = L.shape[:2]
        if T_pred is not None and p.roi_search and self._initialized and self._since_full < p.full_every - 1:
            pred = self._predicted_uv(T_pred)
            dets = []
            n_exp = []
            for img, (uv, rpx) in zip((L, R), pred):
                inview = np.isfinite(uv).all(1) & (uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h)
                n_exp.append(int(inview.sum()))
                dets.append(detect_near(img, uv[inview], 2.0 * rpx[inview] + p.roi_margin_px, self.target_params))
            if all(len(d) >= max(p.min_targets, p.roi_min_found * n) for d, n in zip(dets, n_exp)):
                self._since_full += 1
                return dets[0], dets[1], "windows"
        self._since_full = 0
        return detect_targets(L, self.target_params), detect_targets(R, self.target_params), "full"

    # ------------------------------------------------------------------ tracking
    def _predict(self) -> np.ndarray | None:
        if not self._initialized:
            return None
        if self._T_prev is None:
            return self._T_last.copy()
        return self._T_last @ (invert_se3(self._T_prev) @ self._T_last)

    def track(self, left_r: np.ndarray, right_r: np.ndarray, t: float | None = None,
              laser_left: np.ndarray | None = None, laser_right: np.ndarray | None = None) -> TrackResult:
        """Pose of the rectified left camera from the targets in a rectified stereo pair."""
        t0 = time.perf_counter()
        T_pred = self._predict()
        dl, dr, how = self.detect(left_r, right_r, T_pred)
        self.last_detections = (dl, dr)  # for a second pass over a finished recording (ohs.app.dot_pass)
        t_det = time.perf_counter() - t0
        res = self.track_detections(dl, dr, t, laser_left, laser_right)
        res.info["detect"] = how
        # views of targets the detector did not take, both images (ohs.vision.targets: partly hidden, or a line
        # brighter than the film on the dot): counted, so that the report says what was left out and why
        res.info["views_not_taken"] = {k: int(dl.rejected.get(k, 0)) + int(dr.rejected.get(k, 0)) for k in NOT_TAKEN[:2]}
        res.info["views_not_taken"]["lit_no_laser"] = int(res.info.get("lit_no_laser", 0))
        res.info["ms_detect"] = 1e3 * t_det
        res.info["ms_total"] = 1e3 * (time.perf_counter() - t0)
        return res

    def track_detections(self, det_l: TargetDetections, det_r: TargetDetections, t: float | None = None,
                         laser_left: np.ndarray | None = None, laser_right: np.ndarray | None = None) -> TrackResult:
        """Pose from detections made elsewhere (same answer as :meth:`track` on those detections)."""
        p = self.params
        t0 = time.perf_counter()
        # views whose ring something lights with no laser line to explain it: something in front of the target in that
        # eye (module docstring, 4): left out, counted
        ul, ur = lit_unexplained(det_l, p, laser_left), lit_unexplained(det_r, p, laser_right)
        det_l, det_r = _keep(det_l, ~ul), _keep(det_r, ~ur)
        fl = distrust(det_l, self.K, p, laser_left)
        fr = distrust(det_r, self.K, p, laser_right)
        st = triangulate_dots(det_l, det_r, self.K, self.baseline, p, fl, fr)
        info: dict = {"n_left": len(det_l), "n_right": len(det_r), "n_stereo": len(st), "n_ambiguous_stereo": st.n_ambiguous,
                      "n_distrusted": int(fl.sum() + fr.sum()), "lit_no_laser": int(ul.sum() + ur.sum())}
        sl_all, sr_all = _sigma_eff(det_l, p, fl), _sigma_eff(det_r, p, fr)
        if not self._initialized:
            if len(st) < p.min_init_targets or _min_height(st.X) < p.min_triangle_height_mm:
                return self._finish(False, self._T_last, info, t, "not_initialized" if len(st) else "no_targets")
            T = np.eye(4)
            ids = [self._new_target(st.X[k], st.cov[k], st.normal[k], st.diameter[k]) for k in range(len(st))]
            obs = self._obs_rows(ids, st, det_l, det_r, sl_all, sr_all, [], [], None)
            self._initialized = True
            info.update({"method": "init", "n_targets": len(ids), "new_targets": ids, "reproj_px": 0.0,
                         "cov": np.zeros((6, 6)), "baseline_mm": self.baseline})
            self._store(t, T, True, obs, info)
            return self._finish(True, T, info, t)
        ids = self._active_ids()
        if len(st) < p.min_targets:
            return self._finish(False, self._T_last, info, t, "not_enough_targets" if len(st) or len(det_l) else "no_targets")
        M = np.array([self._X[i] for i in ids])
        T_pred = self._predict()
        size = self.image_size if self.image_size is not None else (int(2 * self.K[0, 2] + 1), int(2 * self.K[1, 2] + 1))
        mm = match_to_map(st.X, st.cov, M, T_pred, p, None, seed=len(self._frames),
                          cov_M=np.array([self._cov(i) for i in ids]), K=self.K, baseline_mm=self.baseline,
                          image_size=size, pattern=self._pattern(ids, M))
        info.update({"method": mm.method, "n_hypotheses": mm.n_hypotheses, "chance": mm.chance, "n_rivals": mm.n_rivals,
                     "ambiguous_resolved": bool(mm.resolved_by_prediction), "n_missing": mm.n_missing,
                     "n_pattern": mm.n_pattern, "certified_by": mm.certified_by})
        if mm.cert_reason:
            info["cert_reason"] = mm.cert_reason
        if not mm.ok:
            return self._finish(False, self._T_last, info, t, mm.reason)
        if mm.resolved_by_prediction and not p.prediction_breaks_ties:
            # placings that fit as well, the prediction choosing: refused here, so that the frame neither grows the map
            # nor moves the prediction on (a stale prediction would carry the scan into another world, x23g)
            return self._finish(False, self._T_last, info, t, "ambiguous")
        pairs = mm.pairs
        mids = ids[pairs[:, 1]]
        rejected_ids = set(int(ids[j]) for j in mm.rejected[:, 1]) if len(mm.rejected) else set()
        info.update({"rms_mm": mm.rms_mm, "rejected": sorted(rejected_ids)})
        T0 = pose_from_points(st.X[pairs[:, 0]], st.cov[pairs[:, 0]], M[pairs[:, 1]])
        # rows: stereo matches, then map targets seen in one image only (by projection; never a target the robust
        # fit just left out: it is seen off its place)
        used_l = set(st.il[pairs[:, 0]].tolist())
        used_r = set(st.ir[pairs[:, 0]].tolist())
        mono_l, mono_r = self._mono(T0, ids, set(mids.tolist()) | rejected_ids, det_l, det_r, used_l, used_r)
        obs = self._obs_rows(list(mids), st.subset(pairs[:, 0]), det_l, det_r, sl_all, sr_all, mono_l, mono_r, None)
        fit = self._fit_pose(T0, obs)
        info.update({"n_mono": len(mono_l) + len(mono_r)})
        if not fit.ok:
            info.update({"reproj_px": fit.rms_px})
            return self._finish(False, self._T_last, info, t, fit.reason)
        T = fit.T_wc
        out_set = set(int(x) for x in fit.outliers)
        info.update({"n_targets": int(len(fit.targets)), "reproj_px": fit.rms_px, "chi2_red": fit.chi2_red, "cov": fit.cov,
                     "outliers": sorted(out_set), "n_obs": fit.n_obs, "baseline_mm": self.baseline})
        # the map. A target is "seen off its place" in this frame when the robust match left its pair out, when the
        # pose left it out, or when an unmatched stereo point lies within merge_mm of it: counted once a frame, and
        # after moved_frames frames in a row the target is marked moved (its new place enters as a new target; the
        # old one is never averaged with it: tentatives next to a target under suspicion wait)
        Xw, cw, nw = self._world_views(T, fit.cov, st)
        off_k: dict[int, set] = {}  # target seen off its place -> the frame's stereo points that saw it so
        for k, j in mm.rejected:
            off_k.setdefault(int(ids[j]), set()).add(int(k))
        matched_frame = set()
        for (k, _), i in zip(pairs, mids):
            i = int(i)
            if i in out_set:
                off_k.setdefault(i, set()).add(int(k))
                continue
            matched_frame.add(int(k))
            self._add_view(i, Xw[k], cw[k], nw[k])
        act = self._active_ids()
        if len(act):
            A = np.array([self._X[i] for i in act])
            mset = set(int(i) for i in mids) - out_set
            for k in range(len(st)):
                if k in matched_frame:
                    continue
                d = np.linalg.norm(A - Xw[k], axis=1)
                j = int(np.argmin(d))
                if d[j] < p.merge_mm and int(act[j]) not in mset:
                    off_k.setdefault(int(act[j]), set()).add(int(k))
        # a view cut in one eye (a wall or an edge in front of the target in that eye only, a line on its disc there)
        # is not a move: a moved target is off its place in both images (module docstring, 4). Such a target is
        # left out of this frame's pose, map and new targets, counted, and its run of frames off its place neither
        # grows nor ends; unless the frames in a row that saw it off its place agree on one other place and its place
        # is unsound (the views it was made from disagree) or the run is twice moved_frames long: then the place is
        # what is wrong (a place first taken from views cut in that eye, or a target moved along that eye's line of
        # sight) and every frame of the run counts as off its place
        one_eye: list[tuple[int, int]] = []
        bad_k: set = set()
        frame_no = len(self._frames)
        for i, ks in sorted(off_k.items()):
            if len(ks) != 1:
                continue
            k = next(iter(ks))
            m2 = self._eye_m2(i, T, fit.cov, (det_l.uv[st.il[k]], det_r.uv[st.ir[k]]),
                              (float(sl_all[st.il[k]]), float(sr_all[st.ir[k]])))
            e_bad = int(np.argmax(m2))
            one = bool(m2[1 - e_bad] <= p.eye_fit_chi2 and m2[e_bad] > p.eye_off_chi2)
            buf = self._suspect.setdefault(i, [])
            buf.append((Xw[k].copy(), cw[k].copy(), one))
            del buf[:-2 * p.moved_frames]
            run = buf[-p.moved_frames:]
            if any(b[2] for b in run) and len(run) >= p.moved_frames and _agree(run, p.match_chi2) and (
                    not _agree(self._views[i], p.match_chi2)
                    or (len(buf) >= 2 * p.moved_frames and _agree(buf, p.match_chi2))):
                # frames in a row that agree on one other place, against a place whose own views disagree (or for
                # twice as many frames): the place is what is wrong, or the target moved along this eye's line of
                # sight; every frame of the run counts as off its place
                self._outrun[i] = max(self._outrun[i], p.moved_frames - 1)
                continue
            if one:
                one_eye.append((i, e_bad))
                bad_k.add(k)
        for i, e in one_eye:
            del off_k[i]
            self.one_eye_off.append((frame_no, i, e))
        if one_eye:
            info["one_eye_off"] = [[int(i), int(e)] for i, e in one_eye]
        off = set(off_k)
        matched_frame |= bad_k
        for i in set(int(i) for i in mids) - out_set:
            self._outrun[i] = 0
            self._suspect.pop(i, None)
        for i in off:
            self._outrun[i] += 1
            if self._outrun[i] >= p.moved_frames and self._state[i] == "active":
                if not _agree(self._views[i], p.match_chi2):
                    # the place, not the target, was wrong: the views it was made from disagree with each other
                    # (taken from views cut in one eye, say)
                    self._state[i] = "replaced"
                    self.replaced.append(i)
                    log.info("dot target %d replaced (seen off its place in %d frames in a row, and the views its place "
                             "was made from disagree with each other)", i, self._outrun[i])
                else:
                    self._state[i] = "moved"
                    self.moved.append(i)
                    log.info("dot target %d moved (seen off its place in %d frames in a row)", i, self._outrun[i])
                self._suspect.pop(i, None)
        info["off_place"] = sorted(off)
        rows = {k: [(0, det_l.uv[st.il[k]].copy(), float(sl_all[st.il[k]])),
                    (1, det_r.uv[st.ir[k]].copy(), float(sr_all[st.ir[k]]))] for k in range(len(st)) if k not in matched_frame}
        new_ids, now = self._tentatives(sorted(rows), Xw, cw, nw, st, len(self._frames), rows)
        info["new_targets"] = new_ids
        info["ms_pose"] = 1e3 * (time.perf_counter() - t0)
        obs = [o for o in obs if int(o[0]) not in out_set] + now
        self._store(t, T, True, obs, info)
        return self._finish(True, T, info, t)

    def track_detections_from(self, det_l: TargetDetections, det_r: TargetDetections, T_last: np.ndarray,
                              T_prev: np.ndarray | None = None, t: float | None = None,
                              laser_left: np.ndarray | None = None, laser_right: np.ndarray | None = None) -> TrackResult:
        """:meth:`track_detections` with the prediction taken from given poses instead of the last tracked frames:
        ``T_last`` the neighbouring positioned frame's, ``T_prev`` the one beyond it (moved on at the same rate), in
        either direction of time. For a second pass over a finished recording (:mod:`ohs.app.dot_pass`): the same
        matching, evidence, pose and map as a frame tracked in order."""
        if not self._initialized:
            raise ValueError("the tracker has no map yet")
        self._T_last = np.asarray(T_last, np.float64).copy()
        self._T_prev = None if T_prev is None else np.asarray(T_prev, np.float64).copy()
        return self.track_detections(det_l, det_r, t, laser_left, laser_right)

    def join_match(self, other: "DotTracker") -> tuple[MapMatch, dict[int, int]]:
        """Match another tracker's map (a segment of the scan tracked on its own) to this one by the distances
        between the targets, with the evidence of a search without a prediction (module docstring, 2: chance and
        rivals; no view to count missing targets in). Returns the match (its ``T_wc`` takes the other's world into
        this one) and the shared targets, the other's ids -> this map's ids (empty unless ``ok``)."""
        a, b = other._active_ids(), self._active_ids()
        Xa = np.array([other._X[i] for i in a]).reshape(-1, 3)
        Xb = np.array([self._X[i] for i in b]).reshape(-1, 3)
        Ca = np.array([other._cov(i) for i in a]).reshape(-1, 3, 3)
        Cb = np.array([self._cov(i) for i in b]).reshape(-1, 3, 3)
        mm = match_to_map(Xa, Ca, Xb, None, self.params, cov_M=Cb)
        if mm.ok and (_alike(Xb, mm.pairs[:, 1], self.params.regular_tol_mm)
                      or _alike(Xa, mm.pairs[:, 0], self.params.regular_tol_mm)):
            # a regular layout (a grid) lays onto itself turned or shifted, often with more shared targets than the
            # true placing (measured: 75 mm and 180 degrees wrong with no rival): nothing in the targets can tell
            mm = MapMatch(np.zeros((0, 2), int), np.eye(4), False, mm.method, "regular_layout", mm.n_hypotheses,
                          chance=mm.chance)
        shared = {int(a[i]): int(b[j]) for i, j in mm.pairs} if mm.ok else {}
        return mm, shared

    def absorb(self, other: "DotTracker", T: np.ndarray, shared: dict[int, int]) -> list[int | None]:
        """Bring another tracker's map segment into this map after a verified join: ``T`` takes its world into this
        one, ``shared`` its target ids -> this map's. Its other active targets enter as new targets (place,
        covariance, normal and views moved by ``T``), its positioned frames are appended to :attr:`frames` (pose
        ``T @ T_wc``, observations renamed, rows of targets not active there dropped, ``segment`` True). Returns
        each of the other's frames' index in :attr:`frames` (None for one not ok there)."""
        T = np.asarray(T, np.float64)
        R, t = T[:3, :3], T[:3, 3]
        idmap = {int(k): int(v) for k, v in shared.items()}
        for s in other._active_ids():
            s = int(s)
            if s in idmap:
                continue
            i = self._new_target(R @ other._X[s] + t, R @ other._cov(s) @ R.T, R @ other._normal(s), other._diam[s])
            self._seen[i] = other._seen[s]
            self._views[i] = [(R @ v[0] + t, R @ v[1] @ R.T) for v in other._views[s]]
            idmap[s] = i
        # its moved and replaced targets enter as such (counted here, never active), its views cut in one eye too
        for lst, state in ((other.moved, "moved"), (other.replaced, "replaced")):
            for s in lst:
                s = int(s)
                i = self._new_target(R @ other._X[s] + t, R @ other._cov(s) @ R.T, R @ other._normal(s),
                                     other._diam[s])
                self._state[i] = state
                (self.moved if state == "moved" else self.replaced).append(i)
                idmap.setdefault(s, i)
        n0 = len(self._frames)
        out: list[int | None] = []
        for f in other._frames:
            if not f["ok"]:
                out.append(None)
                continue
            obs = [(idmap[int(o[0])],) + tuple(o[1:]) for o in f["obs"] if int(o[0]) in idmap
                   and self._state[idmap[int(o[0])]] == "active"]
            self._frames.append({"t": f["t"], "T_wc": T @ f["T_wc"], "ok": True, "keyframe": f["keyframe"],
                                 "obs": obs, "segment": True, "cov_track": f.get("cov_track")})
            out.append(len(self._frames) - 1)
        for fno, s, e in other.one_eye_off:
            j = out[fno] if 0 <= fno < len(out) and out[fno] is not None else n0
            self.one_eye_off.append((j, idmap.get(int(s), -1), e))
        return out

    def _mono(self, T, ids, matched: set, det_l, det_r, used_l, used_r):
        """Map targets not matched in stereo whose projection has a detection within ``mono_gate_px`` (unused,
        unique) in the left or right image: (target id, detection index) lists."""
        p = self.params
        rest = [int(i) for i in ids if int(i) not in matched]
        if not rest:
            return [], []
        X = np.array([self._X[i] for i in rest])
        T_cw = invert_se3(T)
        Pc = X @ T_cw[:3, :3].T + T_cw[:3, 3]
        out = []
        for e, det, used in ((0, det_l, used_l), (1, det_r, used_r)):
            lst = []
            if len(det) == 0:
                out.append(lst)
                continue
            Pe = Pc - e * np.array([self.baseline, 0.0, 0.0])
            front = Pe[:, 2] > 10.0
            uv = np.full((len(Pe), 2), np.nan)
            uv[front] = _project(Pe[front], self.K)
            D = np.linalg.norm(uv[:, None, :] - det.uv[None, :, :], axis=2)
            D = np.where(np.isfinite(D), D, np.inf)
            for a, i in enumerate(rest):
                j = int(np.argmin(D[a]))
                if D[a, j] > p.mono_gate_px or j in used:
                    continue
                if np.sum(D[a] < 2 * p.mono_gate_px) > 1 or np.sum(D[:, j] < 2 * p.mono_gate_px) > 1:
                    continue
                lst.append((i, j))
            out.append(lst)
        return out[0], out[1]

    def _eye_m2(self, i: int, T_wc: np.ndarray, cov6: np.ndarray | None, uv: tuple, sigma: tuple) -> np.ndarray:
        """(2,) the squared residuals, in sigmas (2 dof), of a frame's left and right detections ``uv`` (their
        ``sigma``) against map target ``i``'s place seen from ``T_wc``: the projected centre plus its perspective
        bias, the covariance holding the detection's sigma, the map place's covariance and the pose's ``cov6``."""
        p = self.params
        T_cw = invert_se3(np.asarray(T_wc, np.float64))
        R, t = T_cw[:3, :3], T_cw[:3, 3]
        Pc = R @ self._X[i] + t
        C_X = self._cov(i)
        out = np.full(2, np.inf)
        for e in (0, 1):
            Pe = Pc - e * np.array([self.baseline, 0.0, 0.0])
            if Pe[2] <= 1.0:
                continue
            pred = _project(Pe[None], self.K)[0]
            if p.bias_correction:
                pred = pred + _bias_px(Pe[None], (R @ self._normal(i))[None], np.array([self._diam[i] / 2.0]), self.K)[0]
            r = pred - np.asarray(uv[e], np.float64)
            fx, fy, z = self.K[0, 0], self.K[1, 1], Pe[2]
            Ju = np.array([[fx / z, 0.0, -fx * Pe[0] / z ** 2], [0.0, fy / z, -fy * Pe[1] / z ** 2]])
            Cr = max(float(sigma[e]), SIGMA_MIN_PX) ** 2 * np.eye(2) + Ju @ R @ C_X @ R.T @ Ju.T
            if cov6 is not None and np.isfinite(cov6).all():
                Jp = np.concatenate([np.cross(Pc[None, :], Ju), Ju], axis=1)
                Cr = Cr + Jp @ cov6 @ Jp.T
            try:  # a view that cannot be judged says nothing (NaN): the target counts as off its place, as before
                out[e] = float(r @ np.linalg.solve(Cr, r))
            except (np.linalg.LinAlgError, ValueError):
                out[e] = np.nan
        return out

    def _obs_rows(self, ids, st: StereoDots, det_l, det_r, sl_all, sr_all, mono_l, mono_r, _):
        rows = []
        for k, i in enumerate(ids):
            rows.append((int(i), 0, det_l.uv[st.il[k]].copy(), float(sl_all[st.il[k]])))
            rows.append((int(i), 1, det_r.uv[st.ir[k]].copy(), float(sr_all[st.ir[k]])))
        for i, j in mono_l:
            rows.append((int(i), 0, det_l.uv[j].copy(), float(sl_all[j])))
        for i, j in mono_r:
            rows.append((int(i), 1, det_r.uv[j].copy(), float(sr_all[j])))
        return rows

    def _fit_pose(self, T0, obs) -> PoseFit:
        tid = np.array([o[0] for o in obs])
        X = np.array([self._X[i] for i in tid])
        cov = np.array([self._cov(i) for i in tid])
        nrm = np.array([self._normal(i) for i in tid])
        rad = np.array([self._diam[i] / 2.0 for i in tid])
        return refine_pose(T0, X, np.array([o[2] for o in obs]), np.array([o[3] for o in obs]),
                           np.array([o[1] for o in obs]), tid, self.K, self.baseline, self.params, cov, nrm, rad)

    def _tentatives(self, ks, Xw, cw, nw, st, frame_no, rows) -> tuple[list[int], list]:
        """Stereo points that matched no map target, toward new targets (module docstring, 4). Their detections
        are kept with them; when a tentative enters the map (or is merged into a target), its earlier frames get
        those detections as observations of it, so the joint solve sees every view. Returns the new target ids
        and the observation rows for the current frame (not stored yet)."""
        p = self.params
        new: list[int] = []
        now: list = []
        act = self._active_ids()
        A = np.array([self._X[i] for i in act]).reshape(-1, 3)
        for k in ks:
            best, bd = None, p.tentative_gate_mm
            for tt in self._tent:
                d = float(np.linalg.norm(tt["X"] - Xw[k]))
                if d < bd and tt["last"] != frame_no:
                    best, bd = tt, d
            if best is None:
                self._tent.append({"X": Xw[k].copy(), "views": [(Xw[k].copy(), cw[k].copy(), nw[k].copy())],
                                   "last": frame_no, "diam": float(st.diameter[k]), "rows": [(frame_no, rows[k])]})
                continue
            best["views"].append((Xw[k].copy(), cw[k].copy(), nw[k].copy()))
            best["rows"].append((frame_no, rows[k]))
            best["X"] = np.mean([v[0] for v in best["views"]], axis=0)
            best["last"] = frame_no

        def attach(i, tt):
            for fno, rr in tt["rows"]:
                r_i = [(int(i), e, uv, s) for e, uv, s in rr]
                if fno < len(self._frames):
                    if not any(o[0] == i for o in self._frames[fno]["obs"]):
                        self._frames[fno]["obs"].extend(r_i)
                elif fno == frame_no:
                    now.extend(r_i)

        keep = []
        for tt in self._tent:
            if len(tt["views"]) >= p.confirm_frames:
                d = np.linalg.norm(A - tt["X"], axis=1) if len(A) else np.zeros(0)
                if len(d) and d.min() < p.merge_mm:
                    i = int(act[int(np.argmin(d))])
                    if self._outrun[i] > 0:  # the target there may have moved: wait until that is decided
                        keep.append(tt)
                        continue
                    for v in tt["views"]:
                        self._add_view(i, *v)
                    attach(i, tt)
                    self.merged.append((-1, i))
                    continue
                v0 = tt["views"][0]
                i = self._new_target(v0[0], v0[1], v0[2], tt["diam"])
                for v in tt["views"][1:]:
                    self._add_view(i, *v)
                attach(i, tt)
                new.append(i)
            elif frame_no - tt["last"] <= p.tentative_expire_frames:
                keep.append(tt)
        self._tent = keep
        return new, now

    def _store(self, t, T, ok, obs, info) -> None:
        p = self.params
        kf = True
        last_kf = next((f for f in reversed(self._frames) if f["keyframe"]), None)
        if last_kf is not None:
            dr, dt = _pose_distance(last_kf["T_wc"], T)
            kf = dt >= p.keyframe_mm or dr >= p.keyframe_deg or bool(info.get("new_targets"))
        info["keyframe"] = kf
        cov = info.get("cov")
        self._frames.append({"t": t, "T_wc": T.copy(), "ok": ok, "keyframe": kf, "obs": obs,
                             "cov_track": None if cov is None else np.asarray(cov, np.float64).copy(),
                             "n_targets": int(info.get("n_targets", 0))})

    def _finish(self, ok: bool, T_wc: np.ndarray, info: dict, t: float | None, reason: str | None = None) -> TrackResult:
        if reason is not None:
            info["reason"] = reason
        if ok:
            self._T_prev = self._T_last.copy() if self.trajectory and self.trajectory[-1][2] else None
            self._T_last = T_wc.copy()
        info["map_size"] = len(self._active_ids())
        info.setdefault("n_targets", 0)
        res = TrackResult(np.asarray(T_wc, np.float64).copy(), bool(ok), info)
        self.trajectory.append((float("nan") if t is None else float(t), res.T_wc.copy(), bool(ok)))
        self.last_result = res
        return res

    # ------------------------------------------------------------------ the joint solve
    def scale_bar(self, length_mm: float, tol_mm: float = 2.0) -> tuple[int, int] | None:
        """The one pair of active map targets ``length_mm`` apart within ``tol_mm``, or ``None`` (none, or more
        than one: then name the bar's targets yourself)."""
        ids = self._active_ids()
        X = np.array([self._X[i] for i in ids])
        if len(X) < 2:
            return None
        D = np.linalg.norm(X[:, None] - X[None, :], axis=2)
        a, b = np.nonzero(np.triu(np.abs(D - length_mm) < tol_mm, 1))
        return (int(ids[a[0]]), int(ids[b[0]])) if len(a) == 1 else None

    def solve(self, scale_bars: Sequence[ScaleBar] = (), all_frames: bool = False, min_views: int = 2) -> BundleResult | None:
        """The joint solve (module docstring, 5) of the keyframes (every tracked frame with ``all_frames``) and the
        targets seen in at least ``min_views`` of them; the map and every frame's pose are updated (frames not in
        the solve are placed again on the solved map). Scale bars name map target ids. Returns the result. Each
        frame's ``placed_by_solve`` (:attr:`frames`) then says how: ``"solved"`` (in the solve), ``"refit"`` (placed
        again on the solved map) or None (left at its pose from before the solve: too few views of active targets,
        or a refit that failed). A solve that returns None (too few frames) sets nothing."""
        p = self.params
        fr = [k for k, f in enumerate(self._frames) if f["ok"] and (all_frames or f["keyframe"])]
        if len(fr) < 2:
            return None
        bar_need = {b.a for b in scale_bars} | {b.b for b in scale_bars}
        while True:  # targets seen in min_views keyframes, keyframes that see min_targets of them
            cnt: dict[int, int] = {}
            for k in fr:
                for i in {o[0] for o in self._frames[k]["obs"]}:
                    cnt[i] = cnt.get(i, 0) + 1
            tg = sorted(i for i, c in cnt.items() if c >= min_views and self._state[i] == "active")
            tset = set(tg)
            fr2 = [k for k in fr if len({o[0] for o in self._frames[k]["obs"]} & tset) >= p.min_targets or k == fr[0]]
            if fr2 == fr:
                break
            fr = fr2
        if len(fr) < 2 or not bar_need <= set(tg):
            if bar_need and not bar_need <= set(tg):
                raise ValueError("a scale bar's targets must be in the map and seen in the keyframes")
            return None
        tpos = {i: n for n, i in enumerate(tg)}
        of, ot, oe, ouv, osg = [], [], [], [], []
        for n, k in enumerate(fr):
            for i, e, uv, s in self._frames[k]["obs"]:
                if i in tpos:
                    of.append(n)
                    ot.append(tpos[i])
                    oe.append(e)
                    ouv.append(uv)
                    osg.append(s)
        T0 = np.array([self._frames[k]["T_wc"] for k in fr])
        X0 = np.array([self._X[i] for i in tg])
        nrm = np.array([self._normal(i) for i in tg])
        rad = np.array([self._diam[i] / 2.0 for i in tg])
        bars = [ScaleBar(tpos[b.a], tpos[b.b], b.length_mm, b.sigma_mm, b.name) for b in scale_bars]
        # the first solved frame is held (the map's first frame, the world, is always a keyframe)
        res = bundle_adjust(T0, X0, np.array(of), np.array(ot), np.array(oe), np.array(ouv), np.array(osg), self.K,
                            self.baseline, nrm, rad, bars, (0,), p)
        for n, i in enumerate(tg):
            self._X[i] = res.X[n].copy()
            self._cov1[i] = res.cov_X[n].copy()
            self._info[i] = np.linalg.inv(res.cov_X[n] + 1e-12 * np.eye(3))
            self._infox[i] = self._info[i] @ self._X[i]
            # its views were in the world before the solve; frames tracked after it add views in the solved one: the
            # solved place stands for them (the agreement of views compares like with like)
            self._views[i] = [(self._X[i].copy(), self._cov1[i].copy())]
        solved = set(fr)
        for k, f in enumerate(self._frames):  # how the solve placed each frame (``frames``): "solved", "refit" or None
            f["placed_by_solve"] = "solved" if k in solved else None
        for n, k in enumerate(fr):
            self._frames[k]["T_wc"] = res.T_wc[n].copy()
            self._frames[k]["cov"] = res.cov_T[n].copy()
        if bars and res.baseline_scale != 1.0:
            # the map now has the bars' scale: frames from here on are triangulated with the spacing that matches it
            log.info("dot targets: camera spacing %.4f -> %.4f mm (scale bars)", self.baseline,
                     self.baseline * res.baseline_scale)
            self.baseline *= res.baseline_scale
        for k, f in enumerate(self._frames):
            if not f["ok"] or k in set(fr) or len(f["obs"]) < 2:
                continue
            obs = [o for o in f["obs"] if self._state[o[0]] == "active"]
            if len({o[0] for o in obs}) < p.min_targets:
                continue
            fit = self._fit_pose(f["T_wc"], obs)
            if fit.ok:
                f["T_wc"] = fit.T_wc
                f["cov"] = fit.cov
                f["placed_by_solve"] = "refit"
        self._merge_duplicates()
        if self._frames:
            self._T_last = self._frames[-1]["T_wc"].copy()
        res.frames = fr
        res.targets = tg
        return res

    def _merge_duplicates(self) -> None:
        ids = self._active_ids()
        if len(ids) < 2:
            return
        X = np.array([self._X[i] for i in ids])
        tree = cKDTree(X)
        for a, b in sorted(tree.query_pairs(self.params.merge_mm)):
            i, j = int(ids[a]), int(ids[b])
            if self._state[i] != "active" or self._state[j] != "active":
                continue
            keep, drop = (i, j) if self._seen[i] >= self._seen[j] else (j, i)
            self._state[drop] = "merged"
            self.merged.append((drop, keep))
            for f in self._frames:
                f["obs"] = [(keep if o[0] == drop else o[0],) + tuple(o[1:]) for o in f["obs"]]
