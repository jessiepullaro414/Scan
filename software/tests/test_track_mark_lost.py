"""A gap the tracker did not see (``MarkerlessTracker.mark_lost``, ``FramePipeline.mark_lost``).

When live processing was off for 10-60 s and then resumes, the first frame is no ordinary successor of the last one:
the hand may have moved anywhere. Without the mark, that frame goes to the tracker as the next frame: only the 40 mm /
20 deg jump gate stands in its way, and on a surface that repeats (a period of 144.5 mm along x) a frame one period on
was taken as tracked and fused 144.5 mm off (measured, scratch t4/m6_gap.py). With the mark the tracker is lost: the
next frame relocalises (the widened gate, no velocity, no stale gyro rotation, the relocalisation rules when on) and is
never reported as tracked.

Scene of m6_gap.py: a wavy surface 300 mm away, the camera moving 2 mm a frame along x, 10 frames a second; Open3D model
on the CPU.
"""
from __future__ import annotations

import logging

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs.track import markerless as M  # noqa: E402
from ohs.track.markerless import FusionParams, MarkerlessTracker  # noqa: E402

LIVE_RELOCK = getattr(M, "LIVE_RELOCK", {})  # ENGINE_PLAN X4q-3's live rules (absent before it: the defaults)

W, H, F = 320, 200, 250.0
K = np.array([[F, 0, W / 2], [0, F, H / 2], [0, 0, 1]])
_U, _V = np.meshgrid(np.arange(W), np.arange(H))
PERIOD = 144.5  # mm along x after which the surface looks the same from the same height (2 pi 23)


def _depth(tx: float) -> np.ndarray:
    z = np.full((H, W), 300.0)
    for _ in range(8):  # the ray's depth where it meets the surface (fixed point)
        X = (_U - W / 2) * z / F + tx
        Y = (_V - H / 2) * z / F
        z = 300.0 + 15.0 * np.sin(X / 23.0) * np.cos(Y / 17.0)
    return z.astype(np.float32)


def _tracker(**kw) -> tuple[MarkerlessTracker, float, float]:
    """12 frames moving 2 mm a frame along x, 10 a second. Returns (tracker, last x, last t)."""
    tr = MarkerlessTracker(K, (W, H), FusionParams(model_backend="open3d", device="cpu", voxel_mm=2.0, **kw))
    x = t = 0.0
    for k in range(12):
        x, t = 2.0 * k, 0.1 * k
        r = tr.track(_depth(x), None, t, None)
        assert r.ok, (k, r.info.get("reason"))
    return tr, x, t


def _tracked(r) -> bool:
    """The frame was taken as an ordinary next frame (not lost, not a relocalisation)."""
    return bool(r.ok and not r.info.get("lost_frames"))


def test_before_the_first_frame_it_does_nothing(caplog):
    tr = MarkerlessTracker(K, (W, H), FusionParams(model_backend="open3d", device="cpu", voxel_mm=2.0))
    try:
        with caplog.at_level(logging.INFO, logger="ohs.track.markerless"):
            tr.mark_lost("processing was off")
        assert not tr.is_lost and tr._n_lost == 0 and not [m for m in caplog.messages if "marked lost" in m]
        r = tr.track(_depth(0.0), None, 0.0, None)
        assert r.ok and r.info.get("first_frame")
    finally:
        tr.close()


def test_the_lost_state_without_a_frame(caplog):
    """What mark_lost sets: lost (count 1), the velocity forgotten, the gyro gap marked, the previous call's time
    cleared; nothing fused, no trajectory entry, the usable-lost count unmoved. Called again while lost: the count stays.
    One log line a call."""
    tr, x, t = _tracker()
    try:
        assert tr._last_step is not None
        n0, traj0, usable0 = tr.n_integrated, len(tr.trajectory), tr._lost_usable
        with caplog.at_level(logging.INFO, logger="ohs.track.markerless"):
            tr.mark_lost("processing was off")
            assert tr.is_lost and tr._n_lost == 1
            assert tr._last_step is None and tr._v_w is None and tr._uncovered >= 1 and tr._t_call is None
            assert tr.n_integrated == n0 and len(tr.trajectory) == traj0 and tr._lost_usable == usable0
            tr.mark_lost("again")
            assert tr._n_lost == 1
        assert len([m for m in caplog.messages if "marked lost" in m]) == 2
    finally:
        tr.close()


@pytest.mark.parametrize("prior", [None, "gyro"], ids=["no-gyro", "gyro-given"])
def test_a_still_hand_relocalises_on_the_first_frame(prior):
    """The hand did not move during the gap: the first frame after it relocalises (around the last good pose, without
    the gyro rotation gathered before the gap even when the pipeline gives one for the frame) within a millimetre."""
    tr, x, t = _tracker()
    try:
        tr.mark_lost("processing was off")
        r = tr.track(_depth(x), None, t + 30.0, None if prior is None else np.eye(3))
        assert r.ok and r.info["lost_frames"] == 1 and r.info["candidate"] == "last_good", r.info
        assert abs(r.T_wc[0, 3] - x) < 1.0 and np.linalg.norm(r.T_wc[:3, 3] - [x, 0, 0]) < 1.0
        assert not tr.is_lost
        r2 = tr.track(_depth(x), None, t + 30.1, None)
        assert _tracked(r2)  # tracking goes on as before
    finally:
        tr.close()


@pytest.mark.parametrize("move", [0.0, 10.0, 30.0, 60.0, 100.0, PERIOD, 200.0])
def test_after_the_mark_the_next_frame_is_never_tracked(move):
    """Whatever the hand did during the gap, the frame after it is relocalised or lost, never taken as tracked."""
    tr, x, t = _tracker()
    try:
        tr.mark_lost("processing was off")
        r = tr.track(_depth(x + move), None, t + 10.0, None)
        assert not _tracked(r), (r.ok, r.info.get("reason"), r.info.get("lost_frames"))
        if r.ok:
            assert r.info["lost_frames"] == 1
    finally:
        tr.close()


@pytest.mark.parametrize("live", [False, True], ids=["defaults", "live-relock-rules"])
def test_one_period_on_after_a_gap_is_not_taken_as_tracked(live):
    """The measured case. Premise: unmarked, the frame one period on is taken as an ordinary next frame at the old
    place (144.5 mm off). Marked: it is not taken as tracked. It still relocalises at the old place on the first frame,
    under the defaults and under the live relocalisation rules alike: on a surface that repeats exactly the frame IS the
    old view (nothing in it, free space included, contradicts the old place), so no number of lost frames changes it;
    telling such re-locks apart is ENGINE_PLAN X4q-3's subject, not this piece's."""
    tr, x, t = _tracker()
    try:
        r = tr.track(_depth(x + PERIOD), None, t + 10.0, None)
        assert _tracked(r) and abs(r.T_wc[0, 3] - x) < 1.0  # the premise: taken as tracked, one period off
    finally:
        tr.close()
    tr, x, t = _tracker(**(LIVE_RELOCK if live else {}))
    try:
        tr.mark_lost("processing was off")
        r = tr.track(_depth(x + PERIOD), None, t + 10.0, None)
        assert not _tracked(r)
        assert r.ok and r.info["lost_frames"] == 1 and abs(r.T_wc[0, 3] - x) < 1.0  # the known limit
        if live and LIVE_RELOCK:
            assert r.info["empty_frac"] is not None and r.info["empty_frac"] < 0.01  # nothing contradicts it
    finally:
        tr.close()


def test_the_pipeline_marks_every_markerless_tracker_and_forgets_the_last_frame_time():
    """FramePipeline.mark_lost: the tracking tracker, the fusion model when it is another MarkerlessTracker, and the
    detail probe are marked once each; the previous frame's time is cleared (no gyro rotation over the gap) and the
    feature odometry goes dormant without its last frame. A fusion model that is no MarkerlessTracker is left alone."""
    from ohs.app.pipeline import FramePipeline

    class _Odo:
        resets = 0

        def reset(self):
            self.resets += 1

    tr, x, t = _tracker()
    fusion, _, _ = _tracker()
    try:
        p = FramePipeline.__new__(FramePipeline)
        p._closed = False
        p._ahead, p.depth_estimator = None, None  # nothing begun ahead (X4q-5: mark_lost drops it)
        p.tracker, p.markerless, p._probe = tr, fusion, tr  # the probe the same object: marked once
        p._t_prev = 12.3
        p.features = _Odo()
        p._fo_awake, p._fo_icp_run, p._fo_prev, p._fo_run, p._fo_feat_run = True, 4, ("frame",), ("run",), 2
        p.mark_lost("processing was off")
        assert tr.is_lost and tr._n_lost == 1 and fusion.is_lost
        assert p._t_prev is None and p.features.resets == 1
        assert (p._fo_awake, p._fo_icp_run, p._fo_prev, p._fo_run, p._fo_feat_run) == (False, 0, None, None, 0)
        p.markerless = object()  # a ConfidenceTsdf: no tracking state
        p._probe = None
        p.mark_lost("again")
    finally:
        tr.close()
        fusion.close()


def test_never_marked_the_tracker_is_as_before():
    """Defaults untouched: a tracker never marked tracks the same poses as before (the frame after a 10 s gap with a
    30 mm move is taken as tracked, as m6_gap.py measured before this piece)."""
    tr, x, t = _tracker()
    try:
        r = tr.track(_depth(x + 30.0), None, t + 10.0, None)
        assert _tracked(r) and abs(r.T_wc[0, 3] - (x + 30.0)) < 0.5
    finally:
        tr.close()
