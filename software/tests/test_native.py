"""The compiled module ``ohs_native`` (``software/native``, Rust) against the Python code it stands in for.

It is optional, and its whole promise is that nothing changes but the time: every number must be the same, bit for
bit. Skipped where the module is not built."""
from __future__ import annotations

from dataclasses import replace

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
