"""``ohs.calib.laser_focus`` (X4m): the width, bow and angle of one laser line on plain paper, and the live
step's verdicts. Synthetic pictures drawn here: a Gaussian line of known FWHM, bow and lean on paper-like
noise (the simulator's line renderer cannot draw a bowed sheet)."""
from __future__ import annotations

import math
import time

import numpy as np
import pytest

from ohs.calib import laser_focus as F

H, W = 800, 1280


def draw(family="vertical", fwhm=8.0, amp=120.0, paper=100.0, noise=2.0, bow=0.0, lean_deg=0.0, centre=None,
         start=100, stop=None, offsets=(0.0,), checker=False, seed=0, with_background=False):
    """A picture with one (or more, ``offsets``) lines. ``lean_deg``: du/dv = tan(lean) for a vertical line
    (dv/du for a horizontal one); ``bow``: px, + = the middle toward larger u (v)."""
    h, w = (H, W) if family == "vertical" else (W, H)  # drawn as a vertical line, transposed for horizontal
    rng = np.random.default_rng(seed)
    bg = paper + noise * rng.standard_normal((h, w))
    if checker:
        yy, xx = np.mgrid[0:h, 0:w]
        bg += np.where(((yy // 40) + (xx // 40)) % 2 == 0, 60.0, -60.0)
    stop = (h - 100) if stop is None else stop
    centre = w / 2 if centre is None else centre
    sigma = fwhm / (2.0 * math.sqrt(2.0 * math.log(2.0)))
    v = np.arange(h, dtype=np.float64)
    vm, half = (start + stop) / 2.0, (stop - start) / 2.0
    x = np.arange(w, dtype=np.float64)
    line = np.zeros((h, w))
    rows = (v >= start) & (v <= stop)
    for off in offsets:
        c = centre + off + math.tan(math.radians(lean_deg)) * (v - vm) + bow * (1.0 - ((v - vm) / half) ** 2)
        line[rows] += amp * np.exp(-((x[None, :] - c[rows, None]) ** 2) / (2 * sigma ** 2))
    img = np.clip(np.round(bg + line), 0, 255).astype(np.uint8)
    bgi = np.clip(np.round(bg), 0, 255).astype(np.uint8)
    if family == "horizontal":
        img, bgi = img.T.copy(), bgi.T.copy()
    return (img, bgi) if with_background else img


def test_width_bow_and_angle_of_a_vertical_line():
    r = F.measure(draw(fwhm=8.0, lean_deg=1.5, bow=0.0))
    assert r.found and r.family == "vertical", r
    assert abs(r.fwhm_px - 8.0) < 0.4, r.fwhm_px  # 5 %
    assert abs(r.angle_deg - (-1.5)) < 0.05, r.angle_deg  # "\" leans counter-clockwise on the screen
    assert abs(r.bow_px) < 0.15 and r.straight_rms_px < 0.2, (r.bow_px, r.straight_rms_px)
    assert abs(r.sharpness - 100 * F.SHARP_REF_PX / 8.0) < 2.0, r.sharpness
    assert r.length_share > 0.7 and not r.flooded and r.saturated_share == 0.0
    b = F.measure(draw(fwhm=8.0, bow=3.0))
    assert abs(b.bow_px - 3.0) < 0.2 and b.straight_rms_px > 0.5, (b.bow_px, b.straight_rms_px)
    b = F.measure(draw(fwhm=8.0, bow=-1.5))
    assert abs(b.bow_px + 1.5) < 0.2, b.bow_px


def test_a_horizontal_line_and_millimetres():
    r = F.measure(draw("horizontal", fwhm=12.0, lean_deg=1.0, bow=-2.0), distance_mm=300.0, focal_px=900.0)
    assert r.found and r.family == "horizontal", r
    assert abs(r.fwhm_px - 12.0) < 0.6 and abs(r.bow_px + 2.0) < 0.2, (r.fwhm_px, r.bow_px)
    assert abs(r.angle_deg - 1.0) < 0.05, r.angle_deg  # dropping to the right: clockwise
    assert abs(r.fwhm_mm - r.fwhm_px / 3.0) < 1e-9 and abs(r.bow_mm - r.bow_px / 3.0) < 1e-9
    assert r.chord_mm == pytest.approx(r.chord_px / 3.0)
    d = r.to_dict()
    assert d["family"] == "horizontal" and isinstance(d["fwhm_px"], float)


def test_with_a_background_picture():
    img, bg = draw(fwhm=6.0, bow=1.0, with_background=True)
    r = F.measure(img, bg)
    assert r.found and abs(r.fwhm_px - 6.0) < 0.3 and abs(r.bow_px - 1.0) < 0.2, r


def test_sharpness_ignores_brightness_and_flooding_gives_no_reading():
    bright = F.measure(draw(fwhm=8.0, amp=100.0))
    dim = F.measure(draw(fwhm=8.0, amp=40.0, seed=1))
    assert dim.found and abs(dim.sharpness - bright.sharpness) < 0.05 * bright.sharpness, (dim.sharpness, bright.sharpness)
    flood = F.measure(draw(fwhm=8.0, amp=700.0))
    assert flood.found and flood.flooded and flood.sharpness is None, flood
    assert flood.fwhm_px > 8.0  # cut flat at the top: wider, never narrower
    v = F.FocusTracker().update("vertical", flood)
    assert v["verdict"] == "flooded" and v["text"] == "Too bright for a reading"


def test_two_lines_and_a_textured_surface_are_refused():
    r = F.measure(draw(offsets=(-80.0, 80.0)))
    assert not r.found and r.reason == F.TWO_LINES, r
    r = F.measure(draw(checker=True, amp=120.0))
    assert not r.found and r.reason == F.NOT_PLAIN, r
    r = F.measure(draw(amp=0.0))
    assert not r.found and r.reason == F.NO_LINE, r


def test_a_broken_up_line_is_refused_not_read():
    # the centres jump between two pieces (a crease, a step in the surface): no width or bow from it
    a, b = draw(fwhm=10.0), draw(fwhm=10.0, centre=W / 2 + 25, seed=1)
    img = a.copy()
    img[H // 2:] = b[H // 2:]  # the lower half 25 px aside
    r = F.measure(img)
    assert not r.found and r.reason == F.WOBBLY == "Lay the paper flat: the line wobbles", r
    img = a.copy()
    img[::2] = b[::2]  # every other row aside: no reading either (and no crash)
    assert not F.measure(img).found


def test_the_wrong_family_is_said():
    r = F.measure(draw("horizontal"), family="vertical")
    assert not r.found and r.family == "horizontal" and "horizontal" in r.reason, r


def test_fast_enough_for_the_live_step():
    img = draw(fwhm=10.0, bow=1.0)
    F.measure(img)
    t0 = time.perf_counter()
    for _ in range(10):
        F.measure(img)
    dt = (time.perf_counter() - t0) / 10
    print(f"METRICS laser_focus.measure 1280x800: {1000 * dt:.1f} ms")
    assert dt < 0.2, dt  # 5 pictures a second at least


def test_the_width_is_across_the_line_at_any_lean():
    for lean in (10.0, 20.0):
        # draw() makes the profile along the rows: fwhm / cos(lean) there is 8 px across the line
        r = F.measure(draw(fwhm=8.0 / math.cos(math.radians(lean)), lean_deg=lean, bow=2.0))
        assert r.found and abs(r.fwhm_px - 8.0) < 0.25, (lean, r.fwhm_px)
        assert abs(r.angle_deg + lean) < 0.1, (lean, r.angle_deg)
        assert abs(r.bow_px - 2.0 * math.cos(math.radians(lean))) < 0.25, (lean, r.bow_px)


def test_a_faint_or_noisy_line_never_reads_thinner():
    refused = 0
    for amp in (12.0, 18.0, 25.0, 35.0, 50.0, 80.0):
        for seed in range(3):
            r = F.measure(draw(fwhm=10.0, amp=amp, noise=4.0, seed=seed))
            if r.found and r.sharpness is not None:
                assert 9.7 <= r.fwhm_px <= 10.8, (amp, seed, r.fwhm_px, r.noise_dn)
            else:
                refused += 1
                assert amp < 40.0, (amp, seed, r)
    assert refused >= 6  # amp 12 and 18 against noise 4: below MIN_SNR, no width
    r = F.measure(draw(fwhm=10.0, amp=18.0, noise=4.0))
    assert r.sharpness is None and r.reason == F.TOO_FAINT and r.noise_dn == pytest.approx(4.0, rel=0.3), r


def test_a_wide_badly_focused_line_is_not_read_thinner():
    for fw in (30.0, 40.0, 60.0):
        r = F.measure(draw(fwhm=fw, amp=100.0))
        assert r.found and 0.97 * fw <= r.fwhm_px <= 1.05 * fw, (fw, r.fwhm_px)
        img, bg = draw(fwhm=fw, amp=100.0, with_background=True)
        r = F.measure(img, bg)
        assert r.found and 0.97 * fw <= r.fwhm_px <= 1.05 * fw, (fw, "background", r.fwhm_px)
    r = F.measure(draw(fwhm=40.0, amp=40.0, noise=3.0))
    assert r.sharpness is None or r.fwhm_px >= 0.97 * 40.0, r


def test_uneven_light_and_a_partly_saturated_line():
    img = draw(fwhm=10.0, amp=80.0).astype(np.float64)
    img += np.linspace(-40.0, 40.0, W)[None, :]  # the paper lit unevenly across the picture
    r = F.measure(np.clip(img, 0, 255).astype(np.uint8))
    assert r.found and abs(r.fwhm_px - 10.0) < 0.4, r.fwhm_px
    sat = draw(fwhm=10.0, amp=120.0)
    hot = draw(fwhm=10.0, amp=400.0)
    sat[100:180] = hot[100:180]  # 80 of the 600 rows clipped: under FLOOD_SHARE, left out of the width
    r = F.measure(sat)
    assert r.found and not r.flooded and 0 < r.saturated_share < F.FLOOD_SHARE and abs(r.fwhm_px - 10.0) < 0.4, r


def test_pictures_grey_or_colour_8_bit_only():
    grey = draw(fwhm=8.0, amp=120.0)
    bgr = np.dstack([np.full_like(grey, 100), np.full_like(grey, 100), grey])  # a red line
    bgr[..., 2] = np.clip(grey.astype(np.int32) * 2, 0, 255).astype(np.uint8)  # the red channel full
    r = F.measure(bgr)
    assert r.found and r.flooded and r.sharpness is None, r  # the grey picture alone would not show it
    with pytest.raises(TypeError):
        F.measure(grey.astype(np.uint16))


def test_a_slightly_wavy_paper_is_still_read_and_the_depth_at_the_line_is_used():
    h, w = H, W
    v = np.arange(h)[:, None]
    img = draw(fwhm=10.0)
    shift = np.round(1.0 * np.sin(v / 60.0)).astype(int)  # +-1 px of wobble: a sheet lying not quite flat
    wavy = np.stack([np.roll(img[i], int(shift[i, 0])) for i in range(h)])
    r = F.measure(wavy)
    assert r.found and r.wobble_px < F.WOBBLE_PX, r
    depth = np.full((h, w), 600.0)
    depth[:, : w // 2 + 40] = 300.0  # the line (at the middle) lies on the near part
    r = F.measure(img, distance_mm=depth, focal_px=900.0)
    assert r.distance_mm == pytest.approx(300.0) and r.fwhm_mm == pytest.approx(r.fwhm_px / 3.0)


def test_a_slanted_edge_or_a_short_line_is_not_read():
    r = F.measure(draw(fwhm=8.0 / math.cos(math.radians(40.0)), lean_deg=40.0))
    assert not r.found and r.reason == F.SLANTED, r  # a print edge at 45 deg read as a thin line, on the real board
    r = F.measure(draw(fwhm=6.0, lean_deg=45.0, start=300, stop=420))
    assert not r.found, r
    short = draw(fwhm=8.0, start=300, stop=560)  # 260 of 800 rows, no mask: too little of the picture
    r = F.measure(short)
    assert not r.found and r.reason == F.TOO_SHORT, r
    mask = np.zeros((H, W), bool)
    mask[280:580] = True  # a strip that holds it (the tool's margin): read
    r = F.measure(short, mask=mask)
    assert r.found and abs(r.fwhm_px - 8.0) < 0.4, r


def _on_print(fwhm, seed=0, square=40, dark=0.25):
    """A vertical line on a printed checkerboard (dark squares reflect ``dark``), and the unlit picture."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W]
    refl = np.where(((yy // square) + ((xx + 13) // square)) % 2 == 0, 1.0, dark)
    sigma = fwhm / (2.0 * math.sqrt(2.0 * math.log(2.0)))
    v = np.arange(H, dtype=np.float64)[:, None]
    c = W / 2 + math.tan(math.radians(3.0)) * (v - H / 2)
    line = np.where((v >= 100) & (v <= H - 100), 110.0 * np.exp(-((xx - c) ** 2) / (2 * sigma ** 2)), 0.0)
    lit = refl * (130.0 + line) + 2.0 * rng.standard_normal((H, W))
    unlit = refl * 130.0 + 2.0 * rng.standard_normal((H, W))
    return np.clip(np.round(lit), 0, 255).astype(np.uint8), np.clip(np.round(unlit), 0, 255).astype(np.uint8)


def test_a_wide_line_over_print_is_read_against_a_background():
    for fw in (11.0, 14.0):
        for square in (40, 12):  # the board's squares, and its markers' bits
            lit, unlit = _on_print(fw, square=square)
            r = F.measure(lit, unlit, "vertical")
            assert r.found and abs(r.fwhm_px - fw) < 0.08 * fw, (fw, square, r.fwhm_px, r.reason, r.wobble_px)
    # a wide line that still wobbles over print gets its own words, not "lay the paper flat"
    lit, _ = _on_print(14.0)
    r = F.measure(lit, family="vertical")
    if not r.found and r.wobble_px is not None and r.wobble_px > F.WOBBLE_PX:
        assert r.reason == F.WIDE_PRINT, r


def _moved_edge(axis_of_edge, shift=6, fwhm=4.5, seed=0):
    """A vertical laser line on paper whose edge (a row, ``axis_of_edge`` 0, or a column, 1) moved by
    ``shift`` px between the unlit and the lit picture (the paper held by hand)."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W]
    pos = yy if axis_of_edge == 0 else xx
    at = 700 if axis_of_edge == 0 else 900
    paper_lit, paper_unlit = pos < at + shift, pos < at
    sigma = fwhm / (2.0 * math.sqrt(2.0 * math.log(2.0)))
    line = 110.0 * np.exp(-((xx - W / 2) ** 2) / (2 * sigma ** 2)) * ((yy >= 60) & (yy <= H - 60))
    lit = np.where(paper_lit, 150.0 + line, 40.0 + 0.27 * line) + 2.0 * rng.standard_normal((H, W))
    unlit = np.where(paper_unlit, 150.0, 40.0) + 2.0 * rng.standard_normal((H, W))
    return np.clip(np.round(lit), 0, 255).astype(np.uint8), np.clip(np.round(unlit), 0, 255).astype(np.uint8)


def test_a_moved_paper_edge_is_never_read_as_the_line():
    for axis in (0, 1):
        lit, unlit = _moved_edge(axis)
        for fam in (None, "vertical"):
            r = F.measure(lit, unlit, fam)
            assert (r.found and r.family == "vertical" and abs(r.fwhm_px - 4.5) < 0.3) or \
                (not r.found and r.reason == F.MOVED), (axis, fam, r.found, r.family, r.fwhm_px, r.reason)
            assert not (r.found and r.family == "horizontal"), (axis, fam)


def test_a_band_only_in_the_difference_falls_back_to_the_lit_picture():
    # the paper moved between the pictures: beside the line a 6 px band shows only in the difference
    lit, unlit = draw(fwhm=4.5, with_background=True)
    unlit = unlit.copy()
    unlit[:, 300:306] = np.clip(unlit[:, 300:306].astype(int) - 60, 0, 255).astype(np.uint8)
    for fam in (None, "vertical"):
        r = F.measure(lit, unlit, fam)
        assert r.found and r.family == "vertical" and abs(r.fwhm_px - 4.5) < 0.3, (fam, r.reason)
        assert r.background_used is False, r
    r = F.measure(*draw(fwhm=4.5, with_background=True))
    assert r.found and r.background_used is True
    # two lines in the lit picture itself: still "two lines"
    lit2, unlit2 = draw(fwhm=4.5, offsets=(-80.0, 80.0), with_background=True)
    assert F.measure(lit2, unlit2).reason == F.TWO_LINES


def test_a_later_pass_that_finds_nothing_keeps_the_first_reading(monkeypatch):
    calls = []
    real = F._measure

    def fake(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            return real(*a, **k)
        return F.FocusReading(False, reason=F.WOBBLY, image_width=W)
    monkeypatch.setattr(F, "_measure", fake)
    r = F.measure(draw(fwhm=30.0))  # wide: a second pass with a longer opening
    assert len(calls) >= 2 and r.found and r.fwhm_px > 20.0, (len(calls), r.reason)


def test_the_wrong_family_needs_enough_of_the_line():
    img = draw("horizontal", fwhm=6.0)
    mask = np.zeros(img.shape, bool)
    mask[:, 600:650] = True  # a short strip of a horizontal line: 25 sampled columns
    r = F.measure(img, family="vertical", mask=mask)
    assert "draws a horizontal line" not in (r.reason or ""), r


def _reading(w, bow=0.2, flooded=False, mm_per_px=None, distance=None, light=1200.0, length=600.0):
    return F.FocusReading(True, family="vertical", fwhm_px=w, sharpness=None if flooded else 100 * 3 / w,
                          flooded=flooded, bow_px=bow, length_share=0.8, length_px=length, image_width=1280,
                          contrast_dn=light / w, distance_mm=distance,
                          fwhm_mm=None if mm_per_px is None else w * mm_per_px,
                          bow_mm=None if mm_per_px is None else bow * mm_per_px)


def _run(widths, noise=0.0, seed=0, laser="v", tracker=None, dt=0.1, **kw):
    rng = np.random.default_rng(seed)
    t = tracker or F.FocusTracker()
    outs = [t.update(laser, _reading(w * (1.0 + noise * rng.standard_normal()), **kw), t=k * dt)
            for k, w in enumerate(widths)]
    return [o["verdict"] for o in outs], outs, t


def _search(top=20.0, low=10.0, over=14.0, rate=0.06):
    """Down from ``top`` to ``low``, on past it to ``over``, held, back to ``low``, held (relative ``rate`` a reading)."""
    seq, w = [top] * 5, top
    while w > low:
        w = max(low, w * (1.0 - rate)); seq.append(w)
    seq += [low] * 5
    while w < over:
        w = min(over, w * (1.0 + rate)); seq.append(w)
    seq += [over] * 5
    while w > low:
        w = max(low, w * (1.0 - rate)); seq.append(w)
    return seq + [low] * 8


def test_the_tracker_follows_the_search_not_a_number():
    assert not hasattr(F, "WIDTH_TARGET_PX")  # no width is good in itself
    for seed in range(5):
        got, outs, t = _run(_search(), noise=0.02, seed=seed)
        assert got[:4] == ["reading"] * 4  # no direction before a median of SMOOTH_N readings
        assert "thinner" in got[:20] and "passed" in got and got[-1] == "done", (seed, got)
        first_passed = got.index("passed")
        assert "done" not in got[:first_passed], (seed, got)
        assert outs[-1]["text"] == "This is the thinnest this laser has shown: done"
        assert outs[-1]["unit"] == "px" and outs[-1]["note"] and outs[-1]["best_px"] == pytest.approx(10.0, rel=0.06)
    # the search in mm when every reading has a distance; width now and best so far both ways
    got, outs, t = _run(_search(), noise=0.0, mm_per_px=0.25, distance=300.0)
    assert outs[-1]["unit"] == "mm" and outs[-1]["note"] is None and got[-1] == "done"
    o = next(o for o in outs if o["verdict"] == "passed")
    assert o["width_mm"] > o["best_mm"] == pytest.approx(2.5) and o["width_px"] > o["best_px"] == pytest.approx(10.0)


def test_no_false_done_or_passed_on_a_noisy_steady_line():
    for noise in (0.03, 0.08):  # per reading; the margins widen with the noise the tracker measures itself
        for seed in range(5):
            got, _, _ = _run([12.0] * 300, noise=noise, seed=seed)
            assert "done" not in got and "passed" not in got, (noise, seed, [g for g in got if g in ("done", "passed")])
    # thin from the first reading but never turned past a minimum: never "done"
    got, _, t = _run([6.0] * 30, noise=0.01)
    assert "done" not in got and got[-1] in ("keep", "steady"), got
    t.accept("v")  # the user says it gets no thinner
    assert t.update("v", _reading(6.0), t=3.1)["verdict"] == "done"
    # accept() before any reading does nothing
    t = F.FocusTracker()
    t.accept("h")
    got, _, _ = _run([9.0] * 12, tracker=t, laser="h")
    assert "done" not in got, got


def test_slow_fast_and_wrong_way_turning():
    slow = [20.0 * 0.99 ** k for k in range(40)]  # 1 % a reading
    for seed in range(3):
        got, _, _ = _run(slow, noise=0.01, seed=seed)
        assert got.count("thinner") >= 10 and "wider" not in got and "passed" not in got, (seed, got)
    fast = [20.0] * 5 + [12.0] * 6 + [9.0] * 6
    got, _, _ = _run(fast, noise=0.02)
    assert "thinner" in got and "done" not in got, got
    wrong = [14.0] * 5 + [14.0 * 1.04 ** k for k in range(1, 12)]
    for seed in range(3):
        got, _, _ = _run(wrong, noise=0.02, seed=seed)
        assert "wider" in got and "passed" not in got and "done" not in got, (seed, got)
    assert F.VERDICTS["wider"] == "Wider: turn the other way"


def test_a_new_best_after_passed_says_thinner_not_done():
    seq = _search()[:-8] + [10.0 * 0.92 ** k for k in range(1, 6)]  # a second, deeper minimum
    got, _, _ = _run(seq)
    i = len(_search()) - 8
    assert "passed" in got[:i] and got[i + 1:].count("thinner") >= 2 and "done" not in got[i + 2:], got[i - 3:]


def test_the_tracker_starts_again_only_when_the_paper_moved():
    # a gap (a hand in the beam) keeps the best: only the short window starts again
    got, outs, t = _run(_search())
    best = t.best("v")
    o = t.update("v", _reading(10.0), t=len(got) * 0.1 + 2.3)
    assert o["gap"] and o["restarted"] is None and t.best("v") == best, o
    later = [t.update("v", _reading(10.0), t=len(got) * 0.1 + 2.3 + 0.1 * k) for k in range(1, 5)]
    assert later[-1]["verdict"] == "done" and not any(x["restarted"] for x in later), later[-1]
    # the light (exposure stepping down, the line getting brighter) is not watched
    _, outs, t = _run([12.0] * 8)
    for k in range(10):
        o = t.update("v", _reading(12.0, light=2400.0), t=0.9 + 0.1 * k)
        assert o["restarted"] is None, o
    # mm: the distance against the distance at the best; 5 % is no move, 15 % held for 1 s is
    _, _, t = _run([12.0] * 8, distance=300.0, mm_per_px=0.25)
    for k in range(15):
        assert t.update("v", _reading(12.0, distance=315.0, mm_per_px=0.25), t=0.8 + 0.1 * k)["restarted"] is None
    _, _, t = _run([12.0] * 8, distance=300.0, mm_per_px=0.25)
    o = [t.update("v", _reading(12.0, distance=345.0, mm_per_px=0.25), t=0.8 + 0.1 * k) for k in range(12)]
    assert o[0]["held"] and o[9]["best_mm"] is not None and not any(x["restarted"] for x in o[:10]), o[0]
    assert any(x["restarted"] == "The paper moved: starting again" for x in o[10:]), o[-1]
    # px: the length of the line (3 % of the distance when one is given), the best kept unless it holds 1 s
    _, _, t = _run([12.0] * 8)
    best = t.best("v")
    o = [t.update("v", _reading(12.0, length=800.0), t=0.8 + 0.1 * k) for k in range(5)]
    assert all(x["held"] for x in o) and t.best("v") == best
    assert t.update("v", _reading(12.0), t=1.3)["restarted"] is None and t.best("v") == best
    # focusing alone is no change
    got, outs, _ = _run(_search())
    assert not any(o["restarted"] for o in outs)


def test_a_glitch_is_held_back_and_a_jump_is_not_a_pass():
    got, outs, t = _run([12.0] * 10)
    best = t.best("v")
    o = t.update("v", _reading(30.0), t=1.0)  # one odd reading: held back, not fed
    assert o["held"] and o["verdict"] == "reading" and t.update("v", _reading(12.0), t=1.1)["width_px"] == 12.0
    assert t.best("v") == best
    # a sudden jump (a hand at the edge of the beam) for under a second: never "passed"
    seq = [20.0 * 0.94 ** k for k in range(12)] + [10.0] * 6  # down to the minimum
    got, outs, t = _run(seq + [13.0] * 8 + [10.0] * 10)
    assert "passed" not in got and "done" not in got, got[-20:]
    # a width that really changed is taken after a second
    got, outs, t = _run([12.0] * 10 + [30.0] * 15)
    assert outs[-1]["width_px"] == pytest.approx(30.0) and not outs[-1]["held"]


def test_the_noise_widening_is_capped_and_done_is_tight():
    assert F.NOISE_CAP <= 0.08
    rng = np.random.default_rng(3)
    noisy = [12.0 * (1.0 + 0.3 * rng.standard_normal()) for _ in range(40)]  # a wild start
    got, outs, t = _run(noisy + _search(top=12.0, low=6.0, over=8.0))
    assert outs[-1]["noise_frac"] * F.NOISE_K <= F.NOISE_CAP + 1e-9
    for o in outs:
        if o["verdict"] == "done":
            assert o["width_px"] <= o["best_px"] * (1 + F.DONE_FRAC) + F.DONE_PX + 0.01, o


def test_the_trend_looks_back_in_seconds():
    # at 20 readings a second the same turn of the lens must still read "thinner" (3 s back, not 10 readings)
    slow = [20.0 * 0.997 ** k for k in range(200)]  # 6 % a second at 20 readings a second
    got, _, _ = _run(slow, dt=0.05)
    assert got.count("thinner") > 50, got.count("thinner")


# the owner's focusing of laser v2 (14 Dec 2026, 8 readings a second, gaps where a hand was in the beam):
# (seconds, width px) up to 17 s, numbers only
OWNER_V2 = [
    (0.06, 5.95), (0.23, 9.04), (0.43, 5.20), (0.53, 8.63), (0.65, 10.35), (0.76, 8.26), (0.87, 26.27), (1.00, 14.23),
    (1.11, 15.58), (1.22, 18.61), (1.34, 14.34), (1.45, 14.23), (1.56, 21.96), (1.67, 10.96), (1.80, 10.61), (1.91, 12.17),
    (2.02, 10.06), (2.14, 16.23), (2.25, 16.63), (2.37, 11.70), (2.47, 39.07), (2.60, 35.77), (2.72, 41.69), (2.84, 31.06),
    (2.95, 35.25), (3.06, 53.69), (3.26, 43.56), (3.39, 22.55), (3.49, 16.19), (3.61, 40.73), (3.72, 17.72), (3.85, 11.09),
    (3.96, 9.43), (4.07, 9.22), (4.20, 8.32), (4.31, 12.21), (4.43, 10.65), (4.54, 11.83), (4.65, 12.20), (4.76, 16.53),
    (4.87, 18.25), (5.00, 20.82), (5.11, 19.76), (5.23, 15.43), (5.34, 13.38), (5.45, 14.32), (5.57, 17.16), (5.70, 20.98),
    (5.82, 35.75), (5.93, 33.81), (6.04, 24.87), (6.15, 34.47), (6.28, 31.08), (6.39, 33.24), (6.50, 5.71), (6.62, 5.31),
    (6.73, 5.40), (6.84, 5.02), (6.95, 5.01), (7.06, 4.61), (7.18, 4.62), (7.29, 4.63), (7.42, 4.58), (7.53, 4.49),
    (7.64, 4.49), (7.75, 4.60), (7.87, 4.50), (7.98, 4.51), (8.09, 4.58), (8.22, 4.56), (8.33, 4.54), (8.44, 4.61),
    (8.55, 4.58), (8.67, 4.50), (8.78, 4.53), (8.89, 4.64), (9.62, 35.71), (9.74, 32.86), (9.85, 25.95), (9.96, 23.00),
    (10.07, 24.55), (10.18, 27.11), (10.30, 26.68), (10.41, 7.55), (10.52, 5.60), (10.63, 4.63), (10.75, 4.46), (10.86, 4.50),
    (10.97, 4.48), (11.08, 4.48), (11.19, 4.52), (11.31, 4.47), (11.43, 4.58), (11.55, 4.49), (11.66, 4.53), (11.77, 4.47),
    (11.88, 4.48), (12.00, 4.49), (12.10, 4.49), (12.23, 4.49), (12.34, 4.49), (12.46, 4.55), (12.57, 4.63), (12.70, 4.63),
    (12.81, 4.66), (12.92, 4.60), (13.03, 4.68), (13.14, 4.78), (13.26, 4.98), (13.37, 5.32), (13.48, 5.42), (13.59, 5.32),
    (13.71, 5.18), (13.84, 5.07), (13.94, 4.97), (14.06, 4.82), (14.18, 4.83), (15.21, 4.60), (15.32, 4.51), (15.46, 4.47),
    (15.58, 4.56), (15.69, 4.55), (15.80, 4.59), (15.91, 4.63), (16.04, 4.63), (16.17, 4.64), (16.27, 4.52), (16.39, 4.53),
    (16.50, 4.50), (16.60, 4.49), (16.71, 4.64), (16.82, 4.55), (16.94, 4.54),
]


def test_the_owners_real_focusing_keeps_the_best_and_ends_done():
    t = F.FocusTracker()
    outs = [t.update("v2", _reading(w, length=None), t=s) for s, w in OWNER_V2]
    got = [o["verdict"] for o in outs]
    assert not any(o["restarted"] for o in outs)
    assert t.best("v2") == pytest.approx(4.48, abs=0.05)  # the thinnest it showed (median of 5)
    i_thin = got.index("thinner")
    assert OWNER_V2[i_thin][0] < 8.0, OWNER_V2[i_thin]
    assert "done" not in got[: got.index("passed")]  # the rise to 5.4 px at 13.5 s is the pass
    assert 13.0 < OWNER_V2[got.index("passed")][0] < 14.5
    assert got[-1] == "done" and outs[-1]["text"] == "This is the thinnest this laser has shown: done"


def test_at_the_minimum_but_bowed_and_too_bright():
    got, outs, t = _run(_search(), bow=3.0)
    assert outs[-1]["text"] == "Bowed: turn or reseat the line lens"
    got, outs, t = _run(_search(), bow=2.0, mm_per_px=0.1)
    assert got[-1] == "done"  # 0.2 mm
    best = t.best("v")
    out = t.update("v", _reading(9.0, flooded=True), t=10.0)
    assert out["text"] == "Too bright for a reading" and t.best("v") == best
