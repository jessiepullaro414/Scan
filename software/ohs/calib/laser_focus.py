"""How sharp and how straight one laser line is: the readings for focusing and straightening a line laser.

One laser lit, aimed at a flat plain surface (white paper, or the white margin of the calibration
board). No board pose is needed: a flat laser sheet on a flat surface draws a straight line in the
rectified picture (straight lines stay straight under the pinhole model), so a curve of the line
is the sheet's own bow (a line lens sitting crooked makes the sheet a shallow cone). It is
measured in pixels, and in millimetres when the surface's distance and the focal length are given
(``distance_mm / focal_px`` mm per pixel: the size of a pixel on a surface square to the camera at
that depth; ``distance_mm`` may be a per-pixel depth picture, then the depth AT the line is used.
A tilted surface stretches the lengths along it, so the mm figures are then approximate).

:func:`measure` reads one picture (the rectified left picture, 8-bit; grey, or colour in OpenCV's
BGR order, where the width is read on the grey picture and saturation on the brightest channel, so
a red laser that fills its own channel counts as saturated):

1. The light that is not the line is taken away. With a ``background`` picture (lasers off, or
   the pixelwise minimum of the other lasers' pictures) it is subtracted and the difference divided
   by it (scaled by its median): print under the line then no longer shapes the line's profile, as
   the line's light and the paper's are both times the print's reflectance. Without one, a grey
   opening across each direction (a structuring element :data:`OPEN_PX` long, made longer for a
   wide line: at least :data:`OPEN_PER_FWHM` line widths) estimates it: an opening along the rows
   removes every bright structure narrower than that, so a vertical line, and leaves the paper.
2. The family is the direction with the most line pixels (``vertical``: the line runs along the
   picture's columns). Rows of a vertical line (columns of a horizontal one) are then counted
   for runs of bright pixels: one run per row is a line, two in most rows are :data:`TWO_LINES`,
   more are a surface that is not plain (:data:`NOT_PLAIN`: print, the board's squares, wood).
3. A robust straight line through the bright pixels gives where to look; across the line, at
   every row (or column), the profile (smoothed by a Gaussian of :data:`SMOOTH_SIGMA_PX`, or
   :data:`SMOOTH_PER_FWHM` of the line's width when that is more, whose own width is taken out
   again in quadrature) gives the width at half its maximum (FWHM, sub-pixel by linear
   interpolation of the two half-maximum crossings; the base is the mean of the two outer tenths
   of a window at least :data:`WIN_PER_FWHM` line widths each side, so it sits beyond the line's
   tails even for a wide, badly focused line), the centre (midway between the crossings), the raw
   peak and whether a raw pixel of the line is saturated (>= :data:`SATURATED_DN`; such rows are left
   out of the width while enough others remain). The row width is turned into the width across the
   line by the cosine of the line's lean.
4. The centres give the angle to the columns (or rows), the straight-line rms and the signed bow:
   the sagitta of a quadratic through the centres over the chord, + when the middle of the line
   lies toward larger u (vertical lines) or larger v (horizontal lines) than its ends. Centres
   that scatter about a smooth curve by more than :data:`WOBBLE_PX` give no reading
   (:data:`WOBBLY`: the paper is not flat, or the line is broken up).

**Sharpness**: ``SHARP_REF_PX / FWHM`` in percent, the FWHM taken at 1280 px picture width (a
line :data:`SHARP_REF_PX` wide reads 100). It is built from the width at HALF the line's own
maximum, which does not change when the line is dimmer or brighter (a dimmer line is the same
shape scaled down). It is not fooled by flooding: a saturated line is cut flat at the top, which
makes its half-maximum width wider than the line, never narrower, so flooding can only lower the
figure. A flooded line (:data:`FLOOD_SHARE` of its profiles saturated) gives no sharpness at all
(``None``, ``flooded`` True: "Too bright for a reading"), and neither does a line whose height is
below :data:`MIN_CONTRAST_DN` or below :data:`MIN_SNR` times the picture's own noise (measured
beside the line), where a noise dip near half height would cut the width short. The sharpness
figure is a scale, not a target.

:class:`FocusTracker` keeps, per laser, a short median over the last readings and the best (narrowest)
width so far, and its verdict turns on the SEARCH, not on a number: no width counts as good in itself
(how thin a line laser can be focused depends on the module; none is assumed). The search is in mm
when every reading has a distance, else in pixels (the result then says that the paper must stay
put). "Done" is said only after the width has gone down to a minimum, stayed wider than it by
:data:`PASSED_FRAC` for :data:`PASSED_N` readings over :data:`PASSED_S` while turning on, after a
rise that built up (not a jump: :data:`BUILD_S`), and come
back to within :data:`DONE_FRAC` (plus :data:`DONE_PX`) of it, or when the user says so
(:meth:`FocusTracker.accept`). A new best after that starts the search again ("Thinner"). The
margins widen with the noise the tracker measures in its own readings, by at most :data:`NOISE_CAP`.

It is forgiving on purpose (the owner focused all four heads with a plain readout: median of 3, best
so far, "at the thinnest so far" within 5 % of the best): a gap of more than :data:`DROPOUT_S` (a
hand in the beam) only starts the short window again; a reading :data:`GLITCH_FRAC` away from the
short median is held back unless it lasts :data:`HOLD_S`; brightness and exposure are not watched (the
width at half maximum does not depend on them). The search starts again, saying why, only when the
paper moved for longer than :data:`HOLD_S`: in mm, its distance :data:`DISTANCE_MM_FRAC` away from its
distance at the best; in pixels, :data:`DISTANCE_PX_FRAC` of it or the line's length on the picture
by :data:`LENGTH_JUMP_FRAC`.

What the focusing step must hold fixed while the user turns the lens:

* the paper's distance (a pixel width changes with it one for one: :data:`DISTANCE_PX_FRAC`; the
  mm search allows :data:`DISTANCE_MM_FRAC`) and, in pixels, its tilt (:data:`LENGTH_JUMP_FRAC`);
* a line peak of about 150 to 200 (of 255), so that the best focus, the brightest, does not flood
  (exposure may step down; the width does not depend on it).

The bow targets (:data:`BOW_TARGET_PX`, :data:`BOW_TARGET_MM`) come from the owner's scanner,
Lasers-step recordings of 13 and 14 Dec 2026 (scratch diagnosis X4f' quality): the straight lasers
read 0-0.3 mm (0.2-1 px) over a 250 mm chord, the one with a crooked lens -0.5 to -1.2 mm (2-4 px).
"""
from __future__ import annotations

import collections
import math
import time
import warnings
from dataclasses import asdict, dataclass

import cv2
import numpy as np

__all__ = ["FocusReading", "FocusTracker", "measure", "VERDICTS", "BOW_TARGET_PX", "BOW_TARGET_MM"]

REF_WIDTH = 1280.0  # pixel figures (sharpness, bow target, wobble) are at this picture width
OPEN_PX = 61  # at 1280 px: wider than a focused or flooded line; longer for a wide line (OPEN_PER_FWHM)
OPEN_PER_FWHM = 3.5  # the opening at least this many line widths long (a Gaussian is ~0.2 % at 1.75 FWHM)
WIN_PX = 40  # half window across the line, at 1280 px ...
WIN_PER_FWHM = 1.6  # ... and at least this many line widths (the outer tenth then lies beyond the tails)
SATURATED_DN = 250
FLOOD_SHARE = 0.2  # this share of the profiles saturated: flooded, no width reading
MIN_CONTRAST_DN = 15.0  # line height above the paper below this: too faint to read
MIN_SNR = 8.0  # ... or below this many times the noise beside the line
MIN_PROFILES = 30  # rows (columns) the line must be read in
TWO_LINE_SHARE = 0.4  # rows with two runs, of the rows with a run
NOT_PLAIN_RUNS = 3.0  # median runs per row at or above this: the surface is not plain
TEXTURE_RATIO = 0.3  # light beside the line (90th percentile) against the line's height
WOBBLE_PX = 2.5  # at 1280 px: centres scattered more than this (rms) about a smooth curve: no reading ...
WOBBLE_PER_FWHM = 0.3  # ... or this share of the line's width, whichever is more
MAX_LEAN_DEG = 25.0  # a "line" further than this from its family's axis is not a laser line (a print edge)
MIN_LENGTH_SHARE = 0.4  # with no mask: the line must be read over this share of the picture's rows (columns)
BASE_STEP_FRAC = 0.25  # a row whose two sides differ by more than this share of the line's height: not a line row
EDGE_STEPS_PX = (10, 20, 40)  # at 1280 px: with a background, a bright pixel whose two sides differ at all these
# distances is a moved edge of the paper, not counted when the family is found
PRINT_ROWS = 0.1  # this share of the rows on an edge of print: a wobble is the print's, not the paper's
BG_FLOOR_DN = 8.0  # the background divides the difference, never by less than this ...
BG_FLOOR_SHARE = 0.15  # ... or this share of its median (dark print and the noise there)
LONG_RUN_SHARE = 0.25  # a bright run across the line longer than this share of the row is no line crossing (an edge)
WRONG_FAMILY_MIN = 30  # sampled rows (every 2nd) the other direction must cross before "draws a ... line" is said
SHARP_REF_PX = 3.0  # the sharpness scale: a line this wide (at 1280 px) would read 100; not a target
BOW_TARGET_PX = 1.0  # at 1280 px, along a line crossing most of the picture
BOW_TARGET_MM = 0.3  # over about 250 mm
SMOOTH_SIGMA_PX = math.sqrt(0.5)  # the profile's smoothing (a 1-2-1 kernel's width) ...
SMOOTH_PER_FWHM = 0.1  # ... or this share of the line's width, whichever is more
_FWHM_PER_SIGMA = 2.0 * math.sqrt(2.0 * math.log(2.0))

NO_LINE = "No laser line in view: point the laser at the white paper"
TOO_FAINT = "The line is too faint to read: dim the room or bring the paper closer"
TWO_LINES = "Two lines in view: light one laser only"
NOT_PLAIN = "The surface is not plain: aim the line at blank white paper"
WOBBLY = "Lay the paper flat: the line wobbles"
TOO_SHORT = "Too little of the line on the paper: let it cross more of the white paper"
SLANTED = "This is not a laser line: it runs at a slant. Aim the line at blank white paper"
WIDE_PRINT = "A wide line over print cannot be read: aim it at blank white paper"
MOVED = "The paper moved between the pictures: hold it still"


@dataclass
class FocusReading:
    found: bool
    reason: str | None = None  # plain words when not found (or found but too faint)
    family: str | None = None  # the direction the line runs in the picture
    angle_deg: float | None = None  # to the columns (vertical) or rows (horizontal), + clockwise in the picture
    length_px: float | None = None  # along the line
    length_share: float | None = None  # of the picture's height (vertical) or width (horizontal)
    n_profiles: int = 0
    fwhm_px: float | None = None  # median, across the line
    fwhm_p90_px: float | None = None
    fwhm_mm: float | None = None
    peak_dn: float | None = None  # median raw peak
    contrast_dn: float | None = None  # median line height above the paper
    noise_dn: float | None = None  # the noise beside the line
    saturated_share: float | None = None
    flooded: bool = False
    straight_rms_px: float | None = None
    bow_px: float | None = None
    chord_px: float | None = None
    wobble_px: float | None = None  # rms of the centres about a smooth curve
    straight_rms_mm: float | None = None
    bow_mm: float | None = None
    chord_mm: float | None = None
    distance_mm: float | None = None  # the depth used for the mm figures
    sharpness: float | None = None  # percent of a SHARP_REF_PX line; None when flooded or too faint
    texture_ratio: float | None = None
    image_width: int = 0
    background_used: bool | None = None  # False: the background was given but the lit picture was read alone

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}


def _pictures(img: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``(grey float32, brightest channel float32)`` of an 8-bit grey or BGR picture."""
    a = np.asarray(img)
    if a.dtype != np.uint8:
        raise TypeError(f"laser_focus reads 8-bit pictures, not {a.dtype}")
    if a.ndim == 3 and a.shape[2] == 1:
        a = a[:, :, 0]
    if a.ndim == 2:
        g = a.astype(np.float32)
        return g, g
    if a.ndim != 3 or a.shape[2] not in (3, 4):
        raise ValueError(f"laser_focus reads a grey or BGR picture, not shape {a.shape}")
    a = a[:, :, :3]
    return cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float32), a.max(axis=2).astype(np.float32)


def _runs(mask: np.ndarray) -> np.ndarray:
    """Runs of True per row (after dropping specks shorter than 3 px)."""
    m = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((1, 3), np.uint8)).astype(bool)
    return m[:, 0].astype(np.int32) + (m[:, 1:] & ~m[:, :-1]).sum(axis=1)


def _profiles(diff: np.ndarray, raw: np.ndarray, rows: np.ndarray, c0: np.ndarray, win: int,
              smooth_sigma: float = SMOOTH_SIGMA_PX, grey: np.ndarray | None = None) -> dict:
    """Per row (a vertical line): FWHM along the row, centre column, raw peak, saturated, height,
    noise and light beside the line (module docstring, step 3). ``grey``: the picture itself; a row
    whose two sides differ there by more than :data:`BASE_STEP_FRAC` of the line's height is not a
    line row (``step`` True: an edge of print or of the paper)."""
    W = 2 * win + 1
    J = np.arange(W)
    cols = np.round(c0).astype(np.int64)[:, None] + (J - win)[None, :]
    S0 = diff[rows[:, None], cols].astype(np.float64)
    R = raw[rows[:, None], cols]
    ks = 2 * int(math.ceil(3.0 * smooth_sigma)) + 1
    S = cv2.GaussianBlur(S0, (ks, 1), sigmaX=float(smooth_sigma), sigmaY=0.0, borderType=cv2.BORDER_REPLICATE)
    ar = np.arange(len(rows))
    nb = max(3, int(round(0.1 * W)))
    base = 0.5 * (np.median(S[:, :nb], axis=1) + np.median(S[:, -nb:], axis=1))
    edge = np.concatenate([np.diff(S0[:, :nb], axis=1), np.diff(S0[:, -nb:], axis=1)], axis=1)
    noise = 1.4826 * np.median(np.abs(edge), axis=1) / math.sqrt(2.0)
    k = S.argmax(axis=1)
    peak = S[ar, k]
    amp = peak - base
    half = base + amp / 2.0
    above = S > half[:, None]
    lo_m1 = np.where(~above & (J[None, :] < k[:, None]), J[None, :], -1).max(axis=1)
    hi_p1 = np.where(~above & (J[None, :] > k[:, None]), J[None, :], W).min(axis=1)
    ok = (lo_m1 >= 0) & (hi_p1 <= W - 1) & (amp > 0)
    a = np.clip(lo_m1, 0, W - 2)
    b = np.clip(hi_p1, 1, W - 1)
    lo, hi = a + 1, b - 1
    with np.errstate(divide="ignore", invalid="ignore"):
        left = a + (half - S[ar, a]) / (S[ar, lo] - S[ar, a])
        right = hi + (S[ar, hi] - half) / (S[ar, hi] - S[ar, b])
    run = (J[None, :] >= lo[:, None]) & (J[None, :] <= hi[:, None])
    # the centre: midway between the half-height edges (a centroid of the pixels above half height
    # locks onto pixel centres and under-reads a bow along a line that runs straight down the columns)
    centre = 0.5 * (left + right)
    fw_s = right - left
    fw = np.sqrt(np.clip(fw_s ** 2 - (_FWHM_PER_SIGMA * smooth_sigma) ** 2, 0.0, None))  # the kernel's own width out
    ok &= np.isfinite(fw) & np.isfinite(centre) & (fw > 0)
    step = np.zeros(len(rows), bool)
    if grey is not None:
        G = grey[rows[:, None], cols]
        step = np.abs(np.median(G[:, :nb], axis=1) - np.median(G[:, -nb:], axis=1)) > BASE_STEP_FRAC * np.maximum(amp, 1e-6)
        ok &= ~step
    Rr = np.where(run, R, 0.0)
    # light beside the line: outside the run widened by its own width
    wide = (J[None, :] >= (lo - (hi - lo + 1))[:, None]) & (J[None, :] <= (hi + (hi - lo + 1))[:, None])
    beside = np.where(wide, np.nan, np.abs(S0 - base[:, None]))
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # a row with nothing beside the line: NaN
        side = np.nanpercentile(beside, 90, axis=1)
    return {"ok": ok, "fwhm": fw, "centre": cols[:, 0] + centre, "peak_raw": Rr.max(axis=1),
            "sat": (Rr >= SATURATED_DN).any(axis=1), "amp": amp, "noise": noise, "side": side, "step": step}


def measure(left: np.ndarray, background: np.ndarray | None = None, family: str | None = None, *,
            distance_mm: float | np.ndarray | None = None, focal_px: float | None = None,
            mask: np.ndarray | None = None) -> FocusReading:
    """The readings of one laser line (module docstring). ``mask``: where the surface is plain (bool, the
    picture's size; None: everywhere). ``family``: the line expected ("vertical" / "horizontal"; None: found).
    ``distance_mm``: the surface's depth, one number or a picture of depths (mm, NaN where unknown).
    With a ``background`` refused as two lines or as moved (the paper moved between the pictures, so an
    edge shows in the difference), the lit picture is read alone; that reading is returned when it finds
    one line of the family (``background_used`` False), else the refusal says the paper moved ("two
    lines" only when the lit picture alone shows two lines too)."""
    out = _measure_once(left, background, family, distance_mm=distance_mm, focal_px=focal_px, mask=mask)
    if background is None:
        return out
    if out.found:
        out.background_used = True
        return out
    if out.reason in (TWO_LINES, MOVED):
        alone = _measure_once(left, None, family, distance_mm=distance_mm, focal_px=focal_px, mask=mask)
        if alone.found and (family is None or alone.family == family):
            alone.background_used = False
            return alone
        out.reason = TWO_LINES if alone.reason == TWO_LINES else MOVED
    return out


def _measure_once(left, background, family, *, distance_mm, focal_px, mask) -> FocusReading:
    img, raw = _pictures(left)
    bg = None if background is None else _pictures(background)[0]
    s = img.shape[1] / REF_WIDTH
    open_n = max(3, int(round(OPEN_PX * s)) | 1)
    win = max(5, int(round(WIN_PX * s)))
    sig = SMOOTH_SIGMA_PX
    memo: dict = {}
    out = _measure(img, raw, bg, family, mask, open_n, win, distance_mm, focal_px, sig, memo)
    first = out
    for _ in range(3):  # a wide line: a longer opening and a wider window, until they hold it
        rf = getattr(out, "_row_fwhm", None)
        if not out.found or rf is None:
            if not out.found and first.found:
                out = first  # a later pass that finds nothing: the earlier reading stands
            break
        need_open = bg is None and OPEN_PER_FWHM * rf > open_n
        need_win = WIN_PER_FWHM * rf > win
        need_sig = SMOOTH_PER_FWHM * rf > 1.2 * sig
        if not (need_open or need_win or need_sig):
            break
        sig = max(SMOOTH_SIGMA_PX, SMOOTH_PER_FWHM * rf)
        if need_open:
            open_n = int(math.ceil(OPEN_PER_FWHM * rf * 1.15)) | 1
        if need_win:
            win = int(math.ceil(WIN_PER_FWHM * rf * 1.15))
        prev, out = out, _measure(img, raw, bg, family, mask, open_n, win, distance_mm, focal_px, sig, memo)
        if not out.found and prev.found:
            out = prev
            break
    if hasattr(out, "_row_fwhm"):
        del out._row_fwhm
    return out


def _measure(img, raw, bg, family, mask, open_n, win, distance_mm, focal_px, sig, memo) -> FocusReading:
    h, w = img.shape
    s = w / REF_WIDTH
    out = FocusReading(False, image_width=int(w))
    if open_n not in memo:
        memo[open_n] = _lines(img, bg, mask, open_n)
    diffs, m, thr_of, count, edges = memo[open_n]
    drawn = max(count, key=count.get)
    fam = family if family in diffs else drawn
    if family in diffs and drawn != family and count[drawn] > max(2 * count[family], WRONG_FAMILY_MIN):
        out.reason = f"This laser draws a {drawn} line, not a {family} one"
        out.family = drawn
        return out
    out.family = fam
    r = _read_line(out, fam, diffs, m, thr_of[fam], raw, win, distance_mm, focal_px, sig, s, img, bg is not None, mask is None)
    if not r.found and edges is not None and r.reason in (TWO_LINES, NOT_PLAIN, MOVED, WOBBLY, WIDE_PRINT):
        # a moved paper edge beside the line: again without the pixels where the picture steps
        again = _read_line(FocusReading(False, family=fam, image_width=int(w)), fam, diffs, m, thr_of[fam], raw, win,
                           distance_mm, focal_px, sig, s, img, True, mask is None, drop=edges[fam])
        if again.found:
            return again
        if again.reason == MOVED:
            r.reason = MOVED
    return r


def _lines(img, bg, mask, open_n) -> tuple:
    """The light that is the line, per direction, and the bright pixels' counts (steps 1 and 2)."""
    h, w = img.shape
    m = np.ones((h, w), bool) if mask is None else np.asarray(mask, bool)
    edges = None
    if bg is not None:
        plain = np.clip(img - bg, 0, None)
        # a pixel whose two sides differ at every distance: an edge that moved, not a line
        s = w / REF_WIDTH
        edges = {}
        for fam, axis in (("vertical", 1), ("horizontal", 0)):
            e = None
            for k0 in EDGE_STEPS_PX:
                k = max(2, int(round(k0 * s)))
                st = np.abs(np.roll(img, -k, axis=axis) - np.roll(img, k, axis=axis))
                e = st if e is None else np.minimum(e, st)
            edges[fam] = e > 0.5 * plain
        # the line's light on the paper's: the print's reflectance divides out
        ref = max(float(np.median(bg)), 1.0)
        d = plain * (ref / np.maximum(bg, max(BG_FLOOR_DN, BG_FLOOR_SHARE * ref)))
        diffs = {"vertical": d, "horizontal": d}
        m_top = m & ~(edges["vertical"] | edges["horizontal"])  # the line's brightness: not from a moved edge
    else:
        diffs = {"vertical": img - cv2.morphologyEx(img, cv2.MORPH_OPEN, np.ones((1, open_n), np.uint8)),
                 "horizontal": img - cv2.morphologyEx(img, cv2.MORPH_OPEN, np.ones((open_n, 1), np.uint8))}
        m_top = m
    # the family: the direction with the most line pixels (a vertical line has runs across the rows)
    thr_of, count = {}, {}
    for fam, d in diffs.items():
        vals = d[m_top] if m_top.any() else d[m]
        top = float(np.percentile(vals, 99.9)) if vals.size else 0.0
        thr_of[fam] = max(MIN_CONTRAST_DN, 0.35 * top)
        bright = (d > thr_of[fam]) & m
        if edges is not None:
            bright &= ~edges[fam]
        dd = bright if fam == "vertical" else bright.T
        r = _runs(dd[::2])
        count[fam] = int((r > 0).sum())  # rows (columns) the line crosses
    return diffs, m, thr_of, count, edges


def _refuse(out: FocusReading, diff: np.ndarray, mk: np.ndarray, seen: bool = False) -> FocusReading:
    """No line read: no line at all, a line too faint against the picture's own noise, or too short.
    ``seen``: bright runs crossed enough rows, so something is there (not "no line")."""
    top = float(np.percentile(diff[mk], 99.9)) if mk.any() else 0.0
    dn = np.abs(np.diff(diff[::4], axis=1))[mk[::4, 1:]]
    noise = 1.4826 * float(np.median(dn)) / math.sqrt(2.0) if dn.size else 0.0
    if not seen and top < 2 * MIN_CONTRAST_DN:
        out.reason = NO_LINE
    elif top < (MIN_SNR + 3.0) * noise:
        out.reason, out.noise_dn = TOO_FAINT, noise
    else:
        out.reason = TOO_SHORT
    return out


def _read_line(out, fam, diffs, m, thr, raw, win, distance_mm, focal_px, sig, s, img, has_bg, whole,
               drop=None) -> FocusReading:
    """Steps 2 (runs) to 4 for the family ``fam``. ``has_bg``: read against a background picture (an
    edge there is the paper having moved); ``whole``: no mask (the line must cross enough of the picture);
    ``drop``: pixels left out (moved edges)."""
    diff, rw, mk = diffs[fam], raw, m
    gr = diff if has_bg else img  # the sides of the line: in the difference (static print is gone there) or the picture
    depth = np.asarray(distance_mm, np.float64) if distance_mm is not None and np.ndim(distance_mm) == 2 else None
    if fam == "horizontal":  # everything below for a vertical line
        diff, rw, mk, gr = diff.T, rw.T, m.T, gr.T
        depth = None if depth is None else depth.T
        drop = None if drop is None else drop.T
    bright = (diff > thr) & mk
    if drop is not None:
        bright &= ~drop
    # a run across the rows longer than any line crossing: an edge across the line (left out)
    L = max(3, int(LONG_RUN_SHARE * diff.shape[1]))
    bright &= ~cv2.morphologyEx(bright.astype(np.uint8), cv2.MORPH_OPEN, np.ones((1, L), np.uint8)).astype(bool)
    moved = False

    def refuse(reason: str) -> FocusReading:
        out.reason = MOVED if moved else reason
        return out

    runs = _runs(bright[::2])
    crossing = runs[runs > 0]
    if len(crossing) < MIN_PROFILES // 2:
        return refuse(_refuse(out, diff, mk).reason)
    if float(np.median(crossing)) >= NOT_PLAIN_RUNS:
        return refuse(NOT_PLAIN)
    if float(np.mean(crossing >= 2)) > TWO_LINE_SHARE:
        return refuse(TWO_LINES)
    ys, xs = np.nonzero(bright)
    vx, vy, x0, y0 = (float(v) for v in cv2.fitLine(np.column_stack([xs, ys]).astype(np.float32),
                                                    cv2.DIST_HUBER, 0, 0.01, 0.01).ravel())
    if abs(vy) < 1e-6:
        out.reason = NO_LINE
        return out
    rows = np.arange(int(ys.min()), int(ys.max()) + 1)
    c0 = x0 + (rows - y0) * vx / vy
    inside = (c0 - win >= 0) & (c0 + win <= diff.shape[1] - 1)
    rows, c0 = rows[inside], c0[inside]
    if len(rows):
        on = mk[rows, np.clip(np.round(c0).astype(int), 0, diff.shape[1] - 1)]
        rows, c0 = rows[on], c0[on]
    if len(rows) < MIN_PROFILES:
        return refuse(_refuse(out, diff, mk, seen=True).reason)
    p = _profiles(diff, rw, rows, c0, win, sig, gr)
    ok = p["ok"] & (p["amp"] >= thr * 0.5)
    stepped = float(np.mean(p["step"])) > 0.5  # most rows sit on an edge: print, or (with a background) a moved edge
    moved = stepped and has_bg
    v, u = rows[ok].astype(np.float64), p["centre"][ok]
    noise_all = float(np.median(p["noise"]))
    short = TOO_FAINT if float(np.median(p["amp"])) < max(MIN_CONTRAST_DN, MIN_SNR * noise_all) else TOO_SHORT
    if len(v) < MIN_PROFILES:
        out.noise_dn = noise_all
        return refuse(NOT_PLAIN if stepped else short)
    # outliers off a quadratic through the centres (a speck, a stray reflection)
    keep = np.ones(len(v), bool)
    for _ in range(2):
        if keep.sum() < MIN_PROFILES:
            break
        vc = v - v[keep].mean()
        q = np.polyfit(vc[keep], u[keep], 2)
        r = u - np.polyval(q, vc)
        mad = 1.4826 * float(np.median(np.abs(r[keep] - np.median(r[keep]))))
        keep = np.abs(r) <= max(3.0 * mad, 1.0 * s)
    if keep.sum() < MIN_PROFILES:
        out.noise_dn = noise_all
        return refuse(NOT_PLAIN if stepped else short)
    sel = np.flatnonzero(ok)[keep]
    v, u = v[keep], u[keep]
    vm = 0.5 * (v.min() + v.max())
    vc = v - vm
    lin = np.polyfit(vc, u, 1)
    cos_lean = 1.0 / math.sqrt(1.0 + float(lin[0]) ** 2)  # the row cut is 1/cos(lean) wider than the line
    if abs(math.degrees(math.atan(lin[0]))) > MAX_LEAN_DEG:
        return refuse(SLANTED)
    if whole and float(v.max() - v.min()) < MIN_LENGTH_SHARE * diff.shape[0]:
        return refuse(TOO_SHORT)
    q2 = np.polyfit(vc, u, 2)
    wobble = float(np.sqrt(np.mean((u - np.polyval(q2, vc)) ** 2))) * cos_lean
    amp = float(np.median(p["amp"][sel]))
    side = p["side"][sel]
    side = side[np.isfinite(side)]  # rows where the window holds nothing beside the line (a first pass on a wide line)
    texture = float(np.median(side) / max(amp, 1e-6)) if len(side) else 0.0
    if texture > TEXTURE_RATIO:
        out.texture_ratio = round(texture, 3)
        return refuse(NOT_PLAIN)
    out.wobble_px = wobble
    fw_guess = float(np.median(p["fwhm"][sel])) * cos_lean
    if wobble > max(WOBBLE_PX * s, WOBBLE_PER_FWHM * fw_guess):  # not one smooth curve: a crease, a step, a curl
        wide_on_print = WOBBLE_PER_FWHM * fw_guess > WOBBLE_PX * s and float(np.mean(p["step"])) >= PRINT_ROWS
        return refuse(WIDE_PRINT if wide_on_print else WOBBLY)
    e = u - np.polyval(lin, vc)
    c2 = float(np.polyfit(vc, e, 2)[0])
    span = float(v.max() - v.min())
    bow = -c2 * (span / 2.0) ** 2 * cos_lean  # the sagitta across the line
    chord = span / cos_lean
    sat_rows = p["sat"][sel]
    clear = ~sat_rows if (~sat_rows).sum() >= MIN_PROFILES else np.ones(len(sel), bool)
    fw_row = p["fwhm"][sel][clear]  # saturated rows read wide (cut flat at the top): left out while enough remain
    fw = fw_row * cos_lean
    sat = float(np.mean(sat_rows))
    flooded = sat >= FLOOD_SHARE
    noise = float(np.median(p["noise"][sel]))
    faint = amp < max(MIN_CONTRAST_DN, MIN_SNR * noise)
    fw_med = float(np.median(fw))
    out.found = True
    # + clockwise on the screen (y down): a vertical line leaning "/" or a horizontal one dropping to the right
    out.angle_deg = math.degrees(math.atan(lin[0])) * (-1.0 if fam == "vertical" else 1.0)
    out.length_px = chord
    out.length_share = span / float(diff.shape[0])
    out.n_profiles = int(len(v))
    out.fwhm_px = fw_med
    out.fwhm_p90_px = float(np.percentile(fw, 90))
    out.peak_dn = float(np.median(p["peak_raw"][sel]))
    out.contrast_dn = amp
    out.noise_dn = noise
    out.saturated_share = sat
    out.flooded = bool(flooded)
    out.straight_rms_px = float(np.sqrt(np.mean(e ** 2))) * cos_lean
    out.bow_px = bow
    out.chord_px = chord
    out.texture_ratio = texture
    if faint:
        out.reason = TOO_FAINT
    out.sharpness = None if (flooded or faint) else 100.0 * SHARP_REF_PX / (fw_med / s)
    z = None
    if depth is not None:
        cu = np.clip(np.round(u).astype(int), 0, depth.shape[1] - 1)
        zz = depth[v.astype(int), cu]
        zz = zz[np.isfinite(zz) & (zz > 0)]
        z = float(np.median(zz)) if len(zz) else None
    elif distance_mm:
        z = float(distance_mm)
    if z and focal_px:
        k = z / float(focal_px)
        out.distance_mm = z
        out.fwhm_mm, out.straight_rms_mm, out.bow_mm, out.chord_mm = fw_med * k, out.straight_rms_px * k, bow * k, chord * k
    out._row_fwhm = float(np.median(fw_row))  # for the window and opening (measure); not a field
    return out


# --------------------------------------------------------------------------- the live step
VERDICTS = {
    "no_reading": None,  # the reading's own reason is shown
    "flooded": "Too bright for a reading",
    "reading": "Hold on: reading",
    "thinner": "Thinner: keep turning",
    "wider": "Wider: turn the other way",
    "passed": "You passed the best: turn back a little",
    "keep": "Keep turning to see if it gets thinner",
    "steady": "Hold on: reading",
    "done": "This is the thinnest this laser has shown: done",
    "bowed": "Bowed: turn or reseat the line lens",
}
RESTART = {
    "moved": "The paper moved: starting again",
    "unit": "The distance is no longer known: starting again",
}
PX_NOTE = "Keep the paper where it is: the width is compared in pixels"
SMOOTH_N = 5  # readings in the short median
MIN_WINDOW = 3  # readings in the short window before a direction is said (also after a gap)
TREND_S = 3.0  # "thinner" / "wider": the short median against the one about this many seconds before
CHANGE_FRAC = 0.05  # a width change smaller than this (relative) is noise
DONE_FRAC = 0.05  # back within this of the best after passing it ...
DONE_PX = 0.03  # ... plus this (px at 1280 px, or its mm): "done"
PASSED_FRAC = 0.12  # wider than the best by this much ...
PASSED_N = 3  # ... for this many readings in a row ...
PASSED_S = 0.3  # ... over at least this long, after it got thinner: passed ...
BUILD_S = 1.5  # ... when the rise built up: a median between the best and that limit in this long before
DROPOUT_S = 1.0  # no reading for longer (a hand in the beam): the short window starts again, the best stays
GLITCH_FRAC = 0.4  # a reading this far from the short median is held back ...
HOLD_S = 1.0  # ... unless it lasts this long; a distance (or length) change must last this long too
DISTANCE_MM_FRAC = 0.10  # mm search: the paper's distance this far from its distance at the best: start again
DISTANCE_PX_FRAC = 0.03  # px search: a pixel width changes with the distance one for one
LENGTH_JUMP_FRAC = 0.15  # px search: the line's length on the picture this far from its length at the best
NOISE_N = 30  # readings the tracker's own noise is measured on (second differences)
NOISE_K = 5.0  # the margins are widened by this many times the short median's noise ...
NOISE_CAP = 0.08  # ... by at most this much


class _Laser:
    def __init__(self, n: int) -> None:
        self.recent: collections.deque = collections.deque(maxlen=n)  # (t, width in the search's unit, px)
        self.pending: list[tuple] = []  # readings held back as glitches
        self.jump_since: float | None = None  # since when the distance (length) has been off
        self.raw: list[float] = []  # every width fed, for the noise
        self.meds: list[tuple[float, float]] = []  # (t, short median)
        self.unit: str | None = None
        self.fed = 0
        self.first: float | None = None
        self.best: float | None = None
        self.best_px: float | None = None
        self.best_mm: float | None = None
        self.best_distance: float | None = None
        self.best_length: float | None = None
        self.above = 0
        self.above_t0: float | None = None
        self.builds = False
        self.best_t = 0.0
        self.passed = False
        self.accepted_at: float | None = None
        self.t_last: float | None = None
        self.last_px: float | None = None
        self.last_mm: float | None = None


class FocusTracker:
    """Per laser: the short median of the width (:data:`SMOOTH_N` readings), the best (narrowest) so far,
    and the verdict of the search (``VERDICTS``; module docstring). ``update(laser, reading, t)`` with
    ``t`` the picture's time in seconds (default: now). Forgiving by design: a gap (a hand in the beam),
    a glitch or a brightness change never throws the best away; only the paper moving does."""

    def __init__(self, smooth_n: int = SMOOTH_N) -> None:
        self.smooth_n = max(1, int(smooth_n))
        self._lasers: dict[str, _Laser] = {}

    def reset(self, laser: str | None = None) -> None:
        if laser is None:
            self._lasers.clear()
        else:
            self._lasers.pop(laser, None)

    def accept(self, laser: str) -> None:
        """The user says the width will not get thinner: "done" at the best from now on, until a new
        best. Nothing without a best yet."""
        st = self._lasers.get(laser)
        if st is not None and st.best is not None:
            st.accepted_at = st.best

    def best(self, laser: str) -> float | None:
        """The best width in the search's unit (mm or px at 1280 px)."""
        st = self._lasers.get(laser)
        return None if st is None else st.best

    def _restart(self, laser: str) -> _Laser:
        st = _Laser(self.smooth_n)
        self._lasers[laser] = st
        return st

    def update(self, laser: str, reading: FocusReading, t: float | None = None) -> dict:
        """``{laser, verdict, text, width_px, best_px, width_mm, best_mm, unit, note, restarted, held, gap,
        bow_px, bow_mm, flooded, passed, n}``. ``restarted``: why the search started again on this reading;
        ``held``: this reading was held back (a glitch, or the paper moving, not yet for :data:`HOLD_S`);
        ``gap``: the short window started again after no reading for :data:`DROPOUT_S`."""
        t = time.monotonic() if t is None else float(t)
        st = self._lasers.get(laser) or self._restart(laser)
        out = {"laser": laser, "verdict": "no_reading", "text": reading.reason, "width_px": st.last_px,
               "best_px": st.best_px, "width_mm": st.last_mm, "best_mm": st.best_mm, "unit": st.unit,
               "note": PX_NOTE if st.unit == "px" else None, "restarted": None, "held": False, "gap": False,
               "bow_px": reading.bow_px, "bow_mm": reading.bow_mm, "flooded": bool(reading.flooded),
               "passed": st.passed, "n": st.fed}
        if not reading.found or reading.fwhm_px is None:
            return out
        if reading.flooded:
            out.update(verdict="flooded", text=VERDICTS["flooded"])
            return out
        if reading.sharpness is None:  # too faint: the reading's own words
            return out
        s = reading.image_width / REF_WIDTH if reading.image_width else 1.0
        px = reading.fwhm_px / s
        unit = "mm" if reading.fwhm_mm is not None else "px"
        val = float(reading.fwhm_mm) if unit == "mm" else px
        length = (reading.length_px or 0.0) / s
        restarted = None
        if st.unit is not None and unit != st.unit:
            st, restarted = self._restart(laser), "unit"
        if st.t_last is not None and t - st.t_last > DROPOUT_S:  # a gap: the short window only
            st.recent.clear()
            st.pending.clear()
            st.jump_since = None
            out["gap"] = True
        st.t_last = t
        # the paper moved? (against its distance, and in px its line's length, at the best)
        lim = DISTANCE_MM_FRAC if unit == "mm" else DISTANCE_PX_FRAC
        moved = bool(reading.distance_mm and st.best_distance and abs(reading.distance_mm / st.best_distance - 1.0) > lim)
        if unit == "px" and length and st.best_length:
            moved = moved or abs(length / st.best_length - 1.0) > LENGTH_JUMP_FRAC
        if moved:
            st.jump_since = t if st.jump_since is None else st.jump_since
            if t - st.jump_since < HOLD_S:
                out.update(verdict="reading", text=VERDICTS["reading"], held=True)
                return out
            st, restarted = self._restart(laser), "moved"
            st.t_last = t
        else:
            st.jump_since = None
        # a glitch? (far from the short median): held back unless it lasts
        item = (t, val, px)
        if len(st.recent) >= MIN_WINDOW:
            m = float(np.median([r[1] for r in st.recent]))
            if abs(val / m - 1.0) > GLITCH_FRAC:
                st.pending.append(item)
                if t - st.pending[0][0] < HOLD_S:
                    out.update(verdict="reading", text=VERDICTS["reading"], held=True)
                    return out
                st.recent.clear()  # it lasted: the width really changed
                st.recent.extend(st.pending[-self.smooth_n:])
                st.pending.clear()
            else:
                st.pending.clear()
                st.recent.append(item)
        else:
            st.recent.append(item)
        st.unit = unit
        st.fed += 1
        st.raw = (st.raw + [val])[-NOISE_N:]
        w = float(np.median([r[1] for r in st.recent]))
        st.meds.append((t, w))
        st.last_px = round(float(np.median([r[2] for r in st.recent])), 2)
        st.last_mm = round(w, 3) if unit == "mm" else None
        out.update(unit=unit, note=PX_NOTE if unit == "px" else None, n=st.fed, width_px=st.last_px,
                   width_mm=st.last_mm, restarted=RESTART[restarted] if restarted else None)
        if st.first is None and len(st.recent) < self.smooth_n or len(st.recent) < min(MIN_WINDOW, self.smooth_n):
            out.update(verdict="reading", text=(RESTART[restarted] if restarted else VERDICTS["reading"]),
                       best_px=st.best_px, best_mm=st.best_mm, passed=st.passed)
            return out
        if st.first is None:
            st.first = w
        a = min(NOISE_CAP, NOISE_K * _median_noise(st.raw, self.smooth_n))  # the readings' own noise, relative
        out["noise_frac"] = round(a / NOISE_K, 4)
        if st.best is None or w < st.best:
            if st.best is not None and w < st.best * (1.0 - CHANGE_FRAC - a):
                st.passed, st.above = False, 0  # a deeper minimum: the search goes on
                if st.accepted_at is not None and w < st.accepted_at * (1.0 - CHANGE_FRAC - a):
                    st.accepted_at = None
            st.best, st.best_px, st.best_mm = w, st.last_px, st.last_mm
            st.best_distance = reading.distance_mm
            st.best_length = length or None
            st.best_t = t
        best = st.best
        went_down = st.first > best * (1.0 + CHANGE_FRAC + a)
        limit = best * (1.0 + PASSED_FRAC + a)
        if went_down and w > limit:
            if st.above == 0:
                st.above_t0 = t
                # a rise that builds: the median went through the widths between the best and the limit
                before = [m for tm, m in st.meds[:-1] if tm > st.best_t and t - BUILD_S <= tm]
                st.builds = any(best * (1.0 + CHANGE_FRAC) < m <= limit for m in before)
            st.above += 1
            if st.builds and st.above >= PASSED_N and t - st.above_t0 >= PASSED_S:
                st.passed = True
        else:
            st.above = 0
        back = [m for tm, m in st.meds if tm <= t - TREND_S]
        ref = back[-1] if back else st.first
        mm_per_px = (reading.fwhm_mm / px) if unit == "mm" and px > 0 else 1.0
        tight = w <= best * (1.0 + DONE_FRAC) + DONE_PX * mm_per_px
        at_best = w <= best * (1.0 + DONE_FRAC + a)
        if tight and (st.passed or st.accepted_at is not None):
            if reading.bow_mm is not None:
                bowed = abs(reading.bow_mm) > BOW_TARGET_MM
            else:  # the target holds for a line across most of the picture; a shorter chord bows less
                bowed = abs((reading.bow_px or 0.0) / s) > BOW_TARGET_PX * max(float(reading.length_share or 1.0), 0.25)
            v = "bowed" if bowed else "done"
        elif w < ref * (1.0 - CHANGE_FRAC - a) and at_best:  # thinner than before, and at the thinnest so far
            v = "thinner"
        elif st.passed:
            v = "passed"
        elif not went_down and (w > best * (1.0 + PASSED_FRAC + a) or w > ref * (1.0 + CHANGE_FRAC + a)):
            v = "wider"
        elif at_best:
            v = "keep"
        else:
            v = "steady"
        out.update(verdict=v, text=VERDICTS[v], best_px=st.best_px, best_mm=st.best_mm, passed=st.passed)
        if restarted:
            out["text"] = RESTART[restarted] + ". " + out["text"]
        return out


def _median_noise(vals: list[float], n: int) -> float:
    """The relative noise of a median of ``n`` readings, from the readings' second differences (which a
    steady turn of the lens does not touch): 1.25 sigma / sqrt(n) for normal noise."""
    if len(vals) < 5:
        return 0.0
    d2 = np.diff(np.log(np.asarray(vals, np.float64)), 2)
    sigma = 1.4826 * float(np.median(np.abs(d2))) / math.sqrt(6.0)
    return 1.25 * sigma / math.sqrt(max(int(n), 1))


def _med(xs: list) -> float | None:
    return float(np.median(xs)) if xs else None
