"""Aligning two scans of one part to each other (research plan 4.7.1 and 4.7.2).

Each scan is a mesh in its own world (the camera frame of its first tracked frame). The answer is
the rigid motion ``T`` that takes points of the *source* scan into the *target* scan's world. We
cannot know what the parts will be: the pose is found from whatever angle the scans were taken
when enough of the part is shared, and when the evidence is not there the answer says "not sure",
why, and which poses it had in mind, and is not accepted (MAINTENANCE_PLAN F11).

1. **Clouds.** The mesh's vertices and normals are thinned to one point per ``voxel_mm`` (fine)
   and per ``coarse_voxel_mm`` (coarse). If one plane holds at least ``support_min_share`` of the
   surface and passes the three tests of a table (:func:`_not_a_table`, as
   :mod:`ohs.mesh.support` judges it: something stands on it; no more of the scan lies well
   behind it than in front; the part does not go on behind it beside what stands on it), it is
   what the part rests on: it is set aside together with everything behind it (the fringe a mesh
   grows at a table's rim), and what is in front is the *part*. A plane that fails them is one of
   the part's own faces and stays (``support_note`` says why); the next largest plane is tried
   once. On a table scan that plane is nine tenths of the mesh and has no features; left in, it
   decides the answer, and every in-plane position and turn fits it equally well (measured: every
   guess came out about 100 degrees wrong on the simulated bracket). Then **stray bits**: the
   part's points joined over gaps of ``piece_link_voxels`` voxels form pieces, and pieces under
   ``piece_min_share`` of the largest (bits left on the table, ``stray``) are left out.
2. **First guesses**, when no ``init`` is given: FPFH features of the coarse part clouds, matched
   by Fast Global Registration and by RANSAC with ``ransac_seeds`` seeds
   (:func:`ohs.track.posegraph.global_match`). Any of them may be wrong, and several can be wrong
   together.
3. **Refinement.** From every guess, point-to-plane ICP of the part clouds, coarse to fine, free
   in all six directions (:func:`ohs.track.posegraph._icp` with a tiny ``weak_rel``: Straighten
   keeps a tracked guess along weak directions; here the guess is not to be trusted anywhere).
   Points picked by hand are a rough start and treated the same way. A start from tags
   (``init_from="tags"``, a few tenths of a millimetre off) is different: it is kept along the
   directions the surfaces pin weakly (``start_weak_rel``), so a sphere or a cylinder stays turned as
   the tags say instead of spinning to wherever two partial views overlap most. (From picked
   points such a part still turns freely: tags are the way to align it.) The ICP's Tukey weights
   (scale ``robust_min_mm``) keep it a robust fit, not a least-squares one; for two scans of one
   part that is the better choice (measured, F11).
4. **Turned round.** The best pose is refined again from itself turned half round about each
   principal axis of the source's part and of the target's part, and a quarter round both ways
   about the source's thinnest direction (:func:`_turned_starts`, ``turn_starts``). A wrong pose
   that scores well is most often the right one turned round, whatever the part (its axes are
   where its shape balances), and the first guesses can all fall into it together: on the
   simulated bracket against its true shape 8 of 9 guesses agreed on a pose turned 180°, which
   scored worse than the true pose that none of them reached.
5. **Sure or not sure.** Every refined pose is scored by the share of part points that find the
   other scan within ``match_mm`` with an agreeing normal (the smaller of the two directions),
   and poses within ``agree_mm`` of each other are one pose. From the shape (no ``init``), the
   best pose is accepted only when

   * enough is shared: ``overlap`` of at least ``min_overlap`` and a tight fit (``fit_mm`` at
     most ``max_fit_mm``);
   * it beats every other pose by a clear margin: the next scores less than ``rival_share``
     (0.9) of it. Measured: on every pair that was found the next pose scored 0.24-0.79 of the
     right one; on a ball, a sphere and a plain plate 0.93-1.0;
   * starts that differ reach it: at least two (``reached``: the first guesses that ended there;
     turned starts count only when they found it from elsewhere, not when they came back to the
     pose they were turned from).

   Otherwise it is "not sure" (``doubt``: ``rival``, ``turned``, ``one_guess``), says why in
   words and what settles it (picked points, or choosing one of its poses), and carries the poses
   in ``poses`` (the best first, then the others that score best, at most :data:`MAX_POSES`).
   A start that was given is checked too: picked points decide between poses that fit alike, but
   when another pose scores better than the points' by ``points_rival_share`` (their pose less
   than 0.8 of it), or the refinement pulled the scan more than ``rival_mm`` from where the points
   put it, the answer is "not sure" (``doubt="points"``). A start from the tags is not overruled
   by a better-scoring pose (a sphere turned round always overlaps more of itself somewhere).
   ``spread_mm`` says how far the starts near the chosen pose ended from it.
6. **Same setup.** If the part was not moved on its support between the two scans
   (``same_setup=True``), the support plane is the same surface in both: the pose is turned and
   lifted, about the part's centre, until the two planes coincide (height and tilt, which a large
   plane pins much better than a small part can), and the part is fitted once more along the
   three motions that are left (sliding on the plane and turning about its normal). When the
   planes are further apart than ``support_max_deg`` / ``support_max_mm`` after the part's fit,
   they are not the same surface and the step is left out. If the part was turned over or moved,
   the support is a different surface in each scan and must stay out (``False``).
7. **Little shared.** An accepted pose whose ``overlap`` is under ``caution_overlap`` carries a
   caution (``little_shared``, ``caution``: what it means and what helps). It changes nothing
   else: the pose, ``accepted`` and the verdict are as without it. Where two scans share little,
   the fit is good where they meet and can be off elsewhere: ENGINE_PLAN X7 found two such merges
   far worse than either scan with nothing said (VALIDATION.md "Two scans that share little", where
   the limit was measured). :func:`shared_overlap` is the same measure at any pose: a merge checks
   the poses it is given with it (:func:`ohs.align.many.shared_at_poses`).
8. **The tag pose held** (ENGINE_PLAN X19; ``hold_tags``, off by default: with it off nothing here changes,
   bit for bit). Where two scans share little, their own fit has its minimum where their surfaces' biases put it
   (0.5 to 1 mm from the truth on the bracket's opposite sides, 3 to 4 mm on two bent sheet scans), and a
   refinement from the tags walks there every time (VALIDATION.md "A pose from tags, where two scans share
   little"). With ``hold_tags`` a start from the tags (``tag_hold``: the tags' agreement, from
   :func:`ohs.align.tags.align_with_tags`) whose refined pose shares less than ``caution_overlap`` is kept as it is
   when ``hold_min_tags`` or more shared tags agree within ``hold_max_rms_mm``: the shapes only check it, through
   the refinement that started at the tags. When that refinement moved the scan by more than the larger of
   ``overrule_mm`` and ``overrule_sigmas`` times the tag pose's own sigma from the tags' pose (a tag map wrong as a
   whole: the table moved with its tags), the tags are not held and the answer is the one without the hold, pose
   and numbers unchanged, with a sentence that says so (:func:`overruled_sentence`). There is no search from the
   shapes alone: a part that fits about as well turned round would overrule right tags with it (ENGINE_PLAN X19,
   the turned-over bracket). ``shape_moves_mm`` is how far the refinement from the tags moved the scan and
   ``overlap_at_shape`` the overlap there, both reported; the overlap is not a trigger (two biased scans always fit
   each other better at their own minimum). Fewer tags, or tags that disagree: the answer without the hold, and a
   sentence says why. At ``caution_overlap`` or more nothing changes, bit for bit. The hold never turns a
   refusal into an acceptance: it weighs only a pose the refinement from the tags accepted (every one of the 31
   measured tag merges had one). And tags on the table do not hold a part that was moved between the scans
   (``same_setup`` False, the tags' corners within ``TABLE_TAG_MM`` of the target scan's table plane): they place the
   table, not the part.
9. **The place a second pass was asked from** (ENGINE_PLAN SR10; ``place``, none by default: without it nothing
   here changes, bit for bit). When the app asked for a pass from a given place (the Scan check's pose, camera C in
   the target scan's world) and the pass's own camera path is known, that place may choose between poses the shapes
   alone fit about equally well (5., ``rival_share``). For each such pose the pass's cameras are put into the
   target's world; per frame the *miss* is the camera's distance from the asked camera plus the asked distance times
   the angle between the two viewing directions (radians), and over the pass its median (:func:`place_miss`). A pose
   is chosen only when it agrees (miss at most ``place_agree_share`` of the asked distance) and every other close
   pose misses clearly (at least ``place_far_share`` of the distance and ``place_far_ratio`` times the chosen one's
   miss), a miss that is not a number counting as neither; only from the shapes' own guesses (not from tags or
   picked points), only when the part was not moved, only when every asked place is for one area (a wrong pose could
   agree with another area's place by chance), only when the target's mesh is still the one the place was worked out
   on, only with ``place_min_frames`` frames of the pass with a position. It chooses among the poses the alignment
   found, never adds one, and every other check of 5. and 6. still applies to the chosen pose (refused by one of them,
   ``place.decided`` is false again). Otherwise the answer
   is "not sure" as before, with a sentence that says why the place did not settle it. The trade, accepted by the
   owner: a pass of the mirror-image feature of a symmetric part, scanned from where the app asked, is placed the
   way the app asked, which is wrong; the verdict says plainly that the place decided (``place``).

The result says how much of the smaller scan's part overlaps (``overlap``) and how well: the RMS
along the normals of what matches within ``match_mm`` (``rmse_mm``), and a robust spread of the
residuals of everything within three times that (``fit_mm``), which is what a poor fit shows in;
how many directions the overlap pins down (``dof``: 6 when all); whether it is sure, and a
sentence for the user. It is a pair's alignment; several scans at once (a pose graph over all
pairs, 4.7.3) build on it.

Known limits: the feature guesses of Open3D's RANSAC are not the same on every run (its threads
share one random generator), so a pair near the limits can be sure on one run and not sure on the
next; a thin plate (1 mm) on its table lies within the table's band, so it goes with the table and
the answer is "too little of the part" (picked points do not help: tags on the part, or a scan of
it standing up, do).
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from ohs.geometry import fit_plane_ransac, invert_se3, kabsch, so3_exp
from ohs.track import posegraph as pg

__all__ = ["AlignParams", "ScanCloud", "PairAlignment", "scan_cloud", "scan_cloud_from_mesh", "align_pair",
           "pose_from_point_pairs", "CAUTION_OVERLAP", "little_shared_caution", "little_shared_merge_warning",
           "shared_overlap", "what_helps", "place_miss"]

log = logging.getLogger(__name__)

Level = tuple[bool, float, int]  # (coarse cloud?, correspondence distance mm, iterations)

#: Below this ``overlap`` an accepted pose carries a caution (module docstring, 7.; VALIDATION.md "Two scans that
#: share little"). Measured 2026-11-23 (tools/merge_overlap_sweep.py, 78 alignments of 39 pairs: bracket, sheet,
#: plate with holes, car panel; 12 of them merged as the app merges, and at the true motion): merges the POSE ruined
#: (worse by 20-35 points of the share more than 0.3 mm off than the better scan, while the same scans at the true
#: motion were not) had overlap 0.397, 0.463, 0.492 and 0.689 (a sheet part with 1-3 mm walls); merges whose pose was
#: sound had 0.717 (better than either scan), 0.861, 0.864, 0.894, 0.938, 0.944, 0.977 (and a sheet pair at 0.795 came
#: out ruined at the true motion too: its two scans do not fit together, whatever the pose). On the bracket the pose was
#: 0.63-1.06 mm off the truth at overlap 0.446-0.492 and 0.12-0.51 mm off at 0.717-0.969. The margin is thin on
#: one side: 0.689 ruined, 0.717 sound (one sheet pair each). rmse_mm, fit_mm, the smaller of the two shares and how
#: far the parts reach beyond what they share did not separate them (VALIDATION.md has their numbers).
CAUTION_OVERLAP = 0.70
#: tags whose corners all lie within this of a scan's table plane are on the table (the tag pose held, module docstring 8.)
TABLE_TAG_MM = 3.0


@dataclass(frozen=True)
class AlignParams:
    """Settings of :func:`align_pair` (mm; module docstring)."""

    voxel_mm: float = 1.0
    coarse_voxel_mm: float = 4.0
    # the support plane
    support_min_share: float = 0.3  # of the coarse points: below this no plane is set aside
    support_dist_mm: float = 1.5  # points this close to the plane belong to it
    # first guesses
    fpfh_radius_mm: float = 20.0
    feature_dist_mm: float = 6.0
    ransac_seeds: int = 8
    # refinement
    icp_part: tuple[Level, ...] = ((True, 15.0, 40), (False, 8.0, 30), (False, 4.0, 30), (False, 2.0, 30))
    robust_min_mm: float = 0.5
    # same setup: the two support planes may be this far apart after the part's fit and still be one surface
    support_max_deg: float = 5.0
    support_max_mm: float = 5.0
    in_plane: tuple[tuple[float, int], ...] = ((4.0, 15), (2.0, 20))  # (correspondence distance mm, iterations)
    # the pick and the verdict
    match_mm: float = 1.0  # a point has a counterpart within this, with an agreeing normal
    min_overlap: float = 0.15
    max_fit_mm: float = 0.7  # the robust spread of the residuals within 3 match_mm
    agree_mm: float = 2.0  # two refined guesses are the same answer within this RMS point distance
    rival_mm: float = 10.0  # a refined guess farther than this from the chosen pose is another answer
    # another pose with this share of the best score makes the pair "not sure" (module docstring, 5.;
    # measured: the next pose scored 0.24-0.79 of the right one on every pair that was found, 0.93-1.0
    # on a ball, a sphere and a plain plate)
    rival_share: float = 0.9
    # picked points are contradicted when their pose scores less than this share of another pose's
    points_rival_share: float = 0.8
    # the place a second pass was asked from (module docstring, 9.; ENGINE_PLAN SR10), all relative to the asked
    # distance d (the working distance, 254 mm on the nominal scanner). A pose agrees with the place when the pass's
    # median miss is at most this share of d: half of d (127 mm) is one step of the Scan check's own grid of
    # directions (20 degrees of tilt is 89 mm at d) and some 40 mm of hand-held slack; measured on the simulated
    # bracket's pass round the asked place, the true pose missed by 0.31-0.36 d, the half-turned pose by 1.99-2.05 d
    place_agree_share: float = 0.5
    # every other pose within rival_share of the best misses by at least this share of d (the asked place is a full
    # working distance or a radian of view away from it) ...
    place_far_share: float = 1.0
    # ... and by at least this many times the chosen pose's miss (the place must be decisive, not just nearer)
    place_far_ratio: float = 3.0
    # frames of the pass with a position, at least (a median of fewer says little about where the pass was)
    place_min_frames: int = 10
    min_part_points: int = 300
    # a plane is the table only when something stands on it, little of the scan lies well behind it,
    # and the part does not go on behind it beside what stands on it (module docstring, 1.)
    support_stand_points: int = 30  # coarse points in front of it, at least
    support_behind_share: float = 0.1  # of those: points well behind it, beside them, at most
    # stray bits left on the table: the part's points joined over gaps of this many voxels form a piece,
    # and pieces under this share of the largest are left out
    piece_link_voxels: float = 3.0
    piece_min_share: float = 0.1
    turn_starts: bool = True  # the chosen pose is tried again turned round (module docstring, 4.)
    weak_rel: float = 3e-3  # a direction with less than this share of the strongest constraint is not pinned
    # a start from tags is kept along directions with less than this share
    # (a sphere's turn about the vertical changes how much of two partial views overlap: at 3e-3 the
    # fit drifted 13 mm from a 0.3 mm start on the simulated sphere, at 0.03 it stayed and fitted better)
    start_weak_rel: float = 0.03
    # an accepted pose with less overlap than this carries a caution (module docstring, 7.); nothing else changes
    caution_overlap: float = CAUTION_OVERLAP
    # the tag pose held where little is shared (module docstring, 8.; ENGINE_PLAN X19): off by default
    hold_tags: bool = False
    hold_min_tags: int = 3  # shared tags that agree, at least
    hold_max_rms_mm: float = 0.5  # the shared tags' corners agree within this RMS (tags farther out are left out)
    # the tags are not held when the refinement from them moved the scan beyond the larger of this and ...
    # (2.0 since 2026-11-26, 8.0 before: over 147 alignments the refinement from right tags moved a scan 1.76 mm at
    # most, and every hold that came out worse than the setting off had moved it 2.25 mm or more; ENGINE_PLAN X19)
    overrule_mm: float = 2.0
    overrule_sigmas: float = 4.0  # ... this many times the tag pose's own sigma

    def __post_init__(self) -> None:
        for name in ("voxel_mm", "coarse_voxel_mm", "support_dist_mm", "match_mm", "agree_mm", "max_fit_mm"):
            if not float(getattr(self, name)) > 0:
                raise ValueError(f"{name} must be positive")
        if int(self.ransac_seeds) < 0:
            raise ValueError("ransac_seeds must be >= 0")
        if not float(self.support_min_share) > 0:
            raise ValueError("support_min_share must be positive (above 1: no support plane is set aside)")


@dataclass
class ScanCloud:
    """One scan's surface as point clouds, in the scan's world (:func:`scan_cloud`)."""

    part: Any  # posegraph._Cloud without the support plane
    full: Any  # posegraph._Cloud of everything
    both: Any  # the part and as many points of the support as the part has: neither outvotes the other
    support: tuple[np.ndarray, float] | None  # the plane n . x + d = 0 that was set aside
    support_share: float  # the share of the surface on it (0 when none was set aside)
    stray: int = 0  # part points left out as stray bits (away from the part's main pieces)
    support_note: str | None = None  # why a large plane was not taken for the table

    @property
    def n_part(self) -> int:
        return int(self.part.n) if self.part is not None else 0


@dataclass
class PairAlignment:
    """What :func:`align_pair` found (module docstring)."""

    T: np.ndarray  # source scan's world into the target scan's world
    accepted: bool = False
    reason: str | None = None  # why not, in plain words
    start: str = "features"  # or "given" (picked points), "tags"
    overlap: float = 0.0  # share of the smaller scan's part points with a counterpart within match_mm
    rmse_mm: float = float("nan")  # of the matches within match_mm, along the normals
    fit_mm: float = float("nan")  # robust spread (1.4826 median) of the residuals of the matches within 3 match_mm
    n_matched: int = 0
    candidates: int = 0  # refined guesses
    agree: int = 0  # of them, at the chosen pose
    spread_mm: float = 0.0  # how far the guesses near the chosen pose ended from it (RMS point distance, the largest)
    dof: int = 0  # directions the overlap pins down (6: all)
    same_setup: bool = False
    used_support: bool = False  # the last step ran on all points
    ms: float = 0.0
    verdict: str = ""
    sure: bool = False  # = accepted: the evidence is there (module docstring, 5.)
    doubt: str | None = None  # why not, in one word: part, guess, overlap, fit, rival, turned, one_guess, points
    poses: list[dict] = field(default_factory=list)  # the poses it had in mind, the chosen one first (module docstring, 5.)
    turned: int = 0  # starts tried turned round
    reached: int = 0  # starts that ended at the chosen pose independently of it (module docstring, 5.)
    little_shared: bool = False  # accepted, but the scans share little (module docstring, 7.)
    caution: str | None = None  # what that means and what helps, in words (with little_shared)
    # the tag pose held (module docstring, 8.): None unless the hold was weighed (hold_tags on, a start from tags, little
    # shared); then {"held_by_tags", "tag_rms_mm", "tags_used", "tag_pose_sigma_mm", "shape_moves_mm", "overruled",
    # "overlap_at_shape"}, which as_dict gives as fields of their own
    tag_hold: dict | None = None
    # the asked place weighed (module docstring, 9.): None unless a place was given and another pose fitted about as
    # well; then {"decided", "why", "words", "poses": [...]} (:func:`_place_decision`), which as_dict gives as "place"
    place: dict | None = None

    def as_dict(self) -> dict:
        d = {k: getattr(self, k) for k in ("accepted", "reason", "start", "overlap", "rmse_mm", "fit_mm", "n_matched", "candidates",
                                           "agree", "spread_mm", "dof", "same_setup", "used_support", "ms", "verdict", "sure",
                                           "doubt", "turned", "reached", "little_shared", "caution")}
        d["T"] = np.asarray(self.T).tolist()
        d["poses"] = [dict(p) for p in self.poses]
        if self.tag_hold is not None:
            d.update(self.tag_hold)
        if self.place is not None:
            d["place"] = dict(self.place)
        return d


# --------------------------------------------------------------------------- clouds
def _cloud(P: np.ndarray, N: np.ndarray, voxel: float, coarse: float) -> Any:
    """A posegraph cloud (fine and coarse level with search trees) of points with normals."""
    from scipy.spatial import cKDTree  # noqa: PLC0415

    o3d = pg._open3d()
    pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(np.asarray(P, dtype=np.float64)))
    pc.normals = o3d.utility.Vector3dVector(np.asarray(N, dtype=np.float64))
    fine = pc.voxel_down_sample(float(voxel))  # averages points and normals per voxel
    fine.normalize_normals()
    co = fine.voxel_down_sample(float(coarse))
    co.normalize_normals()
    levels = []
    for pcd in (fine, co):
        pts = np.asarray(pcd.points, dtype=np.float64).copy()
        nrm = np.asarray(pcd.normals, dtype=np.float64).copy()
        levels.append(pg._Level(pts, nrm, cKDTree(pts, balanced_tree=False, compact_nodes=False) if len(pts) else None))
    return pg._Cloud(levels[0], levels[1], None, len(levels[0].pts))


def scan_cloud(V: np.ndarray, N: np.ndarray, params: AlignParams | None = None, seed: int = 0) -> ScanCloud:
    """The clouds of a scan from its mesh vertices ``V`` (n,3) and unit normals ``N`` (n,3)."""
    p = params if params is not None else AlignParams()
    V = np.asarray(V, dtype=np.float64).reshape(-1, 3)
    N = np.asarray(N, dtype=np.float64).reshape(-1, 3)
    ok = np.all(np.isfinite(V), axis=1) & np.all(np.isfinite(N), axis=1) & (np.linalg.norm(N, axis=1) > 0.5)
    V, N = V[ok], N[ok]
    if len(V) == 0:
        raise ValueError("the scan's mesh has no vertices with normals")
    order = np.lexsort((V[:, 2], V[:, 1], V[:, 0]))  # a mesh comes with its vertices in a different order every run
    V, N = V[order], N[order]
    full = _cloud(V, N, p.voxel_mm, p.coarse_voxel_mm)
    support, share, part_mask, note = None, 0.0, np.ones(len(V), bool), None
    C = full.coarse.pts  # evenly spread, so a share of points is a share of the surface
    left = np.ones(len(C), bool)
    for _ in range(2):  # the largest plane, and when that is a face of the part, the next one
        if left.sum() < 50:
            break
        try:
            n, d, _, _ = fit_plane_ransac(C[left], thresh=float(p.support_dist_mm), iters=800, seed=seed, min_inliers=10)
        except ValueError:
            break
        mask = np.abs(C @ n + d) <= p.support_dist_mm
        if mask.mean() < p.support_min_share:
            break
        # the plane's normal towards the side it was seen from: the part rests on that side, and what
        # lies behind the support (the fringe a mesh grows at a table's rim and underside) is not the part
        if float(np.sum(full.coarse.nrm[mask] @ n)) < 0:
            n, d = -n, -d
        why = _not_a_table(C, n, float(d), p)
        if why is None:
            support, share = (n, float(d)), float(mask.mean())
            part_mask = V @ n + d > p.support_dist_mm
            break
        note = f"a plane holding {100 * mask.mean():.0f} % of the scan was kept as part of the part: it {why}"
        left &= ~mask
    part = _cloud(V[part_mask], N[part_mask], p.voxel_mm, p.coarse_voxel_mm) if part_mask.any() else None
    part, stray = _main_pieces(part, p)
    both = full
    if support is not None and part is not None and part.n:
        # the support near the part, thinned to the part's number of points
        S, NS = full.fine.pts, full.fine.nrm
        on = np.abs(S @ support[0] + support[1]) <= p.support_dist_mm
        reach = 2.0 * float(np.percentile(np.linalg.norm(part.fine.pts - part.fine.pts.mean(axis=0), axis=1), 95))
        near = on & (np.linalg.norm(S - part.fine.pts.mean(axis=0), axis=1) <= reach)
        idx = np.flatnonzero(near if near.sum() >= 50 else on)
        if len(idx) > part.n:
            idx = idx[np.random.default_rng(seed).choice(len(idx), part.n, replace=False)]
        both = _cloud(np.vstack([part.fine.pts, S[idx]]), np.vstack([part.fine.nrm, NS[idx]]), p.voxel_mm, p.coarse_voxel_mm)
    return ScanCloud(part, full, both, support, share, stray=stray, support_note=note)


def _not_a_table(C: np.ndarray, n: np.ndarray, d: float, p: AlignParams) -> str | None:
    """Why the plane ``n . x + d = 0`` (its normal towards where it was seen from) is not what the
    part stands on, or None when it can be. The three guards of :mod:`ohs.mesh.support`, on the
    same coarse cloud:

    * something stands on it: ``support_stand_points`` points or more in front of it (or nothing
      lies behind it either: a bare table, or one with only a thin part on it, is still a table);
    * no more of the scan lies well behind it than in front (a part's own face has the part
      behind it). Only what lies more than twice the band behind counts: a noisy table (Open3D's
      mesh of a short scan, 0.4-0.8 mm scatter) has as many points just outside its band behind
      it as a small part has in front;
    * the part does not go on behind it beside what stands on it (a face of the part with more of
      the part beyond its edge): points well behind it, seen along its normal, within the reach of
      what stands in front, fewer than ``support_behind_share`` of the front.

    Without these, a block scanned all round lost itself: its top face (31 % of the surface) was
    taken for the table and everything behind it, the whole block, set aside."""
    from scipy.spatial import cKDTree  # noqa: PLC0415

    band = float(p.support_dist_mm)
    h = C @ n + d
    front = h > band
    deep = h < -2.0 * band
    nf = int(front.sum())
    if nf < int(p.support_stand_points):
        if int(deep.sum()) < int(p.support_stand_points):
            return None  # nothing in front and nothing behind: a bare table (or one with only a thin part on it)
        return "has nothing standing on it"
    if int(deep.sum()) > nf:
        return "has more of the scan behind it than in front, as a face of the part has the part behind it"
    if deep.any():
        X = C - h[:, None] * n  # seen along the normal
        Xf = X[front]
        reach = max(10.0, float(np.percentile(np.linalg.norm(Xf - Xf.mean(axis=0), axis=1), 95)))
        dist, _ = cKDTree(Xf).query(X[deep], k=1, distance_upper_bound=reach)
        near = int(np.isfinite(dist).sum())
        if near >= max(10, float(p.support_behind_share) * nf):
            return "has the part going on behind it beside what stands on it, as a part's own face has"
    return None


def _main_pieces(c: Any, p: AlignParams) -> tuple[Any, int]:
    """The part's cloud with stray bits left out: its fine points joined over gaps of
    ``piece_link_voxels`` voxels form pieces, and pieces under ``piece_min_share`` of the largest
    go. A table scan leaves such bits on the table when the plane is set aside (33 points, 1.4 %
    of the simulated bracket's part, up to 290 mm away); few as they are, with them 8 of 9 first
    guesses of that scan against the bracket's true shape agreed on a pose turned 180°.
    ``(cloud, points left out)``."""
    from scipy.sparse import coo_matrix  # noqa: PLC0415
    from scipy.sparse.csgraph import connected_components  # noqa: PLC0415
    from scipy.spatial import cKDTree  # noqa: PLC0415

    if c is None or c.n < 2:
        return c, 0
    P, N = c.fine.pts, c.fine.nrm
    pairs = cKDTree(P).query_pairs(float(p.piece_link_voxels) * float(p.voxel_mm), output_type="ndarray")
    A = coo_matrix((np.ones(len(pairs), dtype=np.int8), (pairs[:, 0], pairs[:, 1])), shape=(len(P), len(P)))
    _, lab = connected_components(A, directed=False)
    size = np.bincount(lab)
    keep = size[lab] >= float(p.piece_min_share) * size.max()
    if keep.all():
        return c, 0
    return _cloud(P[keep], N[keep], p.voxel_mm, p.coarse_voxel_mm), int((~keep).sum())


def scan_cloud_from_mesh(path: str | Path, params: AlignParams | None = None, seed: int = 0) -> ScanCloud:
    """:func:`scan_cloud` of a mesh file (a processed scan's ``mesh.ply``)."""
    from ohs.mesh.topology import vertex_normals  # noqa: PLC0415
    from ohs.track.export import load_mesh  # noqa: PLC0415

    V, F, N = load_mesh(path)
    if N is None or len(N) != len(V):
        N = vertex_normals(V, F)
    return scan_cloud(V, N, params, seed)


# --------------------------------------------------------------------------- a rough pose from picked points
def pose_from_point_pairs(src: np.ndarray, dst: np.ndarray) -> tuple[np.ndarray, float]:
    """The rigid motion that takes points picked on the source scan onto the matching points
    picked on the target scan (three pairs or more, not in one line), and how well they then
    agree: ``(T, RMS distance of the pairs in mm)``. A start for :func:`align_pair` (``init``),
    good to how well the points were picked; a large RMS means two pairs do not match.
    ``ValueError`` for fewer than three pairs or pairs that lie in one line."""
    A = np.asarray(src, dtype=np.float64).reshape(-1, 3)
    B = np.asarray(dst, dtype=np.float64).reshape(-1, 3)
    if len(A) != len(B) or len(A) < 3:
        raise ValueError(f"three or more pairs of points are needed ({len(A)} and {len(B)} given)")
    if not (np.all(np.isfinite(A)) and np.all(np.isfinite(B))):
        raise ValueError("a picked point is not a number")
    for P in (A, B):  # points in one line leave the turn about that line open
        s = np.linalg.svd(P - P.mean(axis=0), compute_uv=False)
        if s[1] < 0.05 * max(s[0], 1e-9) or s[0] < 1.0:
            raise ValueError("the picked points lie in one line or on one spot: pick points that span a triangle")
    R, t = kabsch(A, B)
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = R, t
    rms = float(np.sqrt(np.mean(np.sum((A @ R.T + t - B) ** 2, axis=1))))
    return T, rms


# --------------------------------------------------------------------------- little shared (module docstring, 7.)
#: what helps, the same words after an alignment and after a merge
def what_helps(then: str) -> str:
    """What makes the position of two scans that share little sure; ``then``: what to do with the new pass
    ("align all three")."""
    return (f"scan one more pass that sees part of what each of them saw and {then}, or put tags on the part where both "
            "scans see them (a thin part scanned from both faces: one pass with it standing on edge sees both faces)")


def little_shared_caution(overlap: float, match_mm: float = 1.0) -> str:
    """The caution of an accepted pose with little shared (module docstring, 7.)."""
    return (f"Little is shared: {100 * overlap:.0f} % of the smaller scan's part lies within {match_mm:g} mm of the other. "
            "The two scans fit where they meet, but away from there the position can be a millimetre or more off, and a "
            "merge can then come out worse than either scan (a wall seen from both sides too thick or too thin). Merging "
            f"is still possible. To make the position sure, {what_helps('align all three')}.")


def little_shared_merge_warning(a: str, b: str, overlap: float, match_mm: float = 1.0, then: str = "merge all three") -> str:
    """The same caution after a merge, for the merged scan's warnings: the scans ``a`` and ``b`` share ``overlap``
    at the positions they were merged at."""
    return (f"\"{a}\" and \"{b}\" share little where they were merged: {100 * overlap:.0f} % of the smaller one's part lies "
            f"within {match_mm:g} mm of the other. They fit where they meet, but away from there one can be a millimetre or "
            "more off, so this merged scan can be worse than either of them (a wall seen from both sides too thick or too "
            f"thin). Compare it with them. To make it sure, {what_helps(then)}.")


def shared_overlap(src: ScanCloud, dst: ScanCloud, T: np.ndarray, params: AlignParams | None = None) -> float:
    """The ``overlap`` of :func:`align_pair` (the share of the smaller scan's part within ``match_mm`` of the other,
    normals agreeing) of two scans at the pose ``T`` (``src`` into ``dst``'s world); 0 when a scan has no part."""
    p = params if params is not None else AlignParams()
    if src.part is None or dst.part is None:
        return 0.0
    return float(_score(src.part, dst.part, np.asarray(T, dtype=np.float64), p.match_mm)[1])


# --------------------------------------------------------------------------- scoring
def _score(src: Any, dst: Any, T: np.ndarray, tol: float) -> tuple[float, float, float, float, int]:
    """``(pick, overlap, rmse, fit, matches)`` of two clouds at ``T``. A fine point matches when it
    has a counterpart within ``tol`` with an agreeing normal. ``pick``: the share of matching
    points, the smaller of the two directions (what the guesses are ranked by); ``overlap``: the
    share for the cloud with fewer points; ``rmse``: of the matches, along the normals; ``fit``:
    1.4826 times the median absolute residual of the matches within ``3 tol``, which a wrong pose
    cannot keep small."""
    nan = float("nan")
    if src.n == 0 or dst.n == 0 or not np.all(np.isfinite(T)):
        return 0.0, 0.0, nan, nan, 0
    i, j = pg._match(src.fine.pts, src.fine.nrm, dst.fine, T, tol)
    i2, _ = pg._match(dst.fine.pts, dst.fine.nrm, src.fine, invert_se3(T), tol)
    if len(i) == 0:
        return 0.0, 0.0, nan, nan, 0
    Q = src.fine.pts @ T[:3, :3].T + T[:3, 3]
    r = np.einsum("ij,ij->i", Q[i] - dst.fine.pts[j], dst.fine.nrm[j])
    iw, jw = pg._match(src.fine.pts, src.fine.nrm, dst.fine, T, 3.0 * tol)
    rw = np.einsum("ij,ij->i", Q[iw] - dst.fine.pts[jw], dst.fine.nrm[jw])
    share_src, share_dst = len(i) / src.n, len(i2) / dst.n
    return (min(share_src, share_dst), share_src if src.n <= dst.n else share_dst, float(np.sqrt(np.mean(r * r))),
            1.4826 * float(np.median(np.abs(rw))), int(len(i)))


def _apart_mm(P: np.ndarray, Ta: np.ndarray, Tb: np.ndarray) -> float:
    """RMS distance between the points ``P`` moved by ``Ta`` and by ``Tb``."""
    D = P @ (Ta[:3, :3] - Tb[:3, :3]).T + (Ta[:3, 3] - Tb[:3, 3])
    return float(np.sqrt(np.mean(np.sum(D * D, axis=1))))


def _dof(src: Any, dst: Any, T: np.ndarray, tol: float, weak_rel: float) -> int:
    """How many of the six directions the matched surfaces pin down at ``T``."""
    i, j = pg._match(src.fine.pts, src.fine.nrm, dst.fine, T, tol)
    if len(i) < 30:
        return 0
    P = src.fine.pts[i] - src.fine.pts[i].mean(axis=0)  # about the overlap's centre: turns and shifts apart
    Ns = dst.fine.nrm[j] @ T[:3, :3]
    J = np.concatenate([np.cross(P, Ns), Ns], axis=1)
    L = float(np.median(np.linalg.norm(P, axis=1))) or 1.0  # the overlap's own size scales a turn to mm
    _, lam, _ = pg._scaled_subspace(J.T @ J / len(i), L, weak_rel)
    return int(len(lam))


# --------------------------------------------------------------------------- same setup
def _onto_support(T: np.ndarray, src_plane: tuple[np.ndarray, float], dst_plane: tuple[np.ndarray, float],
                  pivot: np.ndarray) -> tuple[np.ndarray, float, float]:
    """``T`` turned about ``pivot`` (a point in the target's world) and shifted along the target
    plane's normal so that the source's support plane, moved by it, is the target's:
    ``(T, the turn in degrees, the shift in mm)``."""
    ns, ds = np.asarray(src_plane[0], dtype=np.float64), float(src_plane[1])
    nd, dd = np.asarray(dst_plane[0], dtype=np.float64), float(dst_plane[1])
    n1 = T[:3, :3] @ ns
    d1 = ds - float(n1 @ T[:3, 3])
    if float(n1 @ nd) < 0:  # a plane's normal has no sign
        n1, d1 = -n1, -d1
    axis = np.cross(n1, nd)
    sn = float(np.linalg.norm(axis))
    angle = float(np.arctan2(sn, float(n1 @ nd)))
    Rc = so3_exp(axis / sn * angle) if sn > 1e-12 else np.eye(3)
    d2 = d1 + float((n1 - nd) @ pivot)  # the plane's offset after the turn about the pivot
    shift = d2 - dd
    C = np.eye(4)
    C[:3, :3] = Rc
    C[:3, 3] = pivot - Rc @ pivot + shift * nd
    return C @ T, float(np.degrees(angle)), float(shift)


def _in_plane_icp(src: Any, dst: Any, T: np.ndarray, normal_src: np.ndarray, levels: tuple, robust_min_mm: float,
                  weak_rel: float | None = None) -> np.ndarray:
    """Point-to-plane ICP of ``src`` onto ``dst`` from ``T`` that only slides on the support plane
    and turns about its normal (``normal_src``: the plane's normal in the source's world). With
    ``weak_rel`` it moves only along the directions the surfaces pin (at least that share of the
    strongest, the turn scaled to mm at the part's size), as :func:`ohs.track.posegraph._icp`
    does: a start that was given is kept along the others (a sphere's turn about the normal)."""
    n = np.asarray(normal_src, dtype=np.float64)
    n = n / np.linalg.norm(n)
    u = np.cross(n, [1.0, 0.0, 0.0] if abs(n[0]) < 0.9 else [0.0, 1.0, 0.0])
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    B = np.zeros((6, 3))  # a motion of the source frame: rotation first, then translation
    B[:3, 0], B[3:, 1], B[3:, 2] = n, u, v
    step = max(1, -(-len(src.fine.pts) // pg._ICP_POINTS))
    P, N = src.fine.pts[::step], src.fine.nrm[::step]
    c = P.mean(axis=0)
    size = float(np.median(np.linalg.norm(P - c, axis=1))) or 1.0
    T = T.copy()
    for dist, n_it in levels:
        for _ in range(int(n_it)):
            sysm = pg._normal_system(P, N, dst.fine, T, float(dist), robust_min_mm)
            if sysm is None:
                return T
            H, g, _, _ = sysm
            # turn about the normal through the part's centre, so that a turn is not also a slide
            Bc = B.copy()
            Bc[3:, 0] = -np.cross(n, c)
            A = Bc.T @ H @ Bc
            if weak_rel is None:
                try:
                    a = -np.linalg.solve(A + 1e-9 * np.trace(A) * np.eye(3), Bc.T @ g)
                except np.linalg.LinAlgError:
                    return T
            else:
                S = np.array([1.0 / size, 1.0, 1.0])  # the turn in mm at the part's size
                lam, U = np.linalg.eigh(A * S[:, None] * S[None, :])
                keep = lam > max(float(weak_rel) * float(lam[-1]), 1e-30)
                U, lam = U[:, keep], lam[keep]
                a = -S * (U @ ((U.T @ (S * (Bc.T @ g))) / lam))
                if not np.all(np.isfinite(a)):
                    return T
            xi = Bc @ a
            T = T @ pg._exp6(xi)
            if np.linalg.norm(xi[:3]) < 1e-6 and np.linalg.norm(xi[3:]) < 1e-4:
                break
    return T


# --------------------------------------------------------------------------- the pair
def align_pair(src: ScanCloud, dst: ScanCloud, params: AlignParams | None = None, *, init: np.ndarray | None = None,
               same_setup: bool = False, init_from: str = "given", tag_hold: dict | None = None,
               place: dict | None = None) -> PairAlignment:
    """Align the scan ``src`` to the scan ``dst`` (module docstring). ``init``: a known rough pose
    of the source in the target's world (from tags or picked points); without it the first guesses
    come from the shape. ``same_setup``: the part was not moved on its support between the scans.
    ``init_from``: where ``init`` came from, for the result's ``start`` and its sentence
    (``"given"``: points picked by the user; ``"tags"``: :func:`ohs.align.tags.pose_from_tags`).
    ``tag_hold``: with ``params.hold_tags`` and a start from tags, how far the shared tags agree
    (``{"ids", "rms_mm", "sigma_mm"}``: :func:`ohs.align.tags.align_with_tags`), for the hold (module docstring, 8.).
    ``place``: the place a second pass was asked from and the pass's camera path (module docstring, 9.):
    ``{"cams": (n, 4, 4) T_wc of the source's frames with a position, in the source's world, "poses": [{"camera_mm",
    "look_dir", "distance_mm", "area"}, ...], "stale": bool}`` (camera C's centre and viewing direction in the
    target's world, and the index of the area the place is for; ``stale``: the target's mesh changed since the place
    was worked out); used only from the shapes' own guesses."""
    p = params if params is not None else AlignParams()
    hold = (p.hold_tags and init is not None and init_from == "tags" and tag_hold is not None)
    pre = tag_hold.get("refined") if hold else None
    if pre is not None:
        res = pre
    elif place is None:  # as before the place existed, bit for bit
        res = _align_pair(src, dst, p, init=init, same_setup=same_setup, init_from=init_from)
    else:
        res = _align_pair(src, dst, p, init=init, same_setup=same_setup, init_from=init_from, place=place)
    if not (hold and res.accepted and res.overlap < p.caution_overlap):
        # never a refusal turned into an acceptance: the hold weighs only an accepted pose (module docstring, 8.); not
        # weighed, the answer is the one without the hold
        off = tag_hold.get("off") if hold else None
        return off if off is not None else res
    return _hold(src, dst, p, res, np.asarray(init, dtype=np.float64).reshape(4, 4), tag_hold)


def _hold(src: ScanCloud, dst: ScanCloud, p: AlignParams, res: PairAlignment, T_tags: np.ndarray, tag: dict) -> PairAlignment:
    """The tag pose held, or not held: then the answer without the hold, with a sentence that says why (module docstring,
    8.). ``res``: the refinement that started at the tags' pose ``T_tags``; the tags are judged by how far it moved the
    scan from them (``shape_moves_mm``) and how much it overlaps there (``overlap_at_shape``), never by a search from the
    shapes alone (a part that fits about as well turned round would overrule right tags: ENGINE_PLAN X19). ``tag``:
    ``ids``, ``rms_mm``, ``sigma_mm``, ``dst_corners`` and, from :func:`ohs.align.tags.align_with_tags`, ``off``: the
    alignment without the hold, returned (its pose and numbers unchanged) whenever the tags are not held."""
    from dataclasses import replace as _replace  # noqa: PLC0415

    a, b = src.part, dst.part
    base = tag.get("off") if tag.get("off") is not None else res
    ids = list(tag.get("ids") or [])
    rms = float(tag.get("rms_mm", float("nan")))
    sigma = float(tag.get("sigma_mm", 0.0))
    moves = (_apart_mm(a.fine.pts, T_tags, res.T) if a is not None and a.n and np.all(np.isfinite(res.T))
             else float("nan"))
    info = {"held_by_tags": False, "tag_rms_mm": round(rms, 4) if np.isfinite(rms) else None, "tags_used": ids,
            "tag_pose_sigma_mm": round(sigma, 4), "shape_moves_mm": round(moves, 3) if np.isfinite(moves) else None,
            "overruled": None, "overlap_at_shape": round(float(res.overlap), 4), "not_held": None}

    def not_held(sentence: str) -> PairAlignment:
        out = _replace(base, T=base.T.copy(), tag_hold=info)
        out.verdict = f"{base.verdict} {sentence}" if sentence else base.verdict
        return out

    if a is None or b is None or a.n == 0:
        return not_held("")
    corners = tag.get("dst_corners")
    if not res.same_setup and dst.support is not None and corners is not None and len(corners):
        # tags on the table say where the table is: when the part was moved between the scans they cannot place it
        n, d = dst.support
        if float(np.max(np.abs(np.asarray(corners, dtype=np.float64).reshape(-1, 3) @ n + d))) <= TABLE_TAG_MM:
            info["not_held"] = "the tags lie on the table and the part was moved between the scans"
            return not_held("Not held by the tags: the tags lie on the table and the part was moved between the scans, "
                            "so they say where the table is, not the part.")
    if len(ids) < p.hold_min_tags or not rms <= p.hold_max_rms_mm:
        why = (f"Only {len(ids)} tag{'s were' if len(ids) != 1 else ' was'} seen by both scans, too few to hold the position"
               if len(ids) < p.hold_min_tags else
               f"The tags both scans saw agree only within {rms:.2f} mm, too loosely to hold the position")
        info["not_held"] = why[0].lower() + why[1:]
        return not_held(f"{why}; the shapes refined it, starting at the tags.")
    limit = max(float(p.overrule_mm), float(p.overrule_sigmas) * sigma)
    if np.isfinite(moves) and moves > limit:
        info["overruled"] = (f"the shapes, starting at the tags, moved the scan {moves:.1f} mm from where the tags put it "
                             f"(more than {limit:.1f} mm)")
        return not_held(overruled_sentence(moves, limit))
    s = _score(a, b, T_tags, p.match_mm)
    if not s[1] >= p.min_overlap:  # the tags put the scans where they hardly meet: nothing to check them with
        info["not_held"] = f"at the tags' position the two scans overlap too little ({100 * s[1]:.0f} %) to check it"
        return not_held(f"At the tags' position the two scans overlap too little ({100 * s[1]:.0f} %) to check it; the "
                        "shapes refined it, starting at the tags.")
    out = PairAlignment(T=T_tags.copy(), start="tags", same_setup=res.same_setup, candidates=res.candidates, agree=res.agree,
                        turned=res.turned, reached=res.reached, ms=res.ms, poses=res.poses)
    _, out.overlap, out.rmse_mm, out.fit_mm, out.n_matched = s
    out.dof = _dof(a, b, T_tags, p.match_mm, p.weak_rel)
    out.accepted = out.sure = True
    info["held_by_tags"] = True
    move = "" if not np.isfinite(moves) else f"; the shapes, starting at the tags, would move it {moves:.1f} mm"
    out.verdict = (f"Aligned from the {len(ids)} tags both scans saw (their corners agree within {rms:.2f} mm). The scans "
                   f"share little of the part ({100 * out.overlap:.0f} %), so the tags decide the position{move}.")
    out.little_shared = True
    out.caution = (f"The scans share little, but the tags hold their position (to about {sigma:.1f} mm, one standard "
                   "deviation). A wall seen from both sides can still come out a little too thick or too thin.")
    out.tag_hold = info
    log.info("held the tag pose: %d tags, %.2f mm RMS, the shapes would move it %.2f mm", len(ids), rms,
             moves if np.isfinite(moves) else -1.0)
    return out


def overruled_sentence(moves_mm: float, limit_mm: float) -> str:
    """What the verdict adds when the tags are not held because the refinement from them moved the scan too far
    (module docstring, 8.): the position is the one without the hold, which started at the tags."""
    return (f"The tags did not hold this position: the shapes, starting at the tags, moved the scan {moves_mm:.1f} mm "
            f"from where the tags put it (more than {limit_mm:.1f} mm). A tag may have moved, or the part was moved with "
            "its table: check the tags.")


def _align_pair(src: ScanCloud, dst: ScanCloud, p: AlignParams, *, init: np.ndarray | None = None,
                same_setup: bool = False, init_from: str = "given", place: dict | None = None) -> PairAlignment:
    """:func:`align_pair` without the tag hold (as before it, bit for bit); ``place``: module docstring, 9."""
    t0 = time.perf_counter()
    if init_from not in ("given", "tags"):
        raise ValueError(f"init_from must be 'given' or 'tags', got {init_from!r}")
    out = PairAlignment(T=np.eye(4) if init is None else np.asarray(init, dtype=np.float64).reshape(4, 4).copy(),
                        start="features" if init is None else init_from, same_setup=bool(same_setup))

    given = {"given": "your points", "tags": "the tags"}.get(out.start, "")

    def done(reason: str | None = None, doubt: str | None = None) -> PairAlignment:
        out.reason = reason
        out.accepted = out.sure = reason is None
        out.doubt = doubt
        out.ms = round(1e3 * (time.perf_counter() - t0), 1)
        by_place = out.place is not None and out.place["decided"]
        if by_place and reason is not None:
            # a later check refused the pose the place chose: the place decided nothing that stands (module docstring, 9.)
            out.place = {**out.place, "decided": False, "why": "not_accepted", "words": None}
            by_place = False
        if reason is None:
            sure = (f"{out.agree} of {out.candidates} starting guesses agree" if out.start == "features" and not by_place
                    # chosen by the place, the pose can be one the first guesses missed (turned starts found it): what
                    # counts is how many starts reached it (at least two, or it is refused)
                    else f"{out.reached} of the {out.candidates + out.turned} starts reached this position" if by_place
                    else "from the tags both scans saw" if out.start == "tags" else "from the start you gave")
            loose = "" if out.dof >= 6 else f" The overlap leaves {6 - out.dof} direction(s) of motion loose."
            out.verdict = (f"Aligned: {100 * out.overlap:.0f} % of the smaller scan's part lies within {p.match_mm:g} mm "
                           f"of the other scan, typically {out.rmse_mm:.2f} mm; {sure}.{loose}")
            if out.start != "features" and len(out.poses) > 1 and out.poses[1]["pick"] >= p.rival_share * out.poses[0]["pick"]:
                out.verdict += f" The shapes alone fit about as well another way: {given} decided."
            out.little_shared = bool(out.overlap < p.caution_overlap)
            out.caution = little_shared_caution(out.overlap, p.match_mm) if out.little_shared else None
        else:
            out.verdict = f"Not aligned: {reason}."
        if out.place is not None and out.place.get("words") and (by_place or doubt in ("turned", "rival")):
            # the place decided an accepted pose, or it did not settle the doubt: said either way (module docstring, 9.)
            out.verdict += " " + out.place["words"]
        return out

    a, b = src.part, dst.part
    if a is None or b is None or min(a.n, b.n) < p.min_part_points:
        return done("one of the scans shows too little of the part besides its support "
                    f"({0 if a is None else a.n} and {0 if b is None else b.n} points; at least {p.min_part_points} each)",
                    "part")
    sp = pg.StraightenParams(fpfh_radius_mm=float(p.fpfh_radius_mm), fgr_max_corr_mm=float(p.feature_dist_mm))
    for c in (a, b):  # the features are kept on the cloud: made again when the radius is another
        if getattr(c, "fpfh_radius_mm", None) != float(p.fpfh_radius_mm):
            c.feat, c.fpfh_radius_mm = None, float(p.fpfh_radius_mm)
    starts = [out.T.copy()] if init is not None else _first_guesses(a, b, sp, p)
    if not starts:
        return done("no starting guess could be made from the shapes", "guess")
    # from the shape's guesses ICP is free in every direction: nothing of a feature guess is worth
    # keeping, nor of points picked by hand (a few millimetres and degrees off); a start from the
    # tags is better than the shape along the directions the surfaces pin weakly, and kept there
    keep = init is not None and init_from == "tags"
    rel = float(p.start_weak_rel) if keep else 1e-9
    kind = "guess" if init is None else out.start
    cands: list[tuple[np.ndarray, tuple, str]] = []
    for T0 in starts:
        T = pg._icp(a, b, T0, p.icp_part, rel, p.robust_min_mm)
        if np.all(np.isfinite(T)):
            cands.append((T, _score(a, b, T, p.match_mm), kind))
    if not cands:
        return done("the refinement failed from every starting guess", "guess")
    out.candidates = len(cands)
    Pa = a.fine.pts[:: max(1, len(a.fine.pts) // 3000)]  # enough to tell poses apart
    if init is None:
        chosen = max(cands, key=lambda c: _rank(c[1]))
    else:
        chosen = cands[0]
        if chosen[1][1] < p.min_overlap:  # the start fits badly: what do the shapes alone say?
            for T0 in _first_guesses(a, b, sp, p):
                T = pg._icp(a, b, T0, p.icp_part, 1e-9, p.robust_min_mm)
                if np.all(np.isfinite(T)):
                    cands.append((T, _score(a, b, T, p.match_mm), "guess"))
    # the chosen pose tried again turned round: a wrong pose that scores well is most often the
    # right one turned half round (or a quarter, about the thinnest direction), and the first
    # guesses can all fall into it together
    T_before_turns = chosen[0]
    if p.turn_starts and (chosen[1][0] > 0 or init is not None):
        for T0 in _turned_starts(a, b, chosen[0]):
            T = pg._icp(a, b, T0, p.icp_part, 1e-9, p.robust_min_mm)
            if np.all(np.isfinite(T)):
                cands.append((T, _score(a, b, T, p.match_mm), "turned"))
                out.turned += 1
        if init is None:
            chosen = max(cands, key=lambda c: _rank(c[1]))
    groups = _group(cands, Pa, p.agree_mm, chosen[0])
    decided = False
    if place is not None and init is None:  # module docstring, 9.: never for a start that was given
        out.place = _place_decision(groups, p, place, same_setup, Pa)
        if out.place is not None and out.place["decided"]:
            decided = True
            k = int(out.place["group"])
            if k != 0:  # another of the poses it found: that one is the chosen pose now, with its own group first
                chosen = cands[groups[k]["members"][0]]  # the group's best-ranked member: the group's pose
                groups = _group(cands, Pa, p.agree_mm, chosen[0])
    T, best = chosen[0], chosen[1]
    first = groups[0]  # the chosen pose's group
    out.agree = sum(1 for k in first["members"] if cands[k][2] != "turned")
    # starts that reached the chosen pose independently: a turned start that came back to the pose it
    # was turned from says nothing new; turned starts that found a better pose elsewhere do
    found_by_turning = _apart_mm(Pa, T_before_turns, chosen[0]) > p.agree_mm
    out.reached = len(first["members"]) if found_by_turning else out.agree
    apart = [_apart_mm(Pa, c[0], T) for c in cands]
    out.spread_mm = round(max((d for d in apart if d <= p.rival_mm), default=0.0), 3)
    out.poses = [_pose_row(g, cands, Pa, T, k == 0, out.start) for k, g in enumerate(groups[:MAX_POSES])]
    out.T = T
    _, out.overlap, out.rmse_mm, out.fit_mm, out.n_matched = best
    other = groups[1] if len(groups) > 1 else None
    if out.start == "given" and other is not None and other["score"][0] * p.points_rival_share > best[0]:
        # points picked by hand are checked against the shapes: they decide between poses that fit
        # alike and are not overruled, but a pose that fits clearly better says the points are off.
        # (Not the tags: measured, they hold a sphere where it is, and a sphere turned round always
        # overlaps more of itself somewhere.)
        return done(f"not sure: {given} put the scan where the shapes fit "
                    + (f"{100 * best[0] / other['score'][0]:.0f} % as well as at another pose"
                       if best[0] > 0 else "nowhere, but they fit at another pose")
                    + f" {other['apart']:.0f} mm away: check {given} (two may be swapped), or choose that pose", "points")
    if best[0] <= 0:
        out.poses = []
        return done("the two scans do not overlap at any of the starting guesses", "overlap")
    if same_setup and src.support is not None and dst.support is not None:
        pivot = a.fine.pts.mean(axis=0) @ T[:3, :3].T + T[:3, 3]
        T2, turn, shift = _onto_support(T, src.support, dst.support, pivot)
        if turn <= p.support_max_deg and abs(shift) <= p.support_max_mm:
            T2 = _in_plane_icp(a, b, T2, src.support[0], p.in_plane, p.robust_min_mm,
                               weak_rel=float(p.start_weak_rel) if keep else None)
            s2 = _score(a, b, T2, p.match_mm)
            if np.all(np.isfinite(T2)) and s2[0] >= 0.9 * best[0]:  # the part still fits: keep what the support added
                out.T, out.used_support = T2, True
                _, out.overlap, out.rmse_mm, out.fit_mm, out.n_matched = s2
                out.poses[0]["T"] = np.asarray(T2).tolist()
        else:
            log.info("same setup asked for, but the two supports are %.1f deg and %.1f mm apart after the part's fit: "
                     "left out", turn, shift)
    use_all = out.used_support
    out.dof = _dof(src.both if use_all else a, dst.both if use_all else b, out.T, p.match_mm, p.weak_rel)
    if out.overlap < p.min_overlap:
        return done(f"too little of the two scans overlaps ({100 * out.overlap:.0f} % of the smaller scan's part within "
                    f"{p.match_mm:g} mm; at least {100 * p.min_overlap:.0f} %)", "overlap")
    if not out.fit_mm <= p.max_fit_mm:
        return done(f"the overlapping surfaces do not match closely (the residuals spread over {out.fit_mm:.2f} mm; "
                    f"at most {p.max_fit_mm:g} mm)", "fit")
    if out.start != "features":
        moved = _apart_mm(Pa, starts[0], chosen[0])  # a refinement that pulled the scan far from the start
        if moved > p.rival_mm:
            return done(f"not sure: the shapes pulled the scan {moved:.0f} mm from where {given} put it: check {given}",
                        "points")
    else:
        if other is not None and other["score"][0] >= p.rival_share * best[0] and not decided:
            turned = all(cands[k][2] == "turned" for k in other["members"])
            what = ("it fits about as well turned round" if turned else
                    "the part fits in more than one position about equally well")
            return done(f"not sure which way it goes: {what} ({100 * other['score'][0] / best[0]:.0f} % as well, "
                        f"{other['apart']:.0f} mm away; a symmetric shape, a repeated feature, or a surface that can slide "
                        "on itself): pick three or more matching points on both scans, or choose one of the poses",
                        "turned" if turned else "rival")
        if out.reached < 2:
            return done(f"not sure: only one of the {out.candidates + out.turned} starts led to this pose, which is too "
                        "little to trust it: pick three or more matching points on both scans, or scan with more overlap",
                        "one_guess")
    log.info("aligned a pair: overlap %.0f %%, %.2f mm RMS, %d of %d guesses agree (%d starts in all), %d directions "
             "pinned (%s)", 100 * out.overlap, out.rmse_mm, out.agree, out.candidates, out.reached, out.dof,
             "with the support" if out.used_support else "part only")
    return done()


MAX_POSES = 4  # poses kept in the result for the person to look at


def _first_guesses(a: Any, b: Any, sp: Any, p: AlignParams) -> list[np.ndarray]:
    """First guesses from the shape: FPFH features matched by FGR and by RANSAC with ``ransac_seeds`` seeds."""
    o3d = pg._open3d()
    out = []
    for method, seed in [("fgr", 0)] + [("ransac", k) for k in range(int(p.ransac_seeds))]:
        if hasattr(o3d.utility, "random"):
            o3d.utility.random.seed(int(seed))  # the same guesses on every run, as far as Open3D allows
        Tg = pg.global_match(a, b, sp, method, seed)
        if Tg is not None:
            out.append(Tg)
    return out


def _rank(s: tuple) -> tuple:
    """How a refined pose is ranked: by the share of matching surface, then by a tight fit."""
    return s[0], -s[3] if np.isfinite(s[3]) else -np.inf


def _turned_starts(a: Any, b: Any, T: np.ndarray) -> list[np.ndarray]:
    """``T`` turned half round about each principal axis of the source's part (through its centre,
    in its own world) and of the target's part (in the target's world), and a quarter round both
    ways about the source's thinnest direction. These are the poses a part that looks alike from
    two sides fits in, whatever the part: its axes are where its shape is balanced."""
    from ohs.geometry import make_se3, so3_exp  # noqa: PLC0415

    def axes(P):
        m = P.mean(axis=0)
        _, U = np.linalg.eigh((P - m).T @ (P - m))  # columns: smallest spread first
        return m, U

    out = []
    m, U = axes(a.fine.pts)
    for k in range(3):
        R = so3_exp(math.pi * U[:, k])
        out.append(T @ make_se3(R, m - R @ m))
    for ang in (0.5 * math.pi, -0.5 * math.pi):
        R = so3_exp(ang * U[:, 0])
        out.append(T @ make_se3(R, m - R @ m))
    m2, U2 = axes(b.fine.pts)
    c = T[:3, :3] @ m + T[:3, 3]  # the source's centre where T puts it
    for k in range(3):
        R = so3_exp(math.pi * U2[:, k])
        out.append(make_se3(R, c - R @ c) @ T)
    del m2
    return out


def _group(cands: list, P: np.ndarray, agree_mm: float, T_first: np.ndarray) -> list[dict]:
    """The refined poses gathered into distinct poses (within ``agree_mm`` RMS over ``P`` of each
    other's best), the one at ``T_first`` first, the others by their score."""
    order = sorted(range(len(cands)), key=lambda k: _rank(cands[k][1]), reverse=True)
    groups: list[dict] = [{"T": T_first, "score": None, "members": [], "apart": 0.0}]
    for k in order:
        T, s, _ = cands[k]
        for g in groups:
            if _apart_mm(P, T, g["T"]) <= agree_mm:
                g["members"].append(k)
                if g["score"] is None:
                    g["score"] = s
                break
        else:
            groups.append({"T": T, "score": s, "members": [k], "apart": _apart_mm(P, T, T_first)})
    first, rest = groups[0], sorted(groups[1:], key=lambda g: _rank(g["score"]), reverse=True)
    return [first] + rest


def place_miss(T: np.ndarray, cams: np.ndarray, camera_mm: Any, look_dir: Any, distance_mm: float) -> tuple[float, float, float]:
    """How far the source's cameras ``cams`` ((n, 4, 4) ``T_wc`` in the source's world), put into the target's world
    by ``T``, were from an asked camera (centre ``camera_mm``, viewing direction ``look_dir``, at ``distance_mm`` from
    what it looks at): the medians over the frames of the miss (distance + ``distance_mm`` x angle in radians, mm), of
    the distance (mm) and of the angle (degrees) (module docstring, 9.)."""
    R, t = np.asarray(T, dtype=np.float64)[:3, :3], np.asarray(T, dtype=np.float64)[:3, 3]
    C = np.asarray(cams, dtype=np.float64).reshape(-1, 4, 4)
    c = C[:, :3, 3] @ R.T + t
    z = C[:, :3, 2] @ R.T
    look = np.asarray(look_dir, dtype=np.float64)
    look = look / np.linalg.norm(look)
    z = z / np.linalg.norm(z, axis=1, keepdims=True)
    mm = np.linalg.norm(c - np.asarray(camera_mm, dtype=np.float64), axis=1)
    ang = np.arccos(np.clip(z @ look, -1.0, 1.0))
    return (float(np.median(mm + float(distance_mm) * ang)), float(np.median(mm)), float(np.degrees(np.median(ang))))


_PLACE_NOT = "The place the app asked the pass to be scanned from did not settle it: "


def _place_decision(groups: list[dict], p: AlignParams, place: dict, same_setup: bool, P: np.ndarray) -> dict | None:
    """The asked place weighed against the poses that fit about as well as the best (module docstring, 9.):
    ``None`` when there is no such other pose or no asked pose (nothing changes), else ``{"decided", "group"`` (the
    index in ``groups`` of the pose it chose, or None), ``"area"`` (the asked area's index, or None), ``"why"`` (when
    not: ``stale``, ``areas``, ``moved``, ``frames``, ``unknown``, ``none``, ``several``, ``near``; ``not_accepted``
    when a later check refused the pose it chose), ``"words"`` (the sentence for the verdict), ``"poses"`` (per close
    pose: ``group``, ``share`` of the best's score, ``apart_mm``, the median ``miss_mm``, ``camera_mm``, ``view_deg``,
    ``distance_mm`` of the asked place it is nearest, ``agrees``)}``. ``place["stale"]``: the first scan's mesh changed
    since the place was worked out (its world may have moved): the place is not used."""
    best = groups[0]["score"]
    if best is None or not best[0] > 0:
        return None
    close = [i for i, g in enumerate(groups) if i == 0 or (g["score"] is not None and g["score"][0] >= p.rival_share * best[0])]
    asked = []
    for q in place.get("poses") or []:
        try:
            cam, look, d = (np.asarray(q["camera_mm"], dtype=np.float64), np.asarray(q["look_dir"], dtype=np.float64),
                            float(q["distance_mm"]))
        except (KeyError, TypeError, ValueError):
            continue
        if cam.shape == (3,) and look.shape == (3,) and np.all(np.isfinite(cam)) and np.all(np.isfinite(look))                 and np.linalg.norm(look) > 1e-9 and math.isfinite(d) and d > 0:
            area = q.get("area")
            asked.append((cam, look, d, int(area) if isinstance(area, (int, np.integer)) and not isinstance(area, bool) else None))
    if len(close) < 2 or not asked:
        return None
    areas = {a for _, _, _, a in asked}
    info: dict[str, Any] = {"decided": False, "group": None, "area": None, "why": None, "words": None, "poses": []}

    def refused(why: str, words: str) -> dict:
        info.update(why=why, words=f"{_PLACE_NOT}{words}.")
        return info

    if place.get("stale"):
        return refused("stale", "the first scan's mesh was changed after the place was worked out, so the place may have "
                                "moved with it")
    if len(areas) > 1 or (None in areas and len(asked) > 1):
        # places for several areas: a wrong position can agree with another area's place by chance
        return refused("areas", "places for more than one area were asked for, so it is not known which one the pass "
                                "was scanned from")
    info["area"] = next(iter(areas))
    if not same_setup:
        return refused("moved", "the part was moved since the first scan, so that place no longer says where the pass was")
    cams = np.asarray(place.get("cams") if place.get("cams") is not None else np.zeros((0, 4, 4)), dtype=np.float64)
    cams = cams.reshape(-1, 4, 4)
    cams = cams[np.all(np.isfinite(cams.reshape(len(cams), -1)), axis=1)]
    if len(cams) < p.place_min_frames:
        return refused("frames", f"only {len(cams)} of the pass's frames have a position (at least {p.place_min_frames})")
    miss = {i: [place_miss(groups[i]["T"], cams, cam, look, d) for cam, look, d, _ in asked] for i in close}
    if not all(math.isfinite(x) for i in close for row in miss[i] for x in row):
        return refused("unknown", "where the pass was could not be worked out in every position that fits")
    for i in close:
        q = min(range(len(asked)), key=lambda k: miss[i][k][0] / asked[k][2])
        m, mm, deg = miss[i][q]
        info["poses"].append({"group": i, "share": round(float(groups[i]["score"][0] / best[0]), 4),
                              "apart_mm": round(float(groups[i]["apart"]), 1), "miss_mm": round(m, 1),
                              "camera_mm": round(mm, 1), "view_deg": round(deg, 1), "distance_mm": round(asked[q][2], 1),
                              "agrees": bool(m <= p.place_agree_share * asked[q][2])})
    agree = [r["group"] for r in info["poses"] if r["agrees"]]
    if not agree:
        return refused("none", "the pass was not scanned from about there in any of the positions that fit")
    if len(agree) > 1:
        return refused("several", "it was scanned from about there in more than one of the positions that fit")
    k = agree[0]
    mk = min(m for m, _, _ in miss[k])
    for j in close:
        # far: a finite miss at or beyond the limit, and nothing else (a miss that is not a number is never far)
        if j != k and not all(math.isfinite(miss[j][q][0])
                              and miss[j][q][0] >= max(p.place_far_share * asked[q][2], p.place_far_ratio * mk)
                              for q in range(len(asked))):
            return refused("near", "it was scanned from about there in one position, but not clearly from elsewhere in "
                                   "another that fits about as well")
    rows = {r["group"]: r for r in info["poses"]}
    j = max((g for g in close if g != k), key=lambda g: groups[g]["score"][0])  # the other pose that fits best
    sk, sj = float(groups[k]["score"][0]), float(groups[j]["score"][0])
    apart = _apart_mm(P, groups[j]["T"], groups[k]["T"])
    how = (f"{100.0 * sj / sk:.0f} % as well as this one, {apart:.0f} mm away" if sk >= sj else
           f"slightly better there: this one fits {100.0 * sk / sj:.0f} % as well, {apart:.0f} mm away")
    which = "" if info["area"] is None else f" (for area {info['area'] + 1})"
    info.update(decided=True, group=k, words=(
        f"The shapes alone fit about as well another way ({how}), so the place the app asked the pass to be scanned "
        f"from{which} decided: in this position the pass was scanned from about there (typically "
        f"{rows[k]['camera_mm']:.0f} mm and {rows[k]['view_deg']:.0f}° from it), in the other {rows[j]['camera_mm']:.0f} mm "
        f"and {rows[j]['view_deg']:.0f}° away. If you scanned the pass from somewhere else, this position is wrong: "
        "align it on the Align page with matching points."))
    return info


def _pose_row(g: dict, cands: list, P: np.ndarray, T_first: np.ndarray, chosen: bool, start: str) -> dict:
    """One pose for the result (module docstring, 5.)."""
    s = g["score"]
    kinds = {cands[k][2] for k in g["members"]}
    how = {"guess": "the first guesses", "turned": "turned round", "given": "your points", "tags": "the tags"}
    return {"T": np.asarray(g["T"]).tolist(), "chosen": bool(chosen), "pick": round(float(s[0]), 4),
            "overlap": round(float(s[1]), 4), "rmse_mm": None if not np.isfinite(s[2]) else round(float(s[2]), 3),
            "fit_mm": None if not np.isfinite(s[3]) else round(float(s[3]), 3), "reached": len(g["members"]),
            "from": [how[k] for k in ("given", "tags", "guess", "turned") if k in kinds],
            "apart_mm": round(float(g["apart"]), 2)}
