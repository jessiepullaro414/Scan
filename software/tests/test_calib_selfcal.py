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
        assert np.median(np.abs(dz)) < 0.7, (n, np.median(dz), z0[n])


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


@pytest.fixture(scope="module")
def closures(reader):
    return line_closures(reader, reader.calibration())


def test_jacobian_column_by_column(reader, closures):
    """Each correction alone, against the exact geometry point by point (the line's place in the right picture is
    worked out from the changed calibration; its measured place stays)."""
    calib, c = reader.calibration(), closures
    piv = selfcal._pivots(c)
    J = selfcal._jacobian(c, calib.lasers, piv)
    for k in range(J.shape[1]):
        v = np.zeros(J.shape[1])
        v[k] = 0.05 if k >= 3 and k % 3 == 2 else 1e-4
        new = apply_corrections(calib, c.names, piv, v)
        ray = c.P / c.P[:, 2:]
        z = np.array([-new.lasers[c.names[i]].d / (r @ new.lasers[c.names[i]].normal) for i, r in zip(c.laser, ray)])
        moved = c.f * c.baseline * (1 / c.P[:, 2] - 1 / z)  # the predicted x in the right picture, px
        q = np.column_stack([c.x, c.y, np.ones(len(c))]) @ so3_exp(v[:3]).T  # the measured point, seen turned
        du, dv = c.f * (q[:, 0] / q[:, 2] - c.x), c.f * (q[:, 1] / q[:, 2] - c.y)
        # what the error falls by: the turn moves the measured line by (du, dv), the sheet the predicted point by
        # `moved` in x; a move along the line (slope s) does not show
        dx = moved - du
        exact = np.where(c.level, -dv - c.slope * dx, dx + c.slope * dv)
        model = J[:, k] * v[k]
        assert np.allclose(model, exact, atol=2e-3 + 0.02 * np.abs(exact).max()), k


def test_laser_without_points_keeps_its_correction(reader, closures):
    c = closures
    p = SelfCalParams()
    calib = reader.calibration()
    piv = selfcal._pivots(c)
    gap, Jg = selfcal._gaps(c, calib.lasers, piv)
    i = c.names.index("horizontal_2")
    J = selfcal._jacobian(c, calib.lasers, piv)
    start = np.zeros(J.shape[1])
    start[3 + 3 * i: 6 + 3 * i] = [1e-3, 2e-3, 0.4]
    step = selfcal._solve(c, J, gap, Jg, c.laser != i, c.cross[:, 2] != i, selfcal._ties(c, p), start, p)
    assert np.allclose(step[3 + 3 * i: 6 + 3 * i], 0.0)
    step = selfcal._solve(c, J, gap, Jg, c.laser == i, c.cross[:, 2] == i, selfcal._ties(c, p), start, p)
    assert np.abs(step[3 + 3 * i: 6 + 3 * i]).max() > 0.05  # seen again: its correction is fitted again


def test_short_scan_says_so(reader):
    calib = wrong(reader.calibration(), turn=(0.0, -1.0 * PX, 0.0))
    out, rep = self_calibrate(reader, calib, SelfCalParams(block_s=1e6))
    assert out is calib and rep["used"] is False and "too short" in rep["reason"] and rep["judged_px"] is None


def test_widening_crossings_refuse_the_correction(reader, monkeypatch):
    calib = wrong(reader.calibration(), turn=(0.0, -1.0 * PX, 0.0))
    real = selfcal.fit_corrections

    def widening(c, planes, params=None):
        v, judged = real(c, planes, params)
        return v, {**judged, "gap_before_mm": 0.5, "gap_after_mm": 0.4, "gaps_narrower": 0.3}

    monkeypatch.setattr(selfcal, "fit_corrections", widening)
    out, rep = self_calibrate(reader, calib, SelfCalParams(min_crossings=1))
    assert out is calib and rep["used"] is False and "apart where they cross" in rep["reason"]


def test_mended_calibration_has_its_own_name(reader):
    stored = replace(wrong(reader.calibration(), turn=(0.0, -1.0 * PX, 0.0)), id="abc", created="2026-12-16T21:04:20+00:00",
                     steps={"lasers": {"created": "2026-12-16T21:02:19+00:00", "temperature_c": 22.4}})
    out, rep = self_calibrate(reader, stored)
    assert rep["used"] is True and rep["stored_id"] == "abc" == stored.id
    assert out.id not in (None, "abc") and out.created != stored.created
    out.steps["lasers"]["temperature_c"] = 0.0
    assert stored.steps["lasers"]["temperature_c"] == 22.4


def test_same_result_with_one_worker(reader):
    calib = reader.calibration()
    a, b = (line_closures(reader, calib, SelfCalParams(max_frames=6, workers=n)) for n in (1, 4))
    assert np.array_equal(a.error, b.error) and np.array_equal(a.cross, b.cross)


def test_picture_that_cannot_be_read(reader):
    class Broken:
        def __getattr__(self, k):
            return getattr(reader, k)

        def __len__(self):
            return len(reader)

        def frame(self, i):
            raise OSError("gone")

    with pytest.raises(OSError):
        line_closures(Broken(), reader.calibration())
