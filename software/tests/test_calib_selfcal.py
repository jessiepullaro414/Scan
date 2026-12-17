"""A scan mends its own calibration from its laser lines (ohs.calib.selfcal): on simulated scans, whose true calibration
is known, and on made-up closures for the parts the simulator cannot show quickly."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from recordings import scan_recording

from ohs.calib import selfcal
from ohs.calib.selfcal import SelfCalParams, apply_corrections, line_closures, self_calibrate
from ohs.geometry import so3_exp
from ohs.io.recording import RecordingReader
from ohs.types import LaserPlane, StereoCalibration

PX = 1.0 / 720.0


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    return RecordingReader(scan_recording(tmp_path_factory.mktemp("selfcal") / "rec", n_frames=24, fps=3.0, seed=3,
                                          lasers=4, depth_every=0, dots=False))


def wrong(calib, turn=(0.0, 0.0, 0.0), sheets=None):
    """``calib`` as a scanner that moved since it was calibrated would have it stored."""
    st = calib.stereo
    stereo = StereoCalibration.from_dict({**st.to_dict(), "R2": (so3_exp(np.array(turn)) @ st.R2).tolist()})
    lasers = dict(calib.lasers)
    for n, (tilt, shift) in (sheets or {}).items():
        pl = lasers[n]
        at = np.array([0.0, 0.0, 280.0])
        dn = np.cross(np.array(tilt), pl.normal)
        lasers[n] = LaserPlane(n, pl.normal + dn, pl.d + shift - float(dn @ at))
    return replace(calib, stereo=stereo, lasers=lasers)


def same_calibration(a, b):
    return np.array_equal(a.stereo.R2, b.stereo.R2) and all(
        np.array_equal(a.lasers[n].normal, b.lasers[n].normal) and a.lasers[n].d == b.lasers[n].d for n in a.lasers)


def test_right_calibration_is_left_alone(reader):
    calib = reader.calibration()
    out, rep = self_calibrate(reader, calib)
    assert out is calib and rep["used"] is False and "fits this scan" in rep["reason"]
    assert rep["judged_px"]["before"] < 0.1


def test_moved_camera_and_sheet_are_mended(reader):
    true = reader.calibration()
    stored = wrong(true, turn=(0.5 * PX, -0.8 * PX, 0.0), sheets={"vertical": ((0.0, 1.5e-3, 0.0), 0.4)})
    before = replace(stored)
    out, rep = self_calibrate(reader, stored)
    assert rep["used"] is True, rep
    assert rep["line_error_px"]["after"] < 0.35 * rep["line_error_px"]["before"]
    assert same_calibration(stored, before)  # the stored calibration itself is not changed
    # what only a person can measure stays: the cameras' distance, the lenses, the left camera
    for k in ("K1", "D1", "K2", "D2", "R1", "P1", "P2", "Q", "T"):
        assert np.array_equal(getattr(out.stereo, k), getattr(stored.stereo, k)), k
    # and the up/down part of the turn, which the lines see directly, comes back to the truth
    left = np.asarray(out.stereo.R2) @ np.asarray(true.stereo.R2).T
    assert abs(left[2, 1]) < 0.35 * 0.5 * PX


def test_ties_keep_the_depth_from_running_away(reader):
    """A wrong angle and wrong sheets that hide each other: the closures cannot tell, so the depth must stay near."""
    calib = reader.calibration()
    c = line_closures(reader, calib)
    z0 = {n: -calib.lasers[n].d / calib.lasers[n].normal[2] for n in c.names}
    stored = wrong(calib, turn=(0.0, -1.0 * PX, 0.0))
    out, rep = self_calibrate(reader, stored)
    assert rep["used"] is True
    for i, n in enumerate(c.names):
        P = c.P[c.laser == i]
        ray = P / P[:, 2:]
        pl = out.lasers[n]
        dz = -pl.d / (ray @ pl.normal) - P[:, 2]
        # 1 px of angle is 2 mm of depth at 300 mm: the sheets, which were right, may follow it by a part only
        assert np.median(np.abs(dz)) < 1.2, (n, np.median(dz), z0[n])


def test_too_few_lines(reader):
    calib = reader.calibration()
    out, rep = self_calibrate(reader, calib, SelfCalParams(min_lines=10_000))
    assert out is calib and rep["used"] is False and "too few laser lines" in rep["reason"]
    none = replace(calib, lasers={})
    out, rep = self_calibrate(reader, none)
    assert out is none and rep["used"] is False


def test_cancel(reader):
    with pytest.raises(InterruptedError):
        self_calibrate(reader, reader.calibration(), cancelled=lambda: True)


def test_model_matches_a_remeasured_line(reader):
    """The first-order model says what measuring again with the changed calibration gives."""
    calib = reader.calibration()
    c = line_closures(reader, calib, SelfCalParams(max_frames=8))
    piv = selfcal._pivots(c)
    J = selfcal._jacobian(c, calib.lasers, piv)
    rng = np.random.default_rng(1)
    v = np.r_[rng.normal(0, 0.4 * PX, 3), np.tile([4e-4, -3e-4, 0.1], len(c.names))]
    c2 = line_closures(reader, apply_corrections(calib, c.names, piv, v), SelfCalParams(max_frames=8))
    for i, n in enumerate(c.names):
        a, b = c.laser == i, c2.laser == i
        if a.sum() < 30 or b.sum() < 30:
            continue
        # with v applied, the error left is the first one minus what v explains
        assert abs(np.median(c2.error[b]) - np.median((c.error - J @ v)[a])) < 0.08, n


def test_crossings_see_a_level_sheet_the_closures_cannot(reader):
    """A level line runs along the cameras' direction: its sheet's depth error shows where it crosses an upright line."""
    true = reader.calibration()
    c = line_closures(reader, true)
    assert len(c.cross) >= 10
    piv = selfcal._pivots(c)
    gap, _ = selfcal._gaps(c, true.lasers, piv)
    assert np.nanmedian(np.abs(gap)) < 0.25
    stored = wrong(true, sheets={"horizontal": ((3e-3, 0.0, 0.0), 0.0)})
    cw = line_closures(reader, stored)
    before, J = selfcal._gaps(cw, stored.lasers, selfcal._pivots(cw))
    i = cw.names.index("horizontal")
    q = cw.cross[:, 2] == i
    assert np.nanmedian(np.abs(before[q])) > 0.6
    v, judged = selfcal.fit_corrections(cw, stored.lasers)
    assert judged["gap_after_mm"] < judged["gap_before_mm"]
    out = apply_corrections(stored, cw.names, selfcal._pivots(cw), v)
    after, _ = selfcal._gaps(cw, out.lasers, selfcal._pivots(cw))
    assert np.nanmedian(np.abs(after[q])) < 0.5 * np.nanmedian(np.abs(before[q]))
    # the first-order model of the gap holds
    assert np.allclose(after, before - J @ v, atol=0.1, equal_nan=True)
