"""Depth one frame ahead (ENGINE_PLAN X4q-5, 2026-12-15; ``[live] depth_ahead``, off by default).

While frame N is tracked and fused, the depth of frame N+1 is already made: on the processor in one worker thread, on
the graphics card enqueued without waiting (``DepthEstimator.start`` / ``collect``). The guards here:

* the same frames in the same order give the same depth, poses, model and laser cloud with it as without it (frame
  N+1's depth depends on nothing frame N's tracking changes);
* a depth started ahead is used for its own frame only; one no longer wanted is collected and dropped, and nothing
  started ahead stays running after another frame, mark_lost, reset, close or an error;
* the live loop processes the frame it started ahead next, and drops it at a pause, a rewind, an error, the preview's
  switch-off and the end of the loop; with the setting off it passes nothing new to the pipeline.

The card tests skip without a graphics card (``OHS_COMPUTE=cpu``)."""
from __future__ import annotations

import dataclasses
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from ohs.types import TrackResult

N = 6


# =============================================================================================== the depth estimator
def _estimator():
    from ohs.vision.depth import DepthEstimator, DepthParams

    K = np.array([[450.0, 0.0, 320.0], [0.0, 450.0, 200.0], [0.0, 0.0, 1.0]])
    return DepthEstimator(K, 60.0, DepthParams(min_depth_mm=150, max_depth_mm=450)), None


def _pair(seed: int, shape=(400, 640)):
    import cv2

    rng = np.random.default_rng(seed)
    left = cv2.GaussianBlur(rng.integers(0, 255, shape, dtype=np.uint8), (3, 3), 0.8)
    right = np.roll(left, -90, axis=1)  # a plane 90 px of disparity away (300 mm)
    return left, right


def _ahead_threads():
    return [t for t in threading.enumerate() if t.name.startswith("ohs-depth")]


def _same_sigma(a, b) -> bool:
    """The CPU's sigma_z is not bit-reproducible even called twice the same way (measured 2026-12-15, t5/probe/sig4.py:
    OpenCV's vector code rounds differently with the arrays' memory alignment; up to 6e-5 mm): equal to 1e-4."""
    if a is None or b is None:  # a pipeline without the confidence model has no sigma
        return a is None and b is None
    return a.shape == b.shape and np.allclose(a, b, rtol=1e-4, atol=1e-6) and np.array_equal(a > 0, b > 0)


def test_start_and_collect_give_what_compute_gives():
    est, _ = _estimator()
    try:
        left, right = _pair(1)
        d0, s0 = est.compute_with_sigma(left, right)
        job = est.start(left, right, sigma=True)
        d1, s1 = est.collect(job)
        assert np.array_equal(d0, d1) and _same_sigma(s0, s1)
        job = est.start(left, right, sigma=False)
        d2, s2 = est.collect(job)
        assert np.array_equal(est.compute(left, right), d2) and s2 is None
        assert est.pending is None
    finally:
        est.close()
    assert not _ahead_threads(), "the depth worker thread is still running after close()"


def test_a_dropped_job_is_never_used_for_another_call():
    """A job no longer wanted is collected and dropped: its result goes nowhere, and a later call computes its own."""
    est, _ = _estimator()
    a, b = _pair(1), _pair(2)
    job = est.start(*a, sigma=True)
    d_b, _ = est.compute_with_sigma(*b)  # another call while the job runs: the job is dropped first
    assert est.pending is None
    with pytest.raises(ValueError, match="no longer"):
        est.collect(job)
    ref, _ = est.compute_with_sigma(*b)
    assert np.array_equal(d_b, ref)
    job = est.start(*a, sigma=True)
    job2 = est.start(*b, sigma=True)  # a second start drops the first
    with pytest.raises(ValueError, match="no longer"):
        est.collect(job)
    assert np.array_equal(est.collect(job2)[0], ref)
    est.start(*a, sigma=True)
    est.drop()
    assert est.pending is None
    est.close()
    assert not _ahead_threads(), "the depth worker thread is still running after close()"


def test_the_processor_path_runs_in_one_worker_thread():
    est, _ = _estimator()
    if est.backend != "cpu":
        pytest.skip("the depth runs on the graphics card here")
    seen: list[str] = []
    real = est.disparity_with_sigma

    def spy(*a, **k):
        seen.append(threading.current_thread().name)
        return real(*a, **k)

    est.disparity_with_sigma = spy
    for k in range(3):
        est.collect(est.start(*_pair(k), sigma=True))
    assert len(set(seen)) == 1 and seen[0].startswith("ohs-depth"), seen
    est.close()
    assert not _ahead_threads()


# ----------------------------------------------------------------------------------------------- the card path
def _card_estimator():
    est, _ = _estimator()
    if est.backend != "gpu":
        est.close()
        pytest.skip(f"no graphics card here: {est.backend_note}")
    return est


def test_the_card_path_enqueues_and_collects_the_same_depth():
    est = _card_estimator()
    left, right = _pair(3)
    d0, s0 = est.compute_with_sigma(left, right)
    job = est.start(left, right, sigma=True)
    assert not _ahead_threads(), "the card path must not use the worker thread"
    d1, s1 = est.collect(job)
    assert np.array_equal(d0, d1) and _same_sigma(s0, s1) and est.sigma_profile == "gpu"
    on_dev = est.device_depth()
    assert on_dev is not None  # the collected map is the one on the device, for the tracking filter
    est.close()


def test_a_card_failure_ahead_switches_at_collect():
    """The backend changes when the frame's depth is collected (in its own frame), never while the frame before is
    tracked: the pipeline reads ``backend`` while it tracks (_detail_raw)."""
    est = _card_estimator()

    def broken(*a, **k):
        raise RuntimeError("simulated device loss")

    est._gpu._start_run = broken
    left, right = _pair(4)
    job = est.start(left, right, sigma=True)
    assert est.backend == "gpu" and est.gpu_failure is None
    d, s = est.collect(job)
    assert est.backend == "cpu" and est.gpu_failure == "simulated device loss"
    ref, _ = est.compute_with_sigma(left, right)
    assert np.array_equal(d, ref)
    est.close()


# =============================================================================================== the pipeline
@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    pytest.importorskip("open3d")
    from recordings import scan_recording

    from ohs.io.recording import RecordingReader

    rec = scan_recording(tmp_path_factory.mktemp("ahead") / "rec", n_frames=N, image_size=(640, 400),
                         realistic=True, seed=4, depth_every=0)
    return RecordingReader(rec)


def _cloud(pipe):
    c = pipe.laser_cloud()
    return {name: np.concatenate(ch) if ch else np.zeros((0, 3)) for name, ch in c._chunks.items()}


def _run(reader, ahead: bool, recon: str = "auto"):
    from ohs.app.pipeline import FramePipeline, PipelineParams

    frames = [reader.frame(i) for i in range(N)]
    with FramePipeline(reader.calibration(), PipelineParams(recon=recon)) as pipe:
        if recon == "confidence":
            assert pipe.has_confidence  # the depth is made with its sigma (as on the graphics card)
        pipe.add_imu(reader.imu_samples())
        res = []
        for k, f in enumerate(frames):
            if ahead:  # the frame choice pinned: the next frame of the recording
                nxt = frames[k + 1] if k + 1 < N else None
                res.append(pipe.process(f, ahead=lambda nxt=nxt: nxt))
            else:
                res.append(pipe.process(f))
        out = ([r.track.T_wc.copy() for r in res], [r.track.ok for r in res], [r.depth for r in res],
               [r.sigma for r in res], pipe.mesh(), _cloud(pipe), [r.extra.get("depth_ahead", False) for r in res])
        assert pipe.ahead_frame is None
    return out


@pytest.mark.parametrize("recon", ["auto", "confidence"])
def test_depth_ahead_gives_the_same_poses_and_model(reader, recon):
    """The depth bit for bit; the sigma, and so the model and poses, to the sigma's own rounding (_same_sigma): a
    depth of the wrong frame, or one changed by the tracking, would be off by millimetres. "confidence": the depth
    with its sigma (compute_with_sigma), as the graphics card's path makes it."""
    off = _run(reader, ahead=False, recon=recon)
    on = _run(reader, ahead=True, recon=recon)
    assert on[6] == [False] + [True] * (N - 1), "the depth of frames 1.. was not started ahead"
    assert off[6] == [False] * N
    assert off[1] == on[1] and all(off[1])
    for k in range(N):
        assert np.array_equal(off[2][k], on[2][k]), f"frame {k}: the depth differs"
        assert _same_sigma(off[3][k], on[3][k]), f"frame {k}: the sigma differs"
        assert np.allclose(off[0][k], on[0][k], rtol=0, atol=1e-4), f"frame {k}: the pose differs"
    (V0, F0, _), (V1, F1, _) = off[4], on[4]
    assert np.array_equal(F0, F1) and np.allclose(V0, V1, rtol=0, atol=1e-3), "the mesh differs"
    assert off[5].keys() == on[5].keys()
    assert all(off[5][n].shape == on[5][n].shape and np.allclose(off[5][n], on[5][n], rtol=0, atol=1e-3) for n in off[5])
    assert not _ahead_threads(), "a depth worker thread outlived its pipeline"


def test_a_depth_started_for_another_frame_is_dropped(reader):
    """The depth started ahead belongs to that frame object only: a different frame (even with the same index) gets
    its own depth, and the one started is dropped."""
    from ohs.app.pipeline import FramePipeline

    f0, f1, f2 = (reader.frame(i) for i in range(3))
    impostor = dataclasses.replace(f2, index=f1.index, t_host=f1.t_host)
    with FramePipeline(reader.calibration()) as ref_pipe:
        ref = ref_pipe.depth_estimator.compute_with_sigma(*ref_pipe.rectifier.rectify(f2.left, f2.right))[0]
    with FramePipeline(reader.calibration()) as pipe:
        pipe.process(f0, ahead=lambda: f1)
        assert pipe.ahead_frame is f1
        r = pipe.process(impostor)
        assert "depth_ahead" not in r.extra and np.array_equal(r.depth, ref)
        assert pipe.ahead_frame is None and pipe.depth_estimator.pending is None


@pytest.mark.parametrize("how", ["mark_lost", "reset", "close", "drop_ahead"])
def test_nothing_started_ahead_outlives(reader, how):
    from ohs.app.pipeline import FramePipeline

    f0, f1 = reader.frame(0), reader.frame(1)
    pipe = FramePipeline(reader.calibration())
    try:
        pipe.process(f0, ahead=lambda: f1)
        assert pipe.ahead_frame is f1 and pipe.depth_estimator.pending is not None
        est = pipe.depth_estimator
        if how == "mark_lost":
            pipe.mark_lost("test")
        else:
            getattr(pipe, how)()
        assert pipe.ahead_frame is None and est.pending is None
    finally:
        pipe.close()
    assert not _ahead_threads(), "the depth worker thread is still running after close()"


def test_an_error_drops_the_depth_started_ahead(reader):
    from ohs.app.pipeline import FramePipeline

    f0, f1 = reader.frame(0), reader.frame(1)
    with FramePipeline(reader.calibration()) as pipe:
        def broken(*a, **k):
            raise RuntimeError("tracking broke")

        pipe._track_markerless = broken
        with pytest.raises(RuntimeError, match="tracking broke"):
            pipe.process(f0, ahead=lambda: f1)
        assert pipe.ahead_frame is None and pipe.depth_estimator.pending is None


def test_a_next_frame_that_cannot_be_started_does_not_fail_this_one(reader):
    from ohs.app.pipeline import FramePipeline

    f0, f1 = reader.frame(0), reader.frame(1)
    bad = dataclasses.replace(f1, left=f1.left[:10], right=f1.right[:10])  # the wrong size: rectify refuses it
    with FramePipeline(reader.calibration()) as pipe:
        r = pipe.process(f0, ahead=lambda: bad)
        assert r.track.ok and pipe.ahead_frame is None and pipe.depth_estimator.pending is None
        with pytest.raises(ValueError):
            pipe.process(bad)  # it fails on its own, as it would have


def _reference(reader, upto: int):
    """Frames 0..upto processed one after the other, without anything begun ahead: their results."""
    from ohs.app.pipeline import FramePipeline

    with FramePipeline(reader.calibration()) as pipe:
        return [pipe.process(reader.frame(i)) for i in range(upto + 1)]


def _same_frame(r, ref):
    assert r.index == ref.index and r.track.ok == ref.track.ok
    assert np.array_equal(r.depth, ref.depth), "the depth differs"
    assert np.allclose(r.track.T_wc, ref.track.T_wc, rtol=0, atol=1e-4), "the pose differs"


@pytest.mark.parametrize("how", ["preview", "compute"])
def test_a_depth_dropped_from_outside_loses_no_frame(reader, how):
    """Review X4q-5, blocking: another call on the shared estimator (the live preview's ViewTools, anything) drops the
    job begun ahead. The frame it was for is then made as if nothing had been begun: never an error, never lost."""
    from ohs.app.pipeline import FramePipeline
    from ohs.server.imaging import ViewTools

    ref = _reference(reader, 1)
    f0, f1, f2 = (reader.frame(i) for i in range(3))
    with FramePipeline(reader.calibration()) as pipe:
        pipe.process(f0, ahead=lambda: f1)
        assert pipe.ahead_frame is f1 and pipe.depth_estimator.pending is not None
        if how == "preview":
            ViewTools.from_pipeline(pipe, (150.0, 450.0)).view(f2)
        else:
            pipe.depth_estimator.compute(*pipe.rectifier.rectify(f2.left, f2.right))
        r1 = pipe.process(f1)
        assert "depth_ahead" not in r1.extra
        _same_frame(r1, ref[1])
        assert pipe.ahead_frame is None and pipe.depth_estimator.pending is None


def test_an_error_after_the_filter_start_leaves_nothing_begun(reader, monkeypatch):
    """Review X4q-5: an exception between the tracking filter's start and the ahead point (its depth was collected,
    nothing new begun): nothing is pending after it, and the next frame is made as usual."""
    from ohs.app.pipeline import FramePipeline

    ref = _reference(reader, 2)
    f0, f1, f2 = (reader.frame(i) for i in range(3))
    with FramePipeline(reader.calibration()) as pipe:
        pipe.process(f0, ahead=lambda: f1)
        real = pipe._start_tracking_input

        def start_then_fail(depth):
            real(depth)
            raise RuntimeError("broke after the filter start")

        monkeypatch.setattr(pipe, "_start_tracking_input", start_then_fail)
        with pytest.raises(RuntimeError, match="after the filter start"):
            pipe.process(f1, ahead=lambda: f2)
        monkeypatch.undo()
        assert pipe.ahead_frame is None and pipe.depth_estimator.pending is None
        r2 = pipe.process(f2)
        assert r2.track.ok and np.array_equal(r2.depth, ref[2].depth)


def _slow(est, seconds=0.4):
    """The CPU worker's job made slow, so that it is still running when the test acts."""
    import time

    for name in ("compute", "compute_with_sigma"):
        def slow(*a, _real=getattr(est, name), **k):
            time.sleep(seconds)
            return _real(*a, **k)

        setattr(est, name, slow)


def test_close_with_a_job_in_flight():
    est, _ = _estimator()
    if est.backend != "cpu":
        est.close()
        pytest.skip("the depth runs on the graphics card here")
    _slow(est)
    job = est.start(*_pair(1), sigma=True)
    assert job.future is not None and not job.future.done(), "the job should still be running"
    est.close()
    assert est.pending is None and job.future.done()
    assert not _ahead_threads(), "the depth worker thread is still running after close()"
    with pytest.raises(ValueError, match="no longer"):
        est.collect(job)
    d, _ = est.compute_with_sigma(*_pair(1))  # still works, synchronously
    assert (d > 0).any()


def test_close_with_a_card_job_in_flight():
    est = _card_estimator()
    job = est.start(*_pair(1), sigma=True)
    est.close()  # waits for the device, drops it
    assert est.pending is None and not _ahead_threads()
    assert est.device_depth() is None, "the dropped job's depth buffer was offered to the tracking filter"
    with pytest.raises(ValueError, match="no longer"):
        est.collect(job)


def test_a_pipeline_closed_with_a_job_in_flight(reader):
    from ohs.app.pipeline import FramePipeline

    f0, f1 = reader.frame(0), reader.frame(1)
    pipe = FramePipeline(reader.calibration())
    if pipe.depth_estimator.backend == "cpu":
        _slow(pipe.depth_estimator)
    pipe.process(f0, ahead=lambda: f1)
    est = pipe.depth_estimator
    pipe.close()
    assert est.pending is None and pipe.ahead_frame is None
    assert not _ahead_threads(), "the depth worker thread is still running after close()"


# =============================================================================================== the live loop
_OK = {"fitness": 0.8, "rmse_mm": 0.3}


class _Hub:
    def publish_json(self, *a, **k):
        pass

    def publish_binary(self, *a, **k):
        pass

    def wants(self, kind):
        return False

    def preview_hz(self):
        return 0.0


class _Worker:
    def submit(self, item):
        pass

    def close(self, timeout=None):
        pass


class _Slot:
    """The camera: a new frame whenever the loop or the pipeline looks (the newest), until there are none."""

    dropped = 0

    def __init__(self, session, items):
        self.s, self.items = session, list(items)

    def take(self, timeout=None):
        if self.items:
            return self.items.pop(0)
        if timeout:  # the loop's own wait: nothing more comes
            self.s._stop_evt.set()
        return None


class _Pipe:
    """Stands in for ``FramePipeline`` with depth ahead: ``process`` asks ``ahead`` for the next frame and keeps it as
    :attr:`ahead_frame`; a frame that is not it drops it, as do drop_ahead and mark_lost."""

    def __init__(self, failing=(), during=None):
        self.failing = set(failing)
        self.during = during or (lambda frame: None)
        self.calls: list[tuple] = []  # (index, its depth was started ahead, the loop passed ahead)
        self.dropped: list[int] = []
        self.ahead_frame = None
        self.gpu_fallbacks: dict = {}
        self.K = np.eye(3)
        self.lasers_enabled = False

    def add_imu(self, samples):
        pass

    def drop_ahead(self):
        if self.ahead_frame is not None:
            self.dropped.append(self.ahead_frame.index)
        self.ahead_frame = None

    def mark_lost(self, reason):
        self.drop_ahead()

    def process(self, frame, **kw):
        used = self.ahead_frame is frame
        if not used:
            self.drop_ahead()
        self.ahead_frame = None
        ahead = kw.get("ahead")
        self.calls.append((frame.index, used, ahead is not None))
        if ahead is not None:  # as FramePipeline.process: the next frame is chosen before this one is tracked
            nxt = ahead()
            if nxt is not None:
                self.ahead_frame = nxt
        self.during(frame)  # what happens meanwhile (a pause, a command, a stop)
        if frame.index in self.failing:
            self.drop_ahead()  # as FramePipeline.process: an error drops what it started
            raise RuntimeError(f"frame {frame.index} is broken")
        return SimpleNamespace(track=TrackResult(np.eye(4), True, dict(_OK)), depth=None, t=float(frame.index),
                               laser_points={}, timings_ms={"total": 10.0}, left_r=None, lines=None)

    def mesh(self, ordered=True):
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), np.zeros((0, 3))


def _session(tmp_path, ahead: bool):
    from ohs.app.config import Config
    from ohs.server.session import ScanSession
    from ohs.sim.nominal import nominal_calibration

    cfg = Config()
    cfg.live.depth_ahead = ahead
    s = ScanSession(calib=nominal_calibration((640, 400)), mode="markerless", rec_dir=tmp_path / "rec", project_id="p",
                    scan_id="s", cfg=cfg, hub=_Hub(), use_imu=False, use_lasers=False)
    s._preview_worker = _Worker()
    s._mesh_worker = _Worker()
    return s


def _loop(s, pipe, frames, viewed=None):
    s._state = "scanning"
    s._stop_evt.clear()
    s._slot = _Slot(s, [(SimpleNamespace(index=i), 0.0, True) for i in frames])
    view = (lambda frame: viewed.append(frame.index) or SimpleNamespace(left=None, lines=None, depth=None)) \
        if viewed is not None else (lambda frame: SimpleNamespace(left=None, lines=None, depth=None))
    s._t_view = -1e9
    s._loop(pipe, tools=SimpleNamespace(view=view))


def test_the_setting_is_off_by_default():
    from ohs.app.config import Config, LiveConfig

    assert LiveConfig().depth_ahead is False and Config().live.depth_ahead is False


def test_off_the_loop_passes_nothing_new(tmp_path):
    s, pipe = _session(tmp_path, ahead=False), _Pipe()
    _loop(s, pipe, range(4))
    assert pipe.calls == [(0, False, False), (1, False, False), (2, False, False), (3, False, False)]


def test_on_the_frame_started_ahead_is_processed_next(tmp_path):
    s, pipe = _session(tmp_path, ahead=True), _Pipe()
    _loop(s, pipe, range(5))
    # frame 0 is taken by the loop; each next one while the frame before is processed, and processed next
    assert [c[0] for c in pipe.calls] == [0, 1, 2, 3, 4]
    assert [c[1] for c in pipe.calls] == [False, True, True, True, True]
    assert pipe.dropped == [] and pipe.ahead_frame is None


def test_a_pause_drops_the_frame_started_ahead(tmp_path):
    s = _session(tmp_path, ahead=True)
    pipe = _Pipe(during=lambda f: setattr(s, "_state", "paused") if f.index == 1 else None)
    viewed: list[int] = []
    _loop(s, pipe, range(4), viewed)
    assert [c[0] for c in pipe.calls] == [0, 1]
    assert pipe.dropped == [2] and pipe.ahead_frame is None
    assert 2 in viewed  # the frame goes to the preview, as any frame while paused


def test_a_rewind_drops_the_frame_started_ahead(tmp_path):
    s = _session(tmp_path, ahead=True)
    rewound: list = []

    def during(frame):
        if frame.index == 1:
            from concurrent.futures import Future
            s._cmds.put(("rewind", 1.0, Future()))

    s._do_rewind = lambda pipe, seconds: rewound.append((pipe.ahead_frame, seconds)) or {}
    pipe = _Pipe(during=during)
    _loop(s, pipe, range(5))
    assert rewound == [(None, 1.0)], "the rewind ran with a depth still started ahead"
    assert pipe.dropped == [2]
    # the frame taken ahead is before the cut's end: it is not processed after the rewind
    assert [c[0] for c in pipe.calls] == [0, 1, 3, 4]


def test_an_error_leaves_nothing_started_ahead(tmp_path):
    s, pipe = _session(tmp_path, ahead=True), _Pipe(failing={1})
    _loop(s, pipe, range(4))
    assert pipe.ahead_frame is None and 2 in pipe.dropped
    processed = [c[0] for c in pipe.calls]
    assert processed.count(2) <= 1 and 3 in processed


def test_the_switch_off_and_the_retry_leave_nothing_started_ahead(tmp_path, monkeypatch):
    import ohs.server.session as S

    monkeypatch.setattr(S, "MAX_CONSECUTIVE_ERRORS", 2)
    s, pipe = _session(tmp_path, ahead=True), _Pipe(failing={0, 1})
    viewed: list[int] = []
    _loop(s, pipe, range(5), viewed)
    assert s.disabled and pipe.ahead_frame is None
    assert not any(c[0] > 1 for c in pipe.calls), "a frame was processed while the processing was off"
    s._retry_at = 0.0  # due now
    pipe2 = _Pipe()
    _loop(s, pipe2, range(10, 13))
    assert not s.disabled and pipe2.ahead_frame is None
    assert [c[0] for c in pipe2.calls] == [10, 11, 12] and [c[1] for c in pipe2.calls] == [False, True, True]


def test_the_end_of_the_loop_drops_the_frame_started_ahead(tmp_path):
    s = _session(tmp_path, ahead=True)
    pipe = _Pipe(during=lambda f: s._stop_evt.set() if f.index == 1 else None)
    _loop(s, pipe, range(4))
    assert [c[0] for c in pipe.calls] == [0, 1]
    assert pipe.dropped == [2] and pipe.ahead_frame is None


@pytest.mark.parametrize("how", ["rewind", "end"])
def test_a_frame_taken_ahead_and_not_processed_counts_as_dropped(tmp_path, how):
    """Review X4q-5: a frame held for the next turn and then discarded (a command, the loop's end) was recorded but not
    processed: live_stats' dropped_frames counts it, as the slot counts a frame replaced before it was taken."""
    s = _session(tmp_path, ahead=True)
    s._do_rewind = lambda pipe, seconds: {}

    def during(frame):
        if frame.index == 1:
            if how == "rewind":
                from concurrent.futures import Future
                s._cmds.put(("rewind", 1.0, Future()))
            else:
                s._stop_evt.set()

    before = s.live_stats()["dropped_frames"]
    _loop(s, _Pipe(during=during), range(4))
    assert s.live_stats()["dropped_frames"] == before + 1
