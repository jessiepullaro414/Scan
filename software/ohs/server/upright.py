"""Do the motion sensor's readings say the cameras are mounted upside down? (the notice of ``[camera] upside_down``)

The app never switches the setting by itself: when this says yes for a scan or a calibration's views, and the
setting is off, the app offers to switch it on, once (``Studio.offer_upside_down``). Nothing here changes a
recording, a calibration or a computation: it only reads the IMU samples the scan or the calibration already gets.

**One reading.** The accelerometer at rest reads the opposite of gravity: about ``-9.8`` m/s^2 on the cameras' y
axis (y points down in the picture) while a scanner the right way up is held level. A reading counts only when it is
close to 1 g (``|a|`` within :data:`REST_TOL` of 9.81: the hand's own accelerations are small), turned into the
cameras' axes by the motion-sensor calibration's ``R_ci`` when there is one (else the sensor's axes are taken as the
cameras', as the build mounts it). It says

* *upside down* when ``a_y / |a| >= COS_DECIDE`` (the picture's up points within 60 degrees of straight down),
* *upright* when ``a_y / |a| <= -COS_DECIDE``,
* nothing otherwise: the scanner pointed down at a table (gravity along the optical axis) or held on its side
  (gravity along x) cannot tell, and such readings still count against "a clear majority".

**The rule (strict).** Upside down for a clear majority: at least :data:`SHARE` of all counted readings (the ones that
cannot tell included) say upside down, at least :data:`RATIO` times as many as say upright, out of at least
:data:`SCAN_MIN_SAMPLES` readings (about 1 s of a scan at 416 Hz), or, for a calibration, one reading per captured
view (the mean of the samples within :data:`VIEW_WINDOW_S` of the view's frame) and at least :data:`VIEW_MIN` views.
A scanner used upside down only for a while, pointed down most of the time, or turned on purpose for a few views
does not trigger it.
"""
from __future__ import annotations

import threading
from typing import Any, Sequence

import numpy as np

__all__ = ["UprightVote", "G", "REST_TOL", "COS_DECIDE", "SHARE", "RATIO", "SCAN_MIN_SAMPLES", "VIEW_MIN",
           "VIEW_WINDOW_S"]

G = 9.81
#: m/s^2: a reading counts when its length is within this of 1 g
REST_TOL = 1.5
#: a_y / |a| at or beyond this: the picture is upside down (or upright): within 60 degrees of vertical
COS_DECIDE = 0.5
#: the share of the counted readings that must say upside down
SHARE = 2.0 / 3.0
#: ... and this many times as many as say upright
RATIO = 4.0
#: a scan: at least this many counted readings
SCAN_MIN_SAMPLES = 400
#: a calibration: at least this many views with a reading
VIEW_MIN = 3
#: seconds either side of a view's frame time whose samples make its reading
VIEW_WINDOW_S = 0.1


class UprightVote:
    """Counts readings that say upside down, upright, or cannot tell (thread-safe; a few vector operations per batch)."""

    def __init__(self, R_ci: Any = None, per_view: bool = False) -> None:
        self.R = None if R_ci is None else np.asarray(R_ci, np.float64).reshape(3, 3)
        self.per_view = bool(per_view)
        self._lock = threading.Lock()
        self._n = {"turned": 0, "upright": 0, "counted": 0}

    def _classify(self, acc: np.ndarray) -> tuple[int, int, int]:
        a = np.asarray(acc, np.float64).reshape(-1, 3)
        if self.R is not None:
            a = a @ self.R.T
        norm = np.linalg.norm(a, axis=1)
        rest = np.isfinite(norm) & (np.abs(norm - G) <= REST_TOL)
        if not rest.any():
            return 0, 0, 0
        c = a[rest, 1] / norm[rest]
        return int((c >= COS_DECIDE).sum()), int((c <= -COS_DECIDE).sum()), int(rest.sum())

    def _count(self, turned: int, up: int, counted: int) -> None:
        with self._lock:
            self._n["turned"] += turned
            self._n["upright"] += up
            self._n["counted"] += counted

    def add(self, samples: Sequence[Any]) -> None:
        """A scan's IMU samples (``ImuSample``: ``accel`` in the sensor's axes, m/s^2), each a reading."""
        if not samples:
            return
        self._count(*self._classify(np.array([s.accel for s in samples], np.float64)))

    def add_view(self, history: Sequence[Any], t: float) -> None:
        """A calibration view at host time ``t``: one reading, the mean of the samples within :data:`VIEW_WINDOW_S`."""
        near = [s.accel for s in history if abs(float(s.t_host) - float(t)) <= VIEW_WINDOW_S]
        if not near:
            return
        self._count(*self._classify(np.mean(np.array(near, np.float64), axis=0)))

    def counts(self) -> dict:
        with self._lock:
            return dict(self._n)

    def says_turned(self) -> bool:
        n = self.counts()
        need = VIEW_MIN if self.per_view else SCAN_MIN_SAMPLES
        return (n["counted"] >= need and n["turned"] >= SHARE * n["counted"]
                and n["turned"] >= RATIO * n["upright"])
