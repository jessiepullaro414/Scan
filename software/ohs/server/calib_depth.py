"""The depth error of each laser while its views are taken (X4r-11 3b): the Lasers step's own fit, redone off the camera
loop each time a view is added or removed.

Each added view's frames (the one-laser frames when the session lit the lasers one at a time, else the view's own
frame) are turned into board observations as the step's solve does (:func:`ohs.app.calib_flow.
laser_observations_from_recording`), once per view, in a thread of its own; then the planes are fitted from every
view's observations (:func:`ohs.calib.laser_planes.fit_laser_planes`, the margin points, with the step's stereo
filter; not the step's refit on the pattern for a laser the margin alone cannot fit: that laser shows no number here) and each laser's depth error
is taken (:func:`ohs.calib.laser_planes.depth_error_mm`, worst along the line at 300 mm, leaving one view out). The
camera loop and the session's lock are never held for it: the session hands over the frames and reads the last result.
The number changes only when a view is added or removed, never between two frames.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from typing import Any, Callable, Sequence

from ohs.server.util import LatestWorker

log = logging.getLogger(__name__)


class LiveDepth:
    """Per laser, the depth error its fit leaves so far; see the module docstring.

    ``calib``: the scanner calibration the step runs with (its stereo pair rectifies the frames); ``spec``, ``paper``:
    the board; ``names``: the configured lasers; ``on_result``: called (from the worker thread) after each refit.
    """

    def __init__(self, calib: Any, spec: Any, paper: str, names: Sequence[str],
                 on_result: Callable[[], None] | None = None, margin_mm: float = 5.0) -> None:
        from ohs.app.calib_flow import _default_laser_params  # the step's own (its solve sees the same lines)
        from ohs.vision.laser import lines_per_family
        from ohs.vision.rectify import Rectifier

        self._rect = Rectifier(calib.stereo, 1.0)
        self._K = self._rect.K
        self._size = tuple(int(v) for v in calib.stereo.image_size)
        self._base = float(calib.stereo.baseline)
        lp = _default_laser_params(self._rect.image_size)
        need = lines_per_family(names)
        self._lp = replace(lp, lines_per_family=need) if lp.lines_per_family < need else lp
        self._lp_one = replace(self._lp, lines_per_family=1)
        self._spec, self._paper, self._names, self._margin = spec, paper, tuple(names), float(margin_mm)
        self._on_result = on_result
        self._lock = threading.Lock()
        self._pending: dict[int, list] = {}  # view index -> [(laser or None, left, right)], not yet observed
        self._obs: dict[int, list] = {}  # view index -> its observations
        self._keep: set[int] = set()  # the session's views now
        self._result: dict[str, dict] = {}
        self._failed: set[int] = set()  # views whose reading failed once (retried once, then not used)
        self._views_fitted = 0
        self.last_s: float | None = None  # how long the last refit took (s), for the log and the tests
        self._worker = LatestWorker("laser depth refit", lambda _: self._run())

    # ------------------------------------------------------------------ the session's side (cheap)
    def add(self, index: int, frame: Any, lit: Sequence[tuple[str, Any]] | None) -> None:
        """A view was added: its frames (the session's own; nothing is computed here)."""
        rows = [(str(laser), f.left, f.right) for laser, f in lit] if lit else [(None, frame.left, frame.right)]
        with self._lock:
            self._pending[int(index)] = rows
            self._keep.add(int(index))
        self._worker.submit(True)

    def remove(self, index: int) -> None:
        with self._lock:
            self._keep.discard(int(index))
            self._pending.pop(int(index), None)
            self._obs.pop(int(index), None)
            self._failed.discard(int(index))
        self._worker.submit(True)

    def result(self) -> dict[str, dict]:
        """Per laser: ``{"depth_mm": float | None, "views": n, "why": None | "views" | "fit" | "lever" | "picture"}``
        from the last refit (empty before the first); ``why`` says why there is no number: fewer than 4 views with its
        line, the fit refused it, its sheet cannot measure depth well (its own message), its line not in the picture at
        300 mm."""
        with self._lock:
            return {n: dict(r) for n, r in self._result.items()}

    def close(self) -> None:
        self._worker.close(timeout=5.0)

    # ------------------------------------------------------------------ the worker
    def _observe(self, rows: list) -> list:
        """One view's observations, as the step's solve makes them (its stereo filter included)."""
        from ohs.app.calib_flow import _stereo_filter
        from ohs.calib.laser_planes import make_observation
        from ohs.vision.laser import extract_laser_lines

        obs = []
        for laser, left, right in rows:
            lp = self._lp if laser is None else self._lp_one
            left_r, right_r = self._rect.rectify(left, right)
            lines = extract_laser_lines(left_r, lp)
            o = make_observation(left_r, self._K, self._spec, lines.as_dict(), self._margin, region="margin",
                                 paper=self._paper)
            if o is not None:
                if laser is not None:
                    o.lit = laser
                # the step's own filter (calib_flow.laser_observations_from_recording, stereo_validate on by default)
                _stereo_filter(o, extract_laser_lines(right_r, lp), self._K, self._base, lp.stereo_tol_px)
                obs.append(o)
        return obs

    def _run(self) -> None:
        from ohs.calib.laser_planes import DEPTH_MIN_VIEWS, depth_error_mm, fit_laser_planes
        from ohs.vision.laser import sheet_report

        t0 = time.perf_counter()
        with self._lock:
            todo = dict(self._pending)
            self._pending.clear()
        for idx, rows in todo.items():
            try:
                obs = self._observe(rows)
            except Exception:  # once more at the next refit, then the view is not used (its words: "views")
                log.exception("laser depth refit: view %d could not be read", idx)
                with self._lock:
                    if idx in self._keep and idx not in self._failed:
                        self._failed.add(idx)
                        self._pending[idx] = rows
                        self._worker.submit(True)
                    continue
            with self._lock:
                if idx in self._keep:
                    self._obs[idx] = obs
        with self._lock:
            views = [self._obs[i] for i in sorted(self._obs)]
        observations = [o for v in views for o in v]
        out: dict[str, dict] = {}
        try:
            if observations:
                planes, report = fit_laser_planes(observations, self._K, names=self._names, region="margin")
                for n in self._names:
                    e = (report.get("lasers") or {}).get(n) or {}
                    depth, why = None, None
                    k = int(e.get("n_observations", 0))
                    if n not in planes:
                        why = "views" if k < DEPTH_MIN_VIEWS else "fit"
                    elif sheet_report(planes[n], self._K, self._base)["measures"] != "ok":
                        why = "lever"
                    else:
                        depth = depth_error_mm(e.get("normal"), float(e.get("d") or 0.0), e.get("view_planes"),
                                               self._K, self._size, self._base)
                        if depth is None:
                            why = "views" if e.get("view_planes") is None else "picture"
                    out[n] = {"depth_mm": None if depth is None else round(depth, 2), "views": k, "why": why}
        except Exception:  # no number rather than an old one
            log.exception("laser depth refit failed")
            out = {n: {"depth_mm": None, "views": 0, "why": "fit"} for n in self._names}
        self.last_s = time.perf_counter() - t0
        log.info("laser depth refit: %d views, %d observations, %.2f s: %s", len(views), len(observations),
                 self.last_s, {n: r["depth_mm"] for n, r in out.items()})
        with self._lock:
            self._result = out
            self._views_fitted = len(views)
        if self._on_result is not None:
            self._on_result()
