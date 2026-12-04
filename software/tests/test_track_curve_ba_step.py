"""ohs.track.curve_ba.adjust_poses: each iteration's ``step_mm`` is the largest length of a frame's
translation step (all three axes), not only its x part."""
from __future__ import annotations

import numpy as np

from ohs.track.curve_ba import CurveParams, Crossings, adjust_poses


def test_a_step_along_y_only_is_reported():
    rng = np.random.default_rng(0)
    n = 60
    xa = np.column_stack([rng.uniform(-40, 40, n), rng.uniform(-30, 30, n), rng.uniform(280, 320, n)])
    # curve tangents along x (frame 0) and z (frame 1): each crossing's miss is measured along y, and
    # frame 1's points lie 0.5 mm off in y, so the solve moves frame 1 along y only
    ta = np.tile([1.0, 0.0, 0.0], (n, 1))
    tb = np.tile([0.0, 0.0, 1.0], (n, 1))
    cr = Crossings(np.zeros(n, np.int64), xa, ta, np.ones(n, np.int64), xa + [0.0, 0.5, 0.0], tb)
    T = {0: np.eye(4), 1: np.eye(4)}
    T2, info = adjust_poses(T, cr, [0, 1], CurveParams(iterations=1))
    moved = T2[1][:3, 3] - T[1][:3, 3]
    assert abs(moved[1]) > 0.1  # a step along y only
    assert abs(moved[0]) < 0.01 and abs(moved[2]) < 0.01
    assert info[0]["step_mm"] > 0.1
    assert abs(info[0]["step_mm"] - np.linalg.norm(moved)) < 1e-3
