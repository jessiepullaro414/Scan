"""The laser planes from a RECORDING of the ChArUco board (a developer tool, X4f').

    python tools/lasers_from_recording.py <recording folder> --out planes.candidate.json
        [--calibration path] [--step 3] [--names vertical,horizontal,vertical_2,horizontal_2]
        [--paper letter] [--max-rms 1.0] [--min-corners 12] [--no-stereo-check]

The Lasers step of Studio takes a handful of views, each held still. This tool takes a normal
recording instead (a Studio scan of the board moved slowly through distances and tilts, all lasers
on, automatic exposure) and uses every usable frame, each on its own: the board and its pose are
found in THAT frame, so nothing has to hold still between frames.

**What it reads with.** The board and the paper come from the recording's own ``meta.json``
(``board``, ``paper``) when it has them, else from the configuration (said in the report and the
summary); the calibration (for the rectification and the comparison) is the recording's own
``calibration.json``, else ``--calibration``, else ``~/.ohs/calibration.json`` (said too; when
``--calibration`` is given and differs from the recording's own, a warning).

**Per frame.** The board's corners are found in the frames looked at and in each one's two
neighbours (the left picture, rectified), so the speed of the board is known around it. Every ``--step``-th
frame whose kind holds the laser lines (``both`` or ``lasers``; :mod:`ohs.io.recording`) is then
looked at with the step's own code: the frame is rectified with the calibration's stereo part
(:class:`ohs.vision.rectify.Rectifier`, as ``ohs.app.calib_flow`` does), the line pixels are
extracted (:func:`ohs.vision.laser.extract_laser_lines`, as many lines per family as the names
have), the board observation is built by :func:`ohs.calib.laser_planes.make_observation`
(``lit=None``: all lasers on) and its line pixels are confirmed by the right image
(``calib_flow._stereo_filter``). A frame is refused, and counted in the report under its reason, when:

* ``no_lasers_kind``: its kind holds no laser lines (``dots``, ``dark``, ``mixed``);
* ``board_not_found``: no ChArUco corner, or no board pose;
* ``too_few_corners``: fewer than ``--min-corners`` corners;
* ``speed_unknown``: the board's speed from the frame before, or to the frame after, cannot be told
  (fewer than 4 corners in common, or no corners there; the first frame of the recording);
* ``moving_too_fast``: from the frame before or to the frame after, the corners moved faster than the
  Lasers step's own rule allows (``calib_guide.speed_ok``: ``LASER_STEADY_PX`` per ``LASER_STEADY_S``
  at 1280 px width for the time between the frames, never less than ``SPEED_FLOOR_PX``);
* ``blurred``: the board's corners are smeared (their median edge width, :func:`edge_width`, above
  :data:`MAX_EDGE_PX` at 1280 px);
* ``reproj_rms_high``: the board pose fits its corners worse than ``--max-rms`` px after the pose's own
  outlier step, or that step dropped more than :data:`MAX_DROPPED_SHARE` of them, or left fewer than
  ``--min-corners`` (the rms over all corners is reported too; on the simulator's still frames a few
  misdetected corners, up to 7 px off, make it 1-1.8 px, so it cannot be the gate);
* ``too_few_line_points``: a family has fewer than ``laser_planes.MIN_POINTS_PER_OBS`` points on the
  white margin (the fit's own least per view; a view where one line of a family misses the margin
  still helps the other).

The accepted frames are then grouped into board poses with the fit's own rule
(``laser_planes.DISTINCT_ROT_DEG`` / ``DISTINCT_TRANS_MM``) and the STEADIEST frame of each pose is
kept, so one long pause does not outweigh the rest (``near_duplicate``).

**The fit** is :func:`ohs.calib.laser_planes.fit_laser_planes` on the white margin (the step's
region), the sheets of a family told apart and named by geometry as the step does. A laser that
cannot be fitted from the margin is NOT fitted ("needs more views where its line crosses the white
edge"), unless the fit on board + margin gives it a plane that passes the gates below; then that
laser alone takes it, and the result is marked: a ``problems`` entry, the summary's first line,
``sufficient`` False and exit code 1 (the printed pattern biases the line pixels on the board).
Every plane must pass the gates: inlier share :data:`MIN_INLIER_FRACTION`, rms
:data:`MAX_PLANE_RMS_MM`, :data:`MIN_PLANE_POINTS` points, :data:`MIN_PLANE_POSES` distinct poses and
the fit's own uncertainties: its direction (:data:`MAX_NORMAL_STD_DEG`) and its position where its
points are, rms / sqrt(points) (:data:`MAX_CENTROID_STD_MM`; the offset at the camera's origin, a
lever of 300 mm and more, is reported but not gated); a plane that fails is not given.

The gates were set on the simulator: no real recording has been through this tool yet.

**The report** judges the result:

* per laser: rms, inlier share, point, view and pose counts, uncertainties, the region used;
* the views: board distances and tilts used, the step's own diversity bins
  (``calib_guide.diversity``), the views the step would count as different (``calib_guide.novelty``)
  and the fit's distinct poses;
* a HELD-OUT check: the kept frames in time order are cut into :data:`HELD_OUT_BLOCKS` blocks, the
  planes fitted on the even blocks are measured on the odd ones and the other way round, on the
  same region as the laser's own fit (``laser_planes.check_laser_planes``). Training frames next to
  the other half are left out (the frame on each side of a block border, when the blocks hold at
  least :data:`GAP_MIN_BLOCK` frames; and any frame whose pose is within :data:`GAP_POSE_FACTOR`
  times the distinct-pose limits of a checked frame). A laser passes only when it was fitted on
  both halves, checked both ways on at least :data:`HELD_OUT_MIN_POINTS` points in
  :data:`HELD_OUT_MIN_VIEWS` views each way, with a median below ``CHECK_OK_MEDIAN_MM``. The check
  cannot see errors that both halves share (a wrong camera calibration, a wrong board scale, a
  bias of the line extractor): it is a test of the noise and the views, not a proof of accuracy;
* against the planes in the calibration: per laser the angle between the normals and the offset at
  300 mm.

``sufficient`` needs every laser fitted on the margin, every plane through the gates, every laser's
held-out check passed and at least :data:`MIN_VIEWS` views the step would count as different.

The output JSON starts with ``"usable"`` (``false`` with the ``reasons`` unless sufficient), then the
planes in the calibration's own form (``LaserPlane.to_dict``) and the report; a short plain-text
summary goes to stdout; exit code 0 only when sufficient. It NEVER writes the calibration: it reads
it, and refuses an output path that is a calibration file (name it e.g. ``planes.candidate.json``).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Sequence

import cv2
import numpy as np

SOFTWARE = Path(__file__).resolve().parents[1]
if str(SOFTWARE) not in sys.path:
    sys.path.insert(0, str(SOFTWARE))

from ohs.app import calib_flow as cf  # noqa: E402
from ohs.calib import laser_planes as lpn  # noqa: E402
from ohs.calib.board import CharucoSpec, detect_charuco, reprojection_errors  # noqa: E402
from ohs.calib.laser_planes import LaserBoardObservation, check_laser_planes, family_points, fit_laser_planes  # noqa: E402
from ohs.calib.laser_planes import make_observation  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.server import calib_guide as guide  # noqa: E402
from ohs.types import LaserPlane, ScannerCalibration  # noqa: E402
from ohs.vision.laser import extract_laser_lines, is_line_name, line_family, lines_per_family  # noqa: E402
from ohs.vision.rectify import Rectifier  # noqa: E402

FOUR = ("vertical", "horizontal", "vertical_2", "horizontal_2")  # the owner's rig (ohs.sim.nominal.LASER_SETS[4])
LASER_KINDS = ("both", "lasers")  # frame kinds that hold the laser lines for the whole exposure
GATES = ("no_lasers_kind", "board_not_found", "too_few_corners", "speed_unknown", "moving_too_fast", "blurred",
         "reproj_rms_high", "too_few_line_points", "near_duplicate")
MAX_RMS_PX = 1.0  # the pose's fit to its corners after the pose's own outlier step (make_observation)
MAX_DROPPED_SHARE = 0.25  # ... which may drop at most this share of the corners (blur hides there otherwise)
MIN_CORNERS = 12
MAX_EDGE_PX = 4.0  # at 1280 px: the median edge width at the corners (a sharp edge reads about 2)
# the Lasers step's view counts (ohs.server.calibration MIN_VIEWS / TARGET_VIEWS["lasers"])
MIN_VIEWS = 3
TARGET_VIEWS = 6
# the gates every plane must pass
MIN_INLIER_FRACTION = 0.9  # the owner's polluted result had 57 %
MAX_PLANE_RMS_MM = 0.5
MIN_PLANE_POINTS = 200
MIN_PLANE_POSES = max(3, lpn.MIN_DISTINCT_POSES)
MAX_NORMAL_STD_DEG = 0.05
MAX_CENTROID_STD_MM = 0.1  # the plane's position uncertainty where its points are (rms / sqrt(points))
GATES_NOTE = "the gates were set on the simulator: no real recording has been through this tool yet"
# the held-out check
HELD_OUT_BLOCKS = 4
HELD_OUT_MIN_POINTS = 100
HELD_OUT_MIN_VIEWS = 3
GAP_MIN_BLOCK = 4  # blocks of at least this many frames lose their border frames from the training side
GAP_POSE_FACTOR = 3.0  # training frames this close (x the distinct-pose limits) to a checked frame are left out
HELD_OUT_BLIND = ("the held-out check cannot see errors both halves share (a wrong camera calibration, a wrong "
                  "board scale, a bias of the line extractor): it tests the noise and the views, not the accuracy")
OFFSET_DEPTH_MM = 300.0
DEFAULT_CALIBRATION = Path("~/.ohs/calibration.json")
NOT_ON_MARGIN = "needs more views where its line crosses the white edge"


@dataclass
class Setup:
    """What every frame is looked at with."""

    rect: Rectifier
    K: np.ndarray
    lp: Any  # LaserParams
    spec: CharucoSpec
    names: tuple[str, ...]
    paper: str = "letter"
    margin_mm: float = guide.MARGIN_CLEARANCE_MM
    region: str = "margin"
    max_rms: float = MAX_RMS_PX
    min_corners: int = MIN_CORNERS
    stereo_check: bool = True


@dataclass
class Frame:
    """One accepted frame."""

    index: int
    t: float
    obs: LaserBoardObservation
    info: dict = field(default_factory=dict)


def make_setup(calib: ScannerCalibration, spec: CharucoSpec, names: Sequence[str] = FOUR, **kw: Any) -> Setup:
    rect = Rectifier(calib.stereo, 1.0)
    lp = cf._default_laser_params(rect.image_size)
    need = lines_per_family(tuple(names))
    if lp.lines_per_family < need:
        lp = replace(lp, lines_per_family=need)
    return Setup(rect, np.asarray(rect.K, np.float64), lp, spec, tuple(names), **kw)


def _families(names: Sequence[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for n in names:
        if is_line_name(n):
            out[line_family(n)] = out.get(line_family(n), 0) + 1
    return out


def _pose_numbers(T: np.ndarray, spec: CharucoSpec, K: np.ndarray) -> dict:
    """Distance (board centre), tilt and the printed face's normal, as ``calib_guide.BoardDetector`` gives them."""
    bw, bh = spec.size_mm
    R, t = T[:3, :3], T[:3, 3]
    centre = R @ np.array([bw / 2, bh / 2, 0.0]) + t
    face = -R[:, 2] / max(float(np.linalg.norm(R[:, 2])), 1e-12)
    uv = K @ centre
    return {"distance_mm": float(np.linalg.norm(centre)),
            "tilt_deg": float(np.degrees(np.arccos(np.clip(abs(R[2, 2]), 0.0, 1.0)))),
            "face": face, "center_uv": uv[:2] / uv[2]}


def edge_width(img: np.ndarray, corners: np.ndarray) -> float | None:
    """The median edge width (px, at 1280 px width) at the board's corners: the patch's contrast over its
    steepest slope across the columns and, apart, across the rows, the wider of the two (a sideways move
    smears only the edges across it). A sharp edge reads about 2; blur of ``b`` px adds about ``b``."""
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = g.astype(np.float32)
    s = g.shape[1] / 1280.0
    r = max(4, int(round(7 * s)))
    gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) / 8.0)
    gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) / 8.0)
    out = []
    for u, v in np.asarray(corners, np.float64).reshape(-1, 2):
        x, y = int(round(u)), int(round(v))
        if x - r < 1 or y - r < 1 or x + r >= g.shape[1] - 1 or y + r >= g.shape[0] - 1:
            continue
        p = g[y - r:y + r + 1, x - r:x + r + 1]
        contrast = float(np.percentile(p, 95) - np.percentile(p, 5))
        sx = float(gx[y - r:y + r + 1, x - r:x + r + 1].max())
        sy = float(gy[y - r:y + r + 1, x - r:x + r + 1].max())
        if contrast > 20 and min(sx, sy) > 0:
            out.append(contrast / min(sx, sy) / s)
    return float(np.median(out)) if out else None


def _track(t: float, corners: np.ndarray, ids: np.ndarray, size: tuple[int, int]) -> SimpleNamespace:
    """A detection in the form ``calib_guide.speed_ok`` reads."""
    return SimpleNamespace(t=float(t), corners_l=np.asarray(corners, np.float64).reshape(-1, 2),
                           ids_l=np.asarray(ids).reshape(-1), image_size=tuple(int(v) for v in size))


def motion(a: SimpleNamespace | None, b: SimpleNamespace | None) -> tuple[bool | None, float | None]:
    """``(speed_ok, speed px/s at 1280 px)`` from ``a`` to ``b`` with the Lasers step's own rule
    (``calib_guide.speed_ok``; None: cannot be told)."""
    if a is None or b is None or b.t <= a.t:
        return None, None
    ok = guide.speed_ok(a, b)
    m = guide._corner_motion(a.corners_l, a.ids_l, b.corners_l, b.ids_l) if ok is not None else None
    speed = None if m is None else m * 1280.0 / float(b.image_size[0]) / (b.t - a.t)
    return ok, speed


def examine(frame: Any, su: Setup, speed: tuple | None = None, *, check_speed: bool = True,
            corners: tuple | None = None) -> tuple[LaserBoardObservation | None, str | None, dict]:
    """``(observation or None, refusal reason or None, info)`` for one stereo frame. ``speed``:
    ``((ok_before, px_s_before), (ok_after, px_s_after))`` from :func:`motion` (``run`` gives it; an
    unknown speed is a refusal). ``check_speed=False`` only for a single picture with no neighbours
    (tests). ``corners``: ``(corners, ids)`` already found in the rectified left picture."""
    left_r, right_r = su.rect.rectify(frame.left, frame.right)
    if corners is None:
        corners = detect_charuco(left_r, su.spec)
    uv, ids = corners
    t = float(frame.t_host)
    info: dict = {"index": int(frame.index), "t": t, "n_corners": int(len(ids))}
    if len(ids) == 0:
        return None, "board_not_found", info
    if len(ids) < su.min_corners:
        return None, "too_few_corners", info
    if check_speed:
        (ok_b, sp_b), (ok_a, sp_a) = speed if speed is not None else ((None, None), (None, None))
        known = [s for s in (sp_b, sp_a) if s is not None]
        if known:
            info["speed_px_s"] = round(float(max(known)), 1)
        if ok_b is False or ok_a is False:
            return None, "moving_too_fast", info
        if ok_b is None or ok_a is None:
            return None, "speed_unknown", info
    ew = edge_width(left_r, uv)
    info["edge_px"] = None if ew is None else round(ew, 2)
    if ew is None or ew > MAX_EDGE_PX:
        return None, "blurred", info
    lines = extract_laser_lines(left_r, su.lp)
    obs = make_observation(left_r, su.K, su.spec, lines.as_dict(), su.margin_mm, region=su.region, paper=su.paper)
    if obs is None:
        return None, "board_not_found", info
    err = np.linalg.norm(reprojection_errors(obs.T_cb, uv, ids, su.spec, su.K), axis=1)
    kept = err <= max(1.0, 4.0 * float(np.median(err)))  # the pose's own outlier rule (make_observation)
    info.update(reproj_rms_px=round(float(obs.reproj_rms_px), 3), reproj_rms_all_px=round(float(np.sqrt(np.mean(err ** 2))), 3),
                corners_dropped=round(float(1.0 - kept.mean()), 3))
    if not obs.reproj_rms_px <= su.max_rms or 1.0 - kept.mean() > MAX_DROPPED_SHARE or kept.sum() < su.min_corners:
        return None, "reproj_rms_high", info
    if su.stereo_check:
        cf._stereo_filter(obs, extract_laser_lines(right_r, su.lp), su.K, su.rect.baseline, su.lp.stereo_tol_px)
    pts = {fam: int(len(family_points(obs, su.K, fam, su.region))) for fam in _families(su.names)}
    info["points"] = pts
    if any(n < lpn.MIN_POINTS_PER_OBS for n in pts.values()):
        return None, "too_few_line_points", info
    info.update({k: v for k, v in _pose_numbers(obs.T_cb, su.spec, su.K).items() if k in ("distance_mm", "tilt_deg")})
    return obs, None, info


def _same_pose(Ra: np.ndarray, ta: np.ndarray, T: np.ndarray, factor: float = 1.0) -> np.ndarray:
    tr = np.einsum("kij,ij->k", Ra, T[:3, :3])
    cos_lim = math.cos(math.radians(lpn.DISTINCT_ROT_DEG * factor))
    return ((tr - 1.0) / 2.0 > cos_lim) & (np.linalg.norm(ta - T[:3, 3], axis=1) < lpn.DISTINCT_TRANS_MM * factor)


def _steadiness(f: Frame) -> tuple:
    sp = f.info.get("speed_px_s")
    return (float("inf") if sp is None else float(sp), float(f.info.get("reproj_rms_px") or 0.0), f.t)


def distinct(frames: Sequence[Frame]) -> list[Frame]:
    """The steadiest frame (lowest speed, then lowest corner rms) of each distinct board pose, in time
    order. Poses are grouped in time order with the fit's rule (``laser_planes._count_distinct_poses``):
    a frame closer than the limits to a group's first frame joins that group."""
    groups: list[list[Frame]] = []
    Rs = np.zeros((0, 3, 3))
    ts = np.zeros((0, 3))
    for f in frames:
        T = np.asarray(f.obs.T_cb, np.float64)
        if len(groups):
            same = _same_pose(Rs, ts, T)
            if same.any():
                groups[int(np.flatnonzero(same)[0])].append(f)
                continue
        groups.append([f])
        Rs = np.concatenate([Rs, T[None, :3, :3]])
        ts = np.concatenate([ts, T[None, :3, 3]])
    return sorted((min(g, key=_steadiness) for g in groups), key=lambda f: f.t)


def _gate(entry: dict) -> list[str]:
    """Why a fitted plane fails the gates (empty: it passes)."""
    bad = []
    if (entry.get("inlier_fraction") or 0.0) < MIN_INLIER_FRACTION:
        bad.append(f"only {100 * (entry.get('inlier_fraction') or 0.0):.0f} % of its points agree with it "
                   f"(needs {100 * MIN_INLIER_FRACTION:.0f} %)")
    if entry.get("rms_mm") is None or entry["rms_mm"] > MAX_PLANE_RMS_MM:
        bad.append(f"rms {entry.get('rms_mm')} mm (at most {MAX_PLANE_RMS_MM})")
    if (entry.get("n_inliers") or entry.get("n_points") or 0) < MIN_PLANE_POINTS:
        bad.append(f"{entry.get('n_inliers') or entry.get('n_points') or 0} points (needs {MIN_PLANE_POINTS})")
    if (entry.get("n_distinct_poses") or 0) < MIN_PLANE_POSES:
        bad.append(f"{entry.get('n_distinct_poses') or 0} distinct poses (needs {MIN_PLANE_POSES})")
    if entry.get("normal_std_deg") is not None and entry["normal_std_deg"] > MAX_NORMAL_STD_DEG:
        bad.append(f"its direction uncertain by {entry['normal_std_deg']:.3f} deg (at most {MAX_NORMAL_STD_DEG})")
    c = centroid_std_mm(entry)
    if c is not None and c > MAX_CENTROID_STD_MM:
        bad.append(f"its position uncertain by {c:.3f} mm where its points are (at most {MAX_CENTROID_STD_MM})")
    return bad


def centroid_std_mm(entry: dict) -> float | None:
    """The plane's position uncertainty at the centroid of its points: rms / sqrt(points)."""
    n = entry.get("n_inliers") or entry.get("n_points")
    if entry.get("rms_mm") is None or not n:
        return None
    return float(entry["rms_mm"]) / math.sqrt(float(n))


def fit(observations: Sequence[LaserBoardObservation], K: np.ndarray, names: Sequence[str],
        region: str = "margin") -> tuple[dict[str, LaserPlane], dict, dict[str, str]]:
    """``(planes, fit report, region used per laser)`` on ``region``. A laser left out on the margin
    takes the board + margin fit's plane only when that plane passes the gates (:func:`_gate`); the
    report then names it in ``fallback`` (the margin planes of the other lasers stay). Planes that
    fail the gates are not given (their entry says why)."""
    names = tuple(names)
    planes, rep = fit_laser_planes(observations, K, names=names, region=region)
    rep.setdefault("lasers", {})
    used = {n: region for n in planes}
    missing = [n for n in names if n not in planes]
    if region == "margin" and missing and observations and observations[0].page is not None:
        planes2, rep2 = fit_laser_planes(observations, K, names=names, region="both")
        fb = {}
        for n in missing:
            e2 = (rep2.get("lasers") or {}).get(n) or {}
            why = (rep["lasers"].get(n) or {}).get("reason")
            if n in planes2 and not _gate(e2):
                planes[n], used[n] = planes2[n], "both"
                rep["lasers"][n] = dict(e2, margin_reason=why)
                fb[n] = why
            else:
                rep["lasers"].setdefault(n, {})["fallback_refused"] = _gate(e2) if n in planes2 else e2.get("reason")
        if fb:
            rep["fallback"] = fb
    for n in list(planes):
        bad = _gate(rep["lasers"].get(n) or {})
        if bad:
            e = rep["lasers"][n]
            e.update(ok=False, gates_failed=bad, reason="fails the gates: " + "; ".join(bad))
            del planes[n]
            used.pop(n, None)
    rep["ok"] = len(planes) == len(names)
    return {n: planes[n] for n in names if n in planes}, rep, used


def residuals(planes: dict[str, LaserPlane], observations: Sequence[LaserBoardObservation], K: np.ndarray,
              region: str = "margin") -> dict:
    """Per laser: distances (mm) of the observations' points from ``planes`` (each family's planes together,
    so every point is measured on the nearest of them; ``laser_planes.check_laser_planes``)."""
    out: dict = {}
    for fam in sorted({line_family(n) for n in planes if is_line_name(n)}):
        group = {n: p for n, p in planes.items() if is_line_name(n) and line_family(n) == fam}
        r = check_laser_planes(group, observations, K, region=region)
        for n in group:
            e = r["lasers"][n]
            out[n] = {k: e.get(k) for k in ("ok", "n_points", "n_observations", "median_abs_mm", "p95_abs_mm",
                                            "max_abs_mm", "rms_mm", "verdict") if k in e}
    return out


def _halves(frames: Sequence[Frame], blocks: int) -> tuple[dict, dict, int]:
    """``({half: frames}, {half: training frames}, blocks)``: the training side loses the frames next to the
    other half (module docstring)."""
    frames = sorted(frames, key=lambda f: f.t)
    n = len(frames)
    nb = max(2, min(int(blocks), n))
    block_of = (np.arange(n) * nb) // max(n, 1)
    half_of = block_of % 2
    halves = {h: [f for f, b in zip(frames, half_of) if b == k] for k, h in enumerate(("even", "odd"))}
    train = {}
    for k, h in enumerate(("even", "odd")):
        other = [f for f, b in zip(frames, half_of) if b != k]
        Ro = np.array([np.asarray(f.obs.T_cb)[:3, :3] for f in other]).reshape(-1, 3, 3)
        to = np.array([np.asarray(f.obs.T_cb)[:3, 3] for f in other]).reshape(-1, 3)
        keep = []
        for i, (f, b) in enumerate(zip(frames, half_of)):
            if b != k:
                continue
            if n // nb >= GAP_MIN_BLOCK and any(0 <= j < n and half_of[j] != k for j in (i - 1, i + 1)):
                continue  # next to a frame of the other half in time
            if len(other) and _same_pose(Ro, to, np.asarray(f.obs.T_cb, np.float64), GAP_POSE_FACTOR).any():
                continue  # nearly the pose of a checked frame
            keep.append(f)
        train[h] = keep
    return halves, train, nb


def held_out(frames: Sequence[Frame], K: np.ndarray, names: Sequence[str], region: str | dict = "margin",
             blocks: int = HELD_OUT_BLOCKS, fit_fn: Callable[..., tuple] | None = None) -> dict:
    """Fit on alternate blocks in time, measure on the others, both ways (module docstring). ``region``:
    one region, or per laser the region of its full fit (the check uses it, and a half fitted on another
    region fails). ``fit_fn(observations, K, names, region) -> (planes, report, region used)``: the fit
    (default :func:`fit`; a test gives a wrong one)."""
    fit_fn = fit_fn or fit
    names = tuple(names)
    region_of = dict(region) if isinstance(region, dict) else {n: region for n in names}
    halves, train, nb = _halves(frames, blocks)
    out: dict = {"blocks": int(nb), "frames": {k: len(v) for k, v in halves.items()},
                 "training_frames": {k: len(v) for k, v in train.items()}, "runs": {}, "blind_to": HELD_OUT_BLIND}
    for a, b in (("even", "odd"), ("odd", "even")):
        res = fit_fn([f.obs for f in train[a]], K, names, "margin") if len(train[a]) else ({}, {}, {})
        planes, used = res[0], (res[2] if len(res) > 2 and res[2] else {})
        frep = ((res[1] if len(res) > 1 and res[1] else {}).get("lasers") or {})
        trained = {n: {"n_points": (frep.get(n) or {}).get("n_points"), "n_views": (frep.get(n) or {}).get("n_observations")}
                   for n in names}
        lasers: dict = {}
        for reg in sorted({region_of.get(n, "margin") for n in planes}):
            group = {n: p for n, p in planes.items() if region_of.get(n, "margin") == reg}
            if group and halves[b]:
                for n, e in residuals(group, [f.obs for f in halves[b]], K, reg).items():
                    lasers[n] = dict(e, region_fit=used.get(n, "margin"), region_checked=reg)
        out["runs"][f"fit_{a}_check_{b}"] = {"fitted": sorted(planes), "lasers": lasers, "trained": trained,
                                             "training_views": len(train[a])}
    per: dict = {}
    for name in names:
        rows = [r["lasers"][name] for r in out["runs"].values() if name in r["lasers"]]
        e: dict = {"n_points": [r.get("n_points") for r in rows], "n_views": [r.get("n_observations") for r in rows],
                   "halves": {k: {"training_views": r["training_views"], "points": r["trained"][name]["n_points"],
                                  "views_with_points": r["trained"][name]["n_views"],
                                  "checked_points": (r["lasers"].get(name) or {}).get("n_points"),
                                  "checked_views": (r["lasers"].get(name) or {}).get("n_observations")}
                              for k, r in out["runs"].items()}}
        if rows:
            e.update(worst_median_abs_mm=round(float(max((r.get("median_abs_mm") or 0.0) for r in rows)), 4),
                     worst_p95_abs_mm=round(float(max((r.get("p95_abs_mm") or 0.0) for r in rows)), 4))
        if region_of.get(name, "margin") != "margin":
            e.update(ok=False, verdict=f"{name} was fitted on board + margin (fallback): it was not checked as a pair "
                                       "of half fits on the margin, so the held-out check says nothing about it")
        elif not rows:
            e.update(ok=False, verdict=f"held-out check not possible: {name} was not fitted on either half")
        elif len(rows) < 2:
            e.update(ok=False, verdict=f"{name} was fitted on one half only: checked one way, not both")
        elif any((r.get("n_points") or 0) < HELD_OUT_MIN_POINTS or (r.get("n_observations") or 0) < HELD_OUT_MIN_VIEWS
                 for r in rows):
            e.update(ok=False, verdict=f"too few held-out points or views for {name} (needs {HELD_OUT_MIN_POINTS} "
                                       f"points in {HELD_OUT_MIN_VIEWS} views each way)")
        elif any(r["region_fit"] != r["region_checked"] for r in rows):
            e.update(ok=False, verdict=f"{name} was fitted on another region in a half than in the full fit")
        elif not all(bool(r.get("ok")) for r in rows):
            e.update(ok=False, verdict=f"{name} FAILS: the halves disagree (median {e['worst_median_abs_mm']:.3f} mm, "
                                       f"limit {lpn.CHECK_OK_MEDIAN_MM} mm)")
        else:
            e.update(ok=True, verdict="ok")
        per[name] = e
    out["lasers"] = per
    return out


def compare(new: dict[str, LaserPlane], old: dict[str, LaserPlane], depth_mm: float = OFFSET_DEPTH_MM) -> dict:
    """Per laser in both: angle between the normals (deg) and the offset (mm) at ``depth_mm``: the point
    of the old plane nearest ``(0, 0, depth_mm)``, measured from the new plane (signed)."""
    out: dict = {}
    for n, p in new.items():
        q = old.get(n)
        if q is None:
            continue
        x0 = np.array([0.0, 0.0, float(depth_mm)])
        on_old = x0 - (float(q.normal @ x0) + q.d) * q.normal
        out[n] = {"angle_deg": round(float(np.degrees(np.arccos(np.clip(abs(float(p.normal @ q.normal)), 0.0, 1.0)))), 4),
                  "offset_at_300mm_mm" if depth_mm == OFFSET_DEPTH_MM else f"offset_at_{depth_mm:g}mm_mm":
                      round(float(p.distance(on_old[None])[0]), 4)}
    return out


def views_report(frames: Sequence[Frame], spec: CharucoSpec, K: np.ndarray, image_size: tuple[int, int]) -> dict:
    """The spread of the views, with the Lasers step's own rules."""
    views = []
    for f in frames:
        p = _pose_numbers(f.obs.T_cb, spec, K)
        views.append(SimpleNamespace(face=p["face"], tilt_deg=p["tilt_deg"], distance_mm=p["distance_mm"],
                                     center_uv=p["center_uv"], image_size=image_size))
    step_views: list = []
    for v in views:  # the views the step would take as new, in time order
        if guide.novelty(v, step_views)[0]:
            step_views.append(v)
    dist = np.array([v.distance_mm for v in views]) if views else np.zeros(0)
    tilt = np.array([v.tilt_deg for v in views]) if views else np.zeros(0)
    div = guide.diversity("lasers", views)
    missing = [b for b in ("near", "mid", "far") if div[b] == 0]
    if not any(div[f"tilt_{t}"] for t in guide.TILT_NAMES):
        missing.append("tilted")
    return {"n": len(views), "step_distinct_views": len(step_views),
            "fit_distinct_poses": lpn._count_distinct_poses([f.obs.T_cb for f in frames]),
            "distance_mm": None if not len(dist) else {"min": round(float(dist.min()), 1), "max": round(float(dist.max()), 1),
                                                         "std": round(float(dist.std()), 1)},
            "tilt_deg": None if not len(tilt) else {"max": round(float(tilt.max()), 1), "median": round(float(np.median(tilt)), 1)},
            "diversity": div, "missing": missing}


def evaluate(accepted: Sequence[Frame], su: Setup, old_planes: dict[str, LaserPlane] | None = None) -> dict:
    """From the accepted frames: the kept poses, the fit, the gates, the held-out check and the verdict.
    ``{"planes", "kept", "lasers", "families", "fallback", "views", "held_out", "vs_calibration",
    "problems", "warnings", "sufficient"}``."""
    names = su.names
    kept = distinct(accepted)
    observations = [f.obs for f in kept]
    planes, rep, used = fit(observations, su.K, names, su.region) if observations else ({}, {"lasers": {}}, {})
    lasers = {}
    for n in names:
        e = (rep.get("lasers") or {}).get(n) or {}
        lasers[n] = {k: e.get(k) for k in ("ok", "reason", "rms_mm", "n_points", "n_inliers", "n_observations",
                                           "n_distinct_poses", "inlier_fraction", "normal_std_deg", "d_std_mm",
                                           "intercept_mm", "gates_failed", "margin_reason", "fallback_refused") if k in e}
        lasers[n]["ok"] = n in planes
        lasers[n]["region_used"] = used.get(n)
    fams = rep.get("families") or {}
    views = views_report(kept, su.spec, su.K, tuple(int(v) for v in su.rect.image_size))
    ho = held_out(kept, su.K, names, {n: used.get(n, su.region) for n in names}) if len(kept) >= 2 else None
    problems = []
    fallback = rep.get("fallback") or {}
    if fallback:
        problems.append("fitted on board + margin, not the margin alone (the printed pattern biases the line): "
                        + ", ".join(fallback))
    for n in names:
        if n in planes:
            continue
        e = lasers[n]
        if e.get("gates_failed"):
            problems.append(f"{n} fails the gates: " + "; ".join(e["gates_failed"]))
        else:
            problems.append(f"{n} NOT fitted: {NOT_ON_MARGIN} ({e.get('reason')})")
    if views["step_distinct_views"] < MIN_VIEWS:
        problems.append(f"the views are too alike: the Lasers step would count {views['step_distinct_views']} "
                        f"different views, it needs {MIN_VIEWS}")
    if ho is None:
        problems.append("held-out check not possible: fewer than 2 kept views")
    else:
        for n in names:
            h = ho["lasers"][n]
            if not h["ok"] and n in planes:
                problems.append(f"held-out: {h['verdict']}")
    warnings = []
    if MIN_VIEWS <= views["step_distinct_views"] < TARGET_VIEWS:
        warnings.append(f"only {views['step_distinct_views']} views the Lasers step would count as different "
                        f"(it asks for {TARGET_VIEWS})")
    if views["missing"]:
        warnings.append("no view " + ", ".join(views["missing"]) + " (the Lasers step's distance and tilt bins)")
    return {"planes": planes, "kept": kept, "lasers": lasers,
            "families": {f: {k: v.get(k) for k in ("names", "planes_found", "n_points", "intercepts_mm",
                                                   "n_points_near_other_sheet") if k in v} for f, v in fams.items()},
            "fallback": fallback or None, "views": views, "held_out": ho,
            "vs_calibration": compare(planes, dict(old_planes or {})),
            "problems": problems, "warnings": warnings, "sufficient": not problems}


def run(rec_path: str | Path, calib: ScannerCalibration, spec: CharucoSpec, *, names: Sequence[str] = FOUR, step: int = 3,
        paper: str = "letter", region: str = "margin", max_rms: float = MAX_RMS_PX, min_corners: int = MIN_CORNERS,
        stereo_check: bool = True, progress: Callable[[int, int], None] | None = None) -> dict:
    """Everything: ``{"usable", "reasons", "planes": {name: LaserPlane.to_dict()}, "report": {...}}``
    (module docstring)."""
    if int(step) < 1:
        raise ValueError("step must be >= 1")
    names = tuple(names)
    reader = RecordingReader(rec_path)
    if len(reader) == 0:
        raise ValueError(f"recording {rec_path} has no frames")
    cf._check_size(reader, calib.stereo)
    su = make_setup(calib, spec, names, paper=paper, region=region, max_rms=max_rms, min_corners=min_corners,
                    stereo_check=stereo_check)
    kinds = reader.kinds()
    lit = [i for i, k in enumerate(kinds) if k in LASER_KINDS]
    counts = dict.fromkeys(GATES, 0)
    counts["no_lasers_kind"] = int(len(kinds) - len(lit))
    looked = set(lit[::int(step)])
    # the board is found only where it is used: the frames looked at and their two neighbours (the speed)
    needed = sorted({q for p in looked for q in (p - 1, p, p + 1) if 0 <= q < len(reader)})
    accepted: list[Frame] = []
    rows: list[dict] = []
    tracks: dict[int, SimpleNamespace | None] = {}
    pending: tuple | None = None  # (frame, position, corners, speed before): waits for the next frame's speed

    def settle(item: tuple, after: tuple) -> None:
        f, _, corners, before = item
        obs, why, info = examine(f, su, (before, after), corners=corners)
        info["refused"] = why
        rows.append(info)
        if why is not None:
            counts[why] += 1
        else:
            accepted.append(Frame(int(f.index), float(f.t_host), obs, info))

    for k, (p, f) in enumerate(zip(needed, reader.iter_ahead(needed))):
        left = su.rect.rectify_left(f.left)
        corners = detect_charuco(left, su.spec)
        tracks[p] = _track(f.t_host, corners[0], corners[1], left.shape[1::-1]) if len(corners[1]) >= 4 else None
        here = motion(tracks[p - 1], tracks[p]) if p - 1 in tracks else (None, None)
        if pending is not None and pending[1] == p - 1:
            settle(pending, here)
            pending = None
        if p in looked:
            pending = (f, p, corners, here)
        if progress is not None:
            progress(k, len(needed))
    if pending is not None:  # the last frame of the recording: nothing after it to move to
        settle(pending, (True, None))
    tracks.clear()
    ev = evaluate(accepted, su, dict(calib.lasers or {}))
    kept = ev["kept"]
    counts["near_duplicate"] = len(accepted) - len(kept)
    report = {
        "recording": str(rec_path), "frames_in_recording": len(reader), "frames_looked_at": len(looked),
        "frames_read": len(needed), "gates_note": GATES_NOTE,
        "step": int(step), "names": list(names), "board": spec.describe(), "paper": paper, "region": region,
        "gates": {"max_rms_px": max_rms, "max_corners_dropped": MAX_DROPPED_SHARE, "min_corners": min_corners, "max_edge_px": MAX_EDGE_PX,
                  "max_speed_px_s": guide.LASER_STEADY_PX / guide.LASER_STEADY_S, "speed_floor_px": guide.SPEED_FLOOR_PX,
                  "min_points_per_laser_per_view": lpn.MIN_POINTS_PER_OBS, "min_inlier_fraction": MIN_INLIER_FRACTION,
                  "max_plane_rms_mm": MAX_PLANE_RMS_MM, "min_plane_points": MIN_PLANE_POINTS,
                  "min_plane_poses": MIN_PLANE_POSES, "max_normal_std_deg": MAX_NORMAL_STD_DEG, "max_centroid_std_mm": MAX_CENTROID_STD_MM,
                  "held_out_min_points": HELD_OUT_MIN_POINTS, "held_out_min_views": HELD_OUT_MIN_VIEWS},
        "refused": counts, "accepted": len(accepted), "kept": len(kept), "kept_indices": [f.index for f in kept],
        **{k: ev[k] for k in ("lasers", "families", "fallback", "views", "sufficient", "problems", "warnings",
                              "held_out", "vs_calibration")},
        "per_frame": rows,
    }
    return {"usable": bool(ev["sufficient"]), "reasons": list(ev["problems"]),
            "planes": {n: p.to_dict() for n, p in ev["planes"].items()}, "report": _jsonable(report)}


def _jsonable(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, (np.floating, np.integer, np.bool_)):
        return x.item()
    return x


def summary(result: dict) -> str:
    """The short plain-text summary (the verdict first)."""
    r = result["report"]
    out = []
    if r.get("fallback"):
        out.append("NOT USABLE: " + ", ".join(r["fallback"]) + " fitted on board + margin (fallback), not the margin alone")
    out.append("SUFFICIENT" if r["sufficient"] else "NOT SUFFICIENT: " + "; ".join(r["problems"]))
    src = r.get("sources")
    if src:
        out.append("read with: " + ", ".join(f"{k} from {v}" for k, v in src.items()))
    out.append("note: " + r.get("gates_note", GATES_NOTE))
    out += [f"recording: {r['recording']}",
            f"frames: {r['frames_in_recording']} in the recording, {r['frames_looked_at']} looked at, "
            f"{r['accepted']} accepted, {r['kept']} kept as distinct poses",
            "refused: " + ", ".join(f"{k} {v}" for k, v in r["refused"].items() if v)]
    v = r["views"]
    if v["distance_mm"]:
        out.append(f"views: distance {v['distance_mm']['min']:.0f}-{v['distance_mm']['max']:.0f} mm, tilt up to "
                   f"{v['tilt_deg']['max']:.0f} deg, {v['step_distinct_views']} the Lasers step would count as different")
    ho = (r.get("held_out") or {}).get("lasers") or {}
    cmp_ = r.get("vs_calibration") or {}
    for n in r["names"]:
        e = r["lasers"][n]
        h = ho.get(n) or {}
        halves = "; ".join(f"{k}: {v['points'] or 0} points in {v['views_with_points'] or 0} of {v['training_views']} views"
                           for k, v in (h.get("halves") or {}).items())
        if not e.get("ok"):
            out.append(f"  {n}: NOT fitted ({e.get('reason') or NOT_ON_MARGIN})")
            if halves:
                out.append(f"    halves: {halves}")
            continue
        inl = e.get("inlier_fraction")
        line = (f"  {n}: rms {e.get('rms_mm', float('nan')):.3f} mm, inliers "
                f"{'?' if inl is None else f'{100 * inl:.0f} %'}, {e.get('n_points')} points in "
                f"{e.get('n_observations')} views ({e.get('region_used')})")
        if h:
            line += (f"; held-out median {h['worst_median_abs_mm']:.3f} mm ok" if h.get("ok")
                     else f"; held-out: {h.get('verdict')}")
        if n in cmp_:
            line += f"; vs calibration {cmp_[n]['angle_deg']:.3f} deg, {cmp_[n]['offset_at_300mm_mm']:+.3f} mm at 300 mm"
        out.append(line)
        if halves:
            out.append(f"    halves: {halves}")
    if r.get("held_out"):
        out.append("note: " + r["held_out"]["blind_to"])
    out += [f"warning: {w}" for w in r["warnings"]]
    return "\n".join(out)


def _is_calibration_path(out: Path, calib_path: Path) -> bool:
    try:
        same = out.resolve() == calib_path.resolve()
    except OSError:
        same = False
    return same or out.name.lower() == "calibration.json"


def sources(rec: Path, calibration: str | None, paper: str | None) -> tuple[ScannerCalibration, CharucoSpec, str, dict, list]:
    """``(calibration, board, paper, {what: where from}, warnings)``: the recording's own first (module docstring)."""
    meta = RecordingReader(rec).meta
    warns: list[str] = []
    src: dict = {}
    own = rec / "calibration.json"
    if calibration:
        cpath = Path(calibration).expanduser()
        src["calibration"] = f"--calibration {cpath}"
        if own.is_file():
            a = ScannerCalibration.load(cpath).stereo.to_dict()
            b = ScannerCalibration.load(own).stereo.to_dict()
            if json.dumps(a, sort_keys=True) != json.dumps(b, sort_keys=True):
                warns.append(f"--calibration differs from the recording's own calibration.json ({own}): the frames "
                             "were made with the recording's")
    elif own.is_file():
        cpath = own
        src["calibration"] = f"the recording's own {own}"
    else:
        cpath = DEFAULT_CALIBRATION.expanduser()
        src["calibration"] = f"{cpath} (the recording has no calibration.json)"
    calib = ScannerCalibration.load(cpath)
    cfg = None
    if meta.get("board"):
        spec = CharucoSpec(**meta["board"])
        src["board"] = "the recording's meta.json"
    else:
        from ohs.app.config import load_config  # reads only

        cfg = load_config()
        spec = cfg.board.spec()
        src["board"] = "the configuration (the recording does not say)"
    if paper:
        src["paper"] = "--paper"
    elif meta.get("paper"):
        paper = str(meta["paper"])
        src["paper"] = "the recording's meta.json"
    else:
        if cfg is None:
            from ohs.app.config import load_config

            cfg = load_config()
        paper = str(cfg.board.paper)
        src["paper"] = "the configuration (the recording does not say)"
    src["calibration_path"] = str(cpath)
    return calib, spec, str(paper).lower(), src, warns


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="Note: " + GATES_NOTE + ".")
    ap.add_argument("recording")
    ap.add_argument("--out", required=True, help="the output JSON (never a calibration file; e.g. planes.candidate.json)")
    ap.add_argument("--calibration", default=None,
                    help="read only (default: the recording's own calibration.json, else ~/.ohs/calibration.json)")
    ap.add_argument("--step", type=int, default=3, help="every n-th frame that holds the laser lines")
    ap.add_argument("--names", default=",".join(FOUR), help="the lasers, in the configuration's order")
    ap.add_argument("--paper", default=None, help="letter or a4 (default: the recording's, else the configuration's)")
    ap.add_argument("--max-rms", type=float, default=MAX_RMS_PX)
    ap.add_argument("--min-corners", type=int, default=MIN_CORNERS)
    ap.add_argument("--no-stereo-check", action="store_true")
    args = ap.parse_args(argv)
    rec = Path(args.recording)
    out = Path(args.out).expanduser()
    guarded = [DEFAULT_CALIBRATION.expanduser(), rec / "calibration.json"]
    if args.calibration:
        guarded.append(Path(args.calibration).expanduser())
    if any(_is_calibration_path(out, c) for c in guarded):
        ap.error("the output must not be a calibration file: this tool never writes the calibration")
    calib, spec, paper, src, warns = sources(rec, args.calibration, args.paper)
    names = tuple(n.strip() for n in args.names.split(",") if n.strip())

    t0 = [time.monotonic()]
    told = [False]

    def bar(k: int, n: int) -> None:
        if k == 10 and not told[0]:  # the expected run time, from the first frames
            left_s = (time.monotonic() - t0[0]) / 10.0 * (n - 10)
            if left_s > 60:
                print(f"\rreading {n} frames: about {left_s / 60:.0f} min more", file=sys.stderr, flush=True)
            told[0] = True
        if k % 100 == 0 or k == n - 1:
            print(f"\r{k + 1}/{n} frames", end="", file=sys.stderr, flush=True)

    result = run(rec, calib, spec, names=names, step=args.step, paper=paper, max_rms=args.max_rms,
                 min_corners=args.min_corners, stereo_check=not args.no_stereo_check, progress=bar)
    print(file=sys.stderr)
    result["report"]["sources"] = {k: v for k, v in src.items() if k != "calibration_path"}
    result["report"]["calibration_read"] = src["calibration_path"]
    result["report"]["warnings"] = warns + result["report"]["warnings"]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(summary(result))
    print(f"written: {out}")
    return 0 if result["report"]["sufficient"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
