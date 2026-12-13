"""The laser step names why it cannot use the laser lines (calib_guide, 2026-12-13).

On the owner's scanner the laser step only ever said "the vertical laser line misses the white page
margin", while the real causes were (1) four lasers lit with Settings > Line lasers on Two and (2)
laser lines far too wide to measure (too bright, at 100 % with automatic exposure, and out of
focus). The live guidance must name both causes, in that order before the margin sentence, and say
nothing new on a good, thin line or with no laser lit.
"""
from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ohs.server import calib_guide as g

TWO = ("vertical", "horizontal")
FOUR = ("vertical", "horizontal", "vertical_2", "horizontal_2")
DATA = Path(__file__).parent / "data"
# the app's calib_left previews (rectified left, 640x400) from the owner's scanner:
WIDE = DATA / "laser_lines_wide_real.jpg"  # four lasers lit, Settings on Two, lines out of focus (board at 141 mm)
BRIGHT = DATA / "laser_lines_bright_real.jpg"  # four set up and lit, focused, lasers at 100 %: lines 20-24 px
OLD_V = "the vertical laser line misses the white page margin (0 points, need 15)"
OLD_H = "the horizontal laser line misses the white page margin (0 points, need 15)"
WIDE_END = " px; the app needs a thin line)"
LOWER = ("Lower the brightness of the {who}: cancel this step, lower it in Settings > Line lasers > Brightness, then "
         "start this step again (the brightness cannot change during a calibration). If the line{s} wide, focus "
         "{each} laser: turn its focus ring until its line on a wall 25 cm away is thinnest (build guide, step 14).")


def _new(problems):
    return [p for p in problems if "in view, but" in p or "too wide" in p]


def _px(sentence):
    return int(sentence.split("(about ")[1].split(" px")[0])


# --------------------------------------------------------------------------- the real pictures
def _real(path, names):
    from ohs.calib.board import CharucoSpec
    from ohs.sim.nominal import nominal_calibration

    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    assert img is not None and img.shape == (400, 640)
    det = g.BoardDetector("lasers", CharucoSpec(), nominal_calibration((640, 400)), "letter", names=names)
    d = det.detect(SimpleNamespace(image_size=(640, 400), left=img, right=img, index=0, t_host=0.0))
    assert d.T_cb is not None
    return d


def test_real_wide_lines_with_two_lasers_set():
    d = _real(WIDE, TWO)
    p = g.line_problems(d)
    assert p[0] == "2 vertical laser lines are in view, but the app is set up for 1", p
    assert p[1].startswith("the vertical laser lines are too wide to measure: too bright or out of focus (about "), p
    assert p[1].endswith(WIDE_END) and 35 <= _px(p[1]) <= 80, p  # about 50 px at 1280 px width
    assert p.index(OLD_V) > 1  # too many, then too wide, then the margin
    assert g.usable_reason(d) == p[0]
    h = g.next_hint("lasers", d, [], d.image_size, (6, 10))
    assert h["text"] == "If your scanner has four line lasers, set Settings > Line lasers to Four, then start this step again."


def test_real_wide_lines_with_four_lasers_set():
    d = _real(WIDE, FOUR)
    p = g.line_problems(d)
    assert _new(p) and not [s for s in p if "in view, but" in s], p
    assert p[0].startswith("the vertical laser lines are too wide to measure: too bright or out of focus"), p
    h = g.next_hint("lasers", d, [], d.image_size, (6, 10))
    assert h["text"] == LOWER.format(who="vertical lasers", s="s stay", each="each")


def test_real_bright_lines_with_four_lasers_set():
    d = _real(BRIGHT, FOUR)
    p = g.line_problems(d)
    assert _new(p) and not [s for s in p if "in view, but" in s], p
    wide = [s for s in p if "too wide to measure" in s]
    assert all(18 <= _px(s) <= 32 for s in wide), wide  # 20-24 px at 1280 px width
    assert "Lower the brightness" in g.next_hint("lasers", d, [], d.image_size, (6, 10))["text"]


# --------------------------------------------------------------------------- the simulator
def _sim(lasers, names, lit=None, sigma=None, dn=None, pose=0):
    from ohs.sim import board_camera as bc

    old = bc.LASER_SIGMA_PX, bc.LASER_DN
    try:
        if sigma is not None:
            bc.LASER_SIGMA_PX = sigma
        if dn is not None:
            bc.LASER_DN = dn
        cam = bc.SimBoardCamera("lasers", realtime=False, lasers=lasers)
        if lit is not None:
            cam.light(lit)
        f = cam.frame_at(cam.dwell_times()[pose])
    finally:
        bc.LASER_SIGMA_PX, bc.LASER_DN = old
    det = g.BoardDetector("lasers", cam.spec, cam.true_calibration, "letter", names=names)
    d = det.detect(f)
    assert d.T_cb is not None
    return d


def test_sim_wide_lines_are_too_wide_and_thin_ones_are_not():
    d = _sim(2, TWO, sigma=8.0, dn=2500.0)  # saturated bands far wider than the extractor takes
    p = g.line_problems(d)
    assert p[0].startswith("the vertical laser line is too wide to measure: too bright or out of focus (about "), p
    assert p[1].startswith("the horizontal laser line is too wide to measure: too bright or out of focus (about "), p
    assert p[2:] == [OLD_V, OLD_H], p
    h = g.next_hint("lasers", d, [], d.image_size, (6, 10))
    assert h["text"] == LOWER.format(who="vertical laser", s=" stays", each="the")
    assert g.line_problems(_sim(2, TWO)) == []  # the same view with thin lines: a good view


@pytest.mark.parametrize("sigma,dn", [(None, None), (1.5, 1500.0)], ids=["thin", "saturated plateau"])
def test_sim_thin_line_that_misses_nothing_new(sigma, dn):
    # only the vertical laser lit: the horizontal one is missing, so the closer look runs; the thin
    # vertical line (also one saturated to a plateau of a few px) is no cause
    d = _sim(2, TWO, lit=("vertical",), sigma=sigma, dn=dn)
    assert g.line_problems(d) == [OLD_H]
    assert g.next_hint("lasers", d, [], d.image_size, (6, 10))["text"] == (
        "Move or turn the board so the horizontal laser line crosses the white margin left or right of the pattern")


def test_sim_no_laser_the_old_sentence():
    for pose in (0, 3):
        d = _sim(2, TWO, lit=(), pose=pose)
        assert g.line_problems(d) == [OLD_V, OLD_H]
        assert g.usable_reason(d) == OLD_V
        assert g.next_hint("lasers", d, [], d.image_size, (6, 10))["text"] == (
            "Move or turn the board so the vertical laser line crosses the white margin above or below the pattern")


def test_sim_two_lasers_set_four_lit_too_many():
    # both vertical lasers of the 4-laser build lit, the app set up for two (the horizontal ones dark)
    d = _sim(4, TWO, lit=("vertical", "vertical_2"))
    p = g.line_problems(d)
    assert p[0] == "2 vertical laser lines are in view, but the app is set up for 1", p
    assert not [s for s in p if "too wide" in s] and p[-1] == OLD_H, p


def test_sim_four_lasers_set_four_lit_nothing_new():
    d = _sim(4, FOUR)
    assert g.line_problems(d) == []
    d = _sim(4, FOUR, lit=("vertical", "vertical_2"))  # the horizontal lines missing: the closer look runs
    p = g.line_problems(d)
    # the simulator's calibration has the four planes: the lines are named (the existing sentences, unchanged)
    assert p == ["the horizontal laser line misses the white page margin (0 points, need 15)",
                 "the second horizontal laser line misses the white page margin (0 points, need 15)"], p


def test_sim_one_wide_line_lit_alone():
    d = _sim(4, FOUR, lit=("vertical",), sigma=8.0, dn=2500.0)
    p = g.line_problems(d)
    assert p[0].startswith("a vertical laser line is too wide to measure: too bright or out of focus (about "), p
    assert not [s for s in p if "in view, but" in s], p
    h = g.next_hint("lasers", d, [], d.image_size, (6, 10))
    assert h["text"] == LOWER.format(who="vertical laser with the wide line", s=" stays", each="the")


# --------------------------------------------------------------------------- the manual capture notice
def test_manual_capture_notice_carries_the_reason():
    from ohs.server.calibration import CalibrationSession
    from ohs.server.protocol import ApiError

    d = _real(WIDE, TWO)
    fake = SimpleNamespace(_lock=threading.Lock(), kind="lasers", state="capturing", _latest=(None, d))
    with pytest.raises(ApiError) as e:
        CalibrationSession.capture(fake)
    assert e.value.detail == "Not captured: 2 vertical laser lines are in view, but the app is set up for 1."
    assert e.value.hint == "If your scanner has four line lasers, set Settings > Line lasers to Four, then start this step again."
    fake._latest = (None, _real(BRIGHT, FOUR))
    with pytest.raises(ApiError) as e:
        CalibrationSession.capture(fake)
    assert "too wide to measure: too bright or out of focus" in e.value.detail, e.value.detail
    assert e.value.hint.startswith("Lower the lasers' brightness: cancel this step") and "focus ring" in e.value.hint


def test_detections_made_by_hand_keep_their_words():
    # a Detection without the closer look (as the existing tests build them): the old sentences only
    img = np.zeros((800, 1280), np.uint8)
    d = g.Detection("lasers", 2, 0.0, (1280, 800), img, T_cb=np.eye(4), margin={"vertical": 40, "horizontal": 3})
    assert g.line_problems(d) == ["the horizontal laser line misses the white page margin (3 points, need 15)"]
