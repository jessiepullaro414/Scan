"""Round retro-reflective targets: find them in one grey image and place their centres to a fraction of a pixel.

A target is a round retro-reflective dot (3 or 6 mm) inside a black ring, lit by LEDs around the lens
(``docs/REV2_STUDY.md`` A2, A3; ``docs/ENGINE_PLAN.md`` X23). In the image it is a small, very bright,
sharply edged ellipse on a dark ring. :func:`detect_targets` returns, per image, arrays of one length N
(:class:`TargetDetections`, the contract with ``ohs/track/dot_targets.py``): ``uv`` the centres, ``axes``
the half axes (major, minor), ``angle`` of the major axis, ``sigma_px`` the centre's own 1 sigma, ``peak``
and ``saturated``. Pixel coordinates are the engine's (``laser.py``, ``geometry.pixels_to_rays``): the
centre of pixel ``img[v, u]`` is at ``(u, v)``, integers. Images are uint8, uint16 or float, in grey levels
of ``TargetParams.full_scale`` (255: 8-bit DN; a uint16 image above 255 needs it stated, else ValueError;
signed, bool and other types raise). They are worked on as 8-bit DN, so every DN setting below is one of 8
bits. NaN or infinite pixels are allowed: a candidate touching one is rejected as ``invalid``, and
:attr:`TargetDetections.warnings` says so (and when a quarter of the image or more clips).

How:

1. **Candidates.** A grey opening with a 3 x 3 square (``open_px``) weakens the projector's dots (2-3 px)
   and thin laser lines. The local background is the darkest pixel of the ``seed_px`` (31 px) square
   around each pixel: a dot is brighter than its own dark ring, whatever the surface beyond (a dot on white
   paper at 250 DN, or beside a part that clips, is seeded; a uniform lit surface is not). Pixels of the
   opened image ``seed_contrast_dn`` (40 DN) over it, and at least ``seed_min_dn``, are grouped into
   connected components; each gives a first centre and ellipse from its second moments. Cheap gates on
   these (border, size, axis ratio). A component that fails them may be a dot joined to a bright laser
   line across its ring: it is opened with discs of ``split_px`` (7, then 11 px), which take the line away
   and keep a wider dot, and the pieces are tried again (the component's rejection is then taken back).
   Then the contrast against the local background, and the ring, contrast and flatness levels (step 4) on
   the first ellipse, ``early_slack`` looser, drop nearly all projector dots before any fitting; all are
   counted under the gates' reasons.
2. **A first ellipse from edge points.** Rays (about one per pixel of perimeter, 32 to 128) are cast
   from the first centre across the expected edge; along each the image's gradient (Scharr) projected on
   the ray is sampled and its most negative value (the brightness falling outward) placed between samples
   by a parabola. A conic with ``A + C = 1`` is fitted to these points by least squares with Sampson
   weights, three rounds, dropping points beyond ``outlier_k`` robust sigmas; then again from the fitted
   ellipse with a narrower window. Only a falling edge counts, so the black ring's outer edge and a
   bright surface beyond the ring are never taken. These points carry a pixel-locking error of 0.03-0.1
   px (bilinear sampling of a discrete gradient), so they serve the gates and the next step's starting
   ellipse (the private ``_detect(..., "edge")`` returns their centre, for the comparison in the tests).
3. **The centre: a dual conic on the edge's gradients** (Ouellet and Hebert, "Precise ellipse estimation
   without contour point extraction", 2009). Every pixel within a band of the ellipse (``dual_band`` of
   the radius, at least 2 px and 3 sigma of the edge's blur, estimated from its slope) whose gradient
   points inward (within acos ``dual_min_cos``) gives the line through it across its gradient; the dual
   conic ``l^T C* l = 0`` (``C*_33 = 1``) is fitted to these lines by linear least squares, each weighed by
   ``|gradient|`` (``dual_weight_power``; the square gives twice the error on saturated discs); its centre
   is ``(C*_13, C*_23)``. Two rounds. No pixel is interpolated, and the ring's outer edge, a bright
   surface beyond it and the dots on the ring (their gradients point outward or sideways) take no part.
   (``_detect(..., "centroid")``: an intensity-weighted centroid, for the comparison only; its sigma is
   not calibrated.)
4. **Gates**, in this order; a candidate is counted under the first that rejects it, and
   :attr:`TargetDetections.rejected` holds the counts, so nothing is dropped silently:

   * ``invalid``: a NaN or infinite pixel within the candidate's reach.
   * ``fit``: the conic is no ellipse (or not finite), fewer than ``min_edge_share`` of the rays found an
     edge that the fit kept, the ray points lie farther than ``max_fit_rms_px`` (RMS) from it, or the dual
     conic failed or moved the centre by more than 0.3 of the radius: not a round sharp disc (a blob, a
     square, a line piece, a merged pair, a disc cut by a shadow). (Checked before ``border``, so a failed
     fit is never counted as a border case; the second ``fit`` check, on the ray points, comes after
     ``axis_ratio``.)
   * ``border``: the ellipse plus the reach of its rays and ring samples comes closer than
     ``border_px`` to the image's edge (also any component touching it). A disc cut by the edge has its
     edge on one side only: its centre would be wrong by up to its radius.
   * ``size``: the major diameter outside ``[min_diameter_px, max_diameter_px]`` (4 to 120 px). Under
     4 px a disc has too few edge pixels for a centre of a few hundredths of a pixel.
   * ``axis_ratio``: minor / major under ``min_axis_ratio`` (0.4, a dot tilted about 66 degrees from the
     line of sight). Beyond that the film's return falls steeply (retro-reflective film is rated to
     entrance angles of about 40-60 degrees), the centre's error grows (0.03 px at 65 degrees saturated
     against 0.016 at 45), and laser-line pieces and pairs of dots look alike.
   * ``contrast``: the disc's level ``peak`` (the median at 0.15 and 0.3 of its radius: a projector dot or
     a laser line on the disc moves it little) less the ``ring`` level under ``min_contrast_dn`` (20 DN), or
     the ring brighter than both ``max_ring_frac`` (0.1) of the level and ``ring_black_dn`` (12 DN). The
     ring level is the darkest of four radii 1.5 to 1.5 + max(1.5, 0.4 r) px outside the edge (each its
     25th percentile), so a narrow ring with a lit surface beyond still reads as the ring. A target's ring
     is black (2.5 to 7.6 DN in the simulator's frames); a projector dot that saturates on a white surface
     has the lit surface around it, and a bright patch without a ring is no target.
   * ``hidden``: something nearer covers part of the target (:func:`_cut_arc`): its ring lit along an arc
     longer than ``hidden_frac`` (15 %) of the disc's perimeter and than ``hidden_min_px`` (10 px), or its edge
     cut or out of place along more than ``hidden_moved_px`` (3 px), or its ring *covered* along an arc longer
     than ``cover_frac`` (5 %) of the perimeter: lit against the opposite side at every one of ``cover_px`` (2 to
     9.5 px) beyond the edge, as a nearer thing over the ring and beyond it is, and a laser line across the ring
     (a band a few px wide) is not. A short lit arc alone is left to the tracker, which knows whether a laser line
     explains it (``lit_px``; ``ohs.track.dot_targets.lit_unexplained``): on a small target a line across the ring
     lights 4 to 7 px, harmlessly (x23h review, R3). Over the 31 recordings of x23h (117,022 detections the
     detector kept before), the covered arc refuses 54 views matched to a target, every one more than 0.1 px off
     (median 0.49 px on the ball bar, 0.63 on the walls and the panel).
   * ``bright_line``: a line on the film brighter than the film's own return. The film sends a laser's light
     back to the laser, so the camera beside it sees the line clipped over an unsaturated dot, and the line's
     sides pass for the dot's edge (x23h: the right eye at 150 mm camera spacing, 0.26 to 0.85 px off with a
     sigma of 0.02). Two signs: the brightest sample inside the disc (7 radii to ``over_reach``, 0.75, of its
     radius, 32 rays) brighter than its level by more than ``max_over`` (1.2) times its contrast (on the ball bar
     125 such views, 49 % more than 0.2 px off; between 0.8 and 1.2 contrasts at most 6 % of a bin); or, on a dot
     whose level is under the clip, clipped samples at ``clip_at`` (0.7 to 0.85) of its radius on a run of more
     than ``clip_run`` (15 %) of its rays (a dot brighter than about 117 DN cannot be 1.2 contrasts under the line,
     which clips: staged at 130 to 240 DN, 0.22 to 0.38 px off; on the 31 recordings 14 more views, at most 0.67
     px off). A saturated dot shows no line on it (its level is the clip): such a view is not seen, not safe.
   * ``flat``: ``(level - ring) / (peak - ring)`` at 0.45-0.6 of the radius under ``min_flat`` (0.85). A
     disc is flat inside (0.95-1.0, saturated 1.0); a projector dot or a glow is a bell (dots: 0.68
     median, 0.93 at most). An unsaturated dot under about 7 px across is a bell too and is rejected here:
     in one image it can not be told from a projector dot by its shape.
   * ``sharpness``: the edge's largest gradient (median over the rays) divided by ``peak - ring`` under
     ``min_sharpness`` (1/px; a step blurred by a Gaussian of sigma s gives 1 / (s sqrt(2 pi)): 0.6 at the
     lens's 0.6 px, 0.15 at 2.7 px). A soft edge is a defocused or moving target or a glint. A soft edge
     usually lights the ring first, so ``contrast`` takes it; a saturated disc keeps a steep clipped edge.
   * ``neighbour``: a kept target, or a candidate dropped for its size, shape, sharpness or the border (a
     solid bright thing), closer than ``min_gap_px`` (1 px) from major axis to major axis: their edges mix.
     Candidates dropped as no fit, not flat or too faint (noise, projector dots) do not count. Two dots
     without a dark ring between them fail the ring first.

5. **The centre is the ellipse's centre**, not the image of the circle's centre: under perspective the
   two differ by up to 0.14 px on the axis and 0.25 px off it for a 6 mm dot at 150 mm (formula and
   sizes: :func:`ellipse_centre_bias`); :func:`correct_centre_bias` removes it when the target's normal
   and depth are known, as from stereo.
6. **sigma_px** = sqrt((k n crb) + floor^2), per axis averaged: ``crb`` the Cramer-Rao bound of a shift of
   the edge's pattern under the camera's noise (``noise_dn``, ``shot_noise``), ``sum(var_i g_i^2) /
   (sum g_i^2)^2`` over the band's pixels; ``n`` (:attr:`TargetDetections.noise_scale`, at least 1) the
   image's own noise against the model's, from the ring's pixels and the disc's unclipped ones (each less
   the mean of its 3 x 3 neighbourhood, robust spread); ``k`` = ``sigma_noise_k`` (1.7: the dual conic
   reaches about 1/1.6 of the bound's precision, measured at 2 to 4 times the camera's noise); ``floor``
   ``sigma_floor_px`` (0.01) for the pixel-phase error, ``sigma_floor_sat_px`` (0.02) for a saturated
   disc, whose clipped edge aliases with the pixel phase (0.015 px RMS, 0.04 at most, every method alike).
   On synthetic discs 95-100 % of the per-axis errors lie within 2 sigma at 0.5 to 4 times the camera's
   noise. Not in it: a laser line along an unsaturated disc's edge (up to 0.1 px; :func:`near_edge` finds
   those), and the projector's dots on the disc: in the simulator's frames, where nearly every dot
   carries some and they are as bright as the film, the errors are 0.11 px RMS against a sigma of 0.026,
   and only half lie within 2 sigma.

Measured on synthetic images rendered by true projection of a tilted disc (``tests/test_vision_targets.py``;
tables in ``VALIDATION.md``, X23 task 2): a 6 mm dot at 250 mm 0.006 px RMS unsaturated, 0.015 saturated;
every case of 3 and 6 mm at 150-450 mm within 0.025 px. On the simulator's own frames (task 1; dots and
lasers on) 0.07 px after the perspective correction for tilts under 30 degrees, 0.11 px over all, 0.05 px
where no projector dot lies on the dot. Time for a 1280 x 800 frame with 20 targets, projector dots and
laser lines on the processor: about 55-95 ms (up to 120 ms with thousands of saturated projector dots)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

__all__ = [
    "TargetParams",
    "TargetDetections",
    "REJECT_REASONS",
    "detect_targets",
    "near_edge",
    "ellipse_centre_bias",
    "correct_centre_bias",
]

#: the gates, in the order they are applied (a candidate counts under the first that rejects it)
REJECT_REASONS = ("invalid", "fit", "border", "size", "axis_ratio", "contrast", "hidden", "bright_line", "flat",
                  "sharpness", "neighbour")


@dataclass(frozen=True)
class TargetParams:
    """Settings of :func:`detect_targets` (module docstring, the steps). Pixel sizes at 1280 x 800."""

    # step 1: candidates
    open_px: int = 3  # disc of the grey opening that takes the projector's dots away (0: none)
    seed_px: int = 31  # the local background: the darkest pixel of this square around each pixel ...
    seed_contrast_dn: float = 40.0  # ... a seed is this far above it (DN; 20 finds dimmer dots, but then a lit
    # surface beyond a narrow ring joins a bright dot, and lit patches inside dark prints become seeds)
    seed_min_dn: float = 20.0  # ... and at least this
    split_px: tuple[int, ...] = (7, 11)  # a component failing the first gates is opened with discs of these
    full_scale: float = 255.0  # the image's grey level of full light (255: 8 bit; 4095: 12 bit in uint16)
    # steps 2-3: edge points and the ellipse
    grad_sigma: float = 0.0  # Gaussian before the gradient (px; 0: none)
    window: float = 0.15  # second pass: the rays reach this share of the radius either side of the edge ...
    window_min_px: float = 2.0  # ... and at least this
    ray_step_px: float = 0.15  # samples along a ray, at most this far apart on the second pass
    outlier_k: float = 3.0  # robust sigmas beyond which an edge point is dropped ...
    outlier_min_px: float = 0.15  # ... but never closer than this
    corr_px: float = 1.0  # "edge": rays closer than this along the edge share their noise (sigma_px)
    noise_dn: float = 2.0  # the camera's read noise (DN; ohs.sim.render.RenderParams.noise_sigma) ...
    shot_noise: float = 0.02  # ... and shot noise (variance per DN of signal), for sigma_px
    sigma_noise_k: float = 1.7  # the noise's share of sigma_px is this times its Cramer-Rao bound (the dual
    # conic reaches 1/1.6 of the bound's precision: measured at 2-4 times the camera's noise)
    sigma_floor_px: float = 0.01  # added in quadrature to sigma_px (what the noise does not explain) ...
    sigma_floor_sat_px: float = 0.02  # ... and this for a disc that clips (its edge aliases with the pixel phase)
    dual_band: float = 0.25  # dual conic: pixels within this share of the radius of the edge ...
    dual_band_min_px: float = 2.0  # ... and at least this (and 3 sigma of the edge's blur)
    dual_weight_power: float = 1.0  # dual conic: each line weighs |gradient| to this power
    dual_min_cos: float = 0.5  # dual conic: a pixel's gradient within acos(this) of the inward direction
    # step 4: gates
    border_px: float = 2.0
    min_diameter_px: float = 4.0
    max_diameter_px: float = 120.0
    min_axis_ratio: float = 0.4
    min_edge_share: float = 0.7
    max_fit_rms_px: float = 0.3
    min_contrast_dn: float = 20.0
    max_ring_frac: float = 0.1  # the ring at most this share of the disc's level ...
    ring_black_dn: float = 12.0  # ... or at most this (a black ring: 2.5 to 7.6 DN in the simulator's frames)
    hidden_min_px: float = 10.0  # a disc whose ring is lit along an arc longer than this ...
    hidden_frac: float = 0.15  # ... and than this share of its perimeter is partly hidden (0: no such gate) ...
    hidden_moved_px: float = 3.0  # ... as is one whose edge is cut or out of place along an arc longer than this
    hidden_lit_dn: float = 10.0  # the ring is lit along a ray where it stands this far over the opposite side
    hidden_edge_px: float = 0.3  # ... or the edge is out of place along a ray by more than this
    cover_frac: float = 0.05  # a disc whose ring is covered (something lit over the ring and beyond it, at each of
    cover_px: tuple[float, ...] = (2.0, 4.5, 7.0, 9.5)  # cover_px beyond its edge) along more than this share of its
    # perimeter (two of the 96 rays at least) is partly hidden (0: no such gate)
    max_over: float = 1.2  # a disc with a sample inside (to over_reach of its radius) brighter than its level by more
    # than this many times its contrast holds a line brighter than the film's own return: rejected (0: no such gate)
    over_reach: float = 0.75
    clip_at: tuple[float, ...] = (0.7, 0.775, 0.85)  # ... as does a disc whose level is under the clip with clipped
    clip_run: float = 0.15  # samples at these shares of its radius on a run of more than this share of its rays (0: off)
    min_flat: float = 0.85  # the disc at half its radius, (level - ring) / (peak - ring): a disc is flat
    early_slack: float = 0.75  # step 1: contrast, ring and flatness on the first ellipse, this much looser
    min_sharpness: float = 0.15
    min_gap_px: float = 1.0
    saturation_dn: float = 254.5  # a disc whose bright pixels reach this clips

    def __post_init__(self) -> None:
        if not self.full_scale > 0:
            raise ValueError("full_scale must be positive")


@dataclass
class TargetDetections:
    """Targets found in one image (module docstring). All arrays have the same length N.

    ``uv`` (N,2) ellipse centres (px, pixel centres at integers); ``axes`` (N,2) half axes (major,
    minor) in px, of the dual conic (a saturated disc's are larger than its true size: its edge is found
    where the clipped profile falls, about 0.5-1 px outside for a disc 3.5 times the clip level);
    ``angle`` (N,) of the major axis in radians, from +u toward +v, in (-pi/2, pi/2];
    ``sigma_px`` (N,) the centre's own 1 sigma per axis (px; the RMS of the two axes' sigmas);
    ``peak`` (N,) the disc's brightness (DN, 90th percentile inside it); ``saturated`` (N,) bool, the
    disc clips; ``ring`` (N,) the level just outside its edge (DN); ``fit_rms_px`` (N,) RMS distance
    of step 2's kept ray edge points to their ellipse (a shape check, not the centre's error); ``rejected`` the count of candidates each gate dropped
    (:data:`REJECT_REASONS`); ``n_candidates`` the components that reached the fitting;
    ``candidates_uv`` / ``candidates_fate`` their centres and the gate that dropped each ("" = kept), for
    inspection.
    """

    uv: np.ndarray
    axes: np.ndarray
    angle: np.ndarray
    sigma_px: np.ndarray
    peak: np.ndarray
    saturated: np.ndarray
    ring: np.ndarray = field(default_factory=lambda: np.zeros(0))
    fit_rms_px: np.ndarray = field(default_factory=lambda: np.zeros(0))
    rejected: dict[str, int] = field(default_factory=lambda: {k: 0 for k in REJECT_REASONS})
    n_candidates: int = 0
    candidates_uv: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))  # for inspection
    candidates_fate: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=str))  # "" kept, else the gate
    noise_scale: np.ndarray = field(default_factory=lambda: np.zeros(0))  # (N,) image noise / model noise, >= 1
    warnings: list[str] = field(default_factory=list)  # what kept the detector from seeing the whole image
    lit_px: np.ndarray = field(default_factory=lambda: np.zeros(0))  # (N,) the longest arc of its ring that something
    # lights (px, :func:`_cut_arc`; kept under the hidden gate's limits): a laser line across the ring, or something in
    # front of it (the tracker tells them apart by the laser points, ``ohs.track.dot_targets``); empty when not measured

    def __len__(self) -> int:
        return int(len(self.uv))

    @staticmethod
    def empty(rejected: dict[str, int] | None = None, n_candidates: int = 0,
              warnings: list[str] | None = None) -> "TargetDetections":
        z = np.zeros(0)
        return TargetDetections(np.zeros((0, 2)), np.zeros((0, 2)), z.copy(), z.copy(), z.copy(),
                                np.zeros(0, bool), z.copy(), z.copy(),
                                dict(rejected) if rejected else {k: 0 for k in REJECT_REASONS}, n_candidates,
                                warnings=list(warnings or []))


# --------------------------------------------------------------------------- helpers
def _as_float(image: np.ndarray, p: TargetParams) -> tuple[np.ndarray, float]:
    """The image as contiguous float32 in 8-bit grey levels, and the factor it was scaled by."""
    a = np.asarray(image)
    if a.ndim != 2:
        raise ValueError(f"expected a grey image (h, w), got shape {a.shape}")
    if a.dtype not in (np.uint8, np.uint16) and a.dtype.kind != "f":
        raise ValueError(f"expected a uint8, uint16 or float image, got {a.dtype}")
    if a.dtype == np.uint16 and p.full_scale == 255.0 and a.size and int(a.max()) > 255:
        raise ValueError("a uint16 image with values above 255: state its full scale, "
                         "TargetParams(full_scale=4095.0) for 12 bits, 65535.0 for 16")
    scale = 255.0 / float(p.full_scale)
    f = np.ascontiguousarray(a, dtype=np.float32)
    if scale != 1.0:
        f = f * np.float32(scale)
    return f, scale


def _sample(img: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear samples of ``img`` at ``(x, y)`` (any equal shapes; pixel centres at integers)."""
    shape = x.shape
    n = x.size
    if n == 0:
        return np.zeros(shape, np.float32)
    cols = 1024
    rows = -(-n // cols)
    mx = np.zeros(rows * cols, np.float32)
    my = np.zeros(rows * cols, np.float32)
    mx[:n] = x.ravel()
    my[:n] = y.ravel()
    out = cv2.remap(img, mx.reshape(rows, cols), my.reshape(rows, cols), cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_REPLICATE)
    return out.ravel()[:n].reshape(shape)


def _ellipse_radius(phi: np.ndarray, a: np.ndarray, b: np.ndarray, th: np.ndarray) -> np.ndarray:
    """Distance from an ellipse's centre to its edge in direction ``phi`` (broadcast)."""
    d = phi - th
    return 1.0 / np.sqrt((np.cos(d) / a) ** 2 + (np.sin(d) / b) ** 2)


def _rays_for(perimeter: np.ndarray) -> np.ndarray:
    """Rays per candidate: about one per pixel of perimeter, in multiples of 16, 32 to 128."""
    return np.clip(16 * np.ceil(perimeter / 16.0), 32, 128).astype(np.int64)


def _perimeter(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    h = ((a - b) / np.maximum(a + b, 1e-9)) ** 2
    return np.pi * (a + b) * (1 + 3 * h / (10 + np.sqrt(np.maximum(4 - 3 * h, 0))))  # Ramanujan


# --------------------------------------------------------------------------- steps 2-3, batched
def _normal(A: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Batched weighted normal matrices ``A^T diag(w) A``: (M,R,k), (M,R) -> (M,k,k)."""
    return np.matmul((A * w[..., None]).transpose(0, 2, 1), A)


def _rhs(A: np.ndarray, w: np.ndarray, r: np.ndarray) -> np.ndarray:
    """Batched ``A^T diag(w) r``: (M,R,k), (M,R), (M,R) -> (M,k)."""
    return np.matmul((A * (w * r)[..., None]).transpose(0, 2, 1), np.ones(A.shape[1]))

def _edge_points(gx, gy, c, a, b, th, n_rays, half, step_max, lo_frac=0.3):
    """Edge points along ``n_rays`` rays of each candidate (all with that ray count).

    Returns ``(pts (M,R,2), slope (M,R), ok (M,R))``: the sub-sample position of the most negative
    outward gradient within ``r_e +- half`` (``half`` (M,)), its value, and whether it lies inside the
    window and is a falling edge."""
    M = len(c)
    R = int(n_rays)
    phi = (np.arange(R) + 0.5) * (2 * np.pi / R)
    cp, sp = np.cos(phi), np.sin(phi)
    re = _ellipse_radius(phi[None, :], a[:, None], b[:, None], th[:, None])  # (M,R)
    S = int(np.clip(np.ceil(2 * half.max() / step_max), 8, 200)) + 1
    s = np.linspace(-1.0, 1.0, S)
    t = re[:, :, None] + half[:, None, None] * s[None, None, :]  # (M,R,S)
    t = np.maximum(t, lo_frac * re[:, :, None])
    x = c[:, 0, None, None] + t * cp[None, :, None]
    y = c[:, 1, None, None] + t * sp[None, :, None]
    d = _sample(gx, x, y) * cp[None, :, None] + _sample(gy, x, y) * sp[None, :, None]
    k = np.argmin(d, axis=2)
    kk = np.clip(k, 1, S - 2)
    ii, jj = np.meshgrid(np.arange(M), np.arange(R), indexing="ij")
    d0, d1, d2 = d[ii, jj, kk - 1], d[ii, jj, kk], d[ii, jj, kk + 1]
    den = d0 - 2 * d1 + d2
    with np.errstate(divide="ignore", invalid="ignore"):
        delta = np.where(den > 1e-12, 0.5 * (d0 - d2) / den, 0.0)
    delta = np.clip(delta, -0.5, 0.5)
    ok = (k >= 1) & (k <= S - 2) & (d1 < 0)
    tt = t[ii, jj, kk]
    dt = (t[ii, jj, kk + 1] - t[ii, jj, kk - 1]) * 0.5
    tr = tt + delta * dt
    pts = np.stack([c[:, 0, None] + tr * cp[None, :], c[:, 1, None] + tr * sp[None, :]], axis=-1)
    slope = d1 - 0.25 * (d0 - d2) * delta
    return pts, slope, ok


def _fit_conics(pts, ok, c0, scale, outlier_k, outlier_min_px):
    """Robust conic fits to the edge points of M candidates (batched).

    Returns a dict with ``centre`` (M,2) px, ``axes`` (M,2), ``angle`` (M,), ``cov`` (M,2,2) px^2 of the
    centre (from the residuals, rays taken as independent), ``rms`` (M,) px, ``kept`` (M,R) bool and
    ``good`` (M,) bool (an ellipse was found)."""
    M, R = ok.shape
    X = (pts[..., 0] - c0[:, 0, None]) / scale[:, None]
    Y = (pts[..., 1] - c0[:, 1, None]) / scale[:, None]
    X = np.where(ok, X, 0.0)
    Y = np.where(ok, Y, 0.0)
    Amat = np.stack([X * X - Y * Y, X * Y, X, Y, np.ones_like(X)], axis=-1)  # (M,R,5)
    rhs = -Y * Y
    kept = ok.copy()
    wg = np.ones((M, R))
    p = np.zeros((M, 5))
    good = np.ones(M, bool)
    dist = np.zeros((M, R))
    eye = 1e-12 * np.eye(5)
    for it in range(4):
        w = np.where(kept, wg, 0.0)
        N = _normal(Amat, w) + eye
        g = _rhs(Amat, w, rhs)
        good_n = kept.sum(1) >= 8
        try:
            p = np.linalg.solve(N, g[..., None])[..., 0]
        except np.linalg.LinAlgError:
            p = np.stack([np.linalg.lstsq(N[i], g[i], rcond=None)[0] for i in range(M)])
        A_, B_, D_, E_, F_ = p.T
        C_ = 1.0 - A_
        q = A_[:, None] * X * X + B_[:, None] * X * Y + C_[:, None] * Y * Y + D_[:, None] * X + E_[:, None] * Y + F_[:, None]
        gxq = 2 * A_[:, None] * X + B_[:, None] * Y + D_[:, None]
        gyq = B_[:, None] * X + 2 * C_[:, None] * Y + E_[:, None]
        gn2 = np.maximum(gxq * gxq + gyq * gyq, 1e-12)
        dist = q / np.sqrt(gn2) * scale[:, None]  # Sampson distance, px
        wg = 1.0 / gn2
        good &= good_n
        if it >= 1 and it < 3:
            dk = np.where(kept, np.abs(dist), np.nan)
            with np.errstate(all="ignore"):
                med = np.nanmedian(dk, axis=1)
                mad = 1.4826 * np.nanmedian(np.abs(dk - med[:, None]), axis=1)
            lim = np.maximum(outlier_k * np.nan_to_num(mad, nan=1.0) + np.nan_to_num(med, nan=0.0), outlier_min_px)
            kept = ok & (np.abs(dist) <= lim[:, None])
    A_, B_, D_, E_, F_ = p.T
    C_ = 1.0 - A_
    det = 4 * A_ * C_ - B_ * B_
    good &= det > 1e-9
    detc = np.where(good, det, 1.0)
    cx = (B_ * E_ - 2 * C_ * D_) / detc
    cy = (B_ * D_ - 2 * A_ * E_) / detc
    Fc = A_ * cx * cx + B_ * cx * cy + C_ * cy * cy + D_ * cx + E_ * cy + F_
    # half axes from the quadratic part's eigenvalues
    tr = A_ + C_
    disc = np.sqrt(np.maximum((A_ - C_) ** 2 + B_ * B_, 0))
    l1 = 0.5 * (tr - disc)  # smaller eigenvalue: major axis
    l2 = 0.5 * (tr + disc)
    good &= (l1 > 1e-12) & (Fc < 0)
    with np.errstate(invalid="ignore", divide="ignore"):
        amaj = np.sqrt(np.where(good, -Fc / np.where(l1 > 0, l1, 1.0), 1.0)) * scale
        amin = np.sqrt(np.where(good, -Fc / np.where(l2 > 0, l2, 1.0), 1.0)) * scale
    ang = 0.5 * np.arctan2(-B_, C_ - A_)  # direction of the eigenvector of l1
    ang = np.where(ang <= -np.pi / 2, ang + np.pi, ang)
    ang = np.where(ang > np.pi / 2, ang - np.pi, ang)
    # covariance of the centre: s^2 (A^T W A)^-1, propagated through c(p)
    w = np.where(kept, wg, 0.0)
    N = _normal(Amat, w) + eye
    nk = kept.sum(1)
    res2 = np.where(kept, (dist / scale[:, None]) ** 2, 0.0).sum(1)
    s2 = res2 / np.maximum(nk - 5, 1)
    try:
        Ninv = np.linalg.inv(N)
    except np.linalg.LinAlgError:
        Ninv = np.stack([np.linalg.pinv(N[i]) for i in range(M)])
    Mi = np.zeros((M, 2, 2))
    Mi[:, 0, 0] = 2 * C_ / detc
    Mi[:, 1, 1] = 2 * A_ / detc
    Mi[:, 0, 1] = Mi[:, 1, 0] = -B_ / detc
    Jp = np.zeros((M, 2, 5))
    Jp[:, 0, 0], Jp[:, 0, 1], Jp[:, 0, 2] = 2 * cx, cy, 1.0
    Jp[:, 1, 0], Jp[:, 1, 1], Jp[:, 1, 3] = -2 * cy, cx, 1.0
    J = -np.einsum("mij,mjk->mik", Mi, Jp)
    cov = s2[:, None, None] * np.einsum("mij,mjk,mlk->mil", J, Ninv, J) * (scale ** 2)[:, None, None]
    rms = np.sqrt(res2 / np.maximum(nk, 1)) * scale
    centre = c0 + np.stack([cx, cy], axis=1) * scale[:, None]
    return {"centre": centre, "axes": np.stack([amaj, amin], axis=1), "angle": ang, "cov": cov,
            "rms": rms, "kept": kept, "good": good}


def _dual_conic(gx, gy, c, a, b, th, band, min_cos=0.5, f=None, noise_dn=2.0, shot=0.02, power=1.0):
    """Ellipses from the image gradient around each candidate's edge (dual conic, Ouellet and Hebert 2009).

    Every pixel within ``band`` (M,) px of the current ellipse (``c``, ``a``, ``b``, ``th``) whose
    gradient points inward (cosine to the inward direction at least ``min_cos``) gives the line through
    it across its gradient; the dual conic ``l^T C* l = 0`` (``C*_33 = 1``) is fitted to them by least
    squares, each line weighed by ``|gradient| ** power``. The ring's outer edge and a bright surface beyond
    it have outward gradients and take no part. Returns ``centre`` (M,2), ``axes`` (M,2), ``angle`` (M,),
    ``cov`` (M,2,2) px^2 and ``good`` (M,), batched by window size."""
    M = len(c)
    centre = c.copy()
    axes = np.stack([a, b], 1)
    angle = th.copy()
    cov = np.zeros((M, 2, 2))
    good = np.zeros(M, bool)
    npx = np.zeros(M)
    crb = np.zeros((M, 2))
    h, w = gx.shape
    half = np.ceil(a + band + 1).astype(np.int64)
    for hw in np.unique(half):
        sel = np.flatnonzero(half == hw)
        off = np.arange(-hw, hw + 1)
        ox, oy = np.meshgrid(off, off)
        ix = np.rint(c[sel, 0]).astype(np.int64)[:, None, None] + ox[None]
        iy = np.rint(c[sel, 1]).astype(np.int64)[:, None, None] + oy[None]
        inside = (ix >= 0) & (ix < w) & (iy >= 0) & (iy < h)
        ixc, iyc = np.clip(ix, 0, w - 1), np.clip(iy, 0, h - 1)
        Gx = gx[iyc, ixc].astype(np.float64)
        Gy = gy[iyc, ixc].astype(np.float64)
        s = np.maximum(a[sel], 1.0)[:, None, None]
        X = (ix - c[sel, 0][:, None, None]) / s
        Y = (iy - c[sel, 1][:, None, None]) / s
        ct, st = np.cos(th[sel])[:, None, None], np.sin(th[sel])[:, None, None]
        U = (X * ct + Y * st) * s / a[sel][:, None, None]
        V = (-X * st + Y * ct) * s / b[sel][:, None, None]
        rho = np.sqrt(U * U + V * V)
        phi = np.arctan2(Y, X)
        re = _ellipse_radius(phi, a[sel][:, None, None], b[sel][:, None, None], th[sel][:, None, None])
        dist = (rho - 1.0) * re
        gn = np.sqrt(Gx * Gx + Gy * Gy)
        rn = np.maximum(np.sqrt(X * X + Y * Y), 1e-9)
        inward = -(Gx * X + Gy * Y) / (rn * np.maximum(gn, 1e-12))
        m = inside & (np.abs(dist) <= band[sel][:, None, None]) & (inward >= min_cos) & (gn > 0)
        na, nb = Gx / np.maximum(gn, 1e-12), Gy / np.maximum(gn, 1e-12)
        nc = -(na * X + nb * Y)
        L = np.stack([na * na, na * nb, nb * nb, na * nc, nb * nc], axis=-1).reshape(len(sel), -1, 5)
        r = (-nc * nc).reshape(len(sel), -1)
        nsel = len(sel)

        def solve(mm):
            wf = np.where(mm, gn ** power, 0.0).reshape(nsel, -1)
            N = _normal(L, wf) + 1e-12 * np.eye(5)
            try:
                q = np.linalg.solve(N, _rhs(L, wf, r)[..., None])[..., 0]
            except np.linalg.LinAlgError:
                q = np.stack([np.linalg.lstsq(N[i], _rhs(L, wf, r)[i], rcond=None)[0] for i in range(nsel)])
            return q, wf, N

        def shape(q):
            A_, B_, C_, D_, E_ = q.T
            cx, cy = 0.5 * D_, 0.5 * E_
            # with C*_33 = 1 the dual conic is [[c c^T - S, c], [c^T, 1]], S the ellipse's shape matrix
            # (eigenvalues: the squared half axes)
            return cx, cy, cx * cx - A_, cx * cy - 0.5 * B_, cy * cy - C_

        q, wf, N = solve(m)
        res = (L @ q[..., None])[..., 0] - r
        nk = m.reshape(nsel, -1).sum(1)
        # weighted least squares: cov = (sum w res^2 / (n - 5)) N^-1
        s2 = (wf * res * res).sum(1) / np.maximum(nk - 5, 1)
        try:
            Ninv = np.linalg.inv(N)
        except np.linalg.LinAlgError:
            Ninv = np.stack([np.linalg.pinv(N[i]) for i in range(nsel)])
        cv = s2[:, None, None] * Ninv
        cx, cy, S11, S12, S22 = shape(q)
        trs = S11 + S22
        ds = np.sqrt(np.maximum((S11 - S22) ** 2 + 4 * S12 * S12, 0))
        lmaj, lmin = 0.5 * (trs + ds), 0.5 * (trs - ds)
        ok = (nk >= 12) & (lmin > 0) & np.isfinite(q).all(1)
        sc = s[:, 0, 0]
        centre[sel] = c[sel] + np.stack([cx, cy], 1) * sc[:, None]
        axes[sel] = np.stack([np.sqrt(np.maximum(lmaj, 0)), np.sqrt(np.maximum(lmin, 0))], 1) * sc[:, None]
        angle[sel] = 0.5 * np.arctan2(2 * S12, S11 - S22)
        cov[sel] = 0.25 * cv[:, 3:5, 3:5] * (sc ** 2)[:, None, None]
        good[sel] = ok
        npx[sel] = nk
        # the noise's share: the Cramer-Rao bound of a shift of the edge's pattern under the pixel
        # noise, var_x = sum(var_i gx_i^2) / (sum gx_i^2)^2 over the edge's pixels
        if f is not None:
            I = f[iyc, ixc].astype(np.float64)
            vi = noise_dn ** 2 + shot * np.maximum(I, 0.0)
            gx2, gy2 = np.where(m, Gx * Gx, 0.0), np.where(m, Gy * Gy, 0.0)
            sx, sy = gx2.sum((1, 2)), gy2.sum((1, 2))
            crb[sel, 0] = (vi * gx2).sum((1, 2)) / np.maximum(sx * sx, 1e-12)
            crb[sel, 1] = (vi * gy2).sum((1, 2)) / np.maximum(sy * sy, 1e-12)
    angle = np.where(angle <= -np.pi / 2, angle + np.pi, angle)
    angle = np.where(angle > np.pi / 2, angle - np.pi, angle)
    return {"centre": centre, "axes": axes, "angle": angle, "cov": cov, "good": good, "npx": npx, "crb": crb}


# --------------------------------------------------------------------------- the detector
def detect_targets(image: np.ndarray, params: TargetParams | None = None) -> TargetDetections:
    """Round retro-reflective targets in one grey image. Module docstring: how.

    ``image``: uint8, uint16 or float, in grey levels of ``params.full_scale`` (255 by default: 8-bit DN;
    a uint16 image holding values above 255 needs its full scale stated, or ``ValueError``). Pixels that
    are NaN or infinite are allowed: a candidate touching one is rejected as ``invalid``."""
    with np.errstate(all="ignore"):
        return _detect(image, params if params is not None else TargetParams(), "dual")


def _detect(image: np.ndarray, p: TargetParams, method: str) -> TargetDetections:
    """:func:`detect_targets` with the centre from ``method``: "dual" (the detector's), or "edge" / "centroid"
    (kept only for the comparison of the methods in the tests; their ``sigma_px`` is not calibrated)."""
    f, scale = _as_float(image, p)
    h, w = f.shape
    rej = {k: 0 for k in REJECT_REASONS}
    warn: list[str] = []
    if h < 8 or w < 8:
        return TargetDetections.empty(rej)
    bad_px = ~np.isfinite(f)
    if bad_px.any():
        warn.append(f"{int(bad_px.sum())} pixels are NaN or infinite: candidates touching them are rejected")
        f = np.where(bad_px, 0.0, f).astype(np.float32)
        bad_u8 = cv2.dilate(bad_px.astype(np.uint8), np.ones((3, 3), np.uint8))
    else:
        bad_u8 = None
    clip_share = float(np.mean(f[::2, ::2] >= p.saturation_dn))
    if clip_share >= 0.25:
        warn.append(f"{100 * clip_share:.0f} % of the image clips: a dot there is found only by its dark ring")
    # step 1: candidates
    if p.open_px > 1:
        k = int(p.open_px) + (1 - int(p.open_px) % 2)  # odd
        shape = cv2.MORPH_RECT if k == 3 else cv2.MORPH_ELLIPSE  # OpenCV's 3 px "ellipse" is a cross
        o = cv2.morphologyEx(f, cv2.MORPH_OPEN, cv2.getStructuringElement(shape, (k, k)))
    else:
        o = f
    # the local background: the darkest pixel within seed_px (a square). A dot is brighter than its own
    # dark ring, whatever the surface beyond; a uniform lit surface is not brighter than itself
    ks = max(3, int(p.seed_px) | 1)
    bg = cv2.erode(f, cv2.getStructuringElement(cv2.MORPH_RECT, (ks, ks)))
    mask = ((o > bg + float(p.seed_contrast_dn)) & (o > float(p.seed_min_dn))).astype(np.uint8)
    mx, my, a0, b0, th0, pre, lab = _components(mask, p, rej)
    # a component too large, too thin or at the border may be a dot joined to a laser line across its ring:
    # opened with a disc of split_px, the line (narrower) goes and the dot (wider) stays. Smallest disc
    # first; what a disc recovers is taken out before the next one (no target twice)
    if len(pre) and (pre != "").any():
        lut = np.zeros(len(pre) + 1, np.uint8)
        lut[1:][pre != ""] = 1
        failed = lut[lab]
        scratch = {kk: 0 for kk in REJECT_REASONS}  # the pieces that fail again are not counted twice
        for k in p.split_px:
            k = int(k) | 1
            m2 = cv2.morphologyEx(failed, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
            if not m2.any():
                continue
            got = _components(m2, p, scratch)
            ok = got[5] == ""
            if not ok.any():
                continue
            # the component a piece came from is replaced by its pieces: its rejection is taken back
            gy_ = np.clip(np.rint(got[1][ok]).astype(np.int64), 0, h - 1)
            gx_ = np.clip(np.rint(got[0][ok]).astype(np.int64), 0, w - 1)
            for o_ in np.unique(lab[gy_, gx_]):
                if o_ > 0 and pre[o_ - 1] not in ("", "replaced"):
                    rej[pre[o_ - 1]] -= 1
                    pre[o_ - 1] = "replaced"
            mx, my, a0, b0, th0 = (np.concatenate([u, v[ok]]) for u, v in zip((mx, my, a0, b0, th0), got[:5]))
            pre = np.concatenate([pre, got[5][ok]])
            lut2 = np.zeros(len(ok) + 1, np.uint8)
            lut2[1:][ok] = 1
            taken = cv2.dilate(lut2[got[6]], cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
            failed = cv2.bitwise_and(failed, cv2.bitwise_not(taken * 255) // 255)
    cand = np.flatnonzero(pre == "")
    if len(cand) == 0:
        return TargetDetections.empty(rej, 0, warn)
    # cheapest first: the local background at the centre (the darkest pixel around: never brighter than the
    # ring) against the brightest pixel next to the centre; a projector dot on a lit surface stops here
    ix = np.clip(np.rint(mx[cand]).astype(np.int64), 0, w - 1)
    iy = np.clip(np.rint(my[cand]).astype(np.int64), 0, h - 1)
    pk = cv2.dilate(f, np.ones((3, 3), np.uint8))[iy, ix]
    dim = (bg[iy, ix] > np.maximum(p.max_ring_frac * pk, p.ring_black_dn)) | (pk - bg[iy, ix] < p.early_slack * p.min_contrast_dn)
    rej["contrast"] += int(dim.sum())
    cand = cand[~dim]
    if len(cand) == 0:
        return TargetDetections.empty(rej, 0, warn)
    # the levels on the first ellipse: most projector dots and lines stop here, before any fitting (the
    # limits are looser than the gates below: the first ellipse is only roughly the edge)
    lv0 = _levels(f, np.stack([mx[cand], my[cand]], 1), a0[cand], b0[cand], th0[cand], p)
    early = np.full(len(cand), "", object)
    con0 = lv0["peak"] - lv0["ring"]
    for name, m in (("contrast", (con0 < p.early_slack * p.min_contrast_dn)
                     | (lv0["ring"] > np.maximum(p.max_ring_frac * lv0["peak"], p.ring_black_dn))),
                    ("flat", lv0["flat"] < p.min_flat * p.early_slack)):
        sel = (early == "") & m
        rej[name] += int(sel.sum())
        early[sel] = name
    cand = cand[early == ""]
    if len(cand) == 0:
        return TargetDetections.empty(rej, 0, warn)
    all_c = np.stack([mx[cand], my[cand]], axis=1)
    all_a = a0[cand]
    c, a, b, th = all_c.copy(), a0[cand].copy(), b0[cand].copy(), th0[cand].copy()
    M = len(cand)
    # gradient
    g = cv2.GaussianBlur(f, (0, 0), p.grad_sigma) if p.grad_sigma > 0 else f
    gx = cv2.Scharr(g, cv2.CV_32F, 1, 0, scale=1 / 32)
    gy = cv2.Scharr(g, cv2.CV_32F, 0, 1, scale=1 / 32)
    # steps 2-3: two passes (moments -> ellipse; ellipse -> ellipse)
    res: dict[str, np.ndarray] = {}
    good = np.ones(M, bool)
    for pss in range(2):
        nr_all = _rays_for(_perimeter(a, b))
        if pss == 0:
            half = np.maximum(3.0, 0.5 * a)
            step = 0.3
        else:
            half = np.maximum(p.window_min_px, p.window * a)
            step = p.ray_step_px
        out = {k: None for k in ("centre", "axes", "angle", "cov", "rms", "share", "slope", "nrays", "good")}
        out["centre"] = c.copy()
        out["axes"] = np.stack([a, b], 1)
        out["angle"] = th.copy()
        out["cov"] = np.zeros((M, 2, 2))
        out["rms"] = np.full(M, np.inf)
        out["share"] = np.zeros(M)
        out["slope"] = np.zeros(M)
        out["nrays"] = nr_all.astype(np.float64)
        out["good"] = np.zeros(M, bool)
        for nr in np.unique(nr_all):
            sel = np.flatnonzero((nr_all == nr) & good)
            if len(sel) == 0:
                continue
            pts, slope, ok = _edge_points(gx, gy, c[sel], a[sel], b[sel], th[sel], nr, half[sel], step)
            fit = _fit_conics(pts, ok, c[sel], np.maximum(a[sel], 1.0), p.outlier_k, p.outlier_min_px)
            out["centre"][sel] = fit["centre"]
            out["axes"][sel] = fit["axes"]
            out["angle"][sel] = fit["angle"]
            out["cov"][sel] = fit["cov"]
            out["rms"][sel] = fit["rms"]
            out["share"][sel] = fit["kept"].sum(1) / float(nr)
            sl = np.where(fit["kept"], -slope, np.nan)
            with np.errstate(all="ignore"):
                out["slope"][sel] = np.nan_to_num(np.nanmedian(sl, axis=1), nan=0.0)
            gd = fit["good"].copy()
            # a fitted centre far from the first one, or an absurd ellipse, is no fit
            shift = np.linalg.norm(fit["centre"] - c[sel], axis=1)
            gd &= shift < np.maximum(2.0, 0.6 * a[sel])
            gd &= np.isfinite(fit["axes"]).all(1) & (fit["axes"][:, 0] < 3 * a[sel] + 3)
            out["good"][sel] = gd
        good &= out["good"]
        c = np.where(good[:, None], out["centre"], c)
        a = np.where(good, out["axes"][:, 0], a)
        b = np.where(good, out["axes"][:, 1], b)
        th = np.where(good, out["angle"], th)
        res = out
    # a non-finite ellipse is no fit; it is parked at a harmless place so that nothing below warns
    fin = np.isfinite(c).all(1) & np.isfinite(a) & np.isfinite(b) & np.isfinite(th) & (a > 0) & (b > 0)
    fin &= (a < 2 * max(h, w)) & (np.abs(c) < 4 * max(h, w)).all(1)
    good &= fin
    c = np.where(fin[:, None], c, 0.0)
    a, b, th = np.where(fin, a, 1.0), np.where(fin, b, 1.0), np.where(fin, th, 0.0)
    res["crb"] = np.zeros((M, 2))
    if method == "dual":
        lv = _levels(f, c, a, b, th, p)
        # the band holds the edge's whole gradient: at least 3 sigma of its blur (slope = contrast / (s sqrt(2 pi)))
        s_edge = np.maximum(lv["peak"] - lv["ring"], 1.0) / (np.maximum(res["slope"], 1e-6) * math.sqrt(2 * math.pi))
        band = np.maximum(np.maximum(p.dual_band_min_px, p.dual_band * a), np.minimum(3.0 * s_edge, 0.9 * a + 2.0))
        for _ in range(2):
            dc = _dual_conic(gx, gy, c, a, b, th, band, f=f, noise_dn=p.noise_dn, shot=p.shot_noise,
                             power=p.dual_weight_power, min_cos=p.dual_min_cos)
            gd = dc["good"] & np.isfinite(dc["centre"]).all(1) & np.isfinite(dc["axes"]).all(1)
            gd &= np.linalg.norm(np.nan_to_num(dc["centre"] - c, nan=1e9), axis=1) < np.maximum(1.0, 0.3 * a)
            good &= gd
            c = np.where(good[:, None], dc["centre"], c)
            a = np.where(good, dc["axes"][:, 0], a)
            b = np.where(good, dc["axes"][:, 1], b)
            th = np.where(good, dc["angle"], th)
        res["crb"] = dc["crb"]
        res["dual_cov"] = dc["cov"]
    a, b = np.maximum(a, 1e-3), np.maximum(b, 1e-3)
    # ring and interior levels (along rays of the final ellipse)
    lv = _levels(f, c, a, b, th, p)
    ring, peak, sat, flat = lv["ring"], lv["peak"], lv["sat"], lv["flat"]
    reach = np.maximum(lv["reach"], a + np.maximum(p.window_min_px, p.window * a))
    # step 4: gates in order
    fate = np.full(M, "", object)

    def gate(name: str, bad: np.ndarray) -> None:
        sel = (fate == "") & bad
        rej[name] += int(sel.sum())
        fate[sel] = name

    if bad_u8 is not None:  # a NaN or infinite pixel within the candidate's reach
        integ = cv2.integral(bad_u8)
        r_ = np.ceil(reach + 1).astype(np.int64)
        x0 = np.clip(np.floor(c[:, 0]).astype(np.int64) - r_, 0, w)
        x1 = np.clip(np.floor(c[:, 0]).astype(np.int64) + r_ + 1, 0, w)
        y0 = np.clip(np.floor(c[:, 1]).astype(np.int64) - r_, 0, h)
        y1 = np.clip(np.floor(c[:, 1]).astype(np.int64) + r_ + 1, 0, h)
        nbad = integ[y1, x1] - integ[y0, x1] - integ[y1, x0] + integ[y0, x0]
        gate("invalid", nbad > 0)
    gate("fit", ~good)
    gate("border", (c[:, 0] - reach < p.border_px) | (c[:, 1] - reach < p.border_px)
         | (c[:, 0] + reach > w - 1 - p.border_px) | (c[:, 1] + reach > h - 1 - p.border_px))
    gate("size", (2 * a < p.min_diameter_px) | (2 * a > p.max_diameter_px))
    gate("axis_ratio", b < p.min_axis_ratio * a)
    gate("fit", (res["share"] < p.min_edge_share) | (res["rms"] > p.max_fit_rms_px))
    con = peak - ring
    gate("contrast", (con < p.min_contrast_dn) | (ring > np.maximum(p.max_ring_frac * peak, p.ring_black_dn)))
    if p.hidden_min_px > 0:
        lit_arc, moved_arc, cov_arc = _cut_arc(f, c, a, b, th, ring, peak, p)
        perim = _perimeter(a, b)
        hid = (lit_arc > np.maximum(p.hidden_min_px, p.hidden_frac * perim)) | (moved_arc > p.hidden_moved_px)
        if p.cover_frac > 0:
            hid |= cov_arc > p.cover_frac * perim
        gate("hidden", hid)
    if p.max_over > 0:
        line = lv["over"] > peak + p.max_over * con
        if p.clip_run > 0:
            line |= (peak < p.saturation_dn) & (lv["clip_run"] > p.clip_run)
        gate("bright_line", line)
    gate("flat", flat < p.min_flat)
    gate("sharpness", res["slope"] < p.min_sharpness * np.maximum(con, 1e-6))
    # neighbours: another bright solid thing too close: a kept target, or a candidate dropped for its size,
    # shape, sharpness or the border (not one dropped as no fit, not flat or too faint: noise, a projector
    # dot); a candidate's first ellipse where its fit failed
    alive = fate == ""
    solid = alive | np.isin(fate, ["size", "axis_ratio", "sharpness", "border"])
    if alive.any() and solid.sum() > 1:
        cc = np.where(alive[:, None], c, all_c)
        aa = np.where(alive, a, all_a)
        dd = np.linalg.norm(cc[:, None, :] - cc[None, :, :], axis=2)
        gap = dd - aa[:, None] - aa[None, :]
        gap[:, ~solid] = np.inf
        np.fill_diagonal(gap, np.inf)
        gate("neighbour", alive & (gap.min(axis=1) < p.min_gap_px))
    keep = np.flatnonzero(fate == "")
    # the noise in the image itself, against the model's: the larger of the two goes into sigma_px
    kn = _noise_scale(f, c[keep], a[keep], b[keep], th[keep], p)
    if method == "dual":
        var = (p.sigma_noise_k * kn) ** 2 * 0.5 * (res["crb"][keep, 0] + res["crb"][keep, 1])
    else:
        cov = res["cov"][keep]
        var = 0.5 * (cov[:, 0, 0] + cov[:, 1, 1])
        perim = _perimeter(a[keep], b[keep])
        var = var * np.maximum(1.0, res["nrays"][keep] * p.corr_px / np.maximum(perim, 1e-6))
    floor = np.where(sat[keep], p.sigma_floor_sat_px, p.sigma_floor_px)
    sigma = np.sqrt(np.maximum(var, 0) + floor ** 2)
    uv = c[keep]
    if method == "centroid" and len(keep):
        uv, sigma = _centroid(f, uv, a[keep], b[keep], th[keep], ring[keep])
    return TargetDetections(
        uv=uv.astype(np.float64), axes=np.stack([a[keep], b[keep]], 1).astype(np.float64),
        angle=th[keep].astype(np.float64), sigma_px=sigma.astype(np.float64),
        peak=(peak[keep] / scale).astype(np.float64), saturated=sat[keep].astype(bool),
        ring=(ring[keep] / scale).astype(np.float64), fit_rms_px=res["rms"][keep].astype(np.float64),
        rejected=rej, n_candidates=M, candidates_uv=c.astype(np.float64),
        candidates_fate=np.asarray(fate, dtype=str), noise_scale=kn.astype(np.float64), warnings=warn,
        lit_px=(lit_arc[keep] if p.hidden_min_px > 0 else np.zeros(len(keep))).astype(np.float64))


def _noise_scale(f, c, a, b, th, p: TargetParams) -> np.ndarray:
    """(N,) the image's own noise around each target over the model's (``noise_dn``, ``shot_noise``), at least
    1: from the pixels inside 0.6 of the disc that do not clip and those of the ring, the robust spread of
    each pixel less the mean of its 3 x 3 neighbourhood (8/9 of the noise's variance for white noise)."""
    M = len(c)
    if M == 0:
        return np.zeros(0)
    h, w = f.shape
    R = 32
    phi = (np.arange(R) + 0.5) * (2 * np.pi / R)
    re = _ellipse_radius(phi[None, :], a[:, None], b[:, None], th[:, None])
    t = np.concatenate([re[:, :, None] * np.linspace(0.0, 0.6, 5)[None, None, :],
                        re[:, :, None] + 1.5 + np.maximum(1.5, 0.4 * re)[:, :, None] * np.linspace(0, 1, 4)[None, None, :]],
                       axis=2)
    x = np.clip(np.rint(c[:, 0, None, None] + t * np.cos(phi)[None, :, None]), 1, w - 2).astype(np.int64).reshape(M, -1)
    y = np.clip(np.rint(c[:, 1, None, None] + t * np.sin(phi)[None, :, None]), 1, h - 2).astype(np.int64).reshape(M, -1)
    hp = np.zeros_like(x, dtype=np.float64)
    near_clip = np.zeros_like(x, dtype=bool)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            v = f[y + dy, x + dx].astype(np.float64)
            hp -= v / 9.0
            near_clip |= v >= p.saturation_dn
    I = f[y, x].astype(np.float64)
    hp += I
    out = np.ones(M)
    for i in range(M):
        u = ~near_clip[i]
        if u.sum() < 20:
            continue
        hv = hp[i, u]
        s_meas = 1.4826 * np.median(np.abs(hv - np.median(hv))) / math.sqrt(8.0 / 9.0)
        s_mod = math.sqrt(float(np.median(p.noise_dn ** 2 + p.shot_noise * np.maximum(I[i, u], 0.0))))
        if np.isfinite(s_meas) and s_mod > 0:
            out[i] = max(1.0, s_meas / s_mod)
    return out


def _components(mask: np.ndarray, p: TargetParams, rej: dict[str, int]):
    """The connected components of ``mask``: centre, half axes and angle from their second moments, and the
    first gates (border, size, axis ratio; counted in ``rej``). Returns ``(mx, my, a0, b0, th0, fate, labels)``."""
    h, w = mask.shape
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8, ltype=cv2.CV_32S)
    if n <= 1:
        z = np.zeros(0)
        return z, z, z, z, z, np.zeros(0, object), lab
    idx = np.flatnonzero(lab)
    lb = lab.ravel()[idx]
    xs = (idx % w).astype(np.float64)
    ys = (idx // w).astype(np.float64)
    cnt = np.bincount(lb, minlength=n).astype(np.float64)
    cnt[0] = 1.0
    mx = np.bincount(lb, xs, n) / cnt
    my = np.bincount(lb, ys, n) / cnt
    sxx = np.bincount(lb, xs * xs, n) / cnt - mx * mx + 1 / 12
    syy = np.bincount(lb, ys * ys, n) / cnt - my * my + 1 / 12
    sxy = np.bincount(lb, xs * ys, n) / cnt - mx * my
    trm, dm = sxx + syy, np.sqrt(np.maximum((sxx - syy) ** 2 + 4 * sxy * sxy, 0))
    a0 = 2 * np.sqrt(np.maximum(0.5 * (trm + dm), 1e-6))
    b0 = 2 * np.sqrt(np.maximum(0.5 * (trm - dm), 1e-6))
    th0 = 0.5 * np.arctan2(2 * sxy, sxx - syy)
    comp = np.arange(1, n)
    bx, by, bw, bh = st[comp, 0], st[comp, 1], st[comp, 2], st[comp, 3]
    a0, b0, th0, mx, my = a0[comp], b0[comp], th0[comp], mx[comp], my[comp]
    touch = (bx <= 0) | (by <= 0) | (bx + bw >= w) | (by + bh >= h)
    small = 2 * a0 < 0.5 * p.min_diameter_px
    large = 2 * a0 > 1.5 * p.max_diameter_px
    thin = b0 < 0.5 * p.min_axis_ratio * a0
    pre = np.full(len(comp), "", object)
    for name, m in (("border", touch), ("size", small | large), ("axis_ratio", thin)):
        sel = (pre == "") & m
        rej[name] += int(sel.sum())
        pre[sel] = name
    return mx, my, a0, b0, th0, pre, lab


def _cut_arc(f, c, a, b, th, ring, level, p: TargetParams, R: int = 96) -> tuple[np.ndarray, np.ndarray]:
    """``(lit, moved)``, (M,) px each: the longest arcs of the disc's edge along which a nearer edge hides it (a
    wall, a plate's edge in front of the sticker): ``lit`` where the ring next to the edge is lit, ``moved``
    where the disc is cut or its edge out of place. Along each of ``R`` rays:

    * the ring is lit: the mean of its samples 1.5 and 2 px outside the edge (the part the centre's
      gradients can reach) stands more than ``hidden_lit_dn`` (or 5 % of the contrast) over the same on the
      opposite side: something grey or lit covers the ring next to the edge there;
    * the disc is cut: less than half lit at 0.55 to 0.75 of the radius (a dark edge across the disc);
    * the edge is moved in: where the profile falls through half the contrast, more than
      ``hidden_edge_px`` from the fitted ellipse (after taking off the median over the rays, which a clipped
      disc's wider edge shifts alike all round): a dark edge cutting the disc near its rim.

    Each arc is the longest run of such rays round the circle, measured along the edge. A laser line across
    the ring lights a short arc (8 px on a 6 mm dot at 250 mm, under 15 % of its perimeter), a nearer edge a long
    one; a moved edge is never seen on a whole target. On a small or tilted target a short arc is a large share of
    its edge: the gate takes the share (``hidden_frac``), with a floor of ``hidden_min_px`` (module docstring)."""
    M = len(c)
    if M == 0:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    phi = (np.arange(R) + 0.5) * (2 * np.pi / R)
    re = _ellipse_radius(phi[None, :], a[:, None], b[:, None], th[:, None])
    cp, sp = np.cos(phi)[None, :, None], np.sin(phi)[None, :, None]
    cx, cy = c[:, 0, None, None], c[:, 1, None, None]
    tr = re[:, :, None] + np.array([1.5, 2.0])[None, None, :]
    rv = _sample(f, cx + tr * cp, cy + tr * sp).mean(axis=2)
    ti = re[:, :, None] * np.array([0.55, 0.65, 0.75])[None, None, :]
    iv = np.median(_sample(f, cx + ti * cp, cy + ti * sp), axis=2)
    # the edge's place along each ray: the first fall through half the contrast, from 0.6 r to r + 2 px
    S = 41
    tt = re[:, :, None] * 0.6 + (0.4 * re[:, :, None] + 2.0) * np.linspace(0, 1, S)[None, None, :]
    pv = _sample(f, cx + tt * cp, cy + tt * sp).astype(np.float64)
    half = (ring + 0.5 * (level - ring))[:, None, None]
    below = pv < half
    k = np.argmax(below, axis=2)  # first sample under half (0 when none or the first)
    has = below.any(axis=2) & (k > 0)
    kk = np.clip(k, 1, S - 1)
    ii, jj = np.meshgrid(np.arange(M), np.arange(R), indexing="ij")
    v0, v1 = pv[ii, jj, kk - 1], pv[ii, jj, kk]
    t0, t1 = tt[ii, jj, kk - 1], tt[ii, jj, kk]
    w = np.clip((v0 - half[:, :, 0]) / np.maximum(v0 - v1, 1e-6), 0, 1)
    dev = np.where(has, t0 + w * (t1 - t0) - re, np.nan)
    with np.errstate(all="ignore"):
        dev = dev - np.nanmedian(dev, axis=1, keepdims=True)
    con = np.maximum(level - ring, 1e-6)[:, None]
    # lit against the opposite side: the ellipse, its blur, a tilt and a lit surface beyond the ring are alike
    # on both sides; a nearer edge is on one
    # a ray along which the brightness never falls to half (a laser line across the ring, or something lit
    # against the edge) counts as lit: a line is narrow, a nearer edge is long
    # (and not where the opposite ray has none either: a line through the centre)
    lit = (rv - np.roll(rv, R // 2, axis=1) > np.maximum(p.hidden_lit_dn, 0.05 * con)) | (~has & np.roll(has, R // 2, axis=1))
    # moved inward only: a dark edge cuts the disc; light (a line, a lit edge) pushes the edge out, and counts as lit
    moved = (iv < ring[:, None] + 0.5 * con) | (has & (np.nan_to_num(dev, nan=0.0) < -p.hidden_edge_px))
    moved &= ~np.roll(moved, R // 2, axis=1)  # moved on both sides alike: a line through the centre, not an edge
    step = 2 * np.pi * re / R  # arc length of one ray's share of the edge
    # covered: something lit stands over the ring and beyond it, against the opposite side, at every one of
    # cover_px beyond the edge along the ray: a nearer thing in front. A laser line across the ring lights a band
    # a few px wide, not all of them (beyond it the ring or the surface is dark again); a lit surface beyond the
    # ring all round is lit on both sides alike
    tc = re[:, :, None] + np.asarray(p.cover_px, np.float64)[None, None, :]
    cv = _sample(f, cx + tc * cp, cy + tc * sp)
    covered = (cv - np.roll(cv, R // 2, axis=1) > np.maximum(p.hidden_lit_dn, 0.05 * con)[:, :, None]).all(axis=2)
    return _longest_run(lit, step), _longest_run(moved, step), _longest_run(covered, step)


def _longest_run(bad: np.ndarray, step: np.ndarray) -> np.ndarray:
    """(M,) the longest run of ``bad`` rays round the circle, as the sum of their ``step`` (px)."""
    out = np.zeros(len(bad))
    for i in range(len(bad)):
        bi = bad[i]
        if not bi.any():
            continue
        if bi.all():
            out[i] = float(step[i].sum())
            continue
        k0 = int(np.argmin(bi))  # start the walk round at a good ray: runs do not wrap
        best = run = 0.0
        for kq in np.roll(np.arange(len(bi)), -k0):
            run = run + step[i, kq] if bi[kq] else 0.0
            best = max(best, run)
        out[i] = best
    return out

def _levels(f, c, a, b, th, p: TargetParams) -> dict[str, np.ndarray]:
    """The ring level (the darkest of four radii just outside the edge, each its 25th percentile), the disc's
    level ``peak`` (the median at 0.15 and 0.3 of its radius: a projector dot or a laser line on it moves the
    median little), ``flat`` (the median at 0.45-0.6 of the radius against it), whether the disc clips (half
    those samples or more at ``saturation_dn``), and the farthest sample's distance from the centre."""
    M = len(c)
    R = 32
    phi = (np.arange(R) + 0.5) * (2 * np.pi / R)
    re = _ellipse_radius(phi[None, :], a[:, None], b[:, None], th[:, None])
    ring_in = re + 1.5
    ring_w = np.maximum(1.5, 0.4 * re)
    tr = ring_in[:, :, None] + ring_w[:, :, None] * np.linspace(0, 1, 4)[None, None, :]
    ti = re[:, :, None] * np.linspace(0.0, 0.6, 5)[None, None, :]
    cp, sp = np.cos(phi)[None, :, None], np.sin(phi)[None, :, None]
    ring_v = _sample(f, c[:, 0, None, None] + tr * cp, c[:, 1, None, None] + tr * sp).reshape(M, -1)
    in_v = _sample(f, c[:, 0, None, None] + ti * cp, c[:, 1, None, None] + ti * sp).reshape(M, R, -1)
    # the darkest of the annulus's radii (its 25th percentile each): a narrow ring with a lit surface beyond
    # it still reads as the ring
    ring = np.percentile(ring_v.reshape(M, R, -1), 25, axis=1).min(axis=1)
    inner = in_v[:, :, 1:3].reshape(M, -1)
    peak = np.median(inner, axis=1)
    mid = np.median(in_v[:, :, 3:5].reshape(M, -1), axis=1)  # at 0.45-0.6 of the radius
    flat = (mid - ring) / np.maximum(peak - ring, 1e-6)
    sat = np.mean(inner >= p.saturation_dn, axis=1) >= 0.5
    # the brightest of the inside to over_reach of the radius (7 radii): a line on the film brighter than the film
    to = re[:, :, None] * np.linspace(0.0, p.over_reach, 7)[None, None, :]
    over = _sample(f, c[:, 0, None, None] + to * cp, c[:, 1, None, None] + to * sp).reshape(M, -1).max(axis=1)
    # the share of the rays (the longest run of them round the circle) holding a clipped sample near the rim
    # (clip_at of the radius): a line clipped over a dot that does not clip itself
    tk = re[:, :, None] * np.asarray(p.clip_at, np.float64)[None, None, :]
    ck = (_sample(f, c[:, 0, None, None] + tk * cp, c[:, 1, None, None] + tk * sp) >= p.saturation_dn).any(axis=2)
    clip_run = _longest_run(ck, np.full(ck.shape, 1.0 / R))
    return {"ring": ring, "peak": peak, "flat": flat, "sat": sat, "reach": (ring_in + ring_w).max(axis=1), "over": over,
            "clip_run": clip_run}


def _centroid(f, uv, a, b, th, ring, grow=2.0, rounds=3, noise_dn=2.0, shot=0.02):
    """Intensity-weighted centroids over each ellipse widened by ``grow`` px, weights ``max(I - ring, 0)``;
    the window is re-centred ``rounds`` times. Sigma from the pixel noise (read ``noise_dn``, shot ``shot``)."""
    h, w = f.shape
    out = uv.copy()
    sig = np.zeros(len(uv))
    for i in range(len(uv)):
        A, B = a[i] + grow, b[i] + grow
        r = int(math.ceil(A)) + 1
        ct, st_ = math.cos(th[i]), math.sin(th[i])
        for _ in range(rounds):
            x0, y0 = int(round(out[i, 0])), int(round(out[i, 1]))
            xa, xb, ya, yb = max(0, x0 - r), min(w, x0 + r + 1), max(0, y0 - r), min(h, y0 + r + 1)
            yy, xx = np.mgrid[ya:yb, xa:xb].astype(np.float64)
            dx, dy = xx - out[i, 0], yy - out[i, 1]
            u_, v_ = dx * ct + dy * st_, -dx * st_ + dy * ct
            inside = (u_ / A) ** 2 + (v_ / B) ** 2 <= 1.0
            I = f[ya:yb, xa:xb].astype(np.float64)
            wt = np.where(inside, np.maximum(I - ring[i], 0.0), 0.0)
            W = wt.sum()
            if W <= 0:
                break
            cx, cy = (wt * xx).sum() / W, (wt * yy).sum() / W
            out[i] = (cx, cy)
        var_i = noise_dn ** 2 + shot * np.maximum(I, 0)
        if W > 0:
            sx2 = (inside * var_i * (xx - out[i, 0]) ** 2).sum() / W ** 2
            sy2 = (inside * var_i * (yy - out[i, 1]) ** 2).sum() / W ** 2
            sig[i] = math.sqrt(0.5 * (sx2 + sy2))
    return out, sig


def near_edge(det: TargetDetections, points_uv: np.ndarray, margin_px: float = 3.0) -> np.ndarray:
    """(N,) bool: a detection with any of ``points_uv`` (K,2) closer than ``margin_px`` to its edge.

    For the laser lines' points (``ohs.vision.laser.extract_laser_lines``) in a frame lit by both: a line
    running along an unsaturated disc's edge pulls its centre by up to 0.1 px, which ``sigma_px`` does not
    hold (``VALIDATION.md``, X23 task 2); such detections are to be weighed down or left out."""
    pts = np.asarray(points_uv, np.float64).reshape(-1, 2)
    out = np.zeros(len(det), bool)
    if len(det) == 0 or len(pts) == 0:
        return out
    for i in range(len(det)):
        d = pts - det.uv[i]
        r = np.hypot(d[:, 0], d[:, 1])
        near = r < det.axes[i, 0] + margin_px + 1.0
        if not near.any():
            continue
        re = _ellipse_radius(np.arctan2(d[near, 1], d[near, 0]), det.axes[i, 0], det.axes[i, 1], det.angle[i])
        out[i] = bool((np.abs(r[near] - re) < margin_px).any())
    return out


# --------------------------------------------------------------------------- the perspective bias
def ellipse_centre_bias(centre_c: np.ndarray, normal_c: np.ndarray, radius_mm: float | np.ndarray,
                        K: np.ndarray) -> np.ndarray:
    """(N,2) px: the centre of the image of a circle less the image of the circle's centre (exact, pinhole).

    A circle of radius ``R`` around ``C`` (camera frame, mm; (N,3) or (3,)) in the plane with unit normal
    ``n`` images as an ellipse whose centre, in homogeneous pixels, is ``K (e3 - n n_z - C C_z / R^2)``
    (the pole of the line at infinity of the image conic ``H^-T diag(1, 1, -R^2) H^-1``, ``H = K [u v C]``).
    In normalised coordinates (``K = I``) the difference to ``C / C_z`` is::

        delta = R^2 (n_z n_xy C_z + C_xy (1 - n_z^2)) / (C_z (C_z^2 - R^2 (1 - n_z^2)))

    so about ``f R^2 sin(2 tilt) / (2 z^2)`` on the optical axis, pointing toward the side of the circle
    nearer the camera, and zero for a circle facing the camera. Either sign of ``n`` gives the same."""
    C = np.atleast_2d(np.asarray(centre_c, np.float64))
    nrm = np.atleast_2d(np.asarray(normal_c, np.float64))
    nrm = nrm / np.linalg.norm(nrm, axis=1, keepdims=True)
    R = np.broadcast_to(np.asarray(radius_mm, np.float64), (len(C),))
    e3 = np.array([0.0, 0.0, 1.0])
    wv = e3[None, :] - nrm * nrm[:, 2:3] - C * (C[:, 2:3] / (R[:, None] ** 2))
    K = np.asarray(K, np.float64)
    pe = wv @ K.T
    pc = C @ K.T
    return pe[:, :2] / pe[:, 2:3] - pc[:, :2] / pc[:, 2:3]


def correct_centre_bias(uv: np.ndarray, normal_c: np.ndarray, depth_mm: float | np.ndarray,
                        radius_mm: float | np.ndarray, K: np.ndarray, iterations: int = 3) -> np.ndarray:
    """(N,2) px: measured ellipse centres ``uv`` moved to the images of the circles' centres.

    ``normal_c`` (N,3) the targets' plane normals and ``depth_mm`` (N,) their centres' depth ``z`` in this
    camera's frame (from stereo), ``radius_mm`` the dots' radius (3 for a 6 mm dot). The centre in 3D is
    taken on the ray of the corrected pixel at that depth, a few fixed-point rounds (the bias changes
    slowly with the position). With a rectified stereo pair, correct each camera's centres with that
    camera's ``K`` and its own frame (the right camera sees the target from another place)."""
    uv = np.atleast_2d(np.asarray(uv, np.float64))
    K = np.asarray(K, np.float64)
    z = np.broadcast_to(np.asarray(depth_mm, np.float64), (len(uv),))
    nrm = np.broadcast_to(np.atleast_2d(np.asarray(normal_c, np.float64)), (len(uv), 3))
    Kinv = np.linalg.inv(K)
    q = uv.copy()
    for _ in range(max(1, int(iterations))):
        ray = np.c_[q, np.ones(len(q))] @ Kinv.T
        C = ray / ray[:, 2:3] * z[:, None]
        q = uv - ellipse_centre_bias(C, nrm, radius_mm, K)
    return q
