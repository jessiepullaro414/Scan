"""The detail probe decides as it did before the tracker's small border (FEATURE_PLAN X4g).

At the start of a scan the pipeline tracks each frame twice: on the filtered depth, and by a second tracker on the
raw depth where the filter dropped it (``ohs.app.pipeline``, "Detailed parts"). A frame the filtered depth cannot
hold, while the second tracker holds it, hands the scan to the second tracker. Since X4g the tracker registers a
frame again on a small border when the full border failed (``info["sparse_model"]``). For the probe's decision such a
frame counts as lost, as it was before: otherwise a detailed part with dots, whose frame the small border rescues,
would stay on the filtered depth (the scorecard's hard-speck: 2 mm worse at its worst pose, 2026-12-14).
"""
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs.app import pipeline as P  # noqa: E402
from ohs.app.pipeline import FramePipeline, PipelineParams  # noqa: E402
from ohs.sim.nominal import nominal_calibration  # noqa: E402
from ohs.types import TrackResult  # noqa: E402

DT = 1 / 30.0
FIRST = (True, {"first_frame": True})
STRONG = (True, {"trans_strength": 3e-3})
#: registered on the small border only (the full border failed), holding the pose well / badly
SMALL = (True, {"trans_strength": 3e-3, "sparse_model": True})
SMALL_WEAK = (True, {"trans_strength": 1e-5, "sparse_model": True})
LOST = (False, {"reason": "few_inliers", "sparse_model": False})


class _Fake:
    """Stands in for MarkerlessTracker: gives the scripted ``(ok, info)`` results in turn."""

    model_status = "fake"

    def __init__(self, script):
        self.script = list(script)
        self.closed = False
        self.detail_mode, self.detail_frame = False, None
        self.last_result = None
        self._n_lost, self._R_acc = 0, np.eye(3)
        self.restarted = None

    def track(self, depth, intensity, t, R_prior, alt_depth=None):
        ok, info = self.script.pop(0)
        self.last_result = TrackResult(np.eye(4), ok, dict(info))
        return self.last_result

    def restart(self, frames):
        self.restarted = len(frames)

    def close(self):
        self.closed = True


def _probe_frames(monkeypatch, main_script, probe_script):
    """Run the frame rule over the scripts: ``(the probe took over, the frame it did at, the results, whether the
    filtered-depth tracker was closed by then, the probe)``."""
    d = np.full((400, 640), 300.0, np.float32)
    with FramePipeline(nominal_calibration(), PipelineParams(scale=0.5, use_lasers=False, use_imu=False)) as pipe:
        pipe.tracker.close()
        main, probe = _Fake(main_script), _Fake(probe_script)
        pipe.tracker = main
        monkeypatch.setattr(P, "MarkerlessTracker", lambda *a, **k: probe)
        out, at = [], None
        for k in range(len(main_script)):
            pipe._n_frames = k
            out.append(pipe._probe_track(d, d, k * DT, None))
            if pipe.tracker is probe:
                at = k
                break
        return pipe.tracker is probe, at, out, main.closed, probe  # read before the pipeline closes its tracker


def test_a_frame_held_only_by_the_small_border_hands_the_scan_over_as_a_lost_one_did(monkeypatch):
    """The filtered depth registers frame 2 only on the small border, the raw-depth tracker holds it on the full
    one: the scan goes to the raw-depth tracker at frame 2, as when frame 2 was lost (before the small border)."""
    switched, at, out, main_closed, probe = _probe_frames(monkeypatch, [FIRST, STRONG, SMALL, STRONG],
                                                         [FIRST] + [STRONG] * 3)
    assert switched and at == 2 and main_closed
    assert probe.detail_mode and probe.detail_frame == 2 and out[-1].info["input"] == "alt"
    # the same script with frame 2 lost: the same decision at the same frame
    switched0, at0, *_ = _probe_frames(monkeypatch, [FIRST, STRONG, LOST, STRONG], [FIRST] + [STRONG] * 3)
    assert (switched0, at0) == (switched, at)


def test_a_frame_only_the_small_border_holds_stays_when_the_raw_depth_tracker_lost_it_too(monkeypatch):
    """Both trackers failed on the full border, the filtered depth's small border holds the frame (a scan without
    dots): no hand-over, and the frame keeps its pose (it was lost before)."""
    switched, at, out, main_closed, probe = _probe_frames(monkeypatch, [FIRST, STRONG, SMALL, STRONG],
                                                         [FIRST, STRONG, LOST, STRONG])
    assert not switched and not main_closed
    assert out[2].ok and out[2].info["sparse_model"] is True


def test_a_weak_frame_on_the_small_border_is_no_sign_of_a_detailed_part(monkeypatch):
    """The strength rule reads the full border's registration only: a frame held on the small border with a weak
    strength, which the raw-depth tracker lost, hands nothing over (before the small border it was a lost frame)."""
    switched, at, out, main_closed, probe = _probe_frames(monkeypatch, [FIRST, STRONG, SMALL_WEAK, STRONG],
                                                   [FIRST, STRONG, LOST, STRONG])
    assert not switched and not main_closed and out[2].ok


def test_the_raw_depth_tracker_takes_over_only_with_a_pose_on_the_full_border(monkeypatch):
    """The filtered depth lost frame 2 and the raw-depth tracker holds it only on its small border: no hand-over
    (before the small border both were lost and the scan stayed on the filtered depth)."""
    switched, at, out, main_closed, probe = _probe_frames(monkeypatch, [FIRST, STRONG, LOST, STRONG],
                                                         [FIRST, STRONG, SMALL, STRONG])
    assert not switched and not main_closed and not out[2].ok


def _window(monkeypatch, main_script, probe_script):
    d = np.full((400, 640), 300.0, np.float32)
    k = len(main_script)
    pp = PipelineParams(scale=0.5, use_lasers=False, use_imu=False, start_frames=k, start_sweeps=0,
                        start_detail="window")
    with FramePipeline(nominal_calibration(), pp) as pipe:
        pipe.tracker.close()
        pipe.start_frames, pipe._start = k, []  # the decision itself does not depend on the model
        main, probe = _Fake(main_script), _Fake(probe_script)
        pipe.tracker = main
        monkeypatch.setattr(P, "MarkerlessTracker", lambda *a, **kw: probe)
        monkeypatch.setattr(pipe, "tracking_input", lambda depth: depth)
        for i in range(k):
            pipe._track_markerless(d, i * DT, {}, {})
            pipe._held_now = None
            pipe._trajectory.append((i * DT, np.eye(4), True))
            if pipe._start_due:
                pipe.finish_start()
        return pipe.tracker is probe, dict(pipe.start_report)


def test_the_window_rule_counts_a_small_border_frame_as_lost(monkeypatch):
    """Over the scan's start one frame of the filtered depth is held only on the small border while the raw-depth
    tracker holds every frame: detail mode, as when that frame was lost."""
    switched, rep = _window(monkeypatch, [FIRST, STRONG, SMALL, STRONG, STRONG], [FIRST] + [STRONG] * 4)
    assert switched and rep["detail_mode"] is True


def test_the_window_rules_median_reads_full_border_frames_only(monkeypatch):
    """Weak strengths of frames held only on the small border, which the raw-depth tracker lost, do not enter the
    start's median: no detail mode (before the small border those frames were lost and outside the median)."""
    switched, rep = _window(monkeypatch, [FIRST, SMALL_WEAK, SMALL_WEAK, SMALL_WEAK, STRONG],
                            [FIRST, LOST, LOST, LOST, STRONG])
    assert not switched and rep["detail_mode"] is False
    assert rep["median_strength"] == pytest.approx(3e-3)
