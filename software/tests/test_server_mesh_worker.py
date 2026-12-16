"""The live mesh snapshot made in a worker process (ohs.server.mesh_worker, ENGINE_PLAN X4q-4b, 2026-12-15).

Open3D's extraction holds Python's lock for its whole run, so the live tracker and the camera stopped for 110-195 ms
at each snapshot late in the owner's scan. Now the processing thread only copies the grid's blocks; a worker process
rebuilds the grid and extracts the mesh. These tests start real worker processes (each imports Open3D, ~1.5 s) and
check that every one is gone at the end.
"""
from __future__ import annotations

import logging
import subprocess
import sys
import textwrap
import time
from types import SimpleNamespace

import numpy as np
import psutil
import pytest

from ohs.types import TrackResult

_OK = {"fitness": 0.8, "rmse_mm": 0.3}
W, H = 320, 200


def _gone(pid: int | None, within: float = 15.0) -> bool:
    if pid is None:
        return True
    t_end = time.monotonic() + within
    while time.monotonic() < t_end:
        if not psutil.pid_exists(pid):
            return True
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.1)
    return False


def _reap(pid: int | None) -> None:
    """A test that failed before its worker was stopped leaves none behind."""
    if pid is None:
        return
    try:
        psutil.Process(pid).kill()
    except psutil.Error:
        pass


def _fuse(m, n_frames: int, z0: float = 300.0, x0: float = 0.0) -> None:
    u, v = np.meshgrid(np.arange(W), np.arange(H))
    for k in range(n_frames):
        z = (z0 + 15.0 * np.sin(u / 23.0 + 0.3 * k) * np.cos(v / 17.0)).astype(np.float32)
        T = np.eye(4)
        T[0, 3] = x0 + 6.0 * k
        m.integrate(z, None, T, t=float(k))


def _model(n_frames: int = 6, **fusion):
    """A live-like reconstruction model (MarkerlessTracker, Open3D grid on the processor, 2 mm voxels) with a wavy
    surface fused from a few poses."""
    from ohs.track.markerless import FusionParams, MarkerlessTracker

    f = 250.0
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    m = MarkerlessTracker(K, (W, H), FusionParams(model_backend="open3d", voxel_mm=2.0, **fusion))
    _fuse(m, n_frames)
    return m


def _tri_positions(V, F):
    """The triangles as their corners' positions, each rotated to start at its smallest corner, rows sorted."""
    P = np.asarray(V)[np.asarray(F)]
    rots = np.stack([np.roll(P, -r, axis=1) for r in range(3)], axis=1)
    first = rots[:, :, 0, :]
    best = np.zeros(len(F), np.int64)
    idx = np.arange(len(F))
    for r in (1, 2):
        a, b = first[idx, best], first[:, r]
        less = (b[:, 0] < a[:, 0]) | ((b[:, 0] == a[:, 0]) & ((b[:, 1] < a[:, 1]) | ((b[:, 1] == a[:, 1]) & (b[:, 2] < a[:, 2]))))
        best = np.where(less, r, best)
    T = rots[idx, best].reshape(len(F), 9)
    return T[np.lexsort(T.T[::-1])]


def _same_up_to_order(a, b) -> bool:
    va, vb = np.c_[a[0], a[2]], np.c_[b[0], b[2]]
    va, vb = va[np.lexsort(va.T[::-1])], vb[np.lexsort(vb.T[::-1])]
    ta, tb = _tri_positions(a[0], a[1]), _tri_positions(b[0], b[1])
    return va.shape == vb.shape and np.array_equal(va, vb) and ta.shape == tb.shape and np.array_equal(ta, tb)


@pytest.fixture
def worker():
    from ohs.server.mesh_worker import MeshWorker

    w = MeshWorker()
    pid = None
    try:
        assert w.wait_ready(90.0), w.failed
        pid = w.pid
        yield w
    finally:
        pid = pid or w.pid
        w.close()
        gone = _gone(pid)
        _reap(pid)
        assert gone, f"the mesh worker {pid} outlived its test"


# ---------------------------------------------------------------------------------------------- the module
def _same_three_ways(m, worker):
    from ohs.server.mesh_worker import copy_grid, extract_copy

    c = copy_grid(m)  # first: it fuses the pending frames, as extract_mesh does
    ref = m.extract_mesh(ordered=False)  # what FramePipeline.mesh(ordered=False) gives today
    here = extract_copy(c)
    there = worker.extract(c, timeout=60.0)
    assert there is not None
    assert _same_up_to_order(ref, here) and _same_up_to_order(ref, there)
    assert [x.dtype for x in there] == [x.dtype for x in ref] == [np.float64, np.int64, np.float64]
    return c, ref


def test_the_worker_makes_the_same_mesh_as_the_model_in_place(worker):
    c, ref = _same_three_ways(_model(), worker)
    assert len(ref[1]) > 1000 and c.weight_threshold == 3.0


def test_the_same_mesh_for_a_young_model_with_its_threshold_capped(worker):
    """Two fused frames: the model's threshold is capped at 1 (n_integrated - 1), the copy's too."""
    m = _model(2)
    c, ref = _same_three_ways(m, worker)
    assert c.weight_threshold == 1.0 and len(ref[1]) > 1000


def test_the_same_mesh_with_frames_still_pending(worker):
    """``fuse_lag``: the newest tracked frame is held out of the model; the copy fuses it first, as the extraction
    does. (``track`` holds it; here it is put where ``track`` puts it.)"""
    m = _model(4, fuse_lag=1)
    u, v = np.meshgrid(np.arange(W), np.arange(H))
    z = (290.0 + 15.0 * np.sin(u / 19.0) * np.cos(v / 13.0)).astype(np.float32)
    T = np.eye(4)
    T[1, 3] = 20.0
    m._pending.append((m._clean_depth(z), T))
    n_before = m._n_integrated
    c, ref = _same_three_ways(m, worker)
    assert not m._pending and m._n_integrated == n_before + 1 and len(ref[1]) > 1000


def test_the_same_mesh_after_a_reset_and_a_larger_copy_after_a_smaller(worker):
    """A model reset (as a rewind's rebuild) and grown again; the worker's shared buffer grows for a larger copy."""
    m = _model(2)
    c1, _ = _same_three_ways(m, worker)
    m.reset()
    _fuse(m, 6, z0=260.0, x0=-40.0)
    _fuse(m, 4, z0=330.0, x0=40.0)
    c2, ref = _same_three_ways(m, worker)
    assert c2.nbytes > 1.3 * c1.nbytes, (c1.nbytes, c2.nbytes)  # past the first buffer's room (1.25 x)
    assert worker.n_extracted == 2 and len(ref[1]) > 1000


def test_an_empty_model_gives_an_empty_mesh_without_the_worker():
    from ohs.server.mesh_worker import copy_grid, extract_copy
    from ohs.track.markerless import FusionParams, MarkerlessTracker

    m = MarkerlessTracker(np.eye(3), (W, H), FusionParams(model_backend="open3d", voxel_mm=2.0))
    c = copy_grid(m)
    assert c is not None and c.n == 0
    V, F, N = extract_copy(c)
    assert V.shape == (0, 3) and F.shape == (0, 3) and N.shape == (0, 3)


def test_a_model_it_cannot_copy_gives_none():
    from ohs.server.mesh_worker import copy_grid, copyable

    m = _model(2)
    assert copyable(m)
    assert copy_grid(None) is None and not copyable(None)
    assert copy_grid(SimpleNamespace(model_backend="gpu", voxel_grid=None)) is None
    m._gpu = object()  # the GPU volume
    try:
        assert not copyable(m) and copy_grid(m) is None
    finally:
        m._gpu = None


def test_no_copy_over_the_size_limit_or_short_of_memory_and_it_is_said_once(monkeypatch, caplog):
    import ohs.server.mesh_worker as mw

    m = _model(2)
    said: list[str] = []
    monkeypatch.setattr(mw, "MAX_COPY_BYTES", 1000)
    assert mw.copy_grid(m, said.append) is None and "over" in said[-1]
    monkeypatch.setattr(mw, "MAX_COPY_BYTES", 1 << 30)
    monkeypatch.setattr(mw, "available_bytes", lambda: 100 << 20)  # 100 MB free: under 6 x the copy + 2 GB
    assert mw.copy_grid(m, said.append) is None and "free" in said[-1]
    monkeypatch.setattr(mw, "available_bytes", lambda: None)  # not known: no limit but the size
    assert mw.copy_grid(m, said.append) is not None and len(said) == 2
    # through a worker (not started: its copy needs no process), said once a scan
    monkeypatch.setattr(mw, "MAX_COPY_BYTES", 1000)
    w = mw.MeshWorker.__new__(mw.MeshWorker)
    w._skip_said = False
    with caplog.at_level(logging.WARNING, logger="ohs.server.mesh_worker"):
        assert w.copy(m) is None and w.copy(m) is None
    assert len([r for r in caplog.records if "live mesh worker" in r.getMessage()]) == 1


def test_a_copy_that_runs_out_of_memory_gives_none(monkeypatch):
    import ohs.server.mesh_worker as mw

    m = _model(2)

    def no_memory(*a, **k):
        raise MemoryError("test")

    said: list[str] = []
    monkeypatch.setattr(mw.np, "take", no_memory)
    assert mw.copy_grid(m, said.append) is None and "out of memory" in said[0]


def test_a_buffer_that_runs_out_of_memory_stops_the_worker(worker, monkeypatch):
    import ohs.server.mesh_worker as mw

    c = mw.copy_grid(_model(2))

    def no_memory(*a, **k):
        raise MemoryError("test")

    monkeypatch.setattr(mw.shared_memory, "SharedMemory", no_memory)
    assert worker.extract(c, timeout=30.0) is None
    assert worker.failed and "memory" in worker.failed and not worker.alive()


def test_the_worker_runs_below_the_normal_priority(worker):
    p = psutil.Process(worker.pid)
    if sys.platform == "win32":
        assert p.nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS
    else:
        assert p.nice() > 0


def test_the_wait_for_an_answer_is_capped(worker, monkeypatch):
    """Second review: one slow answer (19 s) must not let the next wait 8 x 19 = 152 s while no snapshot, in place
    neither, is taken: the limit is at most MAX_ANSWER_WAIT_S (60 s; 2 s here)."""
    import ohs.server.mesh_worker as mw

    default = getattr(mw, "MAX_ANSWER_WAIT_S", None)
    monkeypatch.setattr(mw, "MAX_ANSWER_WAIT_S", 2.0, raising=False)
    c = mw.copy_grid(_model(2))
    worker.last_s = 19.0
    worker.send_sleep(8.0)
    t0 = time.perf_counter()
    out = worker.extract(c, timeout=1.0)
    took = time.perf_counter() - t0
    assert out is None and took < 5.0, f"waited {took:.1f} s for an answer"
    assert worker.failed and "2 s" in worker.failed
    assert default == 60.0


def test_the_free_memory_read_is_plausible():
    """Second review: a wrong structure would read nonsense and switch the memory guard off without a word. The free
    memory must lie between 0 and the total, the total read here on its own."""
    from ohs.server.mesh_worker import available_bytes

    free = available_bytes()
    if sys.platform != "win32":
        assert free is None
        return
    import ctypes

    class MemStatus(ctypes.Structure):  # MEMORYSTATUSEX, written out again here
        _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64)]

    st = MemStatus()
    st.dwLength = ctypes.sizeof(MemStatus)
    assert ctypes.sizeof(MemStatus) == 64
    assert ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(st))
    total = int(st.ullTotalPhys)
    assert total > 1 << 30
    assert free is not None and 0 < free <= total, (free, total)
    assert abs(free - int(st.ullAvailPhys)) < total // 4  # the same reading, give or take what moved meanwhile


def test_a_worker_slower_than_the_timeout_but_like_its_last_round_trip_is_waited_for(worker):
    """The limit is the timeout or 8 x the last round trip, whichever is longer."""
    from ohs.server.mesh_worker import copy_grid

    c = copy_grid(_model(2))
    assert worker.extract(c, timeout=30.0) is not None
    worker.last_s = 1.0  # as for a large grid on a loaded computer
    worker.send_sleep(3.0)
    assert worker.extract(c, timeout=2.0) is not None, worker.failed
    assert worker.failed is None and worker.alive()


def test_the_worker_ends_when_the_app_goes_away(tmp_path):
    """No orphan: an app that ends without stopping the worker (a crash, a hard exit) leaves no worker behind."""
    script = tmp_path / "app.py"
    script.write_text(textwrap.dedent("""
        import os, sys
        sys.path.insert(0, sys.argv[1])
        from ohs.server.mesh_worker import MeshWorker
        if __name__ == "__main__":
            w = MeshWorker()
            assert w.wait_ready(90.0), w.failed
            print(w.pid, flush=True)
            os._exit(0)  # gone without a word: no close(), no atexit
    """), encoding="utf-8")
    import ohs

    software = str(__import__("pathlib").Path(ohs.__file__).resolve().parents[1])
    out = subprocess.run([sys.executable, str(script), software], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr
    pid = int(out.stdout.strip().splitlines()[-1])
    assert _gone(pid, within=20.0), f"the mesh worker {pid} outlived its app"


# ---------------------------------------------------------------------------------------------- the session
class _Hub:
    def __init__(self):
        self.meshes: list[bytes] = []

    def publish_json(self, *a, **k):
        pass

    def publish_binary(self, kind, data, *a, **k):
        if kind == "mesh":
            self.meshes.append(data)

    def wants(self, kind):
        return True

    def preview_hz(self):
        return 0.0


class _Sync:
    """The mesh thread, run at once in the caller's thread."""

    def __init__(self, fn):
        self.fn = fn

    def submit(self, item):
        self.fn(item)

    def close(self, timeout=None, drain=False):
        pass


class _Pipe:
    def __init__(self, model):
        self.markerless = model
        self.gpu_fallbacks: dict = {}
        self.K = np.eye(3)
        self.n_mesh = 0

    def mesh(self, ordered=True):
        self.n_mesh += 1
        return self.markerless.extract_mesh(ordered=ordered)


def _session(tmp_path, mesh_worker=None, hub=None):
    from ohs.app.config import Config
    from ohs.server.session import ScanSession
    from ohs.sim.nominal import nominal_calibration

    cfg = Config()
    if mesh_worker is not None:
        cfg.live.mesh_worker = mesh_worker
    s = ScanSession(calib=nominal_calibration((640, 400)), mode="markerless", rec_dir=tmp_path / "rec", project_id="p",
                    scan_id="s", cfg=cfg, hub=hub or _Hub(), use_imu=False, use_lasers=False)
    return s


def _tracked(s, pipe, k, x_mm=0.0):
    T = np.eye(4)
    T[0, 3] = x_mm
    res = SimpleNamespace(track=TrackResult(T, True, dict(_OK)), depth=None, t=0.1 * k, laser_points={},
                          timings_ms={"total": 10.0}, left_r=None, lines=None)
    s._after(pipe, res, 0.0)


def _mesh_of(data):
    from ohs.server.protocol import unpack_binary

    h, mv, _ = unpack_binary(data)
    n, t = h["vertices"], h["triangles"]
    b = bytes(mv)
    V = np.frombuffer(b, "<f4", 3 * n, 0).reshape(-1, 3)
    F = np.frombuffer(b, "<u4", 3 * t, 28 * n).reshape(-1, 3)
    return h, V, F


class _SlowPipe(_Pipe):
    """An extraction in place that takes 0.6 s (as a large grid's): a processing thread that made it would show it."""

    def mesh(self, ordered=True):
        time.sleep(0.6)
        return super().mesh(ordered)


def _wait(cond, within: float = 15.0) -> bool:
    t_end = time.monotonic() + within
    while not cond() and time.monotonic() < t_end:
        time.sleep(0.02)
    return bool(cond())


def test_with_the_worker_the_processing_thread_only_copies(tmp_path, worker):
    """The snapshot's time on the processing thread is the copy (and the coverage), not the extraction nor the
    worker's time: the mesh is extracted in the worker, and the one the client gets is the model's own (up to order).
    The copy is handed over in a holder the mesh thread empties (it is not kept alive while the mesh is encoded)."""
    from ohs.server.util import LatestWorker

    hub = _Hub()
    s = _session(tmp_path, hub=hub)
    s._mesh_worker = LatestWorker("ohs-scan-mesh", s._encode_mesh)
    items: list = []
    submit = s._mesh_worker.submit
    s._mesh_worker.submit = lambda item: (items.append(item), submit(item))
    s._mesh_remote = worker
    m = _model()
    pipe = _SlowPipe(m)
    worker.send_sleep(1.0)  # a slow answer: the processing thread must not wait for it
    try:
        _tracked(s, pipe, 0)
        t0 = time.perf_counter()
        s._maybe_mesh(pipe)
        took = time.perf_counter() - t0
        assert pipe.n_mesh == 0, "the processing thread extracted the mesh itself"
        assert took < 0.3 and s._mesh_ex < 0.3, (took, s._mesh_ex)  # what the duty limit and the still rule go by
        assert _wait(lambda: hub.meshes) and worker.n_extracted == 1
    finally:
        s._mesh_worker.close()
    h, V, F = _mesh_of(hub.meshes[0])
    ref = m.extract_mesh(ordered=False)
    assert h["triangles"] == len(ref[1]) and h["vertices"] == len(ref[0])
    a = _tri_positions(V.astype(np.float64), F.astype(np.int64))
    b = _tri_positions(ref[0].astype(np.float32).astype(np.float64), ref[1])
    assert np.array_equal(a, b)
    assert s.live_stats()["model"] == {"vertices": len(ref[0]), "triangles": len(ref[1])}
    holders = [x for item in items for x in item if isinstance(x, tuple) and len(x) == 2 and isinstance(x[1], list)]
    assert len(holders) == 1 and holders[0][1] == [], "the copy is still held after the worker had it"


def test_the_coverage_snapshot_counts_in_the_snapshot_time(tmp_path, worker):
    """The coverage cells' snapshot is taken on the processing thread too (it holds Python's lock): the duty limit and
    the still-moment rule see its time."""
    s = _session(tmp_path)
    s._mesh_worker = _Sync(s._encode_mesh)
    s._mesh_remote = worker
    pipe = _Pipe(_model(2))
    snapshot = s._coverage.snapshot

    def slow_snapshot():
        time.sleep(0.3)
        return snapshot()

    s._coverage.snapshot = slow_snapshot
    _tracked(s, pipe, 0)
    s._maybe_mesh(pipe)
    assert s.n_mesh == 1 and s._mesh_ex >= 0.3, s._mesh_ex


def test_a_slow_worker_never_blocks_the_scan_and_the_session_goes_on_in_place(tmp_path, worker, monkeypatch, caplog):
    import ohs.server.session as session_mod
    from ohs.server.util import LatestWorker

    monkeypatch.setattr(session_mod, "MESH_WORKER_TIMEOUT_S", 2.0)
    hub = _Hub()
    s = _session(tmp_path, hub=hub)
    s._mesh_worker = LatestWorker("ohs-scan-mesh", s._encode_mesh)
    s._mesh_remote = worker
    m = _model()
    pipe = _Pipe(m)
    worker.send_sleep(30.0)  # it will not answer in time
    try:
        with caplog.at_level(logging.WARNING, logger="ohs.server.mesh_worker"):
            _tracked(s, pipe, 0)
            t0 = time.perf_counter()
            s._maybe_mesh(pipe)
            assert time.perf_counter() - t0 < 1.0, "the processing thread waited for the worker"
            s._t_mesh -= 100.0  # due again while the worker is busy: no second copy, nothing waits
            _tracked(s, pipe, 1)
            _tracked(s, pipe, 2)
            t0 = time.perf_counter()
            s._maybe_mesh(pipe)
            assert time.perf_counter() - t0 < 0.2 and s.n_mesh == 1
            t_end = time.monotonic() + 15.0
            while worker.failed is None and time.monotonic() < t_end:
                time.sleep(0.05)
            assert worker.failed and "did not answer" in worker.failed
            t_end = time.monotonic() + 5.0
            while s._remote_busy and time.monotonic() < t_end:
                time.sleep(0.05)
        said = [r for r in caplog.records if "live mesh worker" in r.getMessage()]
        assert len(said) == 1, [r.getMessage() for r in said]
        assert hub.meshes == []  # the preview stays as it was
        assert not worker.alive()
        # from now on in place, with the still-moment rule (here: still)
        s._t_mesh -= 100.0
        _tracked(s, pipe, 3)
        s._maybe_mesh(pipe)
        assert pipe.n_mesh == 1
        t_end = time.monotonic() + 10.0
        while not hub.meshes and time.monotonic() < t_end:
            time.sleep(0.05)
        assert len(hub.meshes) == 1
    finally:
        s._mesh_worker.close()


def _rewound(m) -> tuple:
    """The model reset and rebuilt from other frames (as a rewind's rebuild): its mesh differs from before."""
    m.reset()
    _fuse(m, 3, z0=260.0, x0=-30.0)
    return m.extract_mesh(ordered=False)


def _shows(data, ref) -> bool:
    h, V, F = _mesh_of(data)
    return h["triangles"] == len(ref[1]) and np.array_equal(
        _tri_positions(V.astype(np.float64), F.astype(np.int64)),
        _tri_positions(ref[0].astype(np.float32).astype(np.float64), ref[1]))


def test_a_rewind_snapshot_comes_in_order_with_the_rewound_model(tmp_path, worker):
    """A regular snapshot, then the model is rebuilt (a rewind) and the forced snapshot is made by the worker: the
    client gets them in that order, and the last one is the rewound model's mesh."""
    from ohs.server.util import LatestWorker

    hub = _Hub()
    s = _session(tmp_path, hub=hub)
    s._mesh_worker = LatestWorker("ohs-scan-mesh", s._encode_mesh)
    s._mesh_remote = worker
    m = _model()
    pipe = _Pipe(m)
    try:
        _tracked(s, pipe, 0)
        s._maybe_mesh(pipe)
        assert _wait(lambda: len(hub.meshes) == 1)
        before = m.extract_mesh(ordered=False)
        after = _rewound(m)
        s._maybe_mesh(pipe, force=True)  # the rewind's
        assert _wait(lambda: len(hub.meshes) == 2)
    finally:
        s._mesh_worker.close()
    assert [_mesh_of(d)[0]["seq"] for d in hub.meshes] == [1, 2]
    assert _shows(hub.meshes[0], before) and _shows(hub.meshes[1], after) and not _shows(hub.meshes[1], before)
    assert pipe.n_mesh == 0 and worker.n_extracted == 2
    assert s.live_stats()["model"]["triangles"] == len(after[1])


def test_a_rewind_snapshot_the_worker_did_not_make_is_made_at_once_in_place(tmp_path, worker):
    """The worker dies during the rewind's snapshot: the client must not keep the mesh from before the rewind until
    tracking comes back. The next pass of the processing thread makes it in place, though the tracker is lost."""
    hub = _Hub()
    s = _session(tmp_path, hub=hub)
    s._mesh_worker = _Sync(s._encode_mesh)
    s._mesh_remote = worker
    m = _model()
    pipe = _Pipe(m)
    _tracked(s, pipe, 0)
    s._maybe_mesh(pipe)
    assert len(hub.meshes) == 1
    after = _rewound(m)
    psutil.Process(worker.pid).kill()  # dies: still "ready" to the session, which copies for it
    assert _gone(worker.pid)
    s._maybe_mesh(pipe, force=True)  # the rewind's: the worker cannot make it
    assert worker.failed and len(hub.meshes) == 1 and pipe.n_mesh == 0
    s._mesh_hold = 3  # the rewound tracker is lost until the user goes back
    s._maybe_mesh(pipe)  # the processing thread's next pass
    assert pipe.n_mesh == 1 and len(hub.meshes) == 2 and _shows(hub.meshes[1], after)


def test_a_worker_killed_mid_run_leaves_the_scan_in_place(tmp_path, worker, caplog):
    hub = _Hub()
    s = _session(tmp_path, hub=hub)
    s._mesh_worker = _Sync(s._encode_mesh)
    s._mesh_remote = worker
    m = _model()
    pipe = _Pipe(m)
    with caplog.at_level(logging.WARNING, logger="ohs.server.mesh_worker"):
        _tracked(s, pipe, 0)
        s._maybe_mesh(pipe)
        assert worker.n_extracted == 1 and len(hub.meshes) == 1
        psutil.Process(worker.pid).kill()
        _tracked(s, pipe, 1)
        s._t_mesh -= 100.0
        s._maybe_mesh(pipe)  # the copy is sent to a dead worker: nothing shown, said once
        assert worker.failed and len(hub.meshes) == 1 and pipe.n_mesh == 0
        assert s._mesh_dirty and s._t_mesh == 0.0  # due again at once
        _tracked(s, pipe, 2)
        s._maybe_mesh(pipe)  # in place from now on
        assert pipe.n_mesh == 1 and len(hub.meshes) == 2
    assert len([r for r in caplog.records if "live mesh worker" in r.getMessage()]) == 1


def test_a_worker_that_cannot_start_leaves_the_snapshot_in_place_with_the_still_rule(tmp_path, monkeypatch):
    import multiprocessing.context as mpc

    from ohs.server.mesh_worker import MeshWorker

    def refuse(self):
        raise OSError("no processes today")

    monkeypatch.setattr(mpc.SpawnProcess, "start", refuse)
    w = MeshWorker()
    assert not w.wait_ready(10.0) and "could not start" in w.failed
    hub = _Hub()
    s = _session(tmp_path, hub=hub)
    s._mesh_worker = _Sync(s._encode_mesh)
    s._mesh_remote = w
    m = _model()
    pipe = _Pipe(m)
    _tracked(s, pipe, 0)
    s._maybe_mesh(pipe)  # the first: in place
    assert pipe.n_mesh == 1 and len(hub.meshes) == 1
    s._mesh_ex = 0.144  # as late in a scan
    for k, x in ((1, 10.0), (2, 20.0)):  # 100 mm/s
        _tracked(s, pipe, k, x_mm=x)
    s._t_mesh -= 3.0  # due
    s._maybe_mesh(pipe)
    assert pipe.n_mesh == 1, "in place while moving: the still-moment rule must hold the snapshot"
    w.close()


def test_the_session_starts_one_worker_and_stops_it(tmp_path):
    from test_app_live import make_stub_pipeline, stub_modules

    pid = None
    try:
        with stub_modules(pipeline=make_stub_pipeline()):
            s = _session(tmp_path)
            s._mesh_copyable = True  # as ohs-scan finds for the live pipeline's reconstruction
            s._start_recording()
            w = s._mesh_remote
            assert w is not None and w.wait_ready(90.0), getattr(w, "failed", None)
            pid = w.pid
            s.stop()
        assert _gone(pid), "the mesh worker outlived its scan"
    finally:
        _reap(pid)


def test_stop_does_not_wait_for_a_busy_worker(tmp_path):
    """Stop (under Studio's lock) while the worker is making a snapshot: the worker is terminated at once, and the
    mesh thread's wait for it ends at once."""
    from test_app_live import make_stub_pipeline, stub_modules

    pid = None
    try:
        with stub_modules(pipeline=make_stub_pipeline()):
            s = _session(tmp_path)
            s._mesh_copyable = True
            s._start_recording()
            w = s._mesh_remote
            assert w is not None and w.wait_ready(90.0), getattr(w, "failed", None)
            pid = w.pid
            pipe = _Pipe(_model(2))
            w.send_sleep(30.0)  # a long extraction
            s._maybe_mesh(pipe, force=True)
            assert s._remote_busy
            time.sleep(0.5)  # the mesh thread has handed the copy over and waits for the answer
            t0 = time.perf_counter()
            s.stop()
            took = time.perf_counter() - t0
        assert took < 2.0, f"Stop took {took:.1f} s"
        assert _gone(pid, within=2.0) and not s._mesh_worker._thread.is_alive()
    finally:
        _reap(pid)


def test_a_failed_start_of_the_scan_stops_the_worker(tmp_path):
    from test_app_live import make_stub_pipeline, stub_modules

    pid = None
    try:
        with stub_modules(pipeline=make_stub_pipeline()):
            s = _session(tmp_path)
            s._mesh_copyable = True
            s._start_recording()
            w = s._mesh_remote
            assert w is not None and w.wait_ready(90.0)
            pid = w.pid
            s._abort_start()
        assert _gone(pid)
    finally:
        _reap(pid)


def test_a_scan_stopped_while_its_worker_starts_leaves_none(tmp_path):
    """Stopped at once (a short scan): the worker still importing Open3D is terminated, not waited for."""
    from test_app_live import make_stub_pipeline, stub_modules

    pid = None
    try:
        with stub_modules(pipeline=make_stub_pipeline()):
            s = _session(tmp_path)
            s._mesh_copyable = True
            s._start_recording()
            w = s._mesh_remote
            assert _wait(lambda: w._proc is not None and w._proc.pid, 30.0)
            pid = w._proc.pid
            assert not w.ready
            t0 = time.perf_counter()
            s.stop()
            took = time.perf_counter() - t0
        assert took < 2.0, f"Stop took {took:.1f} s"
        assert _gone(pid, within=2.0)
    finally:
        _reap(pid)


def test_the_switch_off_starts_no_worker(tmp_path):
    from test_app_live import make_stub_pipeline, stub_modules

    with stub_modules(pipeline=make_stub_pipeline()):
        s = _session(tmp_path, mesh_worker=False)
        s._mesh_copyable = True
        s._start_recording()
        assert s._mesh_remote is None
        s.stop()


@pytest.mark.parametrize("copyable_model", [False, True])
def test_a_worker_only_for_a_reconstruction_it_can_copy(tmp_path, monkeypatch, copyable_model):
    """ohs-scan looks at the pipeline's reconstruction once it has made the pipeline: a worker is started for the
    Open3D model in the computer's memory (the live pipeline's), none for anything else."""
    import ohs.app.pipeline as pipeline_mod
    import ohs.server.session as session_mod
    from test_app_live import make_stub_pipeline, stub_modules

    model = _model(1) if copyable_model else None
    monkeypatch.setattr(pipeline_mod, "FramePipeline", lambda calib, params: SimpleNamespace(
        markerless=model, close=lambda: None))
    monkeypatch.setattr(session_mod.ViewTools, "from_pipeline", classmethod(lambda cls, pipe, rng: None))
    s = _session(tmp_path)
    s._stop_evt.set()  # the processing thread makes the pipeline, looks at it, and ends
    s._run()
    assert s._mesh_copyable is copyable_model
    pid = None
    try:
        with stub_modules(pipeline=make_stub_pipeline()):  # the recording's start, without a real pipeline
            s._start_recording()
            w = s._mesh_remote
            assert (w is not None) is copyable_model
            if w is not None:
                assert _wait(lambda: w._proc is not None and w._proc.pid, 30.0)
                pid = w._proc.pid
            s.stop()
        assert _gone(pid)
    finally:
        _reap(pid)


def test_the_switch_is_in_the_live_settings(tmp_path):
    from ohs.app.config import Config, load_config

    assert Config().live.mesh_worker is True
    p = tmp_path / "ohs.toml"
    p.write_text("[live]\nmesh_worker = false\n", encoding="utf-8")
    assert load_config(p, must_exist=True).live.mesh_worker is False
