"""The compiled part of the calibration check (``native/src/selfcal.rs``) against the NumPy code it stands in for.

Only the search for the nearest pair of an upright and a level line (``selfcal._nearest_pair``, the heart of
``_crossing``) is compiled; every answer must be the same, bit for bit (``np.array_equal``, same dtype), also where
points are exactly or almost equally near, and where a number is not finite (handed back to NumPy). Skipped where the
module is not built."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import ohs.vision.laser as L
from ohs.calib import selfcal

native = pytest.importorskip("ohs_native")
pytestmark = pytest.mark.skipif(not hasattr(native, "crossing_candidates"), reason="the module is built without selfcal")

RECORDING = Path("C:/Users/Garage/OpenHandScan/projects/test-4792/scans/scan-20261216-161108/recording")


def _table(a: np.ndarray, b: np.ndarray) -> tuple[int, int, float]:
    """The Python path, as it was before the module: the whole table."""
    d = np.hypot(a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1])
    i, j = np.unravel_index(int(np.argmin(d)), d.shape)
    return int(i), int(j), float(d[i, j])


def _both(monkeypatch: pytest.MonkeyPatch, fn):
    monkeypatch.setattr(L, "_NATIVE", False)
    ref = fn()
    monkeypatch.setattr(L, "_NATIVE", native)
    return ref, fn()


def _check(monkeypatch, a, b) -> None:
    ref = _table(a, b)
    got_py, got_nat = _both(monkeypatch, lambda: selfcal._nearest_pair(a, b))
    assert got_py == ref
    assert got_nat == ref
    assert isinstance(got_nat[2], float)


def test_hypot_matches_here():
    """Identity rests on ``np.hypot`` giving the same number for a cell alone and inside the table."""
    rng = np.random.default_rng(1)
    a, b = rng.uniform(-2000, 2000, (400, 2)), rng.uniform(-2000, 2000, (300, 2))
    d = np.hypot(a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1])
    ii, jj = rng.integers(0, 400, 5000), rng.integers(0, 300, 5000)
    assert np.array_equal(d[ii, jj], np.hypot(a[ii, 0] - b[jj, 0], a[ii, 1] - b[jj, 1]))


@pytest.mark.parametrize("n,m", [(1, 1), (1, 40), (40, 1), (25, 25), (300, 250), (1500, 700)])
def test_random(monkeypatch, n, m):
    rng = np.random.default_rng(n * 1000 + m)
    for scale in (1.0, 30.0, 1500.0):
        a, b = rng.uniform(0, scale, (n, 2)), rng.uniform(0, scale, (m, 2))
        _check(monkeypatch, a, b)


def test_integers_and_exact_ties(monkeypatch):
    """Pixel-grid points: many cells are exactly equally near, the first in row-major order must win."""
    rng = np.random.default_rng(7)
    for _ in range(40):
        a = rng.integers(0, 12, (30, 2)).astype(np.float64)
        b = rng.integers(0, 12, (30, 2)).astype(np.float64)
        _check(monkeypatch, a, b)
    a = np.tile([[5.0, 5.0]], (6, 1))  # every cell the same
    _check(monkeypatch, a, np.tile([[7.0, 9.0]], (4, 1)))
    _check(monkeypatch, np.zeros((5, 2)), np.zeros((5, 2)))  # distance 0 everywhere


def test_near_ties_one_ulp_apart(monkeypatch):
    """Cells whose squared distances differ by a rounding step: NumPy's hypot decides, not the compiled sum."""
    rng = np.random.default_rng(11)
    for _ in range(300):
        a = rng.uniform(100, 1000, (20, 2))
        b = rng.uniform(100, 1000, (20, 2))
        # a second copy of a point, moved by one unit in the last place
        k = rng.integers(0, 20)
        a = np.vstack([a, np.nextafter(a[k], np.inf), np.nextafter(a[k], -np.inf)])
        b[3] = a[k] + [0.25, 0.0]
        _check(monkeypatch, a, b)


def test_not_finite_goes_back(monkeypatch):
    rng = np.random.default_rng(3)
    a, b = rng.uniform(0, 50, (30, 2)), rng.uniform(0, 50, (30, 2))
    for bad in (np.nan, np.inf, -np.inf):
        a2 = a.copy()
        a2[4, 1] = bad
        assert native.crossing_candidates(a2, b) is None
        ref = _table(a2, b)
        got_py, got_nat = _both(monkeypatch, lambda: selfcal._nearest_pair(a2, b))
        assert got_py[:2] == got_nat[:2] == ref[:2]
        assert np.array_equal([got_py[2]], [got_nat[2]], equal_nan=True)


def test_empty_and_shapes():
    assert native.crossing_candidates(np.zeros((0, 2)), np.zeros((3, 2))) is None
    assert native.crossing_candidates(np.zeros((3, 2)), np.zeros((0, 2))) is None
    with pytest.raises(ValueError):
        native.crossing_candidates(np.zeros((3, 3)), np.zeros((3, 2)))
    got = native.crossing_candidates(np.array([[0.0, 0.0]]), np.array([[3.0, 4.0]]))
    assert got.dtype == np.int64 and np.array_equal(got, [[0, 0]])


def test_non_float64_and_views(monkeypatch):
    rng = np.random.default_rng(5)
    a32, b = rng.uniform(0, 80, (50, 2)).astype(np.float32), rng.uniform(0, 80, (60, 2))
    got_py, got_nat = _both(monkeypatch, lambda: selfcal._nearest_pair(a32, b))
    assert got_py == got_nat
    big = rng.uniform(0, 80, (60, 4))
    a, bb = big[:, :2], big[:, 2:]  # not contiguous
    _check(monkeypatch, a, bb)


def _line(rng, vertical: bool, at: float, n=60, noise=0.05):
    t = np.linspace(-80, 80, n)
    t = t[np.abs(t) > 7.0]  # the gap the finder leaves at a crossing
    u = at + 0.002 * t * t + rng.normal(0, noise, len(t))
    return np.column_stack([u, t + 300.0]) if vertical else np.column_stack([t + 400.0, u])


def test_crossing_whole(monkeypatch):
    """``_crossing`` on made-up crossing lines, and on lines that do not cross: same answer, same type."""
    rng = np.random.default_rng(2)
    for k in range(60):
        up = _line(rng, True, 400.0 + rng.uniform(-3, 3))
        lev = _line(rng, False, 300.0 + rng.uniform(-3, 3))
        if k % 6 == 0:
            lev = lev + [0.0, 45.0]  # too far apart
        if k % 7 == 0:
            up = up[:20]  # too short
        ref, got = _both(monkeypatch, lambda: selfcal._crossing(up, lev))
        assert (ref is None) == (got is None)
        if ref is not None:
            assert ref == got and all(type(v) is float for v in got)


@pytest.mark.skipif(not RECORDING.is_dir(), reason="the kept recording is not here")
def test_line_closures_on_recording(monkeypatch):
    from ohs.io.recording import RecordingReader

    reader = RecordingReader(RECORDING)
    calib = reader.calibration()
    p = selfcal.SelfCalParams(max_frames=24, workers=2)
    ref, got = _both(monkeypatch, lambda: selfcal.line_closures(reader, calib, p))
    assert len(ref) > 0
    for k in ("frame", "t", "laser", "level", "P", "x", "y", "slope", "error", "cross"):
        a, b = getattr(ref, k), getattr(got, k)
        assert a.dtype == b.dtype and a.shape == b.shape and np.array_equal(a, b, equal_nan=True), k
