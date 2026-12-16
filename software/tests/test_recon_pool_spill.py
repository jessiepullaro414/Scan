"""A mesh model larger than the graphics card's share moves its coldest bricks to the computer's memory (X4r-14).

A 192 s real scan needed 172,127 bricks (32 KiB each with every channel); the NVIDIA laptop's limit (half of its 8 GB)
holds 131,056, so the surface first seen after that was left out, with a warning. Now the card holds at most
``resident_bricks`` (by default that same half of its memory) and, when that is full, the bricks the longest untouched
wait in the computer's memory, exactly as they are, and come back when a frame reaches them again. Nothing is left
out and nothing changes: every voxel gets the same observations in the same arithmetic, so the model and its mesh are
the ones a model without the limit makes. A scan that fits is not touched at all. An explicit ``max_bricks`` is still
a limit on the whole model (tests/test_recon_pool_full.py).
"""
from __future__ import annotations

import numpy as np
import pytest

from ohs import compute
from ohs.track.recon_tsdf import NVOX, ConfidenceTsdf, _encode
from test_track_recon_tsdf import H, K, W, plane_depth, poses

BACKENDS = ["cpu", "gpu"]


@pytest.fixture(autouse=True)
def _no_memory_budget(monkeypatch):
    """The computer's free memory is not asked (as where it is not known), unless a test sets it."""
    import ohs.track.recon_tsdf as rt  # noqa: PLC0415

    monkeypatch.setattr(rt, "available_bytes", lambda: None)


def _model(backend: str, **kw) -> ConfidenceTsdf:
    """A model with every channel (the band behind the surface and the opposite sides on, as a markerless scan)."""
    if backend == "gpu" and compute.get_device() is None:
        pytest.skip(f"no GPU: {compute.status()}")
    return ConfidenceTsdf(K, (W, H), voxel_mm=2.0, trunc_mm=8.0, depth_min_mm=150.0, depth_max_mm=450.0,
                          backend=backend, back_mm=4.0, opposite_mm=2.0, initial_bricks=64, **kw)


def _small(backend: str, resident: int) -> ConfidenceTsdf:
    try:
        return _model(backend, resident_bricks=resident)
    except TypeError:  # a model with one limit only (before X4r-14): the card's limit is the whole model's
        return _model(backend, max_bricks=resident)


def _frames() -> list:
    """Along the ground and back over it, and once more out: the bricks of the start go cold, then are reached again."""
    rng = np.random.default_rng(14)
    xs = [40.0 * k for k in range(11)]
    path = xs + xs[::-1] + xs
    Ts = [poses(2, x)[1] for x in path]
    return [(plane_depth(T, 0.3, rng), rng.uniform(0.2, 1.5, (H, W)).astype(np.float32), T) for T in Ts]


def _fuse(m: ConfidenceTsdf, frames) -> None:
    for d, s, T in frames:
        m.integrate(d, s, T)


def _by_key(m: ConfidenceTsdf) -> tuple[np.ndarray, dict]:
    keys, ch = m.download()
    o = np.argsort(_encode(keys), kind="stable")
    return keys[o], {c: a[o] for c, a in ch.items()}


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_model_past_the_cards_share_loses_nothing_and_is_the_same_model(backend):
    fr = _frames()
    ref = _model(backend)
    _fuse(ref, fr)
    total = ref.n_bricks
    one = max(len(ref._frame_bricks(d, T)) for d, _, T in fr)  # the most one frame needs at once
    resident = one + 300
    assert resident < total * 0.8, (one, total)  # the card's share holds a good deal less than the model
    small = _small(backend, resident)
    _fuse(small, fr)
    st = small.capacity_status()
    assert st["full"] is False and st["bricks_refused"] == 0 and st["first_refused_call"] is None, st
    assert st["bricks"] == total  # all of the model, on the card and in memory
    assert small.n_bricks <= resident and small.capacity <= resident
    assert st["on_host"] > 0 and st["on_host"] + small.n_bricks == total
    assert st["brought_back"] > 0  # the way back reached bricks that had gone to memory
    # the same bricks with the same bytes in every channel
    (ka, ca), (kb, cb) = _by_key(small), _by_key(ref)
    assert np.array_equal(ka, kb)
    assert set(ca) == set(cb)
    for c in ca:
        assert ca[c].tobytes() == cb[c].tobytes(), c
    # and the same mesh, byte for byte
    pytest.importorskip("open3d")
    Va, Fa, Na, Sa, La = small.extract_mesh(with_sigma=True, with_looks=True)
    Vb, Fb, Nb, Sb, Lb = ref.extract_mesh(with_sigma=True, with_looks=True)
    assert len(Fa) > 1000
    for a, b in ((Va, Vb), (Fa, Fb), (Na, Nb), (Sa, Sb), (La, Lb)):
        assert a.shape == b.shape and a.tobytes() == b.tobytes()
    small.close()
    ref.close()


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_scan_that_fits_is_untouched(backend):
    """With room to spare the model is the one it always was: the same bricks in the same slots."""
    fr = _frames()[:6]
    a, b = _model(backend), _small(backend, 10 ** 6)
    _fuse(a, fr)
    _fuse(b, fr)
    assert a.n_bricks == b.n_bricks and np.array_equal(a._keys[: a.n_bricks], b._keys[: b.n_bricks])
    (ka, ca), (kb, cb) = a.download(), b.download()
    assert np.array_equal(ka, kb)
    for c in ca:
        assert ca[c].tobytes() == cb[c].tobytes(), c
    st = b.capacity_status()
    assert st["full"] is False and st["on_host"] == 0 and st["brought_back"] == 0
    a.close()
    b.close()


def test_a_reset_forgets_the_bricks_in_memory():
    fr = _frames()
    one = max(len(_model("cpu")._frame_bricks(d, T)) for d, _, T in fr)
    m = _small("cpu", one + 300)
    _fuse(m, fr)
    assert m.capacity_status()["on_host"] > 0
    m.reset()
    st = m.capacity_status()
    assert st["on_host"] == 0 and st["bricks"] == 0 and st["brought_back"] == 0
    keys, ch = m.download()
    assert len(keys) == 0 and all(len(a) == 0 for a in ch.values())


def test_the_cards_share_is_what_the_limit_was():
    """On the graphics card the share it holds is today's limit (half its memory); the whole model may be larger."""
    dev = compute.get_device()
    if dev is None:
        pytest.skip(f"no GPU: {compute.status()}")
    m = _model("gpu")
    per = NVOX * 4 * (len(m._channels) + 1)
    by_mem = int(dev.mem_mb * 2 ** 20 * 0.5 // per)
    by_alloc = int(dev.max_alloc_mb * 2 ** 20 // (NVOX * 4))
    assert m.resident_max == max(64, min(by_alloc, by_mem))
    assert m.max_bricks >= m.resident_max
    m.close()


# --------------------------------------------------------------------------- review mends (X4r-14, second round)
import copy  # noqa: E402
import logging  # noqa: E402
import tracemalloc  # noqa: E402

import ohs.track.recon_tsdf as RT  # noqa: E402


class _Buf:
    def __init__(self, size):
        self.a = np.zeros(int(size), dtype=np.uint8)
        self.size = int(size)

    def release(self):
        self.a = None


class _Queue:
    def __init__(self):
        self.commands = 0

    def finish(self):
        pass

    def flush(self):
        pass


class _FakeCL:
    """Enough of pyopencl for the pool's storage on the processor: buffers are numpy bytes, every queued command is
    counted, and the copy kernel runs as its numpy twin (:func:`ohs.track.recon_tsdf.copy_slots_numpy`)."""

    class mem_flags:
        READ_WRITE = READ_ONLY = WRITE_ONLY = 0

    class Error(Exception):
        pass

    class status_code:
        pass

    MemoryError = MemoryError

    def __init__(self, q):
        self.q = q

    def Buffer(self, ctx, flags, size):
        return _Buf(size)

    def enqueue_copy(self, queue, dst, src, byte_count=None, src_offset=0, dst_offset=0, is_blocking=True):
        queue.commands += 1
        if isinstance(src, _Buf) and isinstance(dst, _Buf):
            dst.a[dst_offset:dst_offset + byte_count] = src.a[src_offset:src_offset + byte_count]
        elif isinstance(src, _Buf):
            v = dst.reshape(-1).view(np.uint8)
            v[:] = src.a[src_offset:src_offset + v.size]
        else:
            v = np.ascontiguousarray(src).reshape(-1).view(np.uint8)
            dst.a[dst_offset:dst_offset + v.size] = v
        return None

    def enqueue_fill_buffer(self, queue, buf, pattern, offset, size):
        queue.commands += 1
        buf.a[offset:offset + size].view(np.uint32)[:] = np.uint32(pattern)
        return None


class _CopyKernel:
    """``recon_copy_slots`` as its numpy twin, counted."""

    def __call__(self, queue, gs, ls, *args, global_offset=None):
        queue.commands += 1
        dst, src, dsl, ssl, dseq, sseq, dbase, sbase, n = args
        d = np.arange(n) + dbase if dseq else dsl.a.view(np.int32)[:n]
        s = np.arange(n) + sbase if sseq else ssl.a.view(np.int32)[:n]
        RT.copy_slots_numpy(dst.a.view(np.uint32), src.a.view(np.uint32), d, s)
        return None


def _on_fake_card(m: ConfidenceTsdf) -> ConfidenceTsdf:
    """A copy of CPU model ``m`` whose pool lives in fake graphics-card buffers (the GPU branch of the storage)."""
    g = copy.deepcopy(m)
    q = _Queue()
    g.cl = _FakeCL(q)
    g.queue = q
    g.dev = type("Dev", (), {"ctx": None, "name": "fake"})()
    g._ckern = _CopyKernel()
    g._wg = 64
    g._cwg = 64
    g._lists = None
    g._last_ev = None
    g._stage = None
    for c, a in m._bufs.items():
        b = _Buf(a.nbytes)
        b.a[:] = a.view(np.uint8)
        g._bufs[c] = b
    return g


def _pool_bytes(m: ConfidenceTsdf, c: str) -> bytes:
    n = m.n_bricks * NVOX * 4
    b = m._bufs[c]
    return (b.a[:n] if isinstance(b, _Buf) else b.view(np.uint8)[:n]).tobytes()


def _scattered(n_frames: int = 8):
    """A CPU model with every channel, its bricks' last use alternating, so that the coldest lie one to a run."""
    m = _model("cpu", resident_bricks=10 ** 6, max_bricks=2 * 10 ** 6)
    _fuse(m, _frames()[:n_frames])
    n = m.n_bricks
    m._last = np.zeros(m.capacity, dtype=np.int64)
    m._last[:n] = np.where(np.arange(n) % 2 == 0, 0, 100)
    return m


def test_a_move_on_the_card_is_few_commands_and_the_same_bytes():
    cpu = _scattered()
    card = _on_fake_card(cpu)
    n = cpu.n_bricks
    k = n // 2 - 10
    assert k > 1000  # some thousand bricks one to a run
    protect = np.zeros(0, dtype=np.int64)
    cpu._spill(k, protect)
    card.queue.commands = 0
    card._spill(k, protect)
    assert card.queue.commands < 200, card.queue.commands
    assert card.n_bricks == cpu.n_bricks == n - k
    assert np.array_equal(card._keys[:card.n_bricks], cpu._keys[:cpu.n_bricks])
    for c in cpu._bufs:
        assert _pool_bytes(card, c) == _pool_bytes(cpu, c), c
        # the freed slots are zeros again, as a new pool's
        assert not card._bufs[c].a[card.n_bricks * NVOX * 4:n * NVOX * 4].any(), c
    (ka, ca), (kb, cb) = _by_key(card), _by_key(cpu)
    assert np.array_equal(ka, kb)
    for c in ca:
        assert ca[c].tobytes() == cb[c].tobytes(), c


def test_the_commands_of_a_move_at_the_laptops_share_are_few():
    """The count for the laptop's share (131,056 bricks: an eighth moved, as scattered as the real scan's)."""
    m = _model("cpu", resident_bricks=10 ** 6, max_bricks=2 * 10 ** 6)
    k = 131056 // 8
    assert RT.move_commands(k, k, len(m._channels) + 1) < 200


def test_what_waits_in_memory_is_what_is_said():
    """``host_mb`` is what the computer's memory really holds for the bricks there, and that stays near what they need
    when bricks come and go (no block kept whole for one brick)."""
    fr = _frames()
    one = max(len(_model("cpu")._frame_bricks(d, T)) for d, _, T in fr)
    m = _small("cpu", one + 300)
    path = fr + fr[::-1] + fr  # back and forth: bricks come back from memory and go again
    _fuse(m, path)
    st = m.capacity_status()
    assert st["spills"] > 3 and st["brought_back"] > 0
    per = NVOX * 4 * (len(m._channels) + 1)
    held = m.host_bytes_held()
    assert st["host_mb"] == round(held / 2 ** 20, 1)
    assert held <= 1.6 * max(st["on_host"], 1) * per + per * int(m.resident_max * RT.SPILL_SHARE + 1)


def test_the_computers_memory_has_a_budget(monkeypatch):
    fr = _frames()
    one = max(len(_model("cpu")._frame_bricks(d, T)) for d, _, T in fr)
    ref = _small("cpu", one + 300)
    _fuse(ref, fr)
    assert ref.capacity_status()["on_host"] > 0 and not ref.pool_full
    monkeypatch.setattr(RT, "available_bytes", lambda: 1 << 30)  # 1 GiB free: under the 2 GiB margin
    m = _small("cpu", one + 300)
    _fuse(m, fr)
    st = m.capacity_status()
    assert st["full"] is True and st["no_memory"] is True and st["bricks_refused"] > 0
    assert st["on_host"] == 0  # nothing moved
    from ohs.app.process import pool_full_warning  # noqa: PLC0415

    assert "the computer had no memory left" in pool_full_warning({**st, "first_refused_frame": 3})
    monkeypatch.setattr(RT, "available_bytes", lambda: None)  # not known: no budget but the model's limit
    m2 = _small("cpu", one + 300)
    _fuse(m2, fr)
    assert not m2.pool_full and m2.capacity_status()["on_host"] > 0


def test_one_warning_at_the_first_move(caplog):
    fr = _frames()
    one = max(len(_model("cpu")._frame_bricks(d, T)) for d, _, T in fr)
    m = _small("cpu", one + 300)
    with caplog.at_level(logging.INFO, logger=RT.log.name):
        _fuse(m, fr)
    assert m.capacity_status()["spills"] > 1
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warned) == 1 and "computer's memory" in warned[0].getMessage(), [r.getMessage() for r in warned]


def test_taking_bricks_back_deletes_by_position(monkeypatch):
    """The bricks that come back leave the memory's index by the positions already found (no search over it again)."""
    fr = _frames()
    one = max(len(_model("cpu")._frame_bricks(d, T)) for d, _, T in fr)
    m = _small("cpu", one + 300)
    _fuse(m, fr[:16])
    assert m.capacity_status()["on_host"] > 0

    class _NoIsin:
        def __getattr__(self, name):
            if name == "isin":
                raise AssertionError("np.isin in _host_take")
            return getattr(np, name)

    orig = ConfidenceTsdf._host_take

    def take(self, enc):
        monkeypatch.setattr(RT, "np", _NoIsin())
        try:
            return orig(self, enc)
        finally:
            monkeypatch.setattr(RT, "np", np)

    monkeypatch.setattr(ConfidenceTsdf, "_host_take", take)
    _fuse(m, fr[16:])
    assert m.capacity_status()["brought_back"] > 0


def test_the_status_tells_one_story():
    """``bricks`` / ``mb`` / ``max_bricks`` are the whole model's (what the sentence says it holds); the card's part
    and the memory's part are said separately and add up."""
    fr = _frames()
    one = max(len(_model("cpu")._frame_bricks(d, T)) for d, _, T in fr)
    m = _small("cpu", one + 300)
    _fuse(m, fr)
    st = m.capacity_status()
    assert st["on_host"] > 0
    assert st["bricks"] == st["card_bricks"] + st["on_host"] and st["card_bricks"] == m.n_bricks
    assert st["mb"] == pytest.approx(st["card_mb"] + st["host_mb"], abs=0.11)
    assert st["card_mb"] == round(m.memory_mb, 1) and st["card_max_bricks"] == m.resident_max
    assert st["max_bricks"] == m.max_bricks >= st["bricks"]


def test_download_does_not_hold_the_model_twice():
    fr = _frames()
    one = max(len(_model("cpu")._frame_bricks(d, T)) for d, _, T in fr)
    m = _small("cpu", one + 300)
    _fuse(m, fr)
    assert m.capacity_status()["on_host"] > 0
    tracemalloc.start()
    try:
        keys, ch = m.download()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    out = keys.nbytes + sum(a.nbytes for a in ch.values())
    one_channel = len(keys) * NVOX * 4
    assert peak <= out + 2 * one_channel, (peak, out, one_channel)


# --------------------------------------------------------------------------- third round: the stage outside the share
def test_the_cards_share_is_the_old_limit():
    """Half the card's memory, as before X4r-14 (187,088 bricks on the Radeon 680M, 131,056 on 8 GB): a scan that fit
    then fits now, byte for byte; a move's stage is made at the first move, outside it."""
    for mem, alloc, ch in ((11693, 2923, 16), (8191, 2047, 16), (8191, 2047, 10), (512, 128, 16)):
        by_alloc = int(alloc * 2 ** 20 // (NVOX * 4))
        by_mem = int(mem * 2 ** 20 * 0.5 // (NVOX * 4 * ch))
        assert RT.card_share_bricks(mem, alloc, ch, 64) == max(64, min(by_alloc, by_mem))
    assert RT.card_share_bricks(11693, 2923, 16, 4096) == 187088
    assert RT.card_share_bricks(8191, 2047, 16, 4096) == 131056


def _at_the_share(fail_stage: bool = False) -> ConfidenceTsdf:
    cpu = _model("cpu", resident_bricks=10 ** 6, max_bricks=2 * 10 ** 6)
    _fuse(cpu, _frames()[:4])
    g = _on_fake_card(cpu)
    g.resident_max = g.capacity  # the pool is at its share of the card
    if fail_stage:
        made = g.cl.Buffer

        def buffer(ctx, flags, size):
            if size == RT.MOVE_PIECE_BRICKS * NVOX * 4:
                raise MemoryError("stand-in: no memory for the stage")
            return made(ctx, flags, size)

        g.cl.Buffer = buffer
    return g


def _far_keys(g: ConfidenceTsdf, n: int) -> np.ndarray:
    k0 = g._keys[: g.n_bricks].max(axis=0) + 10
    return (k0 + np.stack([np.arange(n), np.zeros(n, int), np.zeros(n, int)], 1)).astype(np.int64)


def test_no_stage_before_the_first_move():
    g = _at_the_share()
    assert g._stage is None
    room = g.capacity - g.n_bricks
    g._slots_for(_far_keys(g, room))  # fits: no move
    assert g._stage is None and g.capacity_status()["spills"] == 0
    g._slots_for(_far_keys(g, room + 50)[room:])  # past the share: the first move makes the stage
    assert g._stage is not None and g.capacity_status()["spills"] == 1


def test_a_stage_without_memory_is_a_move_without_memory():
    g = _at_the_share(fail_stage=True)
    n0 = g.n_bricks
    before = {c: _pool_bytes(g, c) for c in g._bufs}
    free0 = g._hfree.copy()
    g._slots_for(_far_keys(g, g.capacity - g.n_bricks + 50))
    st = g.capacity_status()
    assert g._host_full and st["no_memory"] is True and st["full"] is True and st["bricks_refused"] == 50
    assert st["on_host"] == 0 and g._stage is None
    assert len(g._hfree) == g._hcap >= len(free0)  # every row free again: the rows given back
    assert len(g._h_enc) == 0
    for c in g._bufs:  # the pool untouched (its old bricks; the new ones that fitted after them)
        assert _pool_bytes(g, c)[: n0 * NVOX * 4] == before[c], c


def test_the_model_on_a_card_takes_the_old_limit(monkeypatch):
    """The constructor's share on an 8 GB card (a stand-in device: nothing is made on it)."""
    dev = type("Dev", (), {"mem_mb": 8191, "max_alloc_mb": 2047, "name": "stand-in 8 GB"})()
    monkeypatch.setattr(compute, "get_device", lambda: dev)
    monkeypatch.setattr(ConfidenceTsdf, "_init_gpu", lambda self, d: setattr(self, "dev", d))
    monkeypatch.setattr(ConfidenceTsdf, "reset", lambda self: None)
    m = ConfidenceTsdf(K, (W, H), voxel_mm=1.0, trunc_mm=4.0, backend="auto", back_mm=2.0, opposite_mm=1.0,
                       initial_bricks=4096)
    assert len(m._channels) + 1 == 16 and m.resident_max == 131056 and m.max_bricks == 1 << 20
