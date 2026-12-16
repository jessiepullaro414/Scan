"""The live mesh snapshot made in a worker process (ENGINE_PLAN X4q-4b, 2026-12-15).

Open3D's ``VoxelBlockGrid.extract_triangle_mesh`` holds Python's lock for its whole run (110-195 ms late in the owner's
scan): while it runs no thread of the app runs, so the tracker and the camera stop. Here the live session's processing
thread (which owns the model: it integrates into it) only *copies* the grid's active blocks (:func:`copy_grid`: block
keys, tsdf, weight; numpy's copy lets go of the lock, which is held for a few ms), and the session's mesh thread hands
the copy to a worker process (:class:`MeshWorker`) over shared memory. The worker rebuilds a grid with the same blocks and
extracts the mesh there: the same triangles, with the same vertices and normals, as the extraction in place gives
(up to their order, which Open3D's own extraction changes from call to call anyway).

Measured on this PC (processor path, D:/OpenHandScan-work/scratch/x4q/t4/m1_*.txt, a synthetic surface in the live
model's layout: 2 mm voxels, 16^3 blocks, tsdf + weight float32):

================  ===============  ==================  ================================  ==================
blocks            extraction       copy (thread time)  copy (lock held, longest)          worker round trip
================  ===============  ==================  ================================  ==================
2 500 (78 MB)     153 ms           18-22 ms            2-5 ms                             310 ms
5 000 (156 MB)    310 ms           36-49 ms            3-9 ms                             540-630 ms
20 000 (625 MB)   1 180 ms         150-177 ms          4-30 ms                            2 200 ms
60 000 (1.9 GB)   (not measured)   414-435 ms          7-12 ms                            (not measured)
================  ===============  ==================  ================================  ==================

The owner's scan late on extracts in 110-195 ms: about 2 000-3 000 blocks. The worker starts in about 1.3-1.6 s
(Open3D's import) and takes 220 MB at 2 500 blocks.

The worker is started once per scan (in the background: until it is ready the session extracts in place) and stopped
with it. It exits by itself when the app goes away (its pipe breaks), and it is a daemon process, so a normal exit of
the app ends it too. A worker that does not answer within ``timeout`` (or 8 times its last round trip, if longer, but at most 60 s) is
killed and reported once; the session then extracts in place for the rest of the scan. Stopping a worker that is busy
or still starting terminates it at once (Stop must not wait for an extraction).

The worker runs below the normal priority (the tracker's thread comes first on a loaded processor) and with Open3D's
own thread count. Measured 2026-12-15 at 2 500 blocks (t4/m3_priority.txt), round trip: normal priority 246 ms, below
normal 247-254 ms (idle or with one core kept busy), below normal on 4 threads 348-353 ms; so no thread limit. A grid
whose copy would be over :data:`MAX_COPY_BYTES`, or would leave the computer short of memory, is not copied: that
snapshot is made in place, and it is said once per scan.
"""
from __future__ import annotations

import logging
import multiprocessing as mp
import os
import threading
import time
from dataclasses import dataclass
from multiprocessing import shared_memory
from typing import Any, Callable

import numpy as np

__all__ = ["GridCopy", "MeshWorker", "copy_grid", "copyable", "extract_copy", "START_TIMEOUT_S", "MAX_COPY_BYTES"]

log = logging.getLogger(__name__)

#: the worker's start-up (a new Python importing Open3D, ~1.5 s here; a slow disk or a cold exe more)
START_TIMEOUT_S = 60.0
#: 2026-12-15 (X4q-4b review): no copy above this size (keys + tsdf + weight: 32 780 bytes a block, so ~32 800 blocks,
#: 13 times the owner's late-scan grid). Such a copy costs the processing thread ~0.25 s, and with it the app holds
#: the copy and the shared buffer (2.25 times it) while the worker holds the rebuilt grid and the mesh: some 6 times
#: the copy in all. Above it the snapshot is made in place, as before the worker
MAX_COPY_BYTES = 1 << 30
#: ... nor when the free memory is under this many times the copy plus MEM_SPARE_BYTES (the same reckoning, and room
#: for the rest of the app and the computer)
MEM_FACTOR = 6
MEM_SPARE_BYTES = 2 << 30
#: a worker is given at least this many times its last round trip to answer (a grid that grew, a loaded computer)
ROUND_TRIP_FACTOR = 8.0
#: ... but never longer than this (second review, 2026-12-15): one slow answer (19 s) must not let the next wait
#: 152 s, while no snapshot is taken in place either
MAX_ANSWER_WAIT_S = 60.0
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000  # Windows' SetPriorityClass


@dataclass
class GridCopy:
    """The active blocks of a live Open3D grid: ``keys`` (n, 3) int32, ``tsdf`` / ``weight`` (n, r, r, r, 1) float32."""

    keys: np.ndarray
    tsdf: np.ndarray
    weight: np.ndarray
    voxel_size: float
    block_resolution: int
    weight_threshold: float

    @property
    def n(self) -> int:
        return int(len(self.keys))

    @property
    def nbytes(self) -> int:
        return int(self.keys.nbytes + self.tsdf.nbytes + self.weight.nbytes)


def _empty_mesh() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), np.zeros((0, 3))


def copyable(model: Any) -> bool:
    """Whether :func:`copy_grid` can copy this reconstruction model: a ``MarkerlessTracker`` with the Open3D grid in
    the computer's own memory (not one on a graphics card, not the GPU volume)."""
    if model is None or getattr(model, "model_backend", None) != "open3d" or not hasattr(model, "voxel_grid"):
        return False
    if getattr(model, "_gpu", None) is not None:
        return False
    dev = getattr(model, "device", None)
    return dev is None or str(dev).lower().startswith("cpu")


def copy_bytes(n_blocks: int, res: int) -> int:
    """The size of a copy of ``n_blocks`` blocks: int32 keys, float32 tsdf and weight."""
    return int(n_blocks) * (12 + 2 * 4 * int(res) ** 3)


def available_bytes() -> int | None:
    """The computer's free memory (Windows), or None where it is not asked for."""
    if os.name != "nt":
        return None
    import ctypes

    class _Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total_phys", ctypes.c_ulonglong),
                    ("avail_phys", ctypes.c_ulonglong), ("total_page", ctypes.c_ulonglong),
                    ("avail_page", ctypes.c_ulonglong), ("total_virtual", ctypes.c_ulonglong),
                    ("avail_virtual", ctypes.c_ulonglong), ("avail_ext", ctypes.c_ulonglong)]

    s = _Status()
    s.length = ctypes.sizeof(_Status)
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            return None
    except Exception:  # noqa: BLE001
        return None
    return int(s.avail_phys)


def copy_grid(model: Any, on_skip: Callable[[str], None] | None = None) -> GridCopy | None:
    """The live reconstruction model's grid, copied (in the thread that integrates into it).

    ``model`` is the pipeline's reconstruction (``FramePipeline.markerless``): a ``MarkerlessTracker`` with the Open3D
    grid in the computer's memory. Pending frames are fused first and the weight threshold is the model's own, as its
    ``extract_mesh`` does. Returns None for anything else (the caller then extracts in place); a model with nothing fused
    gives a copy of no blocks (an empty mesh, as ``FramePipeline.mesh``). Also None, with ``on_skip(why)``, when the copy
    would be over :data:`MAX_COPY_BYTES`, would leave too little free memory, or ran out of memory."""
    if not copyable(model):
        return None
    p = model.params
    res = int(p.block_resolution)
    if getattr(model, "n_integrated", 0) == 0:
        z = np.zeros((0, res, res, res, 1), np.float32)
        return GridCopy(np.zeros((0, 3), np.int32), z, z.copy(), float(p.voxel_mm), res, 0.0)
    model.flush_pending()  # as extract_mesh (MarkerlessTracker._grid_for_extraction)
    vbg = model.voxel_grid
    hm = vbg.hashmap()
    est = copy_bytes(int(hm.size()), res)
    why = None
    if est > MAX_COPY_BYTES:
        why = f"the model's copy would take {est / 2**20:,.0f} MB, over {MAX_COPY_BYTES / 2**20:,.0f} MB"
    else:
        free = available_bytes()
        if free is not None and free < MEM_FACTOR * est + MEM_SPARE_BYTES:
            why = f"only {free / 2**20:,.0f} MB of memory is free for a {est / 2**20:,.0f} MB copy"
    if why is None:
        try:
            act = hm.active_buf_indices().numpy().astype(np.int64)
            keys = np.take(hm.key_tensor().numpy(), act, axis=0).astype(np.int32, copy=False)
            tsdf = np.take(vbg.attribute("tsdf").numpy(), act, axis=0)
            weight = np.take(vbg.attribute("weight").numpy(), act, axis=0)
        except MemoryError:
            why = f"the computer ran out of memory for a {est / 2**20:,.0f} MB copy"
    if why is not None:
        if on_skip is not None:
            on_skip(why)
        return None
    thr = float(model._weight(None))  # the model's own threshold rule (capped below the fused frame count)
    return GridCopy(keys, tsdf, weight, float(p.voxel_mm), res, thr)


def extract_copy(c: GridCopy, o3d: Any = None, o3c: Any = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rebuild a grid from the copy and extract its mesh: ``(V (N,3) float64 mm, F (M,3) int64, N (N,3) float64)``,
    as ``MarkerlessTracker.extract_mesh(ordered=False)`` / ``FramePipeline.mesh`` give it (empty when Open3D raises)."""
    if c.n == 0:
        return _empty_mesh()
    if o3d is None:
        import open3d as o3d
        import open3d.core as o3c
    vbg = o3d.t.geometry.VoxelBlockGrid(attr_names=("tsdf", "weight"), attr_dtypes=(o3c.float32, o3c.float32),
                                        attr_channels=((1), (1)), voxel_size=float(c.voxel_size),
                                        block_resolution=int(c.block_resolution), block_count=int(c.n * 1.1) + 16,
                                        device=o3c.Device(o3c.Device.DeviceType.CPU, 0))
    buf, _ = vbg.hashmap().activate(o3c.Tensor(np.ascontiguousarray(c.keys, dtype=np.int32)))
    buf = buf.numpy().astype(np.int64)
    vbg.attribute("tsdf").numpy()[buf] = c.tsdf
    vbg.attribute("weight").numpy()[buf] = c.weight
    try:
        mesh = vbg.extract_triangle_mesh(weight_threshold=float(c.weight_threshold))
    except RuntimeError:  # Open3D raises instead of returning an empty mesh (as FramePipeline.mesh)
        return _empty_mesh()
    V = mesh.vertex.positions.numpy().astype(np.float64)
    if len(V) == 0:
        return _empty_mesh()
    return V, mesh.triangle.indices.numpy().astype(np.int64), mesh.vertex.normals.numpy().astype(np.float64)


def _views(buf: Any, n: int, res: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    vox = res ** 3
    k = np.ndarray((n, 3), np.int32, buf, 0)
    t = np.ndarray((n, res, res, res, 1), np.float32, buf, 12 * n)
    w = np.ndarray((n, res, res, res, 1), np.float32, buf, 12 * n + 4 * vox * n)
    return k, t, w


def _lower_priority() -> None:
    """This process below the normal priority (Windows: below normal; elsewhere nice 5)."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32")
            k32.GetCurrentProcess.restype = wintypes.HANDLE  # a 64-bit handle: an int would be cut to 32 bits
            k32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            k32.SetPriorityClass.restype = wintypes.BOOL
            k32.SetPriorityClass(k32.GetCurrentProcess(), _BELOW_NORMAL_PRIORITY_CLASS)
        elif hasattr(os, "nice"):
            os.nice(5)
    except Exception:  # noqa: BLE001 - a worker at the normal priority still works
        pass


def _child(conn: Any, low_priority: bool = True, threads: int = 0) -> None:
    """The worker process: rebuild and extract each copy it is sent; ends when the pipe closes or None comes.
    ``threads`` > 0: Open3D's thread limit in this process (0: Open3D's own choice)."""
    if low_priority:
        _lower_priority()
    import open3d as o3d
    import open3d.core as o3c

    if threads > 0 and hasattr(o3d.utility, "set_max_threads"):
        o3d.utility.set_max_threads(int(threads))
    conn.send(("ready", os.getpid()))
    shm: shared_memory.SharedMemory | None = None
    try:
        while True:
            try:
                msg = conn.recv()
            except (EOFError, OSError):  # the app went away
                break
            if msg is None:
                break
            kind = msg[0]
            if kind == "sleep":  # tests: a worker that is slow to answer
                time.sleep(float(msg[1]))
                continue
            _, name, n, res, voxel, thr = msg
            try:
                if shm is None or shm.name != name:
                    if shm is not None:
                        shm.close()
                    shm = shared_memory.SharedMemory(name=name)
                k, t, w = _views(shm.buf, n, res)
                try:
                    V, F, N = extract_copy(GridCopy(k, t, w, voxel, res, thr), o3d, o3c)
                finally:
                    del k, t, w
                conn.send(("mesh", V, F, N))
            except (EOFError, OSError):
                break
            except Exception as e:  # noqa: BLE001 - told to the app, which extracts in place from then on
                try:
                    conn.send(("error", repr(e)))
                except (EOFError, OSError):
                    break
    finally:
        if shm is not None:
            shm.close()


class MeshWorker:
    """One worker process for a scan's live mesh snapshots (module docstring). :meth:`extract` is called by one thread
    (the session's mesh thread); :meth:`close` from any."""

    def __init__(self, start_timeout: float = START_TIMEOUT_S, low_priority: bool = True, threads: int = 0) -> None:
        self._lock = threading.Lock()  # the shared memory and the pipe's sending end
        self._ready = threading.Event()
        self._closed = False
        self._busy = False  # an extraction is in flight (close() then terminates at once)
        self.failed: str | None = None  # why it is not usable (once said in the log)
        self.pid: int | None = None
        self._proc: Any = None
        self._conn: Any = None
        self._shm: shared_memory.SharedMemory | None = None
        self.n_extracted = 0
        self.last_s = 0.0  # the last extraction's round trip (s)
        self._skip_said = False
        self.skipped: str | None = None  # why a copy was left out (said once), for live_stats
        self._child_args = (bool(low_priority), int(threads))
        self._starter = threading.Thread(target=self._start, args=(float(start_timeout),), name="ohs-mesh-worker-start",
                                         daemon=True)
        self._starter.start()

    # ------------------------------------------------------------------ state
    @property
    def ready(self) -> bool:
        """Started and usable (not failed, not closed)."""
        return self._ready.is_set() and self.failed is None and not self._closed

    def wait_ready(self, timeout: float) -> bool:
        self._ready.wait(timeout)
        return self.ready

    def _fail(self, why: str) -> None:
        if self.failed is None and not self._closed:
            self.failed = why
            log.warning("live mesh worker: %s; the live mesh is made in the app's own process from now on", why)
        self._kill()

    def _start(self, timeout: float) -> None:
        try:
            ctx = mp.get_context("spawn")
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=_child, args=(child, *self._child_args), name="ohs-mesh-worker", daemon=True)
            proc.start()
            child.close()  # this side's copy of the child's end: the child sees EOF when the app goes away
            with self._lock:
                self._proc, self._conn = proc, parent
                if self._closed:
                    self._kill_locked()
                    return
            if not parent.poll(timeout):
                self._fail(f"it did not start within {timeout:.0f} s")
                return
            kind, pid = parent.recv()
            self.pid = int(pid)
            self._ready.set()
            log.info("live mesh worker started (process %d)", self.pid)
        except Exception as e:  # noqa: BLE001 - the session extracts in place instead
            self._fail(f"it could not start ({e!r})")
        finally:
            self._ready.set()

    # ------------------------------------------------------------------ work
    def copy(self, model: Any) -> GridCopy | None:
        """:func:`copy_grid` (the processing thread); a copy left out for its size or the free memory is said once."""
        return copy_grid(model, self._skip)

    def _skip(self, why: str) -> None:
        if not self._skip_said:
            self._skip_said = True
            self.skipped = why
            log.warning("live mesh worker: %s; such snapshots are made in the app's own process", why)

    def extract(self, c: GridCopy, timeout: float) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """The mesh of ``c`` made in the worker (the mesh thread), or None (not ready, failed, closed, or no answer
        within ``timeout`` or ``ROUND_TRIP_FACTOR`` times the last round trip, at most ``MAX_ANSWER_WAIT_S``: then the
        worker is killed and said once).
        """
        if c.n == 0:
            return _empty_mesh()
        if not self.ready:
            return None
        limit = min(max(float(timeout), ROUND_TRIP_FACTOR * self.last_s), MAX_ANSWER_WAIT_S)
        self._busy = True
        t0 = time.perf_counter()
        try:
            with self._lock:
                if self._closed:
                    return None
                need = c.nbytes
                if self._shm is None or self._shm.size < need:
                    old, self._shm = self._shm, None
                    if old is not None:  # the worker opens the new one by its name (and closes the old)
                        _close_shm(old)
                    self._shm = shared_memory.SharedMemory(create=True, size=int(need * 1.25) + 4096)
                k, t, w = _views(self._shm.buf, c.n, c.block_resolution)
                try:
                    np.copyto(k, c.keys)
                    np.copyto(t, c.tsdf)
                    np.copyto(w, c.weight)
                finally:
                    del k, t, w
                self._conn.send(("extract", self._shm.name, c.n, c.block_resolution, c.voxel_size, c.weight_threshold))
            conn = self._conn
            if not conn.poll(limit):
                self._fail(f"it did not answer within {limit:.0f} s")
                return None
            msg = conn.recv()
        except MemoryError:
            self._fail(f"there was not enough memory for its {c.nbytes / 2**20:,.0f} MB buffer")
            return None
        except (EOFError, OSError, ValueError) as e:
            if not self._closed:
                self._fail(f"it stopped ({e!r})")
            return None
        finally:
            self._busy = False
        if msg[0] != "mesh":
            self._fail(f"it failed: {msg[1] if len(msg) > 1 else msg}")
            return None
        self.n_extracted += 1
        self.last_s = time.perf_counter() - t0
        return msg[1], msg[2], msg[3]

    def send_sleep(self, seconds: float) -> None:
        """Tests: keep the worker busy ``seconds`` (a slow worker)."""
        with self._lock:
            if self._conn is not None and not self._closed:
                self._conn.send(("sleep", float(seconds)))

    # ------------------------------------------------------------------ stop
    def close(self, timeout: float = 3.0) -> None:
        """Stop the worker and free the shared memory. Idempotent. An idle worker is asked to end (then terminated);
        one that is extracting or still starting is terminated at once (Stop must not wait for it: the mesh thread's
        wait then ends at once, and as the worker was closed nothing is said)."""
        self._closed = True
        proc, conn = self._proc, self._conn
        if conn is not None and self.pid is not None and not self._busy:
            try:
                with self._lock:
                    conn.send(None)
            except (EOFError, OSError, ValueError):
                pass
            if proc is not None:
                proc.join(timeout)
        self._kill()
        self._starter.join(timeout)

    def _kill(self) -> None:
        with self._lock:
            self._kill_locked()

    def _kill_locked(self) -> None:
        proc = self._proc
        if proc is not None and proc.is_alive():
            proc.terminate()
            proc.join(3.0)
            if proc.is_alive():
                proc.kill()
                proc.join(3.0)
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError:
                pass
        if self._shm is not None:
            _close_shm(self._shm)
            self._shm = None

    def alive(self) -> bool:
        p = self._proc
        return bool(p is not None and p.is_alive())


def _close_shm(shm: shared_memory.SharedMemory) -> None:
    try:
        shm.close()
    except Exception:  # noqa: BLE001
        pass
    try:
        shm.unlink()
    except Exception:  # noqa: BLE001 - Windows frees it with its last handle
        pass
