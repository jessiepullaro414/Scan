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
   ``not_enough_evidence``, ``ambiguous``, a pose's own refusals). **A pose marked ``ambiguous_resolved``** (two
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
``report["dot_targets"]``. Each dot frame left out also has its cause (:data:`DOT_CAUSES`); the report's
``warnings`` speak of those lost because a laser frame beside them has no pose (not of the unavoidable first or last
dot frame, a cut, or a gap the recording itself has); the app warns, it does not stop. ``dot_targets.json`` in the result folder holds the solved target map.

A recording without frame kinds is refused (:data:`NEEDS_IN_TURN`): this first version reads the targets in laser
frames only.
"""
from __future__ import annotations

import logging
import math
from collections import Counter
from dataclasses import asdict
from typing import Any, Iterable, Sequence

import numpy as np

from ohs.track.dot_targets import DotParams, DotTracker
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
                          target_params: TargetParams | None = None) -> DotPositions:
    """Position laser frames (raw :class:`ohs.types.StereoFrame`, in recording order) on the targets (module docstring,
    1). ``pipe``: the :class:`ohs.app.pipeline.FramePipeline` of the pass (its rectifier, ``K``, baseline and laser
    lines: :meth:`FramePipeline.laser_frame` with ``keep_images``)."""
    import time  # noqa: PLC0415

    out = DotPositions()
    trk = DotTracker(pipe.K, float(pipe.baseline), params, target_params, image_size=tuple(pipe.image_size))
    out.tracker = trk
    stored: list[int] = []  # for each frame the tracker stored (in its frames list): our row
    dead: list[int] = []  # places in the tracker's frames list of a frame stored by a call that then failed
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
            res = trk.track(r.left_r, r.right_r, float(r.t), laser_uv(r.lines), laser_uv(r.lines_right))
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
    fr = [f for j, f in enumerate(trk.frames) if j not in gone]
    if len(fr) != len(stored):  # the tracker stores exactly its accepted frames (dot_targets._store)
        raise RuntimeError(f"dot targets: {len(fr)} stored frames for {len(stored)} accepted")
    for j, k in enumerate(stored):  # a low-trust pose stays out of the joint solve
        if out.reason[k] == "ambiguous_resolved":
            fr[j]["ok"] = False
    try:
        out.solve = trk.solve()
    except Exception as exc:  # noqa: BLE001 - the tracked poses stand, and the report says why
        out.solve_error = f"{type(exc).__name__}: {exc}"
    if out.solve is None:
        log.warning("positioning on targets: the joint solve did not run (%s); the laser frames keep the tracker's "
                    "own poses, frame by frame", out.solve_error or "fewer than two positioned keyframes")
    for j, k in enumerate(stored):
        if out.reason[k] is not None:
            continue
        if out.solve is not None and fr[j].get("placed_by_solve") not in ("solved", "refit"):
            # left at its pose from before the solve while the others moved to the solved map: not to the same trust
            out.reason[k] = "not_re_placed"
            continue
        out.T_wc[k] = np.asarray(fr[j]["T_wc"], dtype=np.float64).copy()
    n_left = sum(1 for why in out.reason if why == "not_re_placed")
    if n_left:
        log.warning("positioning on targets: %d laser frame(s) could not be placed again on the solved map and carry "
                    "no pose", n_left)
    return out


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
                    "merged": len(trk.merged) if trk is not None else 0,
                    "in_view_per_positioned_frame": _stats(n_in_view)},
        "laser_frames": {"tracked": len(pos.index), "positioned": int(sum(ok)),
                         "refused": {k: int(v) for k, v in sorted(refused.items())},
                         "ambiguous_resolved": int(refused.get("ambiguous_resolved", 0)),
                         "stretches_without_pose": runs,
                         "ms_per_frame": _stats(pos.ms)},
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
    n_nr = refused.get("not_re_placed", 0)
    if n_nr:
        warnings.append(f"Positioning on targets: {n_nr} laser frame(s) could not be placed again on the solved map "
                        "of the targets and carry no pose.")
    if trk is not None and trk.moved:
        warnings.append(f"Positioning on targets: {len(trk.moved)} target(s) moved during the scan and were left out "
                        "of the map from then on.")
    return block, warnings


#: why a dot frame is left out, by its cause (``report["dot_targets"]["dot_frames"]["left_out_by_cause"]``)
DOT_CAUSES = {
    "laser_frame_refused": "a laser frame beside it was read but has no pose (refused by the tracker, the tracker "
                           "failed, or not placed again by the joint solve)",
    "scan_end": "the first or last dot frame, with no laser frame read on that side",
    "cut": "a cut lies between the laser frames beside it",
    "recording_gap": "the laser frames beside it are farther apart than the gap rule allows with no refused laser "
                     "frame between (frames the recording does not hold: mixed or dark frames, or a gap in time)",
}


def _cause(p: Placed, pos: DotPositions) -> str:
    """The cause of a dot frame left out (:data:`DOT_CAUSES`)."""
    if p.reason == "cut":
        return "cut"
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

    def st(e):
        return {"n": len(e), "rot_deg": _stats(x[0] for x in e), "trans_mm": _stats(x[1] for x in e)}

    return {"aligned_by": "rigid fit of the positioned laser frames (camera centres and points 250 mm ahead)",
            "laser_frames": st(el),
            "dot_frames": st(ed)}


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
            "merged": [[int(a), int(b)] for a, b in trk.merged]}
