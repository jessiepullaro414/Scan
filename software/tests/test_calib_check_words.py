"""BRIEF6 8: the calibration check tells what it found, in plain sentences with the number and what to do.

The engine's check verdicts are written for the log ("left/right height mismatch 0.48 px ... (want
< 0.3 px)"): the user-words filter withheld them and the owner saw only "The calibration could not
be worked out from these views". Every reason the check can give gets its own sentence, built from
the check's numbers, that passes the filter.
"""
from __future__ import annotations

import pytest

from ohs.server.calib_results import build_result
from ohs.server.protocol import _NOT_PLAIN, plain_reason

GENERIC = "could not be worked out"
STEREO_OK = {"ok": True, "mean_abs_dv_px": 0.12, "scale_error_pct": 0.1, "verdict": "good"}
LASERS_OK = {"ok": True, "lasers": {"vertical": {"ok": True, "median_abs_mm": 0.08, "verdict": "good"}}}
IMU_NONE = {"ok": None, "verdict": "no motion sensor calibration or no motion sensor samples"}


def _verdict(stereo=STEREO_OK, lasers=LASERS_OK, imu=IMU_NONE, engine="see the log"):
    rep = {"stereo": stereo, "lasers": lasers, "imu": imu, "ok": False, "verdict": engine}
    r = build_result("check", None, rep, sim=False)
    assert r["grade"] == "poor" and r["headline"] == "The calibration needs attention", r
    v = r["verdict"]
    # the filter's words test (its length limit is for one caught message; several findings are longer)
    assert GENERIC not in v and not _NOT_PLAIN.search(v), v
    assert all(plain_reason(s, "GENERIC") == s for s in v.split(". ")), v
    return v


def test_the_height_mismatch_says_the_number_and_what_to_do():
    st = {"ok": False, "mean_abs_dv_px": 0.48, "scale_error_pct": 0.1,
          "verdict": "left/right height mismatch 0.48 px is too large (want < 0.3 px): the cameras may have moved or "
                     "the calibration belongs to another scanner or resolution; recalibrate"}
    assert _verdict(stereo=st, engine="cameras: " + st["verdict"]) == (
        "The left and right pictures no longer line up (0.48 px apart in height; under 0.3 px is wanted): calibrate "
        "the cameras again (step 4). The lasers and the motion sensor are kept when they still fit.")


@pytest.mark.parametrize("scale, words", [(0.81, "0.81 % too large"), (-0.62, "0.62 % too small")])
def test_a_scale_error_says_the_number_and_what_to_do(scale, words):
    st = {"ok": False, "mean_abs_dv_px": 0.1, "scale_error_pct": scale,
          "verdict": f"the cameras' scale is off by {scale:.2f} %: check the printed square size (print at 100 %) and "
                     "recalibrate"}
    assert _verdict(stereo=st) == (f"The cameras measure the board {words} (within 0.5 % is wanted): check that the "
                                   "board was printed at 100 % (the 100 mm bar), then calibrate the cameras again "
                                   "(step 4).")


def test_no_board_in_both_pictures():
    st = {"ok": False, "mean_abs_dv_px": None, "verdict": "the board was not found in both images of any pair"}
    assert _verdict(stereo=st) == ("The board was not found in both the left and the right picture: hold the whole "
                                   "board in view of both cameras, then run the check again.")


def test_each_laser_off_its_plane_or_not_seen():
    la = {"ok": False, "lasers": {
        "vertical": {"ok": True, "median_abs_mm": 0.07, "verdict": "good"},
        "vertical_2": {"ok": False, "median_abs_mm": 0.62, "verdict": "median distance 0.62 mm to the calibrated "
                       "vertical_2 plane (want < 0.5 mm): the laser may have moved; recalibrate the laser lines"},
        "horizontal": {"ok": False, "n_points": 0, "verdict": "the horizontal line was not seen on the board"}}}
    assert _verdict(lasers=la, engine="lasers: vertical_2: median distance ...") == (
        "The second vertical laser line lies 0.62 mm from where the calibration puts it (under 0.5 mm is wanted): "
        "the laser may have moved; calibrate the lasers again (step 5). The horizontal laser line was not seen on the "
        "board: hold the board so every laser line crosses the white margin, then run the check again.")


def test_the_motion_sensor():
    imu = {"ok": False, "median_residual_deg": 0.31,
           "verdict": "the motion sensor and the board rotations disagree by 0.31 deg per frame (want < 0.15 deg): "
                      "recalibrate the motion sensor"}
    assert _verdict(imu=imu) == ("The motion sensor and the board's turning disagree by 0.31° per frame (under 0.15° "
                                 "is wanted): calibrate the motion sensor again (step 6).")


def test_the_quoted_limits_are_the_limits_the_check_applies(monkeypatch):
    """Review: a sentence quotes the threshold the engine applies (its constant), not a copy."""
    import inspect

    from ohs.app import calib_flow
    from ohs.calib import laser_planes, stereo
    from ohs.server import calib_results as cr

    monkeypatch.setattr(laser_planes, "CHECK_OK_MEDIAN_MM", 0.4)
    monkeypatch.setattr(calib_flow, "IMU_CHECK_OK_DEG", 0.2)
    la = {"ok": False, "lasers": {"vertical": {"ok": False, "median_abs_mm": 0.45, "verdict": "x"}}}
    imu = {"ok": False, "median_residual_deg": 0.31, "verdict": "x"}
    v = _verdict(lasers=la, imu=imu)
    assert "(under 0.4 mm is wanted)" in v and "(under 0.2° is wanted)" in v, v
    # the cameras' limits are numbers in rectification_check (no constant there): the same numbers here
    src = inspect.getsource(stereo.rectification_check)
    assert f"mean_abs < {cr.RECT_DV_PX}" in src and f"abs(scale_err) < {cr.RECT_SCALE_PCT}" in src


def test_a_positive_scale_error_is_a_board_measured_too_large():
    """``scale_error_pct`` is (measured / printed - 1) x 100 in ``rectification_check``: positive = too large."""
    import inspect

    from ohs.calib import stereo

    src = inspect.getsource(stereo.rectification_check)
    assert "d_est[sel] / d_true[sel]" in src and "(np.median(scale_ratios) - 1.0) * 100.0" in src


def test_several_findings_are_all_told_cameras_first():
    st = {"ok": False, "mean_abs_dv_px": 0.48, "scale_error_pct": 0.1, "verdict": "x"}
    imu = {"ok": False, "median_residual_deg": 0.31, "verdict": "x"}
    v = _verdict(stereo=st, imu=imu)
    assert v.startswith("The left and right pictures") and v.endswith("(step 6)."), v
