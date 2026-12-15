"""The live scan's processing thread carries less (X4q-1, 2026-12-15), without the server, a device or a pipeline.

On the owner's real scan the live tracker handled 7.5 frames a second and jumped. Two extras sat on the one
processing thread (``ohs-scan``) of :class:`ohs.server.session.ScanSession`:

* the lasers' line finding on every frame, whose live points only feed the laser count and the preview overlay
  (Make mesh recomputes them from the recording): now only on every ``LIVE_LASER_EVERY``-th processed frame; the
  count and the overlay still update, less often; with the lasers off (or none calibrated) every frame is processed
  as before;
* the live mesh snapshots: now at most ``MESH_DUTY`` of the thread, and none while the tracker is lost or has just
  relocalised (the next frame matters most then).
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from ohs.types import TrackResult

_OK = {"fitness": 0.8, "rmse_mm": 0.3}
_LOST = {"reason": "few_inliers"}


class _Hub:
    def __init__(self, mesh: bool = True):
        self.mesh = mesh

    def publish_json(self, *a, **k):
        pass

    def publish_binary(self, *a, **k):
        pass

    def wants(self, kind):
        return self.mesh

    def preview_hz(self):
        return 1000.0  # a preview of every frame: what the overlay shows is seen on each


class _Worker:
    def __init__(self):
        self.items: list = []

    def submit(self, item):
        self.items.append(item)

    def close(self, timeout=None):
        pass


class _Slot:
    """Hands the given frames to the loop one by one, then stops it."""

    dropped = 0

    def __init__(self, session, items):
        self.s, self.items = session, list(items)

    def take(self, timeout=None):
        if self.items:
            return self.items.pop(0)
        self.s._stop_evt.set()
        return None


class _Pipe:
    """Stands in for ``FramePipeline``: every frame tracked, 10 laser points (and its own lines) when they are looked
    for, none otherwise (as ``process(frame, lasers=False)`` gives)."""

    def __init__(self, lasers_enabled: bool = True, lost=()):
        self.lasers_enabled = lasers_enabled
        self.lost = set(lost)  # the frames the tracker loses
        self.calls: list[dict] = []
        self.gpu_fallbacks: dict = {}
        self.K = np.eye(3)

    def add_imu(self, samples):
        pass

    def process(self, frame, **kw):
        self.calls.append(dict(kw))
        looked = kw.get("lasers", True) and self.lasers_enabled
        pts = {"L1": np.zeros((10, 3))} if looked else {}
        lines = ("lines of frame", frame) if looked else None
        ok = frame not in self.lost
        return SimpleNamespace(track=TrackResult(np.eye(4), ok, dict(_OK if ok else _LOST)), depth=None,
                               t=float(frame), laser_points=pts, timings_ms={"total": 10.0}, left_r=("left", frame),
                               lines=lines)

    def mesh(self, ordered=True):
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), np.zeros((0, 3))


def _session(tmp_path, use_lasers: bool, hub=None):
    from ohs.app.config import Config
    from ohs.server.session import ScanSession
    from ohs.sim.nominal import nominal_calibration

    s = ScanSession(calib=nominal_calibration((640, 400)), mode="markerless", rec_dir=tmp_path / "rec", project_id="p",
                    scan_id="s", cfg=Config(), hub=hub or _Hub(mesh=False), use_imu=False, use_lasers=use_lasers)
    s._preview_worker = _Worker()
    s._mesh_worker = _Worker()
    return s


def _run(s, pipe, n):
    s._state = "scanning"
    s._slot = _Slot(s, [(i, 0.0, True) for i in range(n)])
    s._loop(pipe, tools=None)


# ---------------------------------------------------------------------------------------------- lasers on fewer frames
def test_live_lasers_are_looked_for_on_every_third_processed_frame_only(tmp_path):
    import ohs.server.session as session_mod

    s, pipe = _session(tmp_path, use_lasers=True), _Pipe()
    _run(s, pipe, 9)
    looked = [c.get("lasers", True) for c in pipe.calls]
    assert looked == [True, False, False] * 3, looked
    assert session_mod.LIVE_LASER_EVERY == 3


def test_the_laser_count_and_overlay_still_update_and_are_held_between(tmp_path):
    s, pipe = _session(tmp_path, use_lasers=True), _Pipe()
    _run(s, pipe, 8)  # lasers on frames 0, 3, 6
    st = s.live_stats()
    assert st["laser_points"] == 30  # the points found; nothing is made up for the frames not looked at
    assert st["laser_points_frame"] == 10  # frame 7 was not looked at: the last count found is shown
    assert sum(e.n_laser for e in s._ring) == 30  # a rewind subtracts what was counted
    shown = [item[1] for item in s._preview_worker.items]  # the overlay of each preview
    assert shown == [("lines of frame", f) for f in (0, 0, 0, 3, 3, 3, 6, 6)], shown
    assert s._last_left == (("left", 7), ("lines of frame", 6))  # the thumbnail's overlay too


def test_a_lost_laser_frame_shows_none_and_the_frames_after_it_the_last_tracked_count(tmp_path):
    """Review of X4q-1: a lost frame on a laser turn counts no points (0 on it, as before); the tracked frames after
    it, until the next laser turn, show the last count found on a tracked frame, not that 0."""
    shown = []
    s, pipe = _session(tmp_path, use_lasers=True), _Pipe(lost={3})  # lasers on 0, 3 (lost), 6
    after = s._after

    def spy(*a, **k):
        after(*a, **k)
        shown.append(s.live_stats()["laser_points_frame"])

    s._after = spy
    _run(s, pipe, 7)
    assert shown == [10, 10, 10, 0, 10, 10, 10], shown
    assert s.live_stats()["laser_points"] == 20  # the lost frame's points are not counted, as before


def test_the_feature_odometry_keeps_the_lasers_on_every_frame(tmp_path):
    """The feature odometry masks the laser lines out of the pictures (FramePipeline._frame_laser_mask): with it on,
    every frame is processed with the lasers, as before."""
    import dataclasses

    s, pipe = _session(tmp_path, use_lasers=True), _Pipe()
    s.params = dataclasses.replace(s.params, feature_odometry=True)
    _run(s, pipe, 6)
    assert pipe.calls == [{}] * 6
    assert s.live_stats()["laser_points"] == 60


def test_a_rewind_after_skipped_laser_frames_keeps_the_count_of_what_remains(tmp_path):
    s, pipe = _session(tmp_path, use_lasers=True), _Pipe()
    _run(s, pipe, 9)  # frames t = 0..8, lasers on 0, 3, 6: 30 points
    assert s.live_stats()["laser_points"] == 30
    s._t_last_rec = 8.0
    out = s._do_rewind(pipe, 3.5)  # drops t >= 4.5: frames 5..8, with the laser frame 6
    assert out["dropped_frames"] == 4 and out["kept_frames"] == 5
    assert [e.t for e in s._ring] == [0.0, 1.0, 2.0, 3.0, 4.0]
    assert s._laser_total == sum(e.n_laser for e in s._ring) == 20
    assert s.live_stats()["laser_points"] == 20


def test_without_lasers_every_frame_is_processed_as_before(tmp_path):
    s, pipe = _session(tmp_path, use_lasers=False), _Pipe(lasers_enabled=False)
    _run(s, pipe, 6)
    assert pipe.calls == [{}] * 6  # process(frame), as today
    assert [item[1] for item in s._preview_worker.items] == [None] * 6
    assert s.live_stats()["laser_points"] == 0


def test_lasers_on_but_none_calibrated_is_processed_as_before(tmp_path):
    s, pipe = _session(tmp_path, use_lasers=True), _Pipe(lasers_enabled=False)
    _run(s, pipe, 6)
    assert pipe.calls == [{}] * 6
    assert [item[1] for item in s._preview_worker.items] == [None] * 6


# ---------------------------------------------------------------------------------------------- mesh snapshots
class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class _MeshPipe:
    """``mesh()`` takes ``ex`` seconds of the (fake) clock."""

    def __init__(self, clock, ex):
        self.clock, self.ex, self.n = clock, ex, 0
        self.gpu_fallbacks: dict = {}
        self.K = np.eye(3)

    def mesh(self, ordered=True):
        self.n += 1
        self.clock.t += self.ex
        V = np.zeros((3, 3))
        return V, np.array([[0, 1, 2]]), V.copy()


@pytest.fixture
def clock(monkeypatch):
    import ohs.server.session as session_mod

    c = _Clock()
    monkeypatch.setattr(session_mod, "time", SimpleNamespace(monotonic=c, perf_counter=c, sleep=lambda s: None))
    return c


def _frame(s, pipe, ok: bool, x_mm: float = 0.0, z_deg: float = 0.0, dt: float = 0.1):
    """One processed frame ``dt`` s of camera time after the last, at ``x_mm`` along x turned ``z_deg`` about z
    (X4q-4a: frames 0.1 s apart; until then every frame had t = 0, which a still scanner also is)."""
    s._test_t = getattr(s, "_test_t", 0.0) + dt
    T = np.eye(4)
    a = np.radians(z_deg)
    T[:2, :2] = [[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]
    T[0, 3] = x_mm
    res = SimpleNamespace(track=TrackResult(T, ok, dict(_OK if ok else _LOST)), depth=None, t=s._test_t,
                          laser_points={}, timings_ms={"total": 10.0}, left_r=None, lines=None)
    s._after(pipe, res, 0.0)


def test_mesh_snapshots_take_at_most_a_tenth_of_the_thread(tmp_path, clock):
    import ohs.server.session as session_mod

    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.3)  # late in a long scan: 0.3 s an extraction
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)
    assert pipe.n == 1
    clock.t = t0 + 2.9  # 0.3 s of 2.9 s: over a tenth
    _frame(s, pipe, True)
    s._maybe_mesh(pipe)
    assert pipe.n == 1, "a snapshot took more than a tenth of the processing thread"
    clock.t = t0 + 3.0
    s._maybe_mesh(pipe)
    assert pipe.n == 2
    assert session_mod.MESH_DUTY == 0.10 and session_mod.MESH_PERIOD_S == 1.5


def test_a_quick_snapshot_keeps_the_period_of_one_and_a_half_seconds(tmp_path, clock):
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.05)
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)
    _frame(s, pipe, True)
    clock.t = t0 + 1.4
    s._maybe_mesh(pipe)
    assert pipe.n == 1
    clock.t = t0 + 1.5
    s._maybe_mesh(pipe)
    assert pipe.n == 2


def test_no_mesh_snapshot_while_lost_or_just_relocalised(tmp_path, clock):
    import ohs.server.session as session_mod

    settle = getattr(session_mod, "MESH_SETTLE_FRAMES", 3)
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.01)
    _frame(s, pipe, True)
    s._maybe_mesh(pipe)
    assert pipe.n == 1
    _frame(s, pipe, True)  # the model changed
    clock.t += 10.0  # long due
    _frame(s, pipe, False)  # lost
    s._maybe_mesh(pipe)
    assert pipe.n == 1, "a snapshot while the tracker is lost"
    for k in range(settle - 1):  # relocalised, and the frames just after
        _frame(s, pipe, True)
        s._maybe_mesh(pipe)
        assert pipe.n == 1, f"a snapshot {k + 1} tracked frame(s) after a relocalisation"
    _frame(s, pipe, True)
    s._maybe_mesh(pipe)
    assert pipe.n == 2  # settled: the snapshot comes
    assert session_mod.MESH_SETTLE_FRAMES == 3


def test_a_rewind_still_shows_its_snapshot_at_once(tmp_path, clock):
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.01)
    _frame(s, pipe, False)  # lost, as after a rewind
    s._maybe_mesh(pipe, force=True)
    assert pipe.n == 1


# ---------------------------------------------------------------------------------------------- X4q-4a: when still
def test_a_snapshot_is_put_off_while_the_scanner_moves_or_turns(tmp_path, clock):
    """Open3D's extraction holds Python's lock for its whole run (144-165 ms late in the owner's scan): the camera and
    the tracker stop meanwhile. A snapshot waits until the motion expected during one (the tracker's last step rate x
    the last snapshot's time) is at most 2 mm and 0.5 degrees."""
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)  # the first: nothing put off yet
    assert pipe.n == 1
    for x in (10.0, 20.0, 30.0):  # 100 mm/s: 14 mm during a snapshot
        _frame(s, pipe, True, x_mm=x)
    clock.t = t0 + 2.0  # due
    s._maybe_mesh(pipe)
    assert pipe.n == 1, "a snapshot while the scanner moves 100 mm/s"
    for z in (1.0, 2.0, 3.0):  # standing, turning 10 deg/s: 1.4 deg during a snapshot
        _frame(s, pipe, True, x_mm=30.0, z_deg=z)
    clock.t = t0 + 2.5
    s._maybe_mesh(pipe)
    assert pipe.n == 1, "a snapshot while the scanner turns 10 deg/s"
    for x in (30.1, 30.2):  # 1 mm/s and no turning: 0.14 mm during a snapshot
        _frame(s, pipe, True, x_mm=x, z_deg=3.0)
    clock.t = t0 + 3.0
    s._maybe_mesh(pipe)
    assert pipe.n == 2, "no snapshot while the scanner is nearly still"
    st = s.live_stats()
    assert st["mesh_snapshots"] == 2 and st["mesh_put_off"] == 1
    assert st["mesh_put_off_max_s"] == pytest.approx(1.0)  # put off from t0 + 2.0 to t0 + 3.0
    import ohs.server.session as session_mod

    assert (session_mod.MESH_STILL_MM, session_mod.MESH_STILL_DEG) == (2.0, 0.5)


def test_a_snapshot_is_not_put_off_for_ever(tmp_path, clock):
    import ohs.server.session as session_mod

    wait = getattr(session_mod, "MESH_MAX_WAIT_S", 5.0)
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)
    x = 0.0
    for dt_wall in (2.0, wait - 0.1):  # moving 100 mm/s all along
        x += 10.0
        _frame(s, pipe, True, x_mm=x)
        clock.t = t0 + dt_wall
        s._maybe_mesh(pipe)
        assert pipe.n == 1, f"a snapshot while moving, {dt_wall} s after the last"
    x += 10.0
    _frame(s, pipe, True, x_mm=x)
    clock.t = t0 + wait
    s._maybe_mesh(pipe)
    assert pipe.n == 2, f"still no snapshot {wait} s after the last"
    st = s.live_stats()
    assert st["mesh_put_off"] == 1 and st["mesh_put_off_max_s"] == pytest.approx(wait - 2.0)
    assert session_mod.MESH_MAX_WAIT_S == 5.0


def test_not_even_the_longest_wait_takes_a_snapshot_while_lost(tmp_path, clock):
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)
    _frame(s, pipe, True, x_mm=10.0)
    _frame(s, pipe, False)
    clock.t = t0 + 60.0
    s._maybe_mesh(pipe)
    assert pipe.n == 1


def test_the_snapshot_counts_go_into_the_recording(tmp_path, clock):
    """meta.json live_stats: how many snapshots were taken, how many put off and the longest wait (a scan shows it)."""
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)
    _frame(s, pipe, True, x_mm=10.0)
    _frame(s, pipe, True, x_mm=20.0)
    clock.t = t0 + 2.0
    s._maybe_mesh(pipe)  # put off
    _frame(s, pipe, True, x_mm=20.0)
    clock.t = t0 + 2.5
    s._maybe_mesh(pipe)  # still: taken
    closed = {}

    class _Rec:
        def close(self, **meta):
            closed.update(meta)
            return {"n_frames": 0, "duration_s": 0.0, "error": None}

    s._recorder = _Rec()
    s._last_left = None  # no picture: no thumbnail
    s.stop()
    ls = closed["live_stats"]
    assert (ls["mesh_snapshots"], ls["mesh_put_off"]) == (2, 1)
    assert ls["mesh_put_off_max_s"] == pytest.approx(0.5)


# ---------------------------------------------------------------------------------------------- X4q-4a review mends
def _moving_then_due(s, pipe, clock):
    """A first snapshot at t0, then the scanner moves 100 mm/s and the next one is due and put off at t0 + 2."""
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)
    for x in (10.0, 20.0):
        _frame(s, pipe, True, x_mm=x)
    clock.t = t0 + 2.0
    s._maybe_mesh(pipe)
    assert pipe.n == 1
    return t0


def test_a_lost_stretch_is_no_wait_for_the_hand(tmp_path, clock):
    """Review (a): a put-off that began before the tracker was lost does not count the lost stretch as waiting."""
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    t0 = _moving_then_due(s, pipe, clock)
    _frame(s, pipe, False)
    clock.t = t0 + 3.0
    s._maybe_mesh(pipe)  # held: lost
    clock.t = t0 + 20.0
    for _ in range(3):
        _frame(s, pipe, True, x_mm=20.0)
    s._maybe_mesh(pipe)
    assert pipe.n == 2
    st = s.live_stats()
    assert (st["mesh_put_off"], st["mesh_put_off_max_s"]) == (0, 0.0), st


def test_a_forced_snapshot_is_not_counted_as_put_off(tmp_path, clock):
    """Review (a): a rewind's forced snapshot takes no pending put-off with it."""
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    t0 = _moving_then_due(s, pipe, clock)
    clock.t = t0 + 2.5
    s._maybe_mesh(pipe, force=True)  # taken while moving: forced
    assert pipe.n == 2
    st = s.live_stats()
    assert (st["mesh_snapshots"], st["mesh_put_off"], st["mesh_put_off_max_s"]) == (2, 0, 0.0), st


def test_no_one_wanting_meshes_is_no_wait_for_the_hand(tmp_path, clock):
    """Review (a): while no client wants meshes nothing is waiting."""
    hub = _Hub(mesh=True)
    s = _session(tmp_path, use_lasers=False, hub=hub)
    pipe = _MeshPipe(clock, ex=0.144)
    t0 = _moving_then_due(s, pipe, clock)
    hub.mesh = False
    clock.t = t0 + 2.2
    s._maybe_mesh(pipe)
    hub.mesh = True
    for _ in range(2):
        _frame(s, pipe, True, x_mm=20.0)  # still
    clock.t = t0 + 4.0
    s._maybe_mesh(pipe)
    assert pipe.n == 2
    assert s.live_stats()["mesh_put_off"] == 0


def test_a_slow_snapshot_is_put_off_too(tmp_path, clock):
    """Review (b): an extraction of 0.6 s makes the duty period 6 s, longer than MESH_MAX_WAIT_S: a still moment is
    still looked for first, until the duty period plus MESH_STILL_LOOK_S."""
    import ohs.server.session as session_mod

    look = getattr(session_mod, "MESH_STILL_LOOK_S", 2.0)
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.6)
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)
    x = 0.0
    for dt_wall in (6.1, 6.0 + look - 0.1):
        x += 10.0
        _frame(s, pipe, True, x_mm=x)
        clock.t = t0 + dt_wall
        s._maybe_mesh(pipe)
        assert pipe.n == 1, f"a 0.6 s snapshot while moving, {dt_wall} s after the last"
    x += 10.0
    _frame(s, pipe, True, x_mm=x)
    # clearly past the latest moment: the fake clock measures the 0.6 s extraction as 0.6000000000000227 s, so the
    # duty period plus MESH_STILL_LOOK_S is 8.000000000000227 s, and t0 + 8.0 itself is still just before it
    clock.t = t0 + 6.0 + look + 0.05
    s._maybe_mesh(pipe)
    assert pipe.n == 2
    assert session_mod.MESH_STILL_LOOK_S == 2.0


def test_a_pause_is_no_step_of_the_hand(tmp_path, clock):
    """Review (c): the first step after a pause spans the pause: it says nothing about the hand's speed."""
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    for x in (0.0, 10.0, 20.0):  # moving 100 mm/s
        _frame(s, pipe, True, x_mm=x)
    s._state = "paused"
    s._slot = _Slot(s, [(0, 0.0, False)])  # a frame while paused: only viewed
    s._loop(pipe, SimpleNamespace(view=lambda f: SimpleNamespace(left=None, lines=None, depth=None)))
    _frame(s, pipe, True, x_mm=30.0, dt=10.0)  # resumed 10 s later, 10 mm on: "1 mm/s"
    s._mesh_ex = 0.144
    assert not s._still_for_mesh()


def test_equal_frame_times_keep_no_stale_motion(tmp_path, clock):
    """Review (c): a frame with the same (or an earlier) time as the last gives no step; the old rate is dropped."""
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    for _ in range(2):
        _frame(s, pipe, True)  # still
    _frame(s, pipe, True, x_mm=50.0, dt=0.0)
    s._mesh_ex = 0.144
    assert not s._still_for_mesh()


def test_the_first_snapshot_comes_with_no_motion_known(tmp_path, clock):
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    _frame(s, pipe, True)  # one frame: no step yet
    s._maybe_mesh(pipe)
    assert pipe.n == 1 and s.live_stats()["mesh_put_off"] == 0


def test_a_still_scanner_keeps_the_period(tmp_path, clock):
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    _frame(s, pipe, True)
    t0 = clock.t
    s._maybe_mesh(pipe)
    for _ in range(2):
        _frame(s, pipe, True)
    clock.t = t0 + 1.49
    s._maybe_mesh(pipe)
    assert pipe.n == 1
    clock.t = t0 + 1.5
    s._maybe_mesh(pipe)
    assert pipe.n == 2 and s.live_stats()["mesh_put_off"] == 0


def test_force_takes_a_snapshot_while_moving(tmp_path, clock):
    s = _session(tmp_path, use_lasers=False, hub=_Hub(mesh=True))
    pipe = _MeshPipe(clock, ex=0.144)
    for x in (0.0, 10.0, 20.0):
        _frame(s, pipe, True, x_mm=x)
    s._maybe_mesh(pipe, force=True)
    assert pipe.n == 1 and s.live_stats()["mesh_put_off"] == 0
