"""The tracker's processor side in ``ohs_native`` (``software/native/src/track.rs``) against the Python code it stands
in for: the same numbers, bit for bit (``np.array_equal``), on synthetic maps and on inputs kept from a real run.

The real inputs are ``.npz`` files from ``D:/OpenHandScan-work/scratch/a4/cap`` (or the folder named by the
environment variable ``OHS_A4_CAPTURE``); those tests skip where they are absent. Skipped altogether where the module
is not built.

Where the Python code is a closure (``_icp``'s ``associate``) or lives in a file this step does not edit
(``markerless.py``), the reference here is a copy of its lines, kept in step by hand; the other references call the
engine's own function."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import ohs.app.pipeline as pl
import ohs.vision.laser as L
from ohs.track.markerless import MarkerlessTracker, _pixel_rays

native = pytest.importorskip("ohs_native")
if not hasattr(native, "associate"):
    pytest.skip("this build of ohs_native has no tracker functions", allow_module_level=True)

CAP = Path(os.environ.get("OHS_A4_CAPTURE", "D:/OpenHandScan-work/scratch/a4/cap"))

def _same(a: np.ndarray, b: np.ndarray) -> None:
    assert a.dtype == b.dtype and a.shape == b.shape, (a.dtype, b.dtype, a.shape, b.shape)
    assert np.array_equal(a, b, equal_nan=True)
    assert np.array_equal(np.signbit(a), np.signbit(b))  # -0.0 against 0.0 too

def _depth(seed: int, h: int = 120, w: int = 160) -> np.ndarray:
    """A tilted plane with a step, holes, NaN, inf, negative and far values."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    d = 300.0 + 0.4 * xx + 0.25 * yy + rng.normal(0, 0.05, (h, w))
    d[:, w // 2:] += 40.0
    d = d.astype(np.float32)
    for val, k in ((0.0, 300), (np.nan, 30), (np.inf, 10), (-5.0, 20), (1e7, 20), (-0.0, 10)):
        d[rng.integers(0, h, k), rng.integers(0, w, k)] = val
    d[10:20, 30:60] = 0.0
    return d

# ------------------------------------------------------------------------------------------------ with_raw_depth
def _with_raw_both(monkeypatch: pytest.MonkeyPatch, f: np.ndarray, r: np.ndarray):
    monkeypatch.setattr(L, "_NATIVE", False)
    ref = pl.with_raw_depth(f, r)
    monkeypatch.setattr(L, "_NATIVE", native)
    return ref, pl.with_raw_depth(f, r)

@pytest.mark.parametrize("seed", range(5))
def test_with_raw_depth_synthetic(monkeypatch: pytest.MonkeyPatch, seed: int) -> None:
    f, r = _depth(seed), _depth(seed + 100)
    f[f > 330] = 0.0
    ref, got = _with_raw_both(monkeypatch, f, r)
    assert (f <= 0).any() and not np.array_equal(ref, f)  # the comparison is of something
    _same(ref, got)

def test_with_raw_depth_nothing_to_fill(monkeypatch: pytest.MonkeyPatch) -> None:
    f = np.full((40, 50), 300.0, np.float32)
    r = np.zeros((40, 50), np.float32)
    ref, got = _with_raw_both(monkeypatch, f, r)
    _same(ref, got)
    r[:] = np.nan
    f[3, 3] = -1.0
    ref, got = _with_raw_both(monkeypatch, f, r)
    _same(ref, got)

def test_with_raw_depth_other_types_stay_in_python(monkeypatch: pytest.MonkeyPatch) -> None:
    f = _depth(1).astype(np.float64)
    r = _depth(2)
    ref, got = _with_raw_both(monkeypatch, f, r)
    _same(ref, got)
    ref, got = _with_raw_both(monkeypatch, _depth(1)[:, ::2], _depth(2)[:, ::2])  # not contiguous
    _same(ref, got)

@pytest.mark.skipif(not (CAP / "raw_90.npz").exists(), reason="no captured inputs")
@pytest.mark.parametrize("name", ["raw_30", "raw_90", "raw_150"])
def test_with_raw_depth_real(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    z = np.load(CAP / f"{name}.npz")
    ref, got = _with_raw_both(monkeypatch, z["filtered"], z["raw"])
    assert not np.array_equal(ref, z["filtered"])
    _same(ref, got)

# ------------------------------------------------------------------------------------------------ _clean_depth
def _tracker_stub(h: int, w: int, lo: float, hi: float, strides=(8, 4), fx: float = 900.0) -> SimpleNamespace:
    K = np.array([[fx, 0.0, w / 2 - 0.5], [0.0, fx * 1.001, h / 2 - 0.5], [0.0, 0.0, 1.0]])
    vs, us = np.mgrid[0:h, 0:w]
    levels = []
    for s in strides:
        o = s // 2
        uu, vv = us[o::s, o::s], vs[o::s, o::s]
        y = (vv - K[1, 2]) / K[1, 1]
        x = (uu - K[0, 2] - K[0, 1] * y) / K[0, 0]
        levels.append((o, s, np.stack([x, y, np.ones_like(x)], axis=-1)))
    return SimpleNamespace(K=K, image_size=(w, h), params=SimpleNamespace(depth_min_mm=lo, depth_max_mm=hi),
                           _src_levels=levels)

def _clean_native(st: SimpleNamespace, d: np.ndarray) -> np.ndarray:
    """What ``_clean_depth`` becomes with the module: the same lines, the masking compiled."""
    d = np.asarray(d, dtype=np.float32)
    out = native.clean_depth(d, np.float32(st.params.depth_min_mm), np.float32(st.params.depth_max_mm))
    return d if out is None else out

@pytest.mark.parametrize("lo,hi", [(50.0, 1200.0), (100.3, 399.7), (0.1, 1e9)])
@pytest.mark.parametrize("seed", range(3))
def test_clean_depth_synthetic(seed: int, lo: float, hi: float) -> None:
    d = _depth(seed)
    st = _tracker_stub(*d.shape, lo, hi)
    ref = MarkerlessTracker._clean_depth(st, d)
    assert not np.array_equal(ref, d)
    _same(ref, _clean_native(st, d))

def test_clean_depth_threshold_is_float32() -> None:
    """A float32 map is compared with a Python float in float32: values next to the limit decide it."""
    lo = 100.1  # not a float32
    d = np.array([[np.float32(lo) - np.float32(1e-5), np.float32(lo), np.nextafter(np.float32(lo), np.float32(0)),
                   np.nextafter(np.float32(lo), np.float32(1e9))]], np.float32)
    st = _tracker_stub(1, 4, lo, 1000.0)
    _same(MarkerlessTracker._clean_depth(st, d), _clean_native(st, d))

@pytest.mark.skipif(not (CAP / "clean_90.npz").exists(), reason="no captured inputs")
@pytest.mark.parametrize("name", ["clean_30", "clean_90", "clean_150"])
def test_clean_depth_real(name: str) -> None:
    z = np.load(CAP / f"{name}.npz")
    d = z["depth"]
    st = _tracker_stub(*d.shape, float(z["lo"]), float(z["hi"]))
    _same(MarkerlessTracker._clean_depth(st, d), _clean_native(st, d))

# ------------------------------------------------------------------------------------------------ _source_points
def _source_native(st: SimpleNamespace, depth: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """``_source_points`` with each level's loop compiled; the sharing of equal levels as in Python."""
    out = []
    done: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
    fx = float(st.K[0, 0])
    d32 = np.ascontiguousarray(depth, dtype=np.float32)
    for o, s, rays in st._src_levels:
        if (o, s) not in done:
            done[o, s] = native.source_level(d32, o, s, np.ascontiguousarray(rays), fx)
        out.append(done[o, s])
    return out

@pytest.mark.parametrize("strides", [(8, 4), (8, 4, 4), (16, 8, 4)])
@pytest.mark.parametrize("seed", range(3))
def test_source_points_synthetic(seed: int, strides: tuple[int, ...]) -> None:
    d = MarkerlessTracker._clean_depth(_tracker_stub(120, 160, 50.0, 1200.0), _depth(seed))
    st = _tracker_stub(*d.shape, 50.0, 1200.0, strides=strides)
    ref = MarkerlessTracker._source_points(st, d)
    got = _source_native(st, d)
    assert len(ref[-1][0]) > 100
    assert len(ref) == len(got)
    for (p0, n0), (p1, n1) in zip(ref, got):
        _same(p0, p1)
        _same(n0, n1)

def test_source_points_odd_sizes() -> None:
    for h, w in ((31, 47), (9, 9), (5, 40)):
        d = np.full((h, w), 400.0, np.float32)
        d += np.linspace(0, 20, w, dtype=np.float32)[None, :]
        st = _tracker_stub(h, w, 50.0, 1200.0, strides=(2, 4))
        for (p0, n0), (p1, n1) in zip(MarkerlessTracker._source_points(st, d), _source_native(st, d)):
            _same(p0, p1)
            _same(n0, n1)

@pytest.mark.skipif(not (CAP / "src_90.npz").exists(), reason="no captured inputs")
@pytest.mark.parametrize("name", ["src_30", "src_90", "src_150"])
def test_source_points_real(name: str) -> None:
    z = np.load(CAP / f"{name}.npz")
    levels = [(int(z[f"o{i}"]), int(z[f"s{i}"]), z[f"rays{i}"]) for i in range(int(z["n"]))]
    st = SimpleNamespace(K=np.array([[float(z["fx"]), 0, 0], [0, 0, 0], [0, 0, 1.0]]), _src_levels=levels)
    ref = MarkerlessTracker._source_points(st, z["depth"])
    got = _source_native(st, z["depth"])
    assert len(ref[-1][0]) > 1000
    for (p0, n0), (p1, n1) in zip(ref, got):
        _same(p0, p1)
        _same(n0, n1)

# ------------------------------------------------------------------------------------------------ ICP step
def _associate_py(P, N, R, t, dmax, K, w, h, tvalid, at, normal_cos):
    """``MarkerlessTracker._icp``'s ``associate``, as it is in markerless.py (``view.at`` given as ``at``)."""
    Q = P @ R.T + t
    z = Q[:, 2]
    zs = np.where(z > 1e-6, z, 1.0)
    u = np.rint(K[0, 0] * Q[:, 0] / zs + K[0, 1] * Q[:, 1] / zs + K[0, 2]).astype(np.int64)
    v = np.rint(K[1, 1] * Q[:, 1] / zs + K[1, 2]).astype(np.int64)
    inside = (z > 1e-6) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
    sel = np.flatnonzero(inside)
    pix = v[sel] * w + u[sel]
    ok = tvalid[pix]
    sel, pix = sel[ok], pix[ok]
    Q = Q[sel]
    Vt, Nt = at(pix)
    diff = Q - Vt
    ok = np.einsum("ij,ij->i", diff, diff) < dmax * dmax
    ok &= np.einsum("ij,ij->i", N[sel] @ R.T, Nt) > normal_cos
    return Q[ok], Vt[ok], Nt[ok]

def _associate_native(P, N, R, t, dmax, K, w, h, tvalid, rays, maps, dense_n, normal_cos):
    """The same with the lookups and gates compiled; the matrix products stay NumPy's."""
    Q = P @ R.T + t
    kk = np.array([K[0, 0], K[0, 1], K[0, 2], K[1, 1], K[1, 2]])
    sel, Qs, Vt, Nt, near = native.associate(Q, kk, w, h, tvalid, rays, dmax, maps=maps, dense_n=dense_n)
    return native.normal_gate(Qs, Vt, Nt, near, N[sel] @ R.T, normal_cos)

def _rot(rng: np.random.Generator, deg: float) -> np.ndarray:
    a = np.radians(deg) * rng.normal(size=3)
    th = np.linalg.norm(a)
    k = a / max(th, 1e-12)
    Kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(th) * Kx + (1 - np.cos(th)) * Kx @ Kx

def _model(seed: int, h: int = 100, w: int = 140):
    """A GPU view's maps: a tilted plane and a bump, some pixels without a hit; and the source points of a
    noisy copy of it."""
    rng = np.random.default_rng(seed)
    K = np.array([[300.0, 0.2, w / 2 - 0.5], [0.0, 301.0, h / 2 - 0.5], [0.0, 0.0, 1.0]])
    rays = _pixel_rays(K, w, h)
    zz = 400.0 + 0.3 * rays[:, 0] * 400 + 30.0 * np.exp(-((rays[:, 0] ** 2 + rays[:, 1] ** 2) / 0.02))
    nrm = np.stack([rng.normal(0.0, 0.08, h * w) - 0.3, rng.normal(0.0, 0.08, h * w), -np.ones(h * w)], 1)
    nrm /= np.linalg.norm(nrm, axis=1)[:, None]
    maps = np.concatenate([zz[:, None], nrm], axis=1).astype(np.float32)
    tvalid = rng.random(h * w) > 0.15
    maps[~tvalid, :] = 0.0
    P = rays * (zz + rng.normal(0, 0.4, h * w))[:, None]
    P = P[rng.random(h * w) > 0.5]
    N = nrm[: len(P)] + rng.normal(0, 0.05, (len(P), 3))
    N /= np.linalg.norm(N, axis=1)[:, None]
    return K, w, h, rays, maps, tvalid, P, N

@pytest.mark.parametrize("dense", [False, True])
@pytest.mark.parametrize("seed", range(4))
def test_associate_synthetic(seed: int, dense: bool) -> None:
    K, w, h, rays, maps, tvalid, P, N = _model(seed)
    rng = np.random.default_rng(seed + 50)
    if dense:
        Vd = (rays * maps[:, :1].astype(np.float64)).copy()
        Nd = maps[:, 1:4].astype(np.float64).copy()
        at = lambda pix: (Vd[pix], Nd[pix])  # noqa: E731
        args = dict(rays=Vd, maps=None, dense_n=Nd)
    else:
        at = lambda pix: (rays[pix] * maps[pix][:, :1].astype(np.float64), maps[pix][:, 1:4].astype(np.float64))  # noqa: E731
        args = dict(rays=rays, maps=maps, dense_n=None)
    n_in = 0
    for deg, shift, dmax in ((0.0, 0.0, 3.0), (1.0, 2.0, 6.0), (3.0, 8.0, 20.0), (10.0, 30.0, 60.0)):
        R, t = _rot(rng, deg), rng.normal(0, shift, 3)
        ref = _associate_py(P, N, R, t, dmax, K, w, h, tvalid, at, 0.8)
        got = _associate_native(P, N, R, t, dmax, K, w, h, tvalid, normal_cos=0.8, **args)
        n_in += len(ref[0])
        for a, b in zip(ref, got):
            _same(a, b)
    assert n_in > 200

def test_associate_edges() -> None:
    """Points on the picture's border, behind the camera, on the rounding half-way marks, and not finite."""
    K, w, h, rays, maps, tvalid, P, N = _model(7)
    tvalid[:] = True
    maps[:, 0] = 400.0
    at = lambda pix: (rays[pix] * maps[pix][:, :1].astype(np.float64), maps[pix][:, 1:4].astype(np.float64))  # noqa: E731
    R, t = np.eye(3), np.zeros(3)
    z = 400.0
    u_half = np.arange(-2, w + 2) + 0.5  # half-way between two pixels, both sides of the border: round to even
    pts = [((u - K[0, 2]) / K[0, 0] * z - K[0, 1] / K[0, 0] * 0.0, 0.0, z) for u in u_half]
    pts += [(0.0, (v + 0.5 - K[1, 2]) / K[1, 1] * z, z) for v in range(-2, h + 2)]
    pts += [(1.0, 1.0, -5.0), (1.0, 1.0, 0.0), (1.0, 1.0, 1e-7), (np.nan, 1.0, z), (1.0, np.nan, z), (1.0, 1.0, np.nan),
            (np.inf, 1.0, z), (1.0, -np.inf, z), (1e300, 1.0, z), (1.0, 1.0, 1e-300)]
    P2 = np.array(pts, dtype=np.float64)
    N2 = np.tile([0.0, 0.0, -1.0], (len(P2), 1))
    ref = _associate_py(P2, N2, R, t, 1e9, K, w, h, tvalid, at, -2.0)
    got = _associate_native(P2, N2, R, t, 1e9, K, w, h, tvalid, rays=rays, maps=maps, dense_n=None, normal_cos=-2.0)
    assert len(ref[0]) > 100
    for a, b in zip(ref, got):
        _same(a, b)

def test_associate_nothing_found() -> None:
    K, w, h, rays, maps, tvalid, P, N = _model(1)
    tvalid[:] = False
    at = lambda pix: (rays[pix] * maps[pix][:, :1].astype(np.float64), maps[pix][:, 1:4].astype(np.float64))  # noqa: E731
    ref = _associate_py(P, N, np.eye(3), np.zeros(3), 5.0, K, w, h, tvalid, at, 0.8)
    got = _associate_native(P, N, np.eye(3), np.zeros(3), 5.0, K, w, h, tvalid, rays=rays, maps=maps, dense_n=None,
                            normal_cos=0.8)
    assert len(ref[0]) == 0
    for a, b in zip(ref, got):
        _same(a, b)

@pytest.mark.skipif(not (CAP / "icp_90.npz").exists(), reason="no captured inputs")
@pytest.mark.parametrize("name", ["icp_30", "icp_90", "icp_150"])
def test_associate_real(name: str) -> None:
    z = np.load(CAP / f"{name}.npz")
    K, (w, h), tvalid = z["K"], tuple(int(x) for x in z["size"]), z["valid"]
    cos = float(z["normal_cos"])
    rng = np.random.default_rng(3)
    if "maps" in z:
        maps, rays = z["maps"], z["rays"]
        at = lambda pix: (rays[pix] * maps[pix][:, :1].astype(np.float64), maps[pix][:, 1:4].astype(np.float64))  # noqa: E731
        args = dict(rays=rays, maps=maps, dense_n=None)
    else:
        Vd, Nd = z["dense_v"], z["dense_n"]
        at = lambda pix: (Vd[pix], Nd[pix])  # noqa: E731
        args = dict(rays=Vd, maps=None, dense_n=Nd)
    n_in = 0
    for P, N, dmax in ((z["P"], z["N"], float(z["dmax"][-1])), (z["P0"], z["N0"], float(z["dmax"][0]) * 1.5)):
        for deg, shift in ((0.0, 0.0), (0.5, 1.0), (2.0, 6.0)):
            R, t = _rot(rng, deg), rng.normal(0, shift, 3)
            ref = _associate_py(P, N, R, t, dmax, K, w, h, tvalid, at, cos)
            got = _associate_native(P, N, R, t, dmax, K, w, h, tvalid, normal_cos=cos, **args)
            n_in += len(ref[0])
            for a, b in zip(ref, got):
                _same(a, b)
    assert n_in > 1000

def _rows_py(Q, Vt, Nt, huber):
    r = np.einsum("ij,ij->i", Q - Vt, Nt)
    ar = np.abs(r)
    wgt = np.where(ar <= huber, 1.0, huber / np.maximum(ar, 1e-12))
    J = np.empty((len(r), 6))
    J[:, :3] = np.cross(Q, Nt)
    J[:, 3:] = Nt
    Jw = J * wgt[:, None]
    return r, J, Jw

@pytest.mark.parametrize("n", [0, 1, 2, 7, 1000, 60001])
@pytest.mark.parametrize("huber", [0.5, 3.0, 1e9])
def test_icp_rows_synthetic(n: int, huber: float) -> None:
    rng = np.random.default_rng(n)
    Q = rng.normal(0, 200, (n, 3))
    Vt = Q + rng.normal(0, 2.0, (n, 3))
    Nt = rng.normal(size=(n, 3))
    Nt /= np.linalg.norm(Nt, axis=1)[:, None] if n else 1
    if n > 3:
        Vt[0, 0] = np.nan  # a non-finite residual takes the same branch
        Q[1, 1] = np.inf
    for a, b in zip(_rows_py(Q, Vt, Nt, huber), native.icp_rows(Q, Vt, Nt, huber)):
        _same(a, b)

@pytest.mark.skipif(not (CAP / "icp_90.npz").exists(), reason="no captured inputs")
@pytest.mark.parametrize("name", ["icp_30", "icp_90", "icp_150"])
def test_icp_rows_real(name: str) -> None:
    z = np.load(CAP / f"{name}.npz")
    K, (w, h), tvalid = z["K"], tuple(int(x) for x in z["size"]), z["valid"]
    if "maps" not in z:
        pytest.skip("a dense view")
    maps, rays = z["maps"], z["rays"]
    at = lambda pix: (rays[pix] * maps[pix][:, :1].astype(np.float64), maps[pix][:, 1:4].astype(np.float64))  # noqa: E731
    Q, Vt, Nt = _associate_py(z["P"], z["N"], np.eye(3), np.zeros(3), float(z["dmax"][-1]), K, w, h, tvalid, at,
                              float(z["normal_cos"]))
    assert len(Q) > 500
    for huber in (float(z["huber"]), max(float(z["huber"]), float(z["huber_frac"]) * float(z["dmax"][0]))):
        for a, b in zip(_rows_py(Q, Vt, Nt, huber), native.icp_rows(Q, Vt, Nt, huber)):
            _same(a, b)

# ------------------------------------------------------------------------------------------------ the kernels' order
@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 100, 4097])
def test_einsum_and_norm_order(n: int) -> None:
    """The orders ``track.rs`` rebuilds: this test says where a NumPy build or CPU would not match them."""
    rng = np.random.default_rng(n)
    a, b = rng.normal(size=(n, 3)) * 1e3, rng.normal(size=(n, 3))
    got = np.einsum("ij,ij->i", a, b)
    p = a * b
    assert np.array_equal(got, (p[:, 0] + p[:, 2]) + p[:, 1])
    assert np.array_equal(np.linalg.norm(a, axis=-1), np.sqrt((a[:, 0] ** 2 + a[:, 1] ** 2) + a[:, 2] ** 2))

# ------------------------------------------------------------------------------------------------ the tracker's methods
# The methods of MarkerlessTracker themselves, with the module on and off (``OHS_NATIVE=0``): the same objects out.
def _switch(monkeypatch: pytest.MonkeyPatch, on: bool) -> None:
    monkeypatch.setattr(L, "_NATIVE", native if on else False)

def test_methods_clean_and_source_points(monkeypatch: pytest.MonkeyPatch) -> None:
    for seed in range(3):
        d = _depth(seed)
        st = _tracker_stub(*d.shape, 50.0, 1200.0)
        _switch(monkeypatch, False)
        c0 = MarkerlessTracker._clean_depth(st, d)
        s0 = MarkerlessTracker._source_points(st, c0)
        _switch(monkeypatch, True)
        c1 = MarkerlessTracker._clean_depth(st, d)
        s1 = MarkerlessTracker._source_points(st, c1)
        _same(c0, c1)
        assert len(s0[-1][0]) > 100 and len(s0) == len(s1)
        for (p0, n0), (p1, n1) in zip(s0, s1):
            _same(p0, p1)
            _same(n0, n1)
    # a map the compiled code does not take (not contiguous, float64) is handled by Python on both sides
    d = _depth(9)
    st = _tracker_stub(*d.shape, 50.0, 1200.0)
    for on in (False, True):
        _switch(monkeypatch, on)
        out = MarkerlessTracker._source_points(st, np.asfortranarray(MarkerlessTracker._clean_depth(st, d)))
        if on:
            _switch(monkeypatch, False)
            ref = MarkerlessTracker._source_points(st, np.asfortranarray(MarkerlessTracker._clean_depth(st, d)))
            for (p0, n0), (p1, n1) in zip(ref, out):
                _same(p0, p1)
                _same(n0, n1)

def _view(seed: int, dense: bool):
    from ohs.track.markerless import _ModelView

    K, w, h, rays, maps, tvalid, P, N = _model(seed)
    if dense:
        dn = (rays * maps[:, :1].astype(np.float64), maps[:, 1:4].astype(np.float64))
        return _ModelView(np.eye(4), tvalid, K, (w, h), dense=dn), K, w, h
    return _ModelView(np.eye(4), tvalid, K, (w, h), rays=rays, maps=maps), K, w, h

@pytest.mark.parametrize("dense", [False, True])
@pytest.mark.parametrize("seed", range(3))
def test_method_icp(monkeypatch: pytest.MonkeyPatch, seed: int, dense: bool) -> None:
    from ohs.track.markerless import FusionParams

    view, K, w, h = _view(seed, dense)
    depth = (view.maps[:, 0] if view.maps is not None else view.dense[0][:, 2]).reshape(h, w).astype(np.float32)
    rng = np.random.default_rng(seed)
    depth = depth + rng.normal(0, 0.3, depth.shape).astype(np.float32)
    depth[~view.valid.reshape(h, w)] = 0.0
    st = _tracker_stub(h, w, 50.0, 1200.0, fx=float(K[0, 0]))
    st.params = FusionParams()
    outs = []
    for on in (False, True):
        _switch(monkeypatch, on)
        src = MarkerlessTracker._source_points(st, MarkerlessTracker._clean_depth(st, depth))
        for extra in (False, True):
            outs.append(MarkerlessTracker._icp(st, src, view, 1.0, 0.1, extra))

    assert outs[0].n_inliers > 100 and outs[0].iterations > 3
    for o0, o1 in zip(outs[:2], outs[2:]):
        for f in o0.__dataclass_fields__:
            x, y = getattr(o0, f), getattr(o1, f)
            if isinstance(x, np.ndarray):
                _same(x, y)
            else:
                assert repr(x) == repr(y), f



# ------------------------------------------------------------------------------------------------ the mask kernels' blocks
@pytest.mark.parametrize("pos", [0, 4094, 4095, 4096, 4097, 8191, 8192, 12287, 12288 + 5])
def test_masks_one_pixel_at_block_edges(monkeypatch: pytest.MonkeyPatch, pos: int) -> None:
    """The masks test blocks of 4096 pixels without early exits: one pixel anywhere (also the last of a short block)
    is found, and nothing else changes."""
    n = 12288 + 6  # the last block is 6 pixels
    for bad_value in (np.nan, np.inf, -np.inf, 1e9, -1.0):
        d = np.full(n, 300.0, np.float32)
        d[pos] = bad_value
        d2 = d.reshape(2, -1)
        st = _tracker_stub(*d2.shape, 50.0, 1200.0)
        _same(MarkerlessTracker._clean_depth(st, d2), _clean_native(st, d2))
        assert MarkerlessTracker._clean_depth(st, d2)[pos // d2.shape[1], pos % d2.shape[1]] == 0.0
        f = np.full(n, 300.0, np.float32)
        r = np.full(n, 250.0, np.float32)
        f[pos] = 0.0
        r[pos] = bad_value
        ref, got = _with_raw_both(monkeypatch, f.reshape(2, -1), r.reshape(2, -1))
        _same(ref, got)
    f = np.full(n, 300.0, np.float32)
    f[pos] = -0.0
    r = np.zeros(n, np.float32)
    r[pos] = 7.0
    ref, got = _with_raw_both(monkeypatch, f.reshape(2, -1), r.reshape(2, -1))
    assert got.reshape(-1)[pos] == 7.0
    _same(ref, got)


@pytest.mark.parametrize("n", [65537, 1_000_003])
def test_einsum_and_norm_order_large(n: int) -> None:
    """``test_einsum_and_norm_order`` again on the sizes of a whole map, where NumPy's loops run in long blocks."""
    test_einsum_and_norm_order(n)
