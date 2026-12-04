"""Positioning on round reflective targets in the frame pass (ENGINE_PLAN X23, task 4; ``PipelineParams(mode="dots")``).

A recording whose frames come in turn (:mod:`ohs.app.process`, "Frames in turn") with retro-reflective targets on or
round the part and the ring lights round the lenses switched with the line lasers: the targets show in the *laser*
frames, without the projector's dots (``VALIDATION.md``, "Round reflective targets", tasks 1b to 3). Here the roles of
today's pass are turned round:

1. **The laser frames are positioned on the targets** (:func:`position_laser_frames`): in time order, each by
   :class:`ohs.track.dot_targets.DotTracker` on its rectified pair, given the frame's own laser points so that a target
   with a laser line along its edge is distrusted; then one joint solve (:meth:`DotTracker.solve`) of the keyframes and
   the targets, every frame placed again on the solved map. A frame the tracker refuses carries no pose, with the
   tracker's reason (``no_targets``, ``not_initialized``, ``not_enough_targets``, ``targets_in_a_line``,
   ``not_enough_evidence``, ``ambiguous``, a pose's own refusals). *A layout that repeats exactly* (x23g; a printed
   sheet, a ruled grid, a ring: ``dot_targets`` docstring 2): a frame whose placing leans on the pattern and that the
   targets off the pattern do not place the same is refused (``repeating_layout``), counted in
   ``laser_frames["repeating_layout"]`` (exactly those) and warned of in plain words; a search cut short by its bound on
   the work per frame is refused too (``search_limit``), counted and warned of. **A pose marked ``ambiguous_resolved``** (two
   placings fit as well and the prediction chose: physically indistinguishable, ``dot_targets`` docstring) is low
   trust: it carries no pose either (reason ``ambiguous_resolved``), and it is taken out of the joint solve. Targets
   marked moved, merged duplicates, weak targets and the solve's warnings are counted and reported.
   *After the solve* a frame carries the solved pose (in the solve) or its pose placed again on the solved map; one
   the solve could not place again (too few views of active targets, or a refit that failed) is left out
   (``not_re_placed``): its pose from before the solve is not in the solved map to the same trust. *A solve that did
   not run or failed* leaves every frame at the tracker's own pose, said in the log and in ``report["warnings"]``.
   *An exception inside the tracker* on one frame leaves that frame out (``tracker_error``, its text in the log and
   the warnings); since the map may then hold part of that frame's update, the tracker is not trusted from there on:
   the laser frames after it carry no pose (``after_tracker_error``); the frames before it are solved and kept.
1b. **The second pass over the refused laser frames** (:func:`_recover`; ``recover``, on): the tracker's map grows only
   from positioned frames and in time order, so frames before it began (``not_initialized``) and a stretch it lost stay
   refused although the finished map may hold their targets. When the first pass refused frames with a reason in
   :data:`RETRY` (and the tracker did not fail and the joint solve ran): (a) *walks* into every stretch of refused
   frames from the positioned frames on either side, each frame from the nearer side, by the same tracker (the same
   matching, evidence, pose and map growth, :meth:`DotTracker.track_detections_from`) with the first pass's own
   prediction: one step past the last frame positioned on that side, at the rate between it and the frame beside it
   when that one is positioned too, never more (so the prediction waives the search's evidence only as in the first
   pass); a side gives up after :data:`WALK_MAX_MISSES` frames in a row it cannot position. (b) *Map segments*, **off
   by default** (``segments``): a stretch still refused (:data:`SEGMENT_MIN_FRAMES` or more) is tracked by a tracker of
   its own; its map is matched to the scan's map by the search with its evidence and no prediction
   (:meth:`DotTracker.join_match`; refused on a regular layout, and with fewer than :data:`SEGMENT_MIN_SHARED` shared
   targets), and the join is verified on a copy by a joint solve with and without it (:data:`JOIN_CHI2_FACTOR`,
   :data:`JOIN_CHI2_ADD`, :data:`JOIN_OUTLIER_ADD`, every frame of it placed). *Not validated*, hence off: no segment
   was ever joined on a rendered recording; the verification does not see a join a fraction of a mm off (the review:
   4 shared targets 9 mm from a line, the join 0.32 mm and 0.08 degree wrong, passed); its checks are not guarded by
   tests that fail when they are removed. A segment not joined leaves its frames without a pose
   (``segment_not_joined``, its cause in the warning). Walks (and segments) repeat while anything is positioned; then
   one joint solve of all frames (the first one's result kept in ``solve_first``). *Any failure* in the second pass
   gives the first pass's result back exactly (poses, reasons, map, solve: a copy is taken before it), said in a
   warning and in ``second_pass["failed"]``. A frame the second pass positions is booked in ``recovered`` ("walk" or "segment") and counted in
   ``report["dot_targets"]["laser_frames"]["second_pass"]``, with each segment (where, how many frames, joined or why
   not); with ground truth its pose errors are given apart from the first pass's frames'. A recording whose first
   pass refused nothing it may retry is not touched (its poses to the last digit as without the second pass).
1c. **A pose too uncertain for the work carries no pose** (both passes, after the joint solve): how sure a frame's
   pose is where the work is (:func:`ohs.track.dot_targets.view_sigma_mm`: the largest 1 sigma of points
   ``view_depth_mm`` in front of the camera at the centre and the corners of the view), the larger of the tracker's
   covariance and the joint solve's (the solve's alone is not honest when a target among few moved: the review's case,
   0.5 mm off at 0.02 mm sigma), above ``DotParams.max_view_sigma_mm`` gives the reason ``pose_too_uncertain``
   (counted, in the stretches and a warning). Frames on exactly three targets cannot check themselves (no redundancy
   for a moved one among them): counted in ``laser_frames["on_three_targets"]``.
2. **The dot frames are placed between the positioned laser frames** (:func:`place_dot_frames`) with the placing code
   of today's pass (:func:`ohs.track.pose_between.place_laser_frames`, the roles swapped: cubic through four where they
   follow one another evenly, else straight between two). Only positioned laser frames are given to it, so a refused
   laser frame is a hole in the list and its gap rule decides: a dot frame whose two laser frames are more than
   ``GAP_FACTOR`` (2.5) usual gaps apart is left out ("gap": one refused laser frame between is still bridged, two
   are not), as is one with no positioned laser frame on one side ("at_the_ends") or a cut between ("cut").
3. The pass then fuses the dense depth of the placed dot frames at those poses (the path that fuses at given poses),
   and each positioned laser frame's laser points at its own pose (:class:`ohs.app.in_turn.LaserFrames`, ``own``).

Nothing is left out in silence: every refused laser frame and every dot frame left out is counted with its reason,
and each stretch of laser frames in a row without a pose is listed (from which frame to which), in
``report["dot_targets"]``; the views of targets not taken in the laser frames (partly hidden, a line brighter than the
film on the dot, a ring lit with no laser line to explain it) are counted by cause in ``targets["views_not_taken"]``.
Each dot frame left out also has its cause (:data:`DOT_CAUSES`); the report's ``warnings`` speak of those lost
because a laser frame beside them has no pose (not of the unavoidable first or last dot frame, a cut, or a gap the
recording itself has); the app warns, it does not stop. ``dot_targets.json`` in the result folder holds the solved
target map.

A recording without frame kinds is refused (:data:`NEEDS_IN_TURN`): this first version reads the targets in laser
frames only.
"""
from __future__ import annotations

import copy
import logging
import math
from collections import Counter
from dataclasses import asdict
from typing import Any, Iterable, Sequence

import numpy as np

from ohs.track.dot_targets import NOT_TAKEN, DotParams, DotTracker, view_sigma_mm
from ohs.track.pose_between import PlacingParams, Placed, place_laser_frames
from ohs.vision.targets import TargetParams

__all__ = ["NEEDS_IN_TURN", "DOT_LEFT_OUT", "DOT_CAUSES", "DotPositions", "position_laser_frames", "place_dot_frames",
           "dot_report", "target_map_json", "laser_uv"]

log = logging.getLogger(__name__)

#: the sentence of the refusal of a recording without frames in turn
NEEDS_IN_TURN = ("positioning on targets (mode \"dots\") reads the targets in the laser frames of a recording whose "
                 "frames come in turn (dot frames and laser frames, with the ring lights switched with the lasers); "
                 "this recording has no such frames: process it in mode \"markerless\" or \"markers\"")
#: why a dot frame is left out (``ohs.track.pose_between.LEFT_OUT_REASONS`` as they read with the roles swapped)
DOT_LEFT_OUT = {
    "at_the_ends": "no positioned laser frame on one side (the scan's ends, or the frames before the targets' map began)",
    "gap": "the positioned laser frames beside it are more than GAP_FACTOR usual gaps apart (refused laser frames between)",
    "cut": "a cut lies between the laser frames beside it",
    "untracked": "a laser frame beside it has no pose",
    "same_time": "a laser frame has the same time as it (a recording fault): it has no time of its own between two",
}


def laser_uv(lines: Any) -> np.ndarray:
    """(N,2) pixel points of a frame's laser lines (:class:`ohs.vision.laser.LaserLines`, both families); empty for
    None."""
    if lines is None:
        return np.zeros((0, 2))
    parts = [np.asarray(a, dtype=np.float64).reshape(-1, 2) for a in (lines.vertical, lines.horizontal) if len(a)]
    return np.vstack(parts) if parts else np.zeros((0, 2))


class DotPositions:
    """What :func:`position_laser_frames` found: per laser frame (recording order) its index, time, pose or None, and
    the reason when None; the tracker (its map), the joint solve's result, counts."""

    def __init__(self) -> None:
        self.index: list[int] = []
        self.t: list[float] = []
        self.T_wc: list[np.ndarray | None] = []
        self.reason: list[str | None] = []
        self.n_targets: list[int] = []
        self.points: dict[int, dict[str, np.ndarray]] = {}  # laser frame index -> its laser points (camera frame)
        self.tracker: DotTracker | None = None
        self.solve: Any = None
        self.solve_error: str | None = None
        self.tracker_error: str | None = None  # the laser frame (and exception) that stopped the tracker, if any
        self.ms: list[float] = []
        self.recovered: dict[int, str] = {}  # row -> how the second pass positioned it ("walk" or "segment")
        self.segments: list[dict] = []  # the second pass's map segments: where, how many frames, joined or why not
        self.solve_first: Any = None  # the first joint solve's result, when the second pass solved again
        self.second_pass_failed: str | None = None  # why the second pass failed (its result then dropped), if it did
        self.view_sigma: dict[int, float] = {}  # row -> how sure its pose is where the work is (view_sigma_mm), mm
        self.views_not_taken: Counter = Counter()  # views of targets the detector did not take, by its gate

    def poses(self) -> dict[int, np.ndarray]:
        """Laser frame index -> ``T_wc`` of the frames that carry a pose."""
        return {i: T for i, T in zip(self.index, self.T_wc) if T is not None}

    def rows(self) -> list[tuple[int, float, bool, np.ndarray]]:
        """``(index, t, True, T_wc)`` of the positioned laser frames, in time order."""
        r = [(i, t, True, T) for i, t, T in zip(self.index, self.t, self.T_wc) if T is not None]
        return sorted(r, key=lambda x: x[1])

    def refused(self) -> dict[int, str]:
        return {i: str(why) for i, T, why in zip(self.index, self.T_wc, self.reason) if T is None}


def position_laser_frames(frames: Iterable[Any], pipe: Any, params: DotParams | None = None,
                          target_params: TargetParams | None = None, recover: bool = True,
                          segments: bool = False) -> DotPositions:
    """Position laser frames (raw :class:`ohs.types.StereoFrame`, in recording order) on the targets (module docstring,
    1). ``pipe``: the :class:`ohs.app.pipeline.FramePipeline` of the pass (its rectifier, ``K``, baseline and laser
    lines: :meth:`FramePipeline.laser_frame` with ``keep_images``). ``recover``: the second pass over the refused
    frames (module docstring, 1b); ``segments``: its map segments (off: not validated, module docstring 1b)."""
    import time  # noqa: PLC0415

    out = DotPositions()
    trk = DotTracker(pipe.K, float(pipe.baseline), params, target_params, image_size=tuple(pipe.image_size))
    out.tracker = trk
    stored: list[int] = []  # for each frame the tracker stored (in its frames list): our row
    dead: list[int] = []  # places in the tracker's frames list of a frame stored by a call that then failed
    inputs: dict[int, tuple] = {}  # our row -> (left, right detections, laser points left, right, t): the second pass
    for frame in frames:
        k = len(out.index)
        if out.tracker_error is not None:  # the tracker failed on an earlier frame: no frame after it is positioned
            out.index.append(int(frame.index))
            out.t.append(float(frame.t_host))
            out.n_targets.append(0)
            out.T_wc.append(None)
            out.reason.append("after_tracker_error")
            continue
        r = pipe.laser_frame(frame, keep_images=True)
        out.points[int(r.index)] = r.laser_points
        out.index.append(int(r.index))
        out.t.append(float(r.t))
        t0 = time.perf_counter()
        n_before = len(trk.frames)
        try:
            lu_l, lu_r = laser_uv(r.lines), laser_uv(r.lines_right)
            trk.last_detections = None
            res = trk.track(r.left_r, r.right_r, float(r.t), lu_l, lu_r)
            out.views_not_taken.update(res.info.get("views_not_taken") or {})
            if (recover and trk.last_detections is not None and not res.ok
                    and str(res.info.get("reason")) in RETRY):  # only what the second pass can use
                inputs[k] = (*trk.last_detections, lu_l, lu_r, float(r.t))
        except Exception as exc:  # noqa: BLE001 - one frame's failure must not cost the scan (module docstring)
            # the map may hold part of this frame's update: the tracker is not trusted from here on
            out.tracker_error = f"{int(r.index)} ({type(exc).__name__}: {exc})"
            log.warning("positioning on targets: the target tracker failed on laser frame %d (%s: %s); that frame and "
                        "every laser frame after it carry no pose", int(r.index), type(exc).__name__, exc)
            dead.extend(range(n_before, len(trk.frames)))
            for j in dead:
                trk.frames[j]["ok"] = False  # never into the joint solve
            out.ms.append(1e3 * (time.perf_counter() - t0))
            out.n_targets.append(0)
            out.T_wc.append(None)
            out.reason.append("tracker_error")
            continue
        out.ms.append(1e3 * (time.perf_counter() - t0))
        out.n_targets.append(int(res.info.get("n_targets", 0)))
        if res.ok:
            stored.append(k)
            if res.info.get("ambiguous_resolved"):
                out.T_wc.append(None)
                out.reason.append("ambiguous_resolved")
            else:
                out.T_wc.append(None)  # filled after the joint solve
                out.reason.append(None)
        else:
            out.T_wc.append(None)
            out.reason.append(str(res.info.get("reason", "unknown")))
    gone = set(dead)
    live = [j for j in range(len(trk.frames)) if j not in gone]
    if len(live) != len(stored):  # the tracker stores exactly its accepted frames (dot_targets._store)
        raise RuntimeError(f"dot targets: {len(live)} stored frames for {len(stored)} accepted")
    slot = {k: live[j] for j, k in enumerate(stored)}  # our row -> its place in the tracker's frames list
    for k, j in slot.items():  # a low-trust pose stays out of the joint solve
        if out.reason[k] == "ambiguous_resolved":
            trk.frames[j]["ok"] = False
    try:
        out.solve = trk.solve()
    except Exception as exc:  # noqa: BLE001 - the tracked poses stand, and the report says why
        out.solve_error = f"{type(exc).__name__}: {exc}"
    inputs = {k: v for k, v in inputs.items() if out.reason[k] in RETRY}  # only what the second pass can use
    retried = sum(1 for why in out.reason if why in RETRY)
    if recover and out.solve is not None and out.tracker_error is None and inputs:
        # the first pass's result as it is: any failure in the second pass gives it back exactly (module docstring, 1b)
        snap = (copy.deepcopy(trk), list(out.reason), dict(slot), list(out.n_targets), out.solve)
        try:
            _recover(out, inputs, slot, params, target_params, segments)
        except Exception as exc:  # noqa: BLE001 - the second pass must never cost the first pass's result
            out.tracker, out.reason, out.n_targets, out.solve = snap[0], snap[1], snap[3], snap[4]
            slot.clear()
            slot.update(snap[2])
            out.recovered, out.segments, out.solve_first = {}, [], None
            out.second_pass_failed = f"{type(exc).__name__}: {exc}"
            log.warning("positioning on targets: the second pass over the refused laser frames failed (%s); the first "
                        "pass's result stands as it was", out.second_pass_failed)
        trk = out.tracker
    if out.solve is None:
        log.warning("positioning on targets: the joint solve did not run (%s); the laser frames keep the tracker's "
                    "own poses, frame by frame", out.solve_error or "fewer than two positioned keyframes")
    p = trk.params
    size = trk.image_size if trk.image_size is not None else (int(2 * trk.K[0, 2] + 1), int(2 * trk.K[1, 2] + 1))
    for k, j in sorted(slot.items()):
        if out.reason[k] is not None:
            continue
        f = trk.frames[j]
        if out.solve is not None and f.get("placed_by_solve") not in ("solved", "refit"):
            # left at its pose from before the solve while the others moved to the solved map: not to the same trust
            out.reason[k] = "not_re_placed"
            continue
        # how sure the pose is where the work is, before and after the joint solve (the larger: module docstring, 1c)
        s = view_sigma_mm(f.get("cov_track"), trk.K, size, p.view_depth_mm, p.view_share)
        if out.solve is not None:
            s = max(s, view_sigma_mm(f.get("cov"), trk.K, size, p.view_depth_mm, p.view_share))
        out.view_sigma[k] = s
        out.n_targets[k] = int(f.get("n_targets", out.n_targets[k]))
        if not s <= p.max_view_sigma_mm:
            out.reason[k] = "pose_too_uncertain"
            continue
        if p.refuse_three_targets and out.n_targets[k] <= 3 and f.get("cov_track") is not None and s > 0.0:
            out.reason[k] = "on_three_targets"  # (not the map's first frame, the world: it has no covariance)
            continue
        out.T_wc[k] = np.asarray(f["T_wc"], dtype=np.float64).copy()
    n_left = sum(1 for why in out.reason if why == "not_re_placed")
    if n_left:
        log.warning("positioning on targets: %d laser frame(s) could not be placed again on the solved map and carry "
                    "no pose", n_left)
    n_unsure = sum(1 for why in out.reason if why == "pose_too_uncertain")
    if n_unsure:
        log.warning("positioning on targets: %d laser frame(s) are placed less surely than %.3f mm where the work is "
                    "and carry no pose", n_unsure, p.max_view_sigma_mm)
    if out.recovered:
        n_now = sum(1 for k in out.recovered if out.T_wc[k] is not None)
        log.info("positioning on targets: the second pass positioned %d of the %d laser frames the first pass refused "
                 "with a reason it tries again (%d by walking, %d in joined map segments)", n_now, retried,
                 sum(1 for k, v in out.recovered.items() if v == "walk" and out.T_wc[k] is not None),
                 sum(1 for k, v in out.recovered.items() if v == "segment" and out.T_wc[k] is not None))
    return out


#: the tracker's refusals the second pass tries again (module docstring, 1b): not a low-trust pose, a frame without
#: targets, or a frame after the tracker failed
RETRY = frozenset({"not_initialized", "no_match", "not_enough_evidence", "not_enough_targets", "targets_in_a_line",
                   "ambiguous", "high_reprojection", "behind_camera", "repeating_layout"})
#: the reason of a laser frame positioned in a map segment of its own that could not be joined to the scan's map
SEGMENT_NOT_JOINED = "segment_not_joined"
#: a segment needs this many laser frames positioned in it before a join is tried
SEGMENT_MIN_FRAMES = 3
#: ... and a join this many targets shared by the segment and the scan's map
SEGMENT_MIN_SHARED = 5
#: a join is verified when the joint solve with the segment fits the observations about as well as without it:
#: the reduced chi-square at most this factor (plus JOIN_CHI2_ADD) of the one without, the share of observations
#: left out as outliers at most JOIN_OUTLIER_ADD more, and every frame of the segment placed by the solve
JOIN_CHI2_FACTOR = 1.2
JOIN_CHI2_ADD = 0.2
JOIN_OUTLIER_ADD = 0.005


def _recover(out: DotPositions, inputs: dict[int, tuple], slot: dict[int, int], params: DotParams | None,
             target_params: TargetParams | None, segments: bool = False, max_rounds: int = 10) -> None:
    """The second pass (module docstring, 1b): walks out from positioned frames (and, with ``segments``, map segments
    of their own joined when verified), again while anything changes; then one joint solve of everything. Updates
    ``out`` (reasons, ``recovered``, ``segments``, ``tracker``, ``solve``) and ``slot`` in place; may raise (the
    caller then gives the first pass's result back)."""
    tried: set[tuple[int, int]] = set()
    changed = True
    rounds = 0
    while changed and rounds < max_rounds:
        rounds += 1
        changed = _walk_all(out, inputs, slot) > 0
        if not segments:
            continue
        for run in _retry_runs(out, inputs):
            key = (run[0], run[-1])
            if key in tried or len(run) < SEGMENT_MIN_FRAMES:
                continue
            tried.add(key)
            if _segment(out, inputs, slot, run, params, target_params):
                changed = True
                break  # the map grew: walk again before the next segment
    if not out.recovered:
        return
    out.solve_first = out.solve
    try:
        out.solve = out.tracker.solve()
        out.solve_error = None
    except Exception as exc:  # noqa: BLE001 - as the first solve: the report says why
        out.solve, out.solve_error = None, f"{type(exc).__name__}: {exc}"


def _good(out: DotPositions, slot: dict[int, int], k: int) -> bool:
    """A laser frame the second pass may walk from: positioned, and placed by the last joint solve (or after it)."""
    if not (0 <= k < len(out.index) and k in slot and out.reason[k] is None):
        return False
    return out.tracker.frames[slot[k]].get("placed_by_solve", "after") in ("solved", "refit", "after")


def _walkable(why: str | None) -> bool:
    return why in RETRY or why == SEGMENT_NOT_JOINED


def _accept(out: DotPositions, slot: dict[int, int], k: int, res: Any, j: int, how: str) -> bool:
    """Book a frame the second pass's tracker accepted (stored at ``j`` in its frames). False for a low-trust pose."""
    slot[k] = j
    out.n_targets[k] = int(res.info.get("n_targets", 0))
    if res.info.get("ambiguous_resolved"):
        out.tracker.frames[j]["ok"] = False
        out.reason[k] = "ambiguous_resolved"
        return False
    out.reason[k] = None
    out.recovered[k] = how
    return True


#: a walk gives up after this many laser frames in a row it could not position. Meanwhile its prediction stays one step
#: past the last frame it positioned, as the first pass's does past a refused frame (which never gives up)
WALK_MAX_MISSES = 3


def _walk_all(out: DotPositions, inputs: dict[int, tuple], slot: dict[int, int]) -> int:
    """Walk into every stretch of refused laser frames from the positioned frames on either side of it, each frame from
    the nearer side, with the first pass's prediction (:meth:`DotTracker.track_detections_from`): the last frame the
    walk positioned on that side moved on one step at the rate between it and the frame beside it, when that frame is
    positioned too (else the last frame's pose itself), never more than one step, whatever the time between; so the
    prediction's waiver of the search's evidence (``match_to_map``: a pose within ``predict_gate_mm`` of the prediction)
    is had under the first pass's conditions. A side gives up after :data:`WALK_MAX_MISSES` frames in a row it could not
    position. Returns how many were positioned."""
    trk = out.tracker
    n = len(out.index)
    got = 0
    runs: list[list[int]] = []
    cur: list[int] = []
    for k in range(n):
        if _walkable(out.reason[k]) and k in inputs:
            cur.append(k)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    for run in runs:
        lo, hi = run[0] - 1, run[-1] + 1
        front = {1: lo if _good(out, slot, lo) else None, -1: hi if _good(out, slot, hi) else None}
        beside = {1: lo - 1 if front[1] is not None and _good(out, slot, lo - 1) else None,
                  -1: hi + 1 if front[-1] is not None and _good(out, slot, hi + 1) else None}
        misses = {1: 0, -1: 0}
        todo = list(run)
        while todo:
            sides = [(todo[0] - front[1], 1)] if front[1] is not None and misses[1] < WALK_MAX_MISSES else []
            if front[-1] is not None and misses[-1] < WALK_MAX_MISSES:
                sides.append((front[-1] - todo[-1], -1))
            if not sides:
                break
            _, step = min(sides)
            k = todo.pop(0) if step == 1 else todo.pop()
            dl, dr, ll, lr, t = inputs[k]
            a1, a2 = front[step], beside[step]
            T1 = trk.frames[slot[a1]]["T_wc"]
            T2 = trk.frames[slot[a2]]["T_wc"] if a2 is not None else None
            n0 = len(trk.frames)
            res = trk.track_detections_from(dl, dr, T1, T2, t, ll, lr)
            if res.ok and len(trk.frames) != n0 + 1:
                raise RuntimeError("dot targets: an accepted frame was not stored")
            if not res.ok or not _accept(out, slot, k, res, n0, "walk"):
                if not res.ok:
                    out.reason[k] = str(res.info.get("reason", "unknown"))
                misses[step] += 1
                continue
            got += 1
            misses[step] = 0
            beside[step] = a1 if abs(k - a1) == 1 else None
            front[step] = k
    return got


def _retry_runs(out: DotPositions, inputs: dict[int, tuple]) -> list[list[int]]:
    """Stretches of laser frames in a row refused with a reason the second pass tries again."""
    runs: list[list[int]] = []
    cur: list[int] = []
    for k in range(len(out.index)):
        if out.reason[k] in RETRY and k in inputs:
            cur.append(k)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return runs


def _segment(out: DotPositions, inputs: dict[int, tuple], slot: dict[int, int], run: list[int],
             params: DotParams | None, target_params: TargetParams | None) -> bool:
    """A map segment of its own on a refused stretch (a tracker of its own: forward through the stretch, then back from
    its first positioned frame), joined to the scan's map when the match of their targets is found with the evidence of
    a search, unambiguous, and verified by a joint solve. True when joined (the scan's tracker then holds it)."""
    main = out.tracker
    seg = DotTracker(main.K, main.baseline, params, target_params, image_size=main.image_size)
    sslot: dict[int, int] = {}
    info: dict[str, Any] = {"from_index": int(out.index[run[0]]), "to_index": int(out.index[run[-1]]),
                            "laser_frames": len(run)}
    for k in run:
        dl, dr, ll, lr, t = inputs[k]
        n0 = len(seg.frames)
        res = seg.track_detections(dl, dr, t, ll, lr)
        if res.ok and len(seg.frames) == n0 + 1:
            if res.info.get("ambiguous_resolved"):
                seg.frames[n0]["ok"] = False
            else:
                sslot[k] = n0
    if sslot:  # back from the segment's first positioned frame (frames before its map began)
        k = min(sslot) - 1
        while k >= run[0] and k + 1 in sslot:
            dl, dr, ll, lr, t = inputs[k]
            n0 = len(seg.frames)
            T_prev = seg.frames[sslot[k + 2]]["T_wc"] if k + 2 in sslot else None
            res = seg.track_detections_from(dl, dr, seg.frames[sslot[k + 1]]["T_wc"], T_prev, t, ll, lr)
            if not res.ok or len(seg.frames) != n0 + 1 or res.info.get("ambiguous_resolved"):
                if res.ok and len(seg.frames) == n0 + 1:
                    seg.frames[n0]["ok"] = False
                break
            sslot[k] = n0
            k -= 1
    info["positioned_in_segment"] = len(sslot)
    info["targets"] = len(seg.map)
    joined = False
    why = None
    if len(sslot) < SEGMENT_MIN_FRAMES:
        why = "too_few_frames"
    else:
        try:
            seg.solve()
            mm, shared = main.join_match(seg)
        except Exception as exc:  # noqa: BLE001 - a segment that fails is left out, said why
            mm, shared, why = None, {}, f"error ({type(exc).__name__}: {exc})"
        if mm is not None:
            info.update({"shared_targets": len(shared), "join": mm.reason or "found", "join_rms_mm": mm.rms_mm,
                         "join_chance": mm.chance})
            if not mm.ok:
                why = f"no_join ({mm.reason})"
            elif len(shared) < SEGMENT_MIN_SHARED:
                why = f"no_join (too_few_shared_targets: {len(shared)} of {SEGMENT_MIN_SHARED})"
            else:
                why = _verify_join(main, seg, mm, shared, sslot, out, slot, info)
                joined = why is None
    info["joined"] = joined
    info["why_not"] = why
    out.segments.append(info)
    if not joined:
        for k in sslot:
            out.reason[k] = SEGMENT_NOT_JOINED
        log.info("positioning on targets: a map segment of %d laser frames (%d to %d) was not joined: %s", len(sslot),
                 info["from_index"], info["to_index"], why)
    return joined


def _verify_join(main: DotTracker, seg: DotTracker, mm: Any, shared: dict[int, int], sslot: dict[int, int],
                 out: DotPositions, slot: dict[int, int], info: dict) -> str | None:
    """Join a segment on a copy of the scan's tracker and solve both with and without it; adopt the copy when the
    join is verified (:data:`JOIN_CHI2_FACTOR` and the rest). Returns None when joined, else why not."""
    base = copy.deepcopy(main)
    r0 = base.solve()
    trial = copy.deepcopy(main)
    idx = trial.absorb(seg, mm.T_wc, shared)
    r1 = trial.solve()
    if r0 is None or r1 is None:
        return "not_verified (no joint solve)"
    sh0 = float(np.count_nonzero(r0.outliers)) / max(int(r0.n_obs), 1)
    sh1 = float(np.count_nonzero(r1.outliers)) / max(int(r1.n_obs), 1)
    info.update({"chi2_red_without": float(r0.chi2_red), "chi2_red_with": float(r1.chi2_red),
                 "outlier_share_without": sh0, "outlier_share_with": sh1})
    placed = all(trial.frames[idx[j]].get("placed_by_solve") in ("solved", "refit") for j in sslot.values())
    if r1.chi2_red > JOIN_CHI2_FACTOR * r0.chi2_red + JOIN_CHI2_ADD:
        return "not_verified (the joint solve fits worse with it)"
    if sh1 > sh0 + JOIN_OUTLIER_ADD:
        return "not_verified (more observations left out with it)"
    if not placed:
        return "not_verified (frames of it not placed by the joint solve)"
    out.tracker = trial
    for k, j in sslot.items():
        slot[k] = idx[j]
        out.reason[k] = None
        out.recovered[k] = "segment"
        out.n_targets[k] = len({o[0] for o in trial.frames[idx[j]]["obs"]})
    return None


def place_dot_frames(dots: Sequence[tuple[int, float]], pos: DotPositions, *, cuts: Sequence[tuple[float, float]] = (),
                     max_gap_s: float = math.inf, placing: PlacingParams | None = None) -> list[Placed]:
    """Place each dot frame ``(index, t)`` between the positioned laser frames (module docstring, 2). ``cuts``: the
    recording's cut intervals (host seconds): a dot frame with one between its two laser frames is left out."""
    rows = pos.rows()
    keep, last = [], -math.inf
    for r in rows:  # strictly increasing times
        if float(r[1]) > last:
            keep.append(r)
            last = float(r[1])
    rows = keep
    lt = [float(r[1]) for r in rows]
    breaks = {k for k in range(1, len(rows)) if any(a <= lt[k] and b >= lt[k - 1] for a, b in cuts)}
    return place_laser_frames(dots, rows, breaks=breaks, max_gap_s=max_gap_s, params=placing)


def _runs(index: Sequence[int], ok: Sequence[bool], reason: Sequence[str | None]) -> list[dict]:
    """Stretches of frames in a row without a pose: from which frame index to which, how many, and why."""
    out: list[dict] = []
    cur: dict | None = None
    for i, good, why in zip(index, ok, reason):
        if not good:
            if cur is None:
                cur = {"from_index": int(i), "to_index": int(i), "frames": 0, "reasons": Counter()}
            cur["to_index"] = int(i)
            cur["frames"] += 1
            cur["reasons"][str(why)] += 1
        elif cur is not None:
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    for c in out:
        c["reasons"] = dict(c["reasons"])
    return out


def _stats(x: Iterable[float]) -> dict:
    a = np.asarray(list(x), dtype=np.float64)
    if a.size == 0:
        return {"n": 0}
    return {"n": int(a.size), "mean": float(a.mean()), "median": float(np.median(a)), "min": float(a.min()),
            "max": float(a.max())}


def dot_report(pos: DotPositions, placed: list[Placed], dots: Sequence[tuple[int, float]], max_gap_s: float,
               params: DotParams | None, target_params: TargetParams | None,
               gt: dict[int, np.ndarray] | None = None) -> tuple[dict, list[str]]:
    """``report["dot_targets"]`` and the sentences for ``report["warnings"]`` (module docstring)."""
    trk = pos.tracker
    ok = [T is not None for T in pos.T_wc]
    refused = Counter(r for r, good in zip(pos.reason, ok) if not good)
    runs = _runs(pos.index, ok, pos.reason)
    left = Counter(p.reason for p in placed if p.T_wc is None)
    by_cause = Counter(_cause(p, pos) for p in placed if p.T_wc is None)
    methods = Counter(p.method for p in placed if p.T_wc is not None)
    # the dot frames each stretch without a pose cost
    lost_idx = [p.index for p in placed if p.T_wc is None]
    for run in runs:  # between the positioned laser frames on either side of the stretch
        k0, k1 = pos.index.index(run["from_index"]), pos.index.index(run["to_index"])
        t_lo = pos.t[k0 - 1] if k0 > 0 else -math.inf
        t_hi = pos.t[k1 + 1] if k1 + 1 < len(pos.t) else math.inf
        run["dot_frames_left_out"] = int(sum(1 for p in placed if p.T_wc is None and t_lo < p.t < t_hi))
    sol = pos.solve
    solve: dict[str, Any]
    if sol is None:
        solve = {"ran": False, "why": pos.solve_error or "fewer than two positioned keyframes",
                 "failed": pos.solve_error is not None}
    else:
        solve = {"ran": True, "keyframes": len(sol.frames), "targets": len(sol.targets), "observations": int(sol.n_obs),
                 "outliers": int(np.count_nonzero(sol.outliers)), "rms_px": float(sol.rms_px),
                 "chi2_red": float(sol.chi2_red), "iterations": int(sol.iterations),
                 "weak_targets": int(np.count_nonzero(sol.weak)), "warnings": list(sol.warnings),
                 "seconds": float(sol.seconds)}
    n_in_view = [n for n, good in zip(pos.n_targets, ok) if good]
    block: dict[str, Any] = {
        "how": "laser frames positioned on the targets (ohs.track.dot_targets), one joint solve, the dot frames placed "
               "between them (ohs.track.pose_between)",
        "targets": {"in_map": len(trk.map) if trk is not None else 0,
                    "moved": len(trk.moved) if trk is not None else 0,
                    "moved_ids": sorted(int(i) for i in trk.moved) if trk is not None else [],
                    "replaced": len(trk.replaced) if trk is not None else 0,
                    "replaced_ids": sorted(int(i) for i in trk.replaced) if trk is not None else [],
                    # views left out as cut in one eye: events (a target, a frame) and the targets they were of
                    "one_eye_off_events": len(trk.one_eye_off) if trk is not None else 0,
                    "one_eye_off_targets": len({int(e[1]) for e in trk.one_eye_off}) if trk is not None else 0,
                    "merged": len(trk.merged) if trk is not None else 0,
                    # views of targets in the laser frames the detector did not take (both eyes; once per frame read):
                    # "hidden" partly hidden by something nearer, "bright_line" a line brighter than the film on the dot
                    # (a laser beside that camera: ohs.vision.targets, gates), "lit_no_laser" a ring lit with no laser line
                    # near (the tracker's: ohs.track.dot_targets.lit_unexplained)
                    "views_not_taken": {k: int(pos.views_not_taken.get(k, 0)) for k in NOT_TAKEN},
                    "in_view_per_positioned_frame": _stats(n_in_view)},
        "laser_frames": {"tracked": len(pos.index), "positioned": int(sum(ok)),
                         "refused": {k: int(v) for k, v in sorted(refused.items())},
                         "ambiguous_resolved": int(refused.get("ambiguous_resolved", 0)),
                         # frames refused by the repeat rule: their placing leaned on a pattern the map repeats and the
                         # targets off the pattern did not give it (dot_targets docstring 2)
                         "repeating_layout": int(refused.get("repeating_layout", 0)),
                         "stretches_without_pose": runs,
                         "ms_per_frame": _stats(pos.ms),
                         "second_pass": {
                             "positioned": {"walk": sum(1 for k, v in pos.recovered.items() if v == "walk" and ok[k]),
                                            "segment": sum(1 for k, v in pos.recovered.items()
                                                           if v == "segment" and ok[k])},
                             "positioned_index": sorted(int(pos.index[k]) for k in pos.recovered if ok[k]),
                             "segments": list(pos.segments),
                             "first_joint_solve_rms_px": (float(pos.solve_first.rms_px) if pos.solve_first is not None
                                                          else None),
                             "failed": pos.second_pass_failed},
                         # how sure each positioned pose is where the work is (view_sigma_mm), against the bound;
                         # frames on exactly three targets cannot check themselves (a moved one among them)
                         "view_sigma_mm": {**_stats(s for k, s in pos.view_sigma.items() if ok[k]),
                                           "bound": float((trk.params if trk is not None else DotParams()).max_view_sigma_mm)},
                         "on_three_targets": sum(1 for k in range(len(ok)) if ok[k] and pos.n_targets[k] == 3)},
        "joint_solve": solve,
        "dot_frames": {"candidates": len(dots), "placed": int(sum(p.T_wc is not None for p in placed)),
                       "left_out": {k: int(v) for k, v in sorted(left.items())},
                       "left_out_index": [int(i) for i in lost_idx],
                       "left_out_by_cause": {k: int(v) for k, v in sorted(by_cause.items())},
                       "causes": {k: DOT_CAUSES[k] for k in by_cause},
                       "reasons": {k: DOT_LEFT_OUT[k] for k in left if k in DOT_LEFT_OUT},
                       "placing": {"cubic": methods["cubic"], "straight": methods["straight"],
                                   "max_gap_s": max_gap_s if math.isfinite(max_gap_s) else None}},
        "camera_spacing_mm": {"used": float(trk.baseline) if trk is not None else None,
                              "calibration": float(trk.baseline_calibration) if trk is not None else None},
        "params": {"dots": asdict(params or DotParams()), "detector": asdict(target_params or TargetParams())},
    }
    if gt:
        block["ground_truth"] = _truth(pos, placed, gt)
    warnings: list[str] = []
    # warned from the cause: a dot frame lost because a laser frame beside it has no pose (not the unavoidable first or
    # last dot frame, a cut, or a gap the recording itself has, such as dropped mixed or dark frames)
    n_ref = by_cause.get("laser_frame_refused", 0)
    if n_ref:
        why = ", ".join(f"{k} {v}" for k, v in sorted(refused.items()))
        where = "; ".join(f"frames {r['from_index']} to {r['to_index']}" for r in runs[:5])
        warnings.append(
            f"Positioning on targets: {n_ref} of {len(dots)} dot frames were left out because a laser frame beside "
            f"them could not be positioned on the targets (laser frames without a pose: {why}"
            + (f"; {where}" + (" and more" if len(runs) > 5 else "") if runs else "")
            + "). The mesh has no surface from those dot frames.")
    if sol is None:
        warnings.append(
            "Positioning on targets: the joint solve of the targets and the frames "
            + (f"failed ({pos.solve_error})" if pos.solve_error else "did not run (fewer than two positioned keyframes)")
            + ": the positions are the tracker's own, frame by frame, not solved together, and less exact.")
    if pos.tracker_error is not None:
        n_after = sum(1 for r in pos.reason if r == "after_tracker_error")
        warnings.append(f"Positioning on targets: the target tracker failed on laser frame {pos.tracker_error}; that "
                        f"frame and the {n_after} laser frame(s) after it carry no pose.")
    n_seg = refused.get(SEGMENT_NOT_JOINED, 0)
    if n_seg:
        why = "; ".join(sorted({str(s["why_not"]) for s in pos.segments if not s["joined"] and s.get("positioned_in_segment")}))
        warnings.append(f"Positioning on targets: {n_seg} laser frame(s) were positioned on the targets among themselves "
                        f"but could not be joined to the rest of the scan ({why}): they carry no pose.")
    if pos.second_pass_failed:
        warnings.append("Positioning on targets: the second pass over the refused laser frames failed "
                        f"({pos.second_pass_failed}); the first pass's result stands as it was.")
    n_unsure = refused.get("pose_too_uncertain", 0)
    if n_unsure:
        b = float((trk.params if trk is not None else DotParams()).max_view_sigma_mm)
        warnings.append(f"Positioning on targets: {n_unsure} laser frame(s) were placed less surely than {b:g} mm where "
                        "the work is (too few targets, or targets nearly in a line): they carry no pose.")
    n_rep = refused.get("repeating_layout", 0)
    if n_rep:
        warnings.append(
            f"Positioning on targets: {n_rep} laser frame(s) carry no pose because most of the targets they saw lie on "
            "an exact pattern (a printed sheet, a ruled grid, a ring), where a view looks the same a pitch further on, "
            "and the few targets off the pattern in those views did not tell where they are. What helps: three or more "
            "targets off the pattern in every view (stuck by hand, not in a row), or no pattern at all (in the "
            "simulator, a 50 mm grid with 0.2 mm or less of scatter in where the targets sit still counted as a "
            "pattern; with 0.5 mm or more every frame was positioned).")
    n_lim = refused.get("search_limit", 0)
    if n_lim:
        warnings.append(f"Positioning on targets: for {n_lim} laser frame(s) the search for their place on the targets "
                        "was cut short (too many placings to test, as on a dense regular pattern): they carry no pose.")
    n_nr = refused.get("not_re_placed", 0)
    if n_nr:
        warnings.append(f"Positioning on targets: {n_nr} laser frame(s) could not be placed again on the solved map "
                        "of the targets and carry no pose.")
    if trk is not None and trk.moved:
        warnings.append(f"Positioning on targets: {len(trk.moved)} target(s) moved during the scan and were left out "
                        "of the map from then on.")
    if trk is not None and trk.replaced:
        warnings.append(f"Positioning on targets: {len(trk.replaced)} target(s) were seen off their place, and the views "
                        "their place was made from disagreed with each other: they were placed again (a place first "
                        "taken from views partly hidden in one camera, or a target that moved).")
    return block, warnings


#: why a dot frame is left out, by its cause (``report["dot_targets"]["dot_frames"]["left_out_by_cause"]``)
DOT_CAUSES = {
    "laser_frame_refused": "a laser frame beside it was read but has no pose (refused by the tracker, the tracker "
                           "failed, or not placed again by the joint solve)",
    "scan_end": "the first or last dot frame, with no laser frame read on that side",
    "cut": "a cut lies between the laser frames beside it",
    "recording_gap": "the laser frames beside it are farther apart than the gap rule allows with no refused laser "
                     "frame between (frames the recording does not hold: mixed or dark frames, or a gap in time)",
    "same_time": "a laser frame was recorded with the same time as it (a recording fault: duplicate times)",
}


def _cause(p: Placed, pos: DotPositions) -> str:
    """The cause of a dot frame left out (:data:`DOT_CAUSES`)."""
    if p.reason in ("cut", "same_time"):
        return str(p.reason)
    good = [t for t, T in zip(pos.t, pos.T_wc) if T is not None]
    bad = [t for t, T in zip(pos.t, pos.T_wc) if T is None]
    lo = max((t for t in good if t < p.t), default=None)
    hi = min((t for t in good if t > p.t), default=None)
    # the laser frames that could have placed it: between its positioned neighbours, or, at an end of the positioned
    # stretch, those on the side that has none (a laser frame refused after the first dot frame does not cost it)
    if lo is None and hi is None:
        span = (-math.inf, math.inf)
    elif lo is None:
        span = (-math.inf, p.t)
    elif hi is None:
        span = (p.t, math.inf)
    else:
        span = (lo, hi)
    if any(span[0] < t < span[1] for t in bad):
        return "laser_frame_refused"
    return "scan_end" if p.reason == "at_the_ends" else "recording_gap"


def _truth(pos: DotPositions, placed: list[Placed], gt: dict[int, np.ndarray]) -> dict:
    """The positioned laser frames and the placed dot frames against the truth, the estimated world put on the true one
    by a rigid fit of all positioned laser frames (each camera centre and a point 250 mm ahead of it: a long scan's
    first frame alone would turn it)."""
    from ohs.geometry import invert_se3, pose_error  # noqa: PLC0415

    las = [(i, T) for i, T in pos.poses().items() if i in gt]
    if len(las) < 2:
        return {"n": 0}
    A = _rigid(np.array([T[:3, 3] + z * T[:3, 2] for _, T in las for z in (0.0, 250.0)]),
               np.array([gt[i][:3, 3] + z * gt[i][:3, 2] for i, _ in las for z in (0.0, 250.0)]))
    A_inv = invert_se3(A)
    el = [pose_error(A_inv @ gt[i], T) for i, T in las]
    ed = [pose_error(A_inv @ gt[p.index], p.T_wc) for p in placed if p.T_wc is not None and p.index in gt]
    second = {int(pos.index[k]) for k in pos.recovered}

    def st(e):
        return {"n": len(e), "rot_deg": _stats(x[0] for x in e), "trans_mm": _stats(x[1] for x in e)}

    out = {"aligned_by": "rigid fit of the positioned laser frames (camera centres and points 250 mm ahead)",
           "laser_frames": st(el),
           "dot_frames": st(ed)}
    if second:
        out["laser_frames_first_pass"] = st([e for (i, _), e in zip(las, el) if i not in second])
        out["laser_frames_second_pass"] = st([e for (i, _), e in zip(las, el) if i in second])
    return out


def _rigid(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    ma, mb = A.mean(axis=0), B.mean(axis=0)
    U, _, Vt = np.linalg.svd((A - ma).T @ (B - mb))
    D = np.diag([1.0, 1.0, np.sign(np.linalg.det(Vt.T @ U.T))])
    R = Vt.T @ D @ U.T
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = R, mb - R @ ma
    return T


def target_map_json(pos: DotPositions) -> dict:
    """The solved target map for ``dot_targets.json``: per target its place (world, mm), 1 sigma per axis, normal,
    diameter, views; the moved targets; the camera spacing."""
    trk = pos.tracker
    if trk is None:
        return {"targets": {}}
    weak: set[int] = set()
    sol = pos.solve
    if sol is not None and len(sol.weak):
        weak = {int(sol.targets[k]) for k in np.flatnonzero(sol.weak)}
    cov, nrm, nobs = trk.map_cov, trk.map_normals, trk.n_observations
    tg = {}
    for i, X in sorted(trk.map.items()):
        tg[str(i)] = {"X_mm": [float(v) for v in X], "sigma_mm": [float(math.sqrt(max(c, 0.0))) for c in np.diag(cov[i])],
                      "normal": [float(v) for v in nrm[i]], "diameter_mm": float(trk._diam[i]),
                      "views": int(nobs[i]), "weak": i in weak}
    return {"frame": "world = the rectified left camera of the first laser frame that started the map, mm",
            "solved": sol is not None, "camera_spacing_mm": float(trk.baseline),
            "camera_spacing_calibration_mm": float(trk.baseline_calibration),
            "targets": tg, "moved": sorted(int(i) for i in trk.moved),
            "replaced": sorted(int(i) for i in trk.replaced),
            "merged": [[int(a), int(b)] for a, b in trk.merged]}
