"""Too close for the live depth: what the distance gauge says when the part comes nearer than the depth can measure.

The live depth (``live.depth_min_mm`` .. ``live.depth_max_mm``, 150-450 mm) has no answer for a surface nearer than
its near limit: such a surface drops out of the depth, and :func:`ohs.server.imaging.central_distance` (the median of
the valid depth in the middle of the picture) then reads whatever is behind it, or nothing. So the gauge could say
"Good distance" with the part 110 mm from the cameras.

:class:`NearCheck` is a second, very small stereo match of the same rectified pair: a quarter of the live width (160 x
100 at the usual 640 x 400), searched from :data:`NEAR_FLOOR_MM` (80 mm) out to past the far limit, with the
left-right check on, a few times a second (:data:`NEAR_HZ`). In the middle 40 % of the scanner's view it counts the
pixels it measured nearer than the near limit. That box is the gauge's, moved right by half the disparity of the near
limit: the middle between the two cameras at that distance. In the left picture's own middle a surface nearer than
~130 mm is outside the right camera's view and could not be measured at all; in the moved box both cameras see it down
to ~110 mm. (Measured on the owner's recording of 2026-12-16: with the unmoved box the share near at 61-63 s was 2-13 %,
with the moved one 29-48 %; a live-size match of the same frames down to 90 mm agrees with the near median within 3 mm.)

The rule (:class:`NearGauge`): "too close" when at least :data:`ENTER_SHARE` of the middle box measures nearer than the
near limit AND those near pixels are at least :data:`NEAR_OF_MEASURED` of what the small match measured there. It stays
"too close" until the share falls under :data:`LEAVE_SHARE` and :data:`HOLD_S` has passed since the last reading that
was too close (no flicker; gone again about half a second after moving back). A middle with nothing measured (dark,
shiny, empty) has no near pixels: never "too close", the gauge says "No surface" as before. A finger or a cable at the
edge is outside the middle box or too small a share of it.

While too close the reported ``distance_mm`` is the median of the near pixels (under the near limit, so no client's
zones say "Good distance"). Nothing else changes: not the depth, the tracking, the fusion, the recording or the mesh;
this is only what the person is told.

**Where "Too close" starts** (``too_close_mm``, sent beside ``distance_mm``): :data:`GAUGE_MARGIN_MM` past the nearest
depth the scan's frames really reach (:func:`too_close_line`). In a scan that is the pipeline's
``FramePipeline.near_end_mm``: about 104 mm when the closer search ("Near depth", ``ohs.app.pipeline``) can run, so
"Too close" under about 114 mm; else the depth's own near limit (150 mm: near search off, marker mode, a person's own
limit, or its matcher could not be had), so under 160 mm. Before recording the closer search is not running; the
gauge then says what the scan about to start will reach (:func:`scan_near_end_mm`, the default markerless scan), so the
words do not change when the recording starts. Between that end and the line the part is measured but the gauge
already warns, on purpose. Once under the line the line sent is :data:`GAUGE_HOLD_MM` further out until the distance
passes it: a hand that hovers at the line does not make the words flicker. The small check above still counts
pixels nearer than the live depth's own limit (150 mm), so its number is right between the two.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

__all__ = ["LiveDistance", "NearCheck", "NearGauge", "NearReading", "NEAR_HZ", "ENTER_SHARE", "LEAVE_SHARE",
           "NEAR_OF_MEASURED", "HOLD_S", "NEAR_FLOOR_MM", "GAUGE_MARGIN_MM", "GAUGE_HOLD_MM", "too_close_line",
           "scan_near_end_mm"]

log = logging.getLogger(__name__)

NEAR_HZ = 5.0  # small matches per second (live follows about 9 frames/s)
NEAR_WIDTH = 160  # px: the small match's image width (a quarter of the live 640)
NEAR_FLOOR_MM = 80.0  # the nearest distance searched
ENTER_SHARE = 0.20  # of the middle box measured nearer than the near limit: too close
LEAVE_SHARE = 0.10  # under this (and HOLD_S after the last too-close reading): no longer too close
NEAR_OF_MEASURED = 0.25  # the near pixels' share of everything the small match measured in the middle box
HOLD_S = 0.6  # s that "too close" stays after the last reading that was too close
FRAC = 0.4  # the middle box (as central_distance)
MIN_TEXTURE = 2.0  # DN: local spread (5 x 5 of the small picture) a pixel needs to count as measured
GAUGE_MARGIN_MM = 10.0  # "Too close" under the nearest depth the scan reaches plus this
GAUGE_HOLD_MM = 3.0  # once under the line, the line sent is this much further out until the distance passes it


def too_close_line(near_end_mm: float) -> float:
    """Where the gauge's "Too close" starts for a scan whose depth reaches ``near_end_mm`` (module docstring)."""
    return float(near_end_mm) + GAUGE_MARGIN_MM


def scan_near_end_mm(calib, cfg, mode: str = "markerless") -> float:
    """The nearest depth a live scan in ``mode`` with this calibration and configuration will reach: what
    ``FramePipeline.near_end_mm`` will say, without making the pipeline (for the gauge before recording)."""
    from ohs.app.live import PipelineProcessor
    from ohs.app.pipeline import near_search_wanted
    from ohs.vision.near_depth import near_limit_mm

    p = PipelineProcessor(calib, cfg, mode=mode, use_imu=False, use_lasers=False).params()
    lo = float(p.depth.min_depth_mm)
    if not near_search_wanted(p, lo):
        return lo
    st = calib.stereo
    z = near_limit_mm(float(np.asarray(st.P1)[0, 0]), float(np.linalg.norm(np.asarray(st.T))), int(st.image_size[0]))
    return z if z < lo else lo


@dataclass(frozen=True)
class NearReading:
    near_share: float  # of the middle box: measured nearer than the near limit
    measured_share: float  # of the middle box: measured at all (any distance the small match covers)
    near_mm: float | None  # median distance of the near pixels


class NearCheck:
    """A very small wide-range stereo match of the rectified live pair (module docstring)."""

    def __init__(self, K: np.ndarray, baseline_mm: float, near_mm: float, far_mm: float = 450.0,
                 width: int = NEAR_WIDTH) -> None:
        self.f = float(np.asarray(K)[0, 0])
        self.baseline = abs(float(baseline_mm))
        self.near_mm = float(near_mm)
        self.width = int(width)
        self.far_mm = float(far_mm)
        self._sgbm = None
        self._scale = 1.0
        self._w = 0

    def _setup(self, w: int) -> None:
        s = min(1.0, self.width / float(w))
        fb = self.f * s * self.baseline
        lo = max(0, int(np.floor(fb / (self.far_mm * 1.25))) - 1)
        num = int(np.ceil((fb / NEAR_FLOOR_MM + 2 - lo) / 16.0)) * 16
        self._scale, self._fb, self._lo, self._num = s, fb, lo, num
        self._sgbm = cv2.StereoSGBM_create(minDisparity=lo, numDisparities=num, blockSize=5, P1=8 * 25, P2=32 * 25,
                                           disp12MaxDiff=1, uniquenessRatio=15, speckleWindowSize=0, speckleRange=0,
                                           preFilterCap=31, mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY)

    def measure(self, left_r: np.ndarray, right_r: np.ndarray) -> NearReading | None:
        L, R = np.asarray(left_r), np.asarray(right_r)
        if L.ndim != 2 or L.shape != R.shape or L.size == 0:
            return None
        h, w = L.shape
        if self._sgbm is None or self._w != w:
            self._w = w
            self._setup(w)
        if self._scale < 1.0:
            size = (max(1, int(round(w * self._scale))), max(1, int(round(h * self._scale))))
            L = cv2.resize(L, size, interpolation=cv2.INTER_AREA)
            R = cv2.resize(R, size, interpolation=cv2.INTER_AREA)
        if L.dtype != np.uint8:
            L, R = cv2.convertScaleAbs(L), cv2.convertScaleAbs(R)
        hs, ws = L.shape
        y0, y1 = int(round(hs * (0.5 - FRAC / 2))), int(round(hs * (0.5 + FRAC / 2)))
        # the middle of the scanner's view (half-way between the cameras) at the near limit lies half the disparity
        # right of the left picture's middle; the box there is the one both cameras see down to ~110 mm
        shift = int(round(0.5 * self._fb / self.near_mm))
        x0 = min(ws - 1, int(round(ws * (0.5 - FRAC / 2))) + shift)
        x1 = min(ws, int(round(ws * (0.5 + FRAC / 2))) + shift)
        m = 4  # rows above and below the box: the match window's and the paths' run-in
        r0, r1 = max(0, y0 - m), min(hs, y1 + m)
        c1 = min(ws, x1 + m)  # a match at column u looks only left of u in the right picture
        pad = self._lo + self._num  # SGBM leaves the leftmost minDisparity + numDisparities columns empty
        d = self._sgbm.compute(cv2.copyMakeBorder(L[r0:r1, :c1], 0, 0, pad, 0, cv2.BORDER_REPLICATE),
                               cv2.copyMakeBorder(R[r0:r1, :c1], 0, 0, pad, 0, cv2.BORDER_REPLICATE))[:, pad:]
        c = d[y0 - r0:y1 - r0, x0:x1].astype(np.float32) / 16.0
        u = np.arange(x0, x1, dtype=np.float32)[None, :]
        # a match inside the right picture (not in the padding), not at the end of the search (where noise on a dark
        # picture lands), on a pixel with texture to match (local spread of the small picture >= MIN_TEXTURE)
        ok = (c > max(self._lo, 0.5)) & (u - c >= 2) & (c < self._lo + self._num - 2)
        Lb = L[r0:r1, :c1].astype(np.float32)
        mean = cv2.boxFilter(Lb, -1, (5, 5))
        spread = np.sqrt(np.maximum(cv2.boxFilter(Lb * Lb, -1, (5, 5)) - mean * mean, 0.0))
        ok &= spread[y0 - r0:y1 - r0, x0:x1] >= MIN_TEXTURE
        z = np.where(ok, self._fb / np.maximum(c, 1e-3), np.inf)
        near = ok & (z < self.near_mm)
        n = c.size
        return NearReading(float(near.sum()) / n, float(ok.sum()) / n,
                           float(np.median(z[near])) if near.any() else None)


class NearGauge:
    """The too-close state of the gauge with its hold time (module docstring)."""

    def __init__(self, check: NearCheck | None, hz: float = NEAR_HZ, clock: Callable[[], float] = time.monotonic) -> None:
        self.check = check
        self.period = 1.0 / float(hz)
        self.clock = clock
        self._t_check = -1e9
        self._t_close = -1e9
        self._close = False
        self._near_mm: float | None = None
        self.last: NearReading | None = None
        self.cost_ms = 0.0  # the last small match's time

    def update(self, left_r: np.ndarray | None, right_r: np.ndarray | None) -> None:
        """Measure (at most ``hz`` times a second) and update the state."""
        now = self.clock()
        if self.check is None or left_r is None or right_r is None or now - self._t_check < self.period:
            return
        self._t_check = now
        t0 = time.perf_counter()
        r = self.check.measure(left_r, right_r)
        self.cost_ms = 1e3 * (time.perf_counter() - t0)
        self.feed(r, now)

    def feed(self, r: NearReading | None, now: float) -> None:
        """One reading at time ``now`` (s): the rule with its hold (module docstring)."""
        self.last = r
        near = r is not None and r.near_mm is not None and r.near_share >= NEAR_OF_MEASURED * r.measured_share
        if near and r.near_share >= ENTER_SHARE:
            self._close, self._t_close, self._near_mm = True, now, r.near_mm
        elif self._close and near and r.near_share >= LEAVE_SHARE:
            self._t_close, self._near_mm = now, r.near_mm
        elif self._close and now - self._t_close >= HOLD_S:
            self._close = False

    def reset(self) -> None:
        self._close, self._near_mm, self.last = False, None, None

    @property
    def too_close(self) -> bool:
        return self._close

    def distance(self, central_mm: float | None) -> float | None:
        """The gauge's number: the near pixels' median while too close (under the near limit), else ``central_mm``."""
        return self._near_mm if self._close and self._near_mm is not None else central_mm


class LiveDistance:
    """The gauge's number for one stream of frames (one per thread): :func:`ohs.server.imaging.central_distance` of
    the live depth, or the near pixels' median while too close. Without the rectified pair or its geometry (a test
    double, no calibration) it is ``central_distance`` alone; a small match that fails switches the check off for this
    stream (logged once), it never stops the frame."""

    def __init__(self, near_mm: float, far_mm: float, hz: float = NEAR_HZ,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.near_mm, self.far_mm = float(near_mm), float(far_mm)
        self.gauge = NearGauge(None, hz, clock)
        self._geom: tuple | None = None
        self._line = too_close_line(near_mm)  # until told the scan's near end (set_near_end)
        self._under = False  # the last distance was under the line (the line sent is then GAUGE_HOLD_MM further)

    def set_near_end(self, near_end_mm: float) -> None:
        """The nearest depth the scan's frames reach (``FramePipeline.near_end_mm``, :func:`scan_near_end_mm`)."""
        self._line = too_close_line(near_end_mm)

    @property
    def too_close_mm(self) -> float:
        """Where "Too close" starts now (the status's ``too_close_mm``; module docstring)."""
        return round(self._line + (GAUGE_HOLD_MM if self._under else 0.0), 1)

    def __call__(self, depth: np.ndarray | None, left_r: np.ndarray | None = None, right_r: np.ndarray | None = None,
                 K: np.ndarray | None = None, baseline: float | None = None) -> float | None:
        from ohs.server.imaging import central_distance

        central = central_distance(depth)
        if self._geom != "off" and K is not None and baseline:
            geom = (float(np.asarray(K)[0, 0]), abs(float(baseline)))
            if geom != self._geom:
                self._geom = geom
                self.gauge.check = NearCheck(K, geom[1], self.near_mm, self.far_mm)
        try:
            self.gauge.update(left_r, right_r)
        except Exception:
            log.exception("the too-close check failed: the distance gauge goes on without it")
            self._geom, self.gauge.check = "off", None
            self.gauge.reset()
        d = self.gauge.distance(central)
        self._under = d is not None and d < self.too_close_mm
        return d
