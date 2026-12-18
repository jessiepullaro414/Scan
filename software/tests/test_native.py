"""The compiled module ``ohs_native`` (``software/native``, Rust) against the Python code it stands in for.

It is optional, and its whole promise is that nothing changes but the time: every number must be the same, bit for
bit. Skipped where the module is not built."""
from __future__ import annotations

import os
import pickle
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

import ohs.vision.laser as L

native = pytest.importorskip("ohs_native")


def _picture(seed: int, lines: int, h: int = 240, w: int = 320) -> np.ndarray:
    """Curved bright lines of both families on a noisy ground, with a few dots, flat (saturated) tops and
    lines that come close to each other and to the border."""
    rng = np.random.default_rng(seed)
    img = rng.normal(18.0, 5.0, (h, w))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    for k in range(lines):
        amp = rng.uniform(60, 400)  # above 237 the top is flat at 255
        x0 = rng.uniform(4, w - 4) + rng.uniform(-0.3, 0.3) * yy[:, :1] + rng.uniform(-8, 8) * np.sin(yy[:, :1] / rng.uniform(15, 60))
        img += amp * np.exp(-0.5 * ((xx - x0) / rng.uniform(0.8, 2.5)) ** 2) * (rng.random((h, 1)) > 0.08)
        y0 = rng.uniform(4, h - 4) + rng.uniform(-0.3, 0.3) * xx[:1] + rng.uniform(-8, 8) * np.sin(xx[:1] / rng.uniform(15, 60))
        img += amp * np.exp(-0.5 * ((yy - y0) / rng.uniform(0.8, 2.5)) ** 2) * (rng.random((1, w)) > 0.08)
    for _ in range(40):
        cy, cx = rng.integers(3, h - 3), rng.integers(3, w - 3)
        img[cy - 1: cy + 2, cx - 1: cx + 2] += rng.uniform(50, 250)
    return np.clip(img, 0, 255).astype(np.uint8)


def _both(monkeypatch: pytest.MonkeyPatch, fn):
    monkeypatch.setattr(L, "_NATIVE", False)
    ref = fn()
    monkeypatch.setattr(L, "_NATIVE", native)
    return ref, fn()


def _same(a: np.ndarray, b: np.ndarray) -> None:
    assert a.dtype == b.dtype and a.shape == b.shape
    assert np.array_equal(a, b, equal_nan=True)


@pytest.mark.parametrize("lines_per_family", [1, 2])
@pytest.mark.parametrize("seed", range(6))
def test_extraction_is_the_same_bit_for_bit(monkeypatch: pytest.MonkeyPatch, seed: int, lines_per_family: int) -> None:
    img = _picture(seed, lines=1 + seed % 3)
    p = replace(L.LaserParams(), lines_per_family=lines_per_family)
    n = 0
    for im in (img, cv2.transpose(img)):
        ref, got = _both(monkeypatch, lambda im=im: L._extract_axis(im, p))
        n += len(ref[0])
        for a, b in zip(ref, got):
            _same(a, b)
    if lines_per_family > 1:
        assert n > 50  # the picture has lines: the comparison is of something
    ref, got = _both(monkeypatch, lambda: L.extract_laser_lines(img, p))
    for name in ("vertical", "horizontal"):
        _same(ref.get(name), got.get(name))
        _same(ref.segments(name), got.segments(name))


@pytest.mark.parametrize("seed", range(4))
def test_row_candidates_and_centres_alone(seed: int) -> None:
    """The two compiled steps against their Python functions, also with a low threshold (many candidates, equal
    neighbours) and with several candidates wanted per row."""
    img = _picture(100 + seed, lines=3)
    img[40:44, 100:140] = 255  # a flat patch: equal samples side by side
    p = L.LaserParams()
    W = int(p.window)
    b = W + max(1, int(p.border))
    resp = cv2.sepFilter2D(img, cv2.CV_32F, L._ridge_kernel(p.ridge_sigma), L._gauss_kernel(p.along_sigma),
                           borderType=cv2.BORDER_REPLICATE)
    inner = resp[:, b: img.shape[1] - b]
    for thr in (0.5, 12.0, 60.0, 1e9):
        for n in (1, 2, 4):
            for radius in (2, 5, 9):
                t, j = L._row_candidates(inner, thr, n, radius)
                nt, nj = native.row_candidates(resp, b, thr, n, radius)
                _same(t, nt)
                _same(j + b, nj)
    t, j = L._row_candidates(inner, 12.0, 2, 5)
    j = j + b
    c, con, wid, ok = L._half_level_centres(img, t, j, W)
    j2 = np.clip(np.rint(np.where(ok, c, j)).astype(np.int64), b, img.shape[1] - b - 1)
    redo = j2 != j
    c[redo], con[redo], wid[redo], ok[redo] = L._half_level_centres(img, t[redo], j2[redo], W)
    sel = ok & (con >= p.min_contrast) & (np.abs(c - j2) <= W - 1)
    got = native.centres(img, t, j, W, b, float(p.min_contrast))
    for a, g in zip((t[sel], c[sel], con[sel], wid[sel]), got):
        _same(a, g)


def test_other_picture_types_stay_in_python(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only 8-bit pictures go to the compiled steps; 16-bit and float ones give what they gave."""
    img = _picture(7, lines=2)
    p = replace(L.LaserParams(), lines_per_family=2)
    for im in (img.astype(np.uint16) * 4, img.astype(np.float32)):
        ref, got = _both(monkeypatch, lambda im=im: L._extract_axis(im, p))
        for a, b in zip(ref, got):
            _same(a, b)


def test_a_candidate_outside_the_picture_is_refused() -> None:
    img = _picture(3, lines=1)
    with pytest.raises(ValueError):
        native.centres(img, np.array([0], np.int64), np.array([2], np.int64), 9, 11, 20.0)
    with pytest.raises(ValueError):
        native.centres(img, np.array([img.shape[0]], np.int64), np.array([50], np.int64), 9, 11, 20.0)


def test_switched_off_by_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(L, "_NATIVE", None)
    monkeypatch.setenv("OHS_NATIVE", "0")
    assert L.native() is None
    monkeypatch.setattr(L, "_NATIVE", None)
    monkeypatch.delenv("OHS_NATIVE")
    assert L.native() is native


def _tail_inputs(img: np.ndarray, p: L.LaserParams):
    """The candidates of one axis as ``_extract_axis`` has them before the linking."""
    W = int(p.window)
    b = W + max(1, int(p.border))
    resp = cv2.sepFilter2D(img, cv2.CV_32F, L._ridge_kernel(p.ridge_sigma), L._gauss_kernel(p.along_sigma),
                           borderType=cv2.BORDER_REPLICATE)
    thr = max(p.min_response, 12.0)
    t, j = native.row_candidates(resp, b, thr, int(p.lines_per_family), L._nms_radius(p))
    return native.centres(img, t, j, W, b, float(p.min_contrast))


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("lines_per_family", [2, 3])
def test_link_tracks_is_the_same(monkeypatch: pytest.MonkeyPatch, seed: int, lines_per_family: int) -> None:
    """The row-by-row linking, with the checks after it, against the Python loop (not the numba one)."""
    monkeypatch.setattr(L, "compiled_link_rows", lambda: None)
    img = _picture(200 + seed, lines=2 + seed % 3)
    p = replace(L.LaserParams(), lines_per_family=lines_per_family)
    n = 0
    for im in (img, cv2.transpose(img)):
        t, c, _, _ = _tail_inputs(np.ascontiguousarray(im), p)
        ref = L._link_tracks(t, c, p)
        got = native.link_tracks(t, c, float(p.family_sep), int(p.max_gap) + 1, float(p.max_step), 8, L._nms_radius(p),
                                 float(p.min_segment))
        _same(ref, got)
        n += int((ref >= 0).sum())
    assert n > 50


@pytest.mark.parametrize("variant", [
    {}, {"smooth_half": 0}, {"width_tol": 0.0}, {"rel_contrast": 0.0}, {"end_trim": 0}, {"smooth": False},
    {"smooth_half": 3, "end_trim": 4}, {"lines_per_family": 1}, {"lines_per_family": 3, "max_gap": 1},
    {"min_segment": 8, "max_slope": 0.5}, {"family_sep": 6.0, "lines_per_family": 3},
])
@pytest.mark.parametrize("seed", range(5))
def test_the_rest_of_the_extraction_is_the_same(monkeypatch: pytest.MonkeyPatch, seed: int, variant: dict) -> None:
    """Every setting of the linking, the checks, the fit and the trimming, on pictures with crossing, close, flat
    and broken lines: the whole of `_extract_axis` and the crossing step after it."""
    img = _picture(300 + seed, lines=1 + seed % 3)
    p = replace(L.LaserParams(), **{"lines_per_family": 2, **variant})
    assert L._native_tail_ok(native, p)
    n = 0
    for im in (img, cv2.transpose(img)):
        ref, got = _both(monkeypatch, lambda im=im: L._extract_axis(im, p))
        n += len(ref[0])
        for a, b in zip(ref, got):
            _same(a, b)
    ref, got = _both(monkeypatch, lambda: L.extract_laser_lines(img, p))
    for name in ("vertical", "horizontal"):
        _same(ref.get(name), got.get(name))
        _same(ref.segments(name), got.segments(name))
    assert n > 0 or seed == 0


def test_a_long_fit_window_stays_in_python(monkeypatch: pytest.MonkeyPatch) -> None:
    img = _picture(11, lines=2)
    p = replace(L.LaserParams(), lines_per_family=2, smooth_half=9)
    assert not L._native_tail_ok(native, p)
    ref, got = _both(monkeypatch, lambda: L._extract_axis(img, p))
    for a, b in zip(ref, got):
        _same(a, b)


def test_the_fit_sum_is_numpys() -> None:
    """The one sum NumPy orders by itself (the along-line fit's convolution), added in order by the compiled code."""
    rng = np.random.default_rng(5)
    for half in (1, 2, 3, 6, 7):  # up to 15 taps; NumPy sums longer ones in blocks (see `_native_tail_ok`)
        for n in (2 * half + 3, 57, 600):
            x = rng.random(n) * (rng.random(n) > 0.4)
            for k in L._fit_kernels(half):
                _same(np.convolve(x, k, "same"), native.convolve_same(x, k))


def test_without_the_same_sum_the_fit_stays_in_python(monkeypatch: pytest.MonkeyPatch) -> None:
    """Where the compiled sum differed from NumPy's, the check turns the step off and the result is Python's."""
    class Odd:
        axis_tail = staticmethod(native.axis_tail)
        convolve_same = staticmethod(lambda x, k: native.convolve_same(x, k) + 1e-12)

    monkeypatch.setattr(L, "_TAIL_OK", {})

    assert not L._native_tail_ok(Odd, L.LaserParams())


_REAL = Path(os.environ.get("OHS_TEST_LASER_FRAMES", "C:/Users/Garage/AppData/Local/Temp/claude/4ff183969b2bebd7/6cc4483b-a464-421e-8793-2fed37d45772/scratchpad/rs"))


@pytest.mark.skipif(not (_REAL / "frames.npy").exists() or not (_REAL / "lp.pkl").exists(),
                    reason="no recorded pictures (OHS_TEST_LASER_FRAMES: a folder with frames.npy and lp.pkl)")
def test_recorded_pictures_are_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    frames = np.load(_REAL / "frames.npy")
    with open(_REAL / "lp.pkl", "rb") as f:
        lp = pickle.load(f)  # noqa: S301 - the owner's own file
    n = 0
    for fr in frames:
        ref, got = _both(monkeypatch, lambda fr=fr: L.extract_laser_lines(fr, lp))
        for name in ("vertical", "horizontal"):
            _same(ref.get(name), got.get(name))
            _same(ref.segments(name), got.segments(name))
            n += len(ref.get(name))
        _same(ref.vertical_strength, got.vertical_strength)
        _same(ref.horizontal_strength, got.horizontal_strength)
    assert n > 0


@pytest.mark.skipif(not (_REAL / "frames.npy").exists() or not (_REAL / "lp.pkl").exists(), reason="no recorded pictures")
def test_recorded_pictures_use_the_compiled_crossing_step(monkeypatch: pytest.MonkeyPatch) -> None:
    frames = np.load(_REAL / "frames.npy")
    with open(_REAL / "lp.pkl", "rb") as f:
        lp = pickle.load(f)  # noqa: S301 - the owner's own file
    seen = []
    real = L._native_cross

    def counted(*a, **k):
        r = real(*a, **k)
        seen.append(r is not None)
        return r

    monkeypatch.setattr(L, "_native_cross", counted)
    monkeypatch.setattr(L, "_NATIVE", native)
    for fr in frames:
        L.extract_laser_lines(fr, lp)
    assert len(seen) > 10 and sum(seen) >= 0.9 * len(seen)


def _lines(rng: np.random.Generator, n: int, vertical: bool, extent: float = 300.0):
    """Points of ``n`` roughly straight lines (one segment each, a few with a gap) as the extraction hands them on:
    ``(points (N, 2), slope, segment)``; a vertical line's point is ``(c, t)``, a horizontal one's ``(t, c)``."""
    pts, slopes, segs = [], [], []
    for k in range(n):
        t0 = rng.uniform(0, extent * 0.4)
        t = np.arange(t0, t0 + rng.uniform(40, extent * 0.6))
        t = t[rng.random(len(t)) > 0.05]
        slope = rng.uniform(-0.8, 0.8)
        c = rng.uniform(20, extent - 20) + slope * (t - t0) + rng.normal(0, 0.05, len(t))
        sl = slope + rng.normal(0, 0.01, len(t))
        pts.append(np.stack([c, t], 1) if vertical else np.stack([t, c], 1))
        slopes.append(sl)
        segs.append(np.full(len(t), k, np.int64))
    return np.concatenate(pts), np.concatenate(slopes), np.concatenate(segs)


@pytest.mark.parametrize("lines_per_family", [1, 2])
@pytest.mark.parametrize("seed", range(12))
def test_crossing_step_is_the_same(seed: int, lines_per_family: int) -> None:
    rng = np.random.default_rng(seed)
    p = replace(L.LaserParams(), lines_per_family=lines_per_family)
    vert, slv, segv = _lines(rng, 1 + seed % 4, True)
    horz, slh, segh = _lines(rng, 1 + (seed // 2) % 4, False)
    ref = L._cross_python(vert, slv, segv, horz, slh, segh, p)
    got = L._native_cross(vert, slv, segv, horz, slh, segh, p)
    assert got is not None  # random noise: no two points are equally near
    for a, b in zip(ref, got):
        _same(a, b)


def test_the_crossing_step_drops_something() -> None:
    """The comparison above is of something: over these clouds points are dropped."""
    dropped = 0
    for seed in range(12):
        rng = np.random.default_rng(seed)
        p = replace(L.LaserParams(), lines_per_family=2)
        vert, slv, segv = _lines(rng, 1 + seed % 4, True)
        horz, slh, segh = _lines(rng, 1 + (seed // 2) % 4, False)
        kv, kh = L._cross_python(vert, slv, segv, horz, slh, segh, p)
        dropped += int((~kv).sum() + (~kh).sum())
    assert dropped > 50


def test_equally_near_points_are_left_to_python() -> None:
    """Where scipy's tree would pick one of two equally near points by its own order, the compiled step gives up."""
    p = replace(L.LaserParams(), lines_per_family=1)
    vert = np.array([[50.0, 10.0], [50.0, 11.0], [50.0, 12.0]])
    horz = np.array([[49.0, 11.0], [51.0, 11.0], [90.0, 90.0]])  # both horizontal points 1 px from the middle one
    z = np.zeros(3)
    s = np.zeros(3, np.int64)
    assert L._native_cross(vert, z, s, horz, z, s, p) is None
    # on the edge of the radius
    horz = np.array([[50.0 + 1.5, 11.0], [90.0, 90.0], [95.0, 95.0]])
    assert L._native_cross(vert, z, s, horz, z, s, p) is None
    ref = L._cross_python(vert, z, s, horz, z, s, p)
    assert len(ref[0]) == 3


def test_the_crossing_step_in_place(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whole extraction, with the compiled crossing step counted: it is what runs on ordinary pictures."""
    seen = []
    real = L._native_cross

    def counted(*a, **k):
        r = real(*a, **k)
        seen.append(r is not None)
        return r

    monkeypatch.setattr(L, "_native_cross", counted)
    monkeypatch.setattr(L, "_NATIVE", native)
    for seed in range(4):
        L.extract_laser_lines(_picture(40 + seed, lines=2), replace(L.LaserParams(), lines_per_family=2))
    assert seen and sum(seen) >= len(seen) // 2


@pytest.mark.parametrize("seed", range(6))
def test_noise_threshold_is_the_same(seed: int) -> None:
    """The adaptive floor of the extraction, on pictures of several sizes (odd and even sample counts)."""
    p = L.LaserParams()
    W = int(p.window)
    b = W + max(1, int(p.border))
    for h, w in ((240, 320), (241, 333), (97, 131), (480, 640), (59, 100)):
        img = _picture(seed, lines=1 + seed % 3, h=h, w=w)
        resp = cv2.sepFilter2D(img, cv2.CV_32F, L._ridge_kernel(p.ridge_sigma), L._gauss_kernel(p.along_sigma),
                               borderType=cv2.BORDER_REPLICATE)
        inner = resp[:, b: w - b]
        sub = inner[:: max(1, h // 60), :: max(1, (w - 2 * b) // 80)]
        med = float(np.median(sub))
        noise = 1.4826 * float(np.median(np.abs(sub - med)))
        for min_response, k in ((p.min_response, p.noise_k), (0.0, 3.0), (1e-3, 0.0), (500.0, 6.0)):
            ref = max(min_response, med + k * noise)
            assert native.noise_threshold(resp, b, float(min_response), float(k)) == ref
