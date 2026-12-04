"""The mesh model's pool holds less memory when it grows and when it is meshed (ENGINE_PLAN SR8).

A merge of two thin-preset scans took about 9 GB on the Radeon 680M (shared memory) for 2.4 GB of bricks: the pool
doubled (77,598 bricks in a pool of 131,072), held the old and the new pool whole while it grew, and meshing copied
every channel of every brick to the host at once, with float64 temporaries over all of them. Now:

- the pool grows by half (not double), one channel at a time: a channel's old buffer goes as soon as it is copied;
- a growth that cannot get its memory leaves the model whole at its old size, and the surface that needed the room
  is refused as a full pool refuses it (counted, warned), instead of the job failing;
- meshing copies the bricks in pieces (everything it computes is per voxel), so the model on the host is never
  whole at once.

None of it changes a model or a mesh: the same bricks, the same values, the same order. Processor path here (the
graphics card's side of the same code is in ``test_track_recon_tsdf``, ``test_gpu_launches``).
"""
from __future__ import annotations

import tracemalloc

import numpy as np
import pytest

import ohs.track.recon_tsdf as RT
from ohs.track.recon_tsdf import NVOX, ConfidenceTsdf, voxel_sigma
from test_track_recon_tsdf import H, K, W, plane_depth, poses

INITIAL = 64


def _model(cls=ConfidenceTsdf, **kw) -> ConfidenceTsdf:
    """A small CPU model with every channel (the band behind the surface and the opposite sides on)."""
    return cls(K, (W, H), voxel_mm=2.0, trunc_mm=8.0, depth_min_mm=150.0, depth_max_mm=450.0, backend="cpu",
               back_mm=4.0, opposite_mm=2.0, initial_bricks=INITIAL, **kw)


def _frames(n: int = 6, step_mm: float = 120.0) -> list:  # fresh ground every frame: the pool grows again
    rng = np.random.default_rng(7)
    return [(plane_depth(T, 0.3, rng), rng.uniform(0.2, 1.5, (H, W)).astype(np.float32), T) for T in poses(n, step_mm)]


class _Today(ConfidenceTsdf):
    """The model as it was before SR8: the pool's growth and meshing exactly as they were (CPU side)."""

    def _alloc(self, cap: int) -> None:
        n = self.n_bricks
        keys = np.zeros((cap, 3), dtype=np.int32)
        if n:
            keys[:n] = self._keys[:n]
        self._keys = keys
        new = {c: np.zeros(cap * NVOX, dtype=np.float32) for c in self._channels}
        new["luv"] = np.zeros(cap * NVOX, dtype=np.uint32)
        for c, a in self._bufs.items():
            new[c][: n * NVOX] = a[: n * NVOX]
        self._bufs = new
        self.capacity = cap

    def to_open3d(self, o3d, o3c):
        keys, ch = self.download()
        if len(keys) == 0:
            return None
        sig = voxel_sigma(ch["wsum"], ch["m2"], ch["nobs"], ch["nlook"], ch["mxc"], ch["hnear"], ch["snh2"],
                          voxel_mm=self.voxel_mm)
        vbg = o3d.t.geometry.VoxelBlockGrid(
            attr_names=("tsdf", "weight", "color"), attr_dtypes=(o3c.float32, o3c.float32, o3c.float32),
            attr_channels=((1), (1), (3)), voxel_size=self.voxel_mm, block_resolution=RT.BRICK,
            block_count=int(len(keys) + 64), device=o3c.Device("CPU:0"))
        buf, _ = vbg.hashmap().activate(o3c.Tensor(np.ascontiguousarray(keys, np.int32)))
        idx = buf.cpu().numpy().astype(np.int64)
        vbg.attribute("tsdf").numpy()[idx] = np.clip(self.fused_tsdf(ch) / np.float32(self.trunc_mm), -1.0, 1.0)[..., None]
        vbg.attribute("weight").numpy()[idx] = ch["nobs"][..., None]
        vbg.attribute("color").numpy()[idx] = np.stack([sig, ch["nlook"], ch["wsum"]], axis=-1)
        return vbg


def _fuse(m: ConfidenceTsdf, frames) -> list[int]:
    caps = []
    for d, s, T in frames:
        m.integrate(d, s, T)
        caps.append(m.capacity)
    return caps


def _same_model(a: ConfidenceTsdf, b: ConfidenceTsdf) -> None:
    (ka, ca), (kb, cb) = a.download(), b.download()
    assert len(ka) > 0 and np.array_equal(ka, kb)
    assert set(ca) == set(cb)
    for c in ca:
        assert ca[c].tobytes() == cb[c].tobytes(), c


# --------------------------------------------------------------------------- growth
def test_a_grown_pool_holds_exactly_what_todays_growth_held():
    fr = _frames()
    new, old = _model(), _model(_Today)
    caps = _fuse(new, fr)
    _fuse(old, fr)
    assert caps[-1] > INITIAL * 4  # it grew several times
    assert new.n_bricks == old.n_bricks and new.n_integrated == old.n_integrated
    _same_model(new, old)
    st_new, st_old = new.capacity_status(), old.capacity_status()
    for k in ("full", "bricks", "bricks_refused", "requests_refused", "calls_refused", "first_refused_call"):
        assert st_new[k] == st_old[k], k


def test_the_pool_grows_by_half_not_double():
    caps = _fuse(_model(), _frames())
    steps, c = {INITIAL}, INITIAL
    while c < 10 ** 7:
        c += c // 2
        steps.add(c)
    assert set(caps) <= steps, caps  # 64, 96, 144, 216, ...
    m = _model()
    _fuse(m, _frames())
    assert m.capacity < 1.5 * m.n_bricks + 1  # never more than half again what it holds


def test_growth_holds_one_old_channel_at_a_time():
    """While the pool grows, the old pool is not held whole next to the new one: one channel of it at most."""
    tracemalloc.start()  # before the pool is made, so that its release is counted too
    try:
        m = _model()
        _fuse(m, _frames(3))
        old_cap, n_ch = m.capacity, len(m._bufs)
        one_old = old_cap * NVOX * 4
        before, _ = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        m._alloc(2 * old_cap)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    grown = (2 * old_cap - old_cap) * NVOX * 4 * n_ch  # what the pool holds more after the growth
    print(f"growth {old_cap} -> {2 * old_cap} bricks: peak +{(peak - before) / 2 ** 20:.1f} MB, "
          f"the bigger pool +{grown / 2 ** 20:.1f} MB, one old channel {one_old / 2 ** 20:.2f} MB")
    assert peak - before <= grown + 2 * one_old  # today: the whole new pool next to the whole old one (+ old pool)


class _FailingNumpy:
    """``numpy`` for the model's module, whose ``zeros`` fails the ``k``-th allocation made while the pool grows (a
    growth past the first pool) with ``error``: the stand-in for a graphics card or a PC that is out of memory. The
    allocations of a growth, in order: the keys, then one per channel (15 float channels here, then ``luv``)."""

    def __init__(self, k: int, error: type[BaseException] = MemoryError):
        self.k, self.error, self.count, self.growing = k, error, 0, False

    def __getattr__(self, name):
        return getattr(np, name)

    def zeros(self, shape, *a, **kw):
        if self.growing:
            self.count += 1
            if self.count == self.k:
                raise self.error("stand-in: out of memory")
        return np.zeros(shape, *a, **kw)


def _spy(fake: _FailingNumpy) -> type[ConfidenceTsdf]:
    class Spy(ConfidenceTsdf):
        def _alloc(self, cap):
            fake.growing = self.capacity > 0  # not the first pool (made by the constructor and reset)
            try:
                super()._alloc(cap)
            finally:
                fake.growing = False

    return Spy


def _held_mb(m: ConfidenceTsdf) -> float:
    return sum(a.nbytes for a in m._bufs.values()) / 2 ** 20


def _same_state(m: ConfidenceTsdf, ref: ConfidenceTsdf) -> None:
    """The pool's bookkeeping: bricks, their keys, and the search index."""
    assert m.n_bricks == ref.n_bricks and m.capacity == ref.capacity
    assert np.array_equal(m._keys[: m.n_bricks], ref._keys[: ref.n_bricks])
    assert np.array_equal(m._enc_sorted, ref._enc_sorted) and np.array_equal(m._slot_sorted, ref._slot_sorted)


@pytest.mark.parametrize("k", [1, 2, 4, 17])  # the keys, the first channel, one part way, the last (luv)
def test_a_growth_without_memory_leaves_the_model_whole_and_refuses_as_a_full_pool(monkeypatch, k):
    fake = _FailingNumpy(k)
    fr = _frames()
    monkeypatch.setattr(RT, "np", fake)
    m = _model(_spy(fake))
    _fuse(m, fr)  # no exception: the job goes on with what fits
    monkeypatch.setattr(RT, "np", np)
    assert fake.count >= k
    ref = _model(max_bricks=INITIAL)  # a pool that may not grow past where the growth failed
    _fuse(ref, fr)
    assert m.capacity == INITIAL and m.n_bricks == ref.n_bricks == INITIAL
    _same_state(m, ref)
    _same_model(m, ref)
    st, sr = m.capacity_status(), ref.capacity_status()
    assert st["full"] is True and m.pool_full
    for key in ("bricks", "bricks_refused", "requests_refused", "calls_refused", "first_refused_call"):
        assert st[key] == sr[key], key
    # what it says it holds is what it holds (channels copied before the failure are larger than the pool)
    assert m.memory_mb == pytest.approx(_held_mb(m)) and st["mb"] == round(_held_mb(m), 1)
    if k <= 2:
        assert st["mb"] == sr["mb"]
    else:
        assert st["mb"] > sr["mb"]
    # it says why: no memory to grow, not the limit
    assert st["no_memory"] is True and sr["no_memory"] is False
    # a new scan in the same model may grow again
    m.reset()
    assert m.capacity_status()["no_memory"] is False
    _fuse(m, fr[:2])
    assert m.capacity > INITIAL and not m.pool_full
    assert m.memory_mb == pytest.approx(_held_mb(m))


def test_another_error_while_growing_is_raised_and_changes_nothing(monkeypatch):
    fake = _FailingNumpy(4, error=ValueError)
    d, s, T = _frames(1)[0]
    monkeypatch.setattr(RT, "np", fake)
    m = _model(_spy(fake))
    with pytest.raises(ValueError, match="stand-in"):
        m.integrate(d, s, T)
    monkeypatch.setattr(RT, "np", np)
    assert m.n_bricks == 0 and m.capacity == INITIAL and len(m._enc_sorted) == 0 and len(m._slot_sorted) == 0
    assert not m.pool_full and m.capacity_status()["no_memory"] is False


def test_which_errors_say_out_of_memory():
    from types import SimpleNamespace

    class Err(Exception):
        def __init__(self, code):
            super().__init__(code)
            self.code = code

    class MemErr(Err):
        pass

    codes = SimpleNamespace(MEM_OBJECT_ALLOCATION_FAILURE=-4, OUT_OF_RESOURCES=-5, OUT_OF_HOST_MEMORY=-6)
    cl = SimpleNamespace(Error=Err, MemoryError=MemErr, status_code=codes)
    for e in (MemoryError(), Err(-4), Err(-5), Err(-6), MemErr(-4)):
        assert RT._is_out_of_memory(e, cl), e
        assert RT._is_out_of_memory(e, None) is isinstance(e, MemoryError)
    for e in (Err(-30), Err(-36), ValueError("x"), RuntimeError("x")):
        assert not RT._is_out_of_memory(e, cl), e
    cl_real = pytest.importorskip("pyopencl")
    for name in ("MEM_OBJECT_ALLOCATION_FAILURE", "OUT_OF_RESOURCES", "OUT_OF_HOST_MEMORY"):
        assert hasattr(cl_real.status_code, name)
    assert issubclass(cl_real.MemoryError, cl_real.Error)


def test_the_warning_says_when_memory_not_the_limit_stopped_the_pool():
    from ohs.app.process import pool_full_warning

    cap = {"full": True, "bricks": 1000, "mb": 31.3, "max_bricks": 1000, "max_mb": 31.3, "bricks_refused": 40,
           "requests_refused": 50, "calls_refused": 3, "first_refused_call": 2, "voxel_mm": 0.5,
           "first_refused_frame": 7}
    limit = pool_full_warning({**cap, "no_memory": False})
    assert limit == pool_full_warning(cap)  # an older report without the field: as before
    assert limit == ("The mesh model ran out of room after frame 7: surface seen after that was not added (40 of 1,040 "
                     "blocks of surface left out; the model holds 1,000 blocks, 31 MB). The mesh is incomplete there. "
                     "Scan a smaller area at a time, or make the mesh at a coarser mesh detail.")
    mem = pool_full_warning({**cap, "no_memory": True})
    assert mem.startswith("The mesh model ran out of room after frame 7")  # the page tells it by these words
    assert "memory" in mem and mem != limit


# --------------------------------------------------------------------------- meshing
def _mesh(m):
    return m.extract_mesh(with_sigma=True, with_looks=True)


def _same_mesh(a, b) -> None:
    assert len(a[0]) > 100
    for x, y in zip(a, b):
        assert x.dtype == y.dtype and x.shape == y.shape and x.tobytes() == y.tobytes()


def test_meshing_in_pieces_makes_todays_mesh(monkeypatch):
    pytest.importorskip("open3d")
    fr = _frames()
    new, old = _model(), _model(_Today)
    _fuse(new, fr)
    _fuse(old, fr)
    want = _mesh(old)
    _same_mesh(_mesh(new), want)
    for piece in (7, 64):  # pieces that do not divide the bricks
        monkeypatch.setattr(RT, "MESH_PIECE_BRICKS", piece, raising=False)
        _same_mesh(_mesh(new), want)
    _same_mesh(_mesh(new), _mesh(new))  # a second extraction from the same model
    _same_model(new, old)  # the model itself is untouched by meshing
    # points come in Open3D's own order, which changes from call to call: compared as sorted rows
    P0, P1 = (np.column_stack(m.extract_points(with_sigma=True)) for m in (new, old))
    assert len(P0) > 100
    assert np.array_equal(P0[np.lexsort(P0.T[::-1])], P1[np.lexsort(P1.T[::-1])])


def test_meshing_never_holds_the_whole_model_on_the_host(monkeypatch):
    o3d = pytest.importorskip("open3d")
    import open3d.core as o3c

    m = _model()
    _fuse(m, _frames())
    whole = m.n_bricks * NVOX * 4 * len(m._bufs)  # every channel of every brick, once
    monkeypatch.setattr(RT, "MESH_PIECE_BRICKS", 64, raising=False)
    tracemalloc.start()
    try:
        before, _ = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        vbg = m.to_open3d(o3d, o3c)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert vbg is not None
    print(f"meshing {m.n_bricks} bricks: host peak +{(peak - before) / 2 ** 20:.1f} MB (numpy), "
          f"the whole model {whole / 2 ** 20:.1f} MB")
    assert peak - before < 0.35 * whole  # today: the whole model, then float64 temporaries over all of it
