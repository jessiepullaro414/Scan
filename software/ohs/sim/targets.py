"""Round retro-reflective targets and the ring lights around the lenses, for the simulator (ENGINE_PLAN X23, task 1).

**A target** (:class:`RetroTarget`) is a round dot of retro-reflective film (glass beads, the road-sign kind),
``diameter_mm`` across (6 mm by default, 3 mm the second size), inside a black ring ``ring_mm`` across (10 mm
for 6 mm, 5 mm for 3 mm: the 6 x 10 mm and 3 x 5 mm stickers sold for hand-held scanners; an assumption, the
outer size differs between makers). It is a sticker of no thickness lying flat on a surface of the scene (the
table, a flat face of the part, a bar): its centre and normal (out of the surface, toward the free side) are
the truth, in world coordinates. Targets are plain, not coded: their ``id`` is for scoring only. They live in
:attr:`ohs.sim.scene.Scene.targets`, not among the primitives, so they change no shape: the renderer finds
the hits that fall on one (on its plane, inside its ring, seen from its front) and shades them as film.

**The ring light** (:class:`RingLight`): ``n_leds`` LEDs on a circle ``radius_mm`` (9.5 mm, REV2_STUDY A3:
a ring round rev1's 14 mm lens holder) round each camera's centre, in the plane square to its axis; ``power``
is the DN the whole ring gives an albedo-1 matt surface square to it at 250 mm (like ``RenderParams``'s
``dot_power``). It is on in every frame by default when a scene has targets. What it does:

* on ordinary surfaces, a small diffuse term ``albedo * power * (250 / r)^2 * cos(incidence)`` from each
  ring (each ring taken as a point at its camera's centre; the other camera's ring with its shadow ray, a
  camera's own ring without one: its shadows lie behind what that camera sees);
* on the film, the retro return toward each LED, summed over the LEDs of both rings (the other camera's ring
  60 mm away is at an observation angle of about 13 degrees at 250 mm and returns about thirty times less);
* the black ring is matt black (albedo 0.04) for every light.

**The film's return** (:class:`RetroFilm`, :func:`retro_coefficient`). The coefficient of retroreflection
``R_A(alpha, beta)`` (cd per lux per m^2) with ``alpha`` the observation angle (at the target, between the
directions to the light and to the camera) and ``beta`` the entrance angle (between the film's normal and
the direction to the light) is modelled as a narrow core plus a broad wing::

    R_A = 322 exp(-(alpha / 0.47 deg)^2) f_core(beta) + 68 / (1 + (alpha / 0.62 deg)^2) f_wing(beta)
    f_core(beta) = exp(-(beta / 33.6 deg)^4.2)
    f_wing(beta) = 1, 1, 0.7, 0.5, 0.4, 0 at 0, 5, 20, 30, 40, 65 deg, linear in between

fitted to the minimum values that EN ISO 20471 (high-visibility clothing, its table for separate
retro-reflective material, class 2) sets at observation angles 12', 20', 1 deg and 1.5 deg and entrance
angles 5, 20, 30 and 40 deg (330 / 250 / 25 / 10 at 5 deg; 330 / 290 / 180 / 65 at 12' and 10 / 7 / 5 / 4 at
1.5 deg along the entrance angles). Those values are quoted from memory of that standard, not read here; the
fit reproduces them within 11 % (25 at 1 deg is 22.4, 65 at 12' and 40 deg is 59). **The model is fitted only at
observation angles 0.2 to 1.5 deg and entrance angles 5 to 40 deg; everything else is an extrapolation (an
assumption)**, and both places the simulator uses it lie outside that range: the ring at 9.5 mm is at 1.4 to
3.6 deg over 400 to 150 mm (the ring's return is the wing extrapolated), and the projector and the lasers at
11 to 25 deg (the wing's tail plus the matt floor). So every brightness the targets get, and the brightness
tests that pin them, rest on an extrapolated value of figures quoted from memory, with no independent
reference. ``scale`` multiplies it (3M's 7610 film is specified
at about 600 at 0.2 deg, about 1.8 times these minima). Above it the film has a matt floor of albedo
``diffuse`` (0.25, an assumption for silver-grey beaded film under room light), which is all it is under the
ambient light and nearly all it is far from the retro direction.

The radiance a camera sees from film lit by a point source is ``L = R_A * E_perp / cos(beta_view)`` (E_perp
the illuminance square to the light; the definition of R_A per area of film), against ``L = albedo * E / pi``
for a matt surface: so in the renderer's units (DN for an albedo-1 matt surface lit square on) the film is a
surface of effective albedo ``pi * R_A / (cos(beta_in) * cos(beta_view)) + diffuse`` for that source
(:func:`film_gain`). The dot projector's dots and the laser lines fall on the film as on any surface, with
this same gain for their own source: the film sends their light back toward the projector and the lasers,
which are 50 to 120 mm from the cameras (observation angles 11 to 25 deg at 250 mm), so the camera sees
them, facing, as on a matt surface of albedo 0.93 (11 deg, the projector) falling to 0.38 (25 deg, the
vertical-line laser): :func:`film_gain` at those angles, its matt floor 0.25 included.

**Grazing views.** A sample whose view lies within 5 deg of a target's plane is not shaded as the target (it
shows the surface the sticker is on) and gets no ``target_id`` or cover: the linearised footprint does not
hold there (the coverage is not valid for views within about 5 degrees of the target's plane). The film
returns next to nothing there anyway, and :func:`targets_in_view` counts targets only to 60 deg.

**Edges** are area-sampled: for each camera sample whose ray lands near a target the sample's footprint on the
target's plane is found from the rays through its box (an affine map), and the share of the box inside the dot
and inside the ring is the box filter of the edge linearised across it (:func:`box_coverage`), the edge moved
in by the mean of its curvature term over the box (``var(across) / (2 rho)``), so the disc's area is exact to
second order (without it a 17 px disc came out 0.12 % too large). The lens blur, noise, quantisation and saturation are the renderer's as for anything
else.

Helpers: :func:`scatter_xy` (random places on a region with a minimum spacing, never in a regular grid or a
line, clear of keep-out shapes, seeded), :func:`targets_on_table`, :func:`targets_on_heightfield`,
:func:`scale_bar`, :func:`ball_bar`, :func:`add_targets`, :func:`targets_truth` (JSON-able truth) and
:func:`targets_in_view` (which targets a frame sees). Scenes: :func:`sphere_on_plane_targets` and
:func:`artefact_scene` (a ball bar and a scale bar on a table with targets).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Iterable, Sequence

import numpy as np

from ohs.geometry import make_se3, so3_exp

__all__ = [
    "RetroFilm",
    "RetroTarget",
    "RingLight",
    "ring_outer_mm",
    "retro_coefficient",
    "film_gain",
    "box_coverage",
    "scatter_xy",
    "spacing_stats",
    "targets_on_table",
    "targets_on_heightfield",
    "scale_bar",
    "ball_bar",
    "add_targets",
    "targets_truth",
    "targets_in_view",
    "keep_out_of_markers",
    "sphere_on_plane_targets",
    "artefact_scene",
]

RING_ALBEDO = 0.04  # the black ring: matt black (the simulator's printed black)


# --------------------------------------------------------------------------- the film and the light
@dataclass(frozen=True)
class RetroFilm:
    """The retro-reflective film's model (module docstring): R_A in cd lx^-1 m^-2, angles in degrees."""

    core_ra: float = 322.0
    core_deg: float = 0.47
    wing_ra: float = 68.0
    wing_deg: float = 0.62
    core_entrance_deg: float = 33.6
    core_entrance_power: float = 4.2
    wing_entrance: tuple = ((0.0, 5.0, 20.0, 30.0, 40.0, 65.0), (1.0, 1.0, 0.7, 0.5, 0.4, 0.0))  # (deg, share)
    scale: float = 1.0  # multiplies the retro part (1 = the EN ISO 20471 class-2 minima fitted)
    diffuse: float = 0.25  # matt floor (albedo) of the film


@dataclass(frozen=True)
class RingLight:
    """The LEDs round each lens (module docstring). ``power``: DN of the whole ring on an albedo-1 matt surface
    square to it at ``ref_distance_mm``; ``other_eye``: the other camera's ring lights this camera's view too."""

    on: bool = True
    power: float = 10.0
    radius_mm: float = 9.5
    n_leds: int = 8
    other_eye: bool = True
    ref_distance_mm: float = 250.0

    def to_dict(self) -> dict:
        return asdict(self)


def ring_outer_mm(diameter_mm: float) -> float:
    """The black ring's outer diameter for a dot of ``diameter_mm`` (6 -> 10 mm, 3 -> 5 mm; an assumption)."""
    return float(diameter_mm) * 5.0 / 3.0


def retro_coefficient(alpha_deg, beta_deg, film: RetroFilm | None = None) -> np.ndarray:
    """R_A (cd lx^-1 m^-2) of the film's retro part at observation angle ``alpha_deg`` and entrance angle
    ``beta_deg`` (degrees; the matt floor is not included): the model of the module docstring. FITTED only at
    observation angles 0.2 to 1.5 deg and entrance angles 5 to 40 deg, to EN ISO 20471 figures quoted from
    memory; the ring (1.4 to 3.6 deg) and the projector and lasers (11 to 25 deg) are outside that range, so
    the values used are extrapolated."""
    f = film or RetroFilm()
    a = np.abs(np.asarray(alpha_deg, dtype=np.float64))
    b = np.abs(np.asarray(beta_deg, dtype=np.float64))
    core = f.core_ra * np.exp(-((a / f.core_deg) ** 2)) * np.exp(-((b / f.core_entrance_deg) ** f.core_entrance_power))
    wing = f.wing_ra / (1.0 + (a / f.wing_deg) ** 2) * np.interp(b, f.wing_entrance[0], f.wing_entrance[1], right=0.0)
    return f.scale * (core + wing)


def film_gain(alpha_deg, beta_in_deg, cos_in, cos_view, film: RetroFilm | None = None) -> np.ndarray:
    """The film's effective albedo for one point source: multiply the matt irradiance ``E`` (which holds
    ``cos_in``) by it. ``pi R_A / (cos_in cos_view)`` for the retro part, plus the matt floor."""
    f = film or RetroFilm()
    ci = np.maximum(np.asarray(cos_in, dtype=np.float64), 1e-3)
    cv = np.maximum(np.asarray(cos_view, dtype=np.float64), 1e-3)
    return math.pi * retro_coefficient(alpha_deg, beta_in_deg, f) / (ci * cv) + f.diffuse


def box_coverage(t: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The share of the unit box ``x, y in [-1/2, 1/2]`` where ``a x + b y < t`` (exact for a straight edge):
    the cumulative distribution of the sum of two uniform variables, a trapezoid."""
    t = np.asarray(t, dtype=np.float64)
    p = np.abs(np.asarray(a, dtype=np.float64)) / 2.0
    q = np.abs(np.asarray(b, dtype=np.float64)) / 2.0
    p, q = np.maximum(p, q), np.minimum(p, q)
    p = np.maximum(p, 1e-12)
    q = np.maximum(q, 1e-15)
    lo, hi = -(p + q), p + q
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        low = (t - lo) ** 2 / (8.0 * p * q)
        mid = (t + p) / (2.0 * p)
        up = 1.0 - (hi - t) ** 2 / (8.0 * p * q)
    out = np.where(t < -(p - q), low, np.where(t <= p - q, mid, up))
    return np.clip(np.where(t <= lo, 0.0, np.where(t >= hi, 1.0, out)), 0.0, 1.0)


# --------------------------------------------------------------------------- the targets
def _unit(v) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64).reshape(3)
    return v / np.linalg.norm(v)


@dataclass
class RetroTarget:
    """One sticker: ``center`` and ``normal`` (out of the surface) in world coordinates, mm. ``u`` and ``v``
    span its plane (derived). ``host`` names what it is stuck on (for the truth only)."""

    id: int
    center: np.ndarray
    normal: np.ndarray
    diameter_mm: float = 6.0
    ring_mm: float | None = None
    host: str = ""
    film: RetroFilm = field(default_factory=RetroFilm)
    u: np.ndarray = field(init=False, repr=False)
    v: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.center = np.asarray(self.center, dtype=np.float64).reshape(3)
        self.normal = _unit(self.normal)
        self.diameter_mm = float(self.diameter_mm)
        if self.ring_mm is None:
            self.ring_mm = ring_outer_mm(self.diameter_mm)
        self.ring_mm = float(self.ring_mm)
        if not self.ring_mm >= self.diameter_mm > 0:
            raise ValueError(f"target {self.id}: needs 0 < diameter <= ring, got {self.diameter_mm}, {self.ring_mm}")
        a = np.array([1.0, 0.0, 0.0]) if abs(self.normal[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        self.u = _unit(np.cross(self.normal, np.cross(a, self.normal)))
        self.v = np.cross(self.normal, self.u)

    @property
    def radius(self) -> float:
        return 0.5 * self.diameter_mm

    @property
    def ring_radius(self) -> float:
        return 0.5 * float(self.ring_mm)

    def to_dict(self) -> dict:
        return {"id": int(self.id), "center": [float(x) for x in self.center], "normal": [float(x) for x in self.normal],
                "diameter_mm": self.diameter_mm, "ring_mm": float(self.ring_mm), "host": self.host,
                "film": asdict(self.film)}


def targets_on_table(xy: Iterable[Sequence[float]], z: float = 0.0, diameter_mm: float = 6.0, first_id: int = 0,
                     host: str = "table", ring_mm: float | None = None) -> list[RetroTarget]:
    """Targets on a level surface at height ``z`` (world x, y; normal +z)."""
    return [RetroTarget(first_id + k, (float(x), float(y), float(z)), (0.0, 0.0, 1.0), diameter_mm, ring_mm, host)
            for k, (x, y) in enumerate(xy)]


def targets_on_heightfield(prim, xy_local: Iterable[Sequence[float]], diameter_mm: float = 6.0, first_id: int = 0,
                           ring_mm: float | None = None) -> list[RetroTarget]:
    """Targets on a :class:`~ohs.sim.scene.HeightField`'s top (its local +z side) at local ``(x, y)``: the
    centre on the surface, the normal the surface's there (the sticker taken as flat: on the gently curved
    panels the surface leaves its plane by less than 0.01 mm under a 10 mm ring)."""
    out = []
    for k, (x, y) in enumerate(xy_local):
        h, hx, hy = prim.height(np.array([float(x)]), np.array([float(y)]))
        pl = np.array([float(x), float(y), float(h[0])])
        nl = _unit([-float(hx[0]), -float(hy[0]), 1.0])
        out.append(RetroTarget(first_id + k, prim.R @ pl + prim.t, prim.R @ nl, diameter_mm, ring_mm, prim.name))
    return out


def add_targets(scene, targets: Iterable[RetroTarget], renumber: bool = True):
    """Add targets to ``scene.targets`` (ids renumbered after the ones there, unless ``renumber`` is False);
    returns the scene."""
    targets = list(targets)
    if renumber:
        base = len(scene.targets)
        for k, t in enumerate(targets):
            t.id = base + k
    scene.targets.extend(targets)
    ids = [t.id for t in scene.targets]
    if len(set(ids)) != len(ids):
        raise ValueError("target ids must be unique")
    return scene


def targets_truth(scene) -> dict:
    """The targets' truth, JSON-able: every target's id, centre, normal, diameters and host, and the scene's
    bars (``meta["scale_bars"]``, ``meta["ball_bar"]``) when it has them."""
    out: dict = {"frame": "sim world (Z up), mm", "targets": [t.to_dict() for t in scene.targets]}
    for key in ("scale_bars", "ball_bar"):
        if key in scene.meta:
            out[key] = scene.meta[key]
    return out


# --------------------------------------------------------------------------- scattering
def _in_keep_out(p: np.ndarray, shapes: Sequence[Sequence[float]], clearance: float) -> bool:
    x, y = float(p[0]), float(p[1])
    for s in shapes:
        if len(s) == 3:  # circle (cx, cy, r)
            if math.hypot(x - s[0], y - s[1]) < s[2] + clearance:
                return True
        elif len(s) == 4:  # rectangle (x0, x1, y0, y1)
            if s[0] - clearance < x < s[1] + clearance and s[2] - clearance < y < s[3] + clearance:
                return True
        else:
            raise ValueError(f"a keep-out shape is (cx, cy, r) or (x0, x1, y0, y1), got {s!r}")
    return False


def scatter_xy(region: Sequence[float] | Sequence[Sequence[float]], seed: int = 0, min_spacing: float = 50.0,
               keep_out: Sequence[Sequence[float]] = (), clearance: float = 6.0,
               line_mm: float = 2.0, line_reach: float = 160.0, attempts: int = 4000,
               max_count: int | None = None, avoid: Sequence[Sequence[float]] = ()) -> np.ndarray:
    """Random places (k, 2) for targets: inside ``region`` (a rectangle ``(x0, x1, y0, y1)``, or a list of them:
    their union) by at least ``clearance`` (mm, at least the ring's radius plus a margin: never over an edge),
    at least ``clearance`` outside every ``keep_out`` shape (circles ``(cx, cy, r)``, rectangles), and at least
    ``min_spacing`` apart. Dart throwing to saturation (``attempts`` misses in a row end it), so a place's
    nearest neighbour ends up ``min_spacing`` to about twice that away (50 to 100 mm by default;
    :func:`spacing_stats`); a place within ``line_mm`` of the line through two others within ``line_reach`` of
    it is refused (no three in a line, so no regular grid either). ``avoid``: places already taken (k, 2), e.g.
    on another surface, that count for the spacing and the lines but are not returned. Seeded: the same
    arguments give the same places. (The stream is ``seed + 4242``: callers that scatter several regions with
    ``seed``, ``seed + 1``, ... share streams across seeds, e.g. one scene's second region with the next seed's
    first. Harmless, and kept so that the scenes already measured stay as they are; a ``SeedSequence([seed,
    region])`` would separate them.)"""
    rects = [tuple(map(float, region))] if len(region) == 4 and np.isscalar(region[0]) else [tuple(map(float, r)) for r in region]
    areas = np.array([max(r[1] - r[0] - 2 * clearance, 0.0) * max(r[3] - r[2] - 2 * clearance, 0.0) for r in rects])
    if areas.sum() <= 0:
        return np.zeros((0, 2))
    rng = np.random.default_rng(int(seed) + 4242)
    old = [np.asarray(a, dtype=np.float64)[:2] for a in avoid]
    pts: list[np.ndarray] = []
    miss = 0
    while miss < attempts and (max_count is None or len(pts) < max_count):
        r = rects[int(rng.choice(len(rects), p=areas / areas.sum()))]
        p = np.array([rng.uniform(r[0] + clearance, r[1] - clearance), rng.uniform(r[2] + clearance, r[3] - clearance)])
        ok = not _in_keep_out(p, keep_out, clearance)
        if ok and (pts or old):
            P = np.asarray(old + pts)
            d = np.hypot(*(P - p).T)
            ok = bool(d.min() >= min_spacing)
            if ok:
                near = P[d < line_reach]
                if len(near) >= 2:
                    i, j = np.triu_indices(len(near), 1)
                    e = near[j] - near[i]
                    w = p - near[i]
                    L = np.maximum(np.hypot(e[:, 0], e[:, 1]), 1e-9)
                    ok = bool(np.all(np.abs(e[:, 0] * w[:, 1] - e[:, 1] * w[:, 0]) / L >= line_mm))
        if ok:
            pts.append(p)
            miss = 0
        else:
            miss += 1
    return np.asarray(pts).reshape(-1, 2)


def spacing_stats(xy: np.ndarray) -> dict:
    """Nearest-neighbour distances of places (k, 2) or (k, 3): min, median, max (mm)."""
    P = np.asarray(xy, dtype=np.float64)
    if len(P) < 2:
        return {"n": int(len(P)), "nn_min": None, "nn_median": None, "nn_max": None}
    D = np.linalg.norm(P[:, None, :] - P[None, :, :], axis=2)
    np.fill_diagonal(D, np.inf)
    nn = D.min(axis=1)
    return {"n": int(len(P)), "nn_min": float(nn.min()), "nn_median": float(np.median(nn)), "nn_max": float(nn.max())}


def keep_out_of_markers(scene, grow_mm: float = 3.0) -> list[tuple[float, float, float]]:
    """Keep-out circles (world x, y, r) round the AprilTag stickers of ``scene.markers`` lying on a level
    surface (their label's corner circle, grown by ``grow_mm`` and by a quarter of the tag for the margin)."""
    out = []
    for X in scene.markers.values():
        X = np.asarray(X, dtype=np.float64)
        c = X.mean(axis=0)
        r = float(np.max(np.linalg.norm(X - c, axis=1)))
        side = float(np.linalg.norm(X[1] - X[0]))
        out.append((float(c[0]), float(c[1]), r + side / 4.0 * math.sqrt(2.0) + grow_mm))
    return out


# --------------------------------------------------------------------------- bars
def scale_bar(center_xy: Sequence[float], yaw_deg: float = 0.0, length_mm: float = 250.0, z: float = 0.0,
              diameter_mm: float = 6.0, bar_size: Sequence[float] = (300.0, 25.0, 6.0), albedo: float = 0.08,
              name: str = "scale_bar"):
    """A scale bar lying on a level surface at height ``z``: a rigid bar (``bar_size`` long, wide, thick; dark
    carbon, ``albedo``) with two targets on its top face ``length_mm`` apart (centre to centre), along it,
    symmetric about its middle. Returns ``(primitive, [target, target], truth)``; the truth has the two
    targets' ids (filled in by :func:`add_targets`: read them from the targets), their centres and the length."""
    from ohs.sim.scene import Box  # noqa: PLC0415 (scene imports this module lazily)

    L, W, H = (float(v) for v in bar_size)
    if length_mm + ring_outer_mm(diameter_mm) + 2.0 > L:
        raise ValueError(f"a {L} mm bar cannot hold targets {length_mm} mm apart")
    R = so3_exp(np.array([0.0, 0.0, math.radians(yaw_deg)]))
    c = np.array([float(center_xy[0]), float(center_xy[1]), z + H / 2.0])
    prim = Box(make_se3(R, c), (L / 2.0, W / 2.0, H / 2.0), albedo, name=name)
    ends = [c + R @ np.array([s * length_mm / 2.0, 0.0, H / 2.0]) for s in (-1.0, 1.0)]
    targets = [RetroTarget(k, e, (0.0, 0.0, 1.0), diameter_mm, host=name) for k, e in enumerate(ends)]
    truth = {"name": name, "length_mm": float(length_mm), "bar_mm": [L, W, H], "yaw_deg": float(yaw_deg),
             "centers": [[float(x) for x in e] for e in ends]}
    return prim, targets, truth


def ball_bar(center_xy: Sequence[float], yaw_deg: float = 0.0, spacing_mm: float = 200.0, ball_mm: float = 25.4,
             z: float = 0.0, seed: int = 0, name: str = "ball_bar"):
    """A ball bar standing on a level surface at height ``z``: two matt balls (``ball_mm``; the 25.4 mm balls
    of ``tools/verify_scan.py``'s example) ``spacing_mm`` apart centre to centre, each on a post (Ø 8 mm, 15 mm
    tall) on a bar (``spacing_mm`` + 40 long, 20 wide, 10 thick). Returns ``(primitives, truth)``."""
    from ohs.sim.scene import Box, Cylinder, NoiseAlbedo, Sphere  # noqa: PLC0415

    R = so3_exp(np.array([0.0, 0.0, math.radians(yaw_deg)]))
    c = np.array([float(center_xy[0]), float(center_xy[1]), z + 5.0])
    dark = NoiseAlbedo(mean=0.15, contrast=0.05, scale_mm=3.0, seed=seed + 31)
    prims = [Box(make_se3(R, c), (spacing_mm / 2.0 + 20.0, 10.0, 5.0), dark, name=f"{name}_bar")]
    r = ball_mm / 2.0
    centers = []
    for k, s in enumerate((-1.0, 1.0)):
        foot = c + R @ np.array([s * spacing_mm / 2.0, 0.0, 5.0])
        prims.append(Cylinder(make_se3(np.eye(3), foot + [0.0, 0.0, 7.5]), 4.0, 7.5, dark, name=f"{name}_post{k}"))
        bc = foot + np.array([0.0, 0.0, 15.0 + r - 0.5])  # the ball sits 0.5 mm into its post's top
        centers.append(bc)
        prims.append(Sphere(bc, r, NoiseAlbedo(mean=0.75, contrast=0.02, scale_mm=2.5, seed=seed + 41 + k), name=f"{name}_ball{k}"))
    truth = {"name": name, "ball_mm": float(ball_mm), "spacing_mm": float(np.linalg.norm(centers[1] - centers[0])),
             "centers": [[float(x) for x in b] for b in centers]}
    return prims, truth


# --------------------------------------------------------------------------- what a frame sees
def targets_in_view(scene, T_wc: np.ndarray, stereo, margin_px: float = 12.0, max_entrance_deg: float = 60.0,
                    occlusion: bool = True, whole_ring: bool = False) -> np.ndarray:
    """Ids of the targets a frame at pose ``T_wc`` sees in both cameras: the centre in front of each camera and
    inside its raw image by ``margin_px``, the entrance angle (normal against the direction to that camera) under
    ``max_entrance_deg`` (past about 60 deg the film returns almost nothing), and (``occlusion``) nothing of the
    scene between the centre and the camera. ``whole_ring``: also nothing between the camera and any of 16 points
    on the black ring's outer edge (a target partly hidden by a nearer edge is left out; with the default only
    its centre has to be seen)."""
    from ohs.sim.render import _raw_frames, project_to_raw  # noqa: PLC0415

    if not scene.targets:
        return np.zeros(0, dtype=np.int64)
    T_wc = np.asarray(T_wc, dtype=np.float64).reshape(4, 4)
    C = np.array([t.center for t in scene.targets])
    N = np.array([t.normal for t in scene.targets])
    ids = np.array([t.id for t in scene.targets])
    Pc = (C - T_wc[:3, 3]) @ T_wc[:3, :3]
    w, h = stereo.image_size
    ok = np.ones(len(C), dtype=bool)
    cos_max = math.cos(math.radians(max_entrance_deg))
    for side, (_, o_c, _, _) in _raw_frames(stereo).items():
        uv = project_to_raw(Pc, stereo, side)
        o_w = T_wc[:3, :3] @ o_c + T_wc[:3, 3]
        to_cam = o_w - C
        dist = np.linalg.norm(to_cam, axis=1)
        ok &= np.isfinite(uv).all(axis=1) & (uv[:, 0] >= margin_px) & (uv[:, 0] <= w - 1 - margin_px)
        ok &= (uv[:, 1] >= margin_px) & (uv[:, 1] <= h - 1 - margin_px)
        ok &= np.einsum("ij,ij->i", N, to_cam) / dist > cos_max
        if occlusion and np.any(ok):
            sel = np.flatnonzero(ok)
            start = C[sel] + 1e-3 * N[sel]
            dvec = to_cam[sel] / dist[sel, None]
            occ = scene.occluded(start, dvec, dist[sel] - 1e-3)
            ok[sel[occ]] = False
        if whole_ring and np.any(ok):
            a = np.linspace(0.0, 2.0 * np.pi, 16, endpoint=False)
            for k in np.flatnonzero(ok):
                t = scene.targets[k]
                P = t.center + t.ring_radius * (np.cos(a)[:, None] * t.u + np.sin(a)[:, None] * t.v) + 1e-3 * t.normal
                v = o_w - P
                dd = np.linalg.norm(v, axis=1)
                if np.any(scene.occluded(P, v / dd[:, None], dd - 1e-3)):
                    ok[k] = False
    return ids[ok]


# --------------------------------------------------------------------------- scenes
def sphere_on_plane_targets(seed: int = 0, diameter_mm: float = 6.0, region_half: float = 260.0,
                            min_spacing_mm: float = 50.0):
    """The sphere on the plane (:func:`ohs.sim.scene.sphere_on_plane`, its AprilTags kept) with targets
    scattered on the table round it, ``min_spacing_mm`` to about twice that apart (50 to 100 mm by default),
    clear of the sphere's foot and of the tags."""
    from ohs.sim.scene import sphere_on_plane  # noqa: PLC0415

    sc = sphere_on_plane(seed=seed)
    r = float(sc.meta["sphere_radius"])
    keep = [(0.0, 0.0, r + 6.0)] + keep_out_of_markers(sc)
    xy = scatter_xy((-region_half, region_half, -region_half, region_half), seed=seed, keep_out=keep,
                    clearance=ring_outer_mm(diameter_mm) / 2.0 + 2.0, min_spacing=min_spacing_mm)
    add_targets(sc, targets_on_table(xy, 0.0, diameter_mm))
    sc.name = "sphere_on_plane_targets"
    sc.meta["targets"] = {"diameter_mm": float(diameter_mm), "layout": "scattered on the table, 50 mm apart at least"}
    return sc


def artefact_scene(seed: int = 0, diameter_mm: float = 6.0, min_spacing_mm: float = 50.0):
    """A ball bar (two matt Ø 25.4 balls 200 mm apart) and a scale bar (two targets 250 mm apart on a dark bar)
    on a matt table with targets scattered round them, for the artefact check of ``tools/verify_scan.py``:
    ``meta["ball_bar"]``, ``meta["scale_bars"]`` hold their truth (the scale bar's target ids too)."""
    from ohs.sim.scene import NoiseAlbedo, Scene, _table  # noqa: PLC0415

    table = _table(0.0, 700.0, NoiseAlbedo(mean=0.45, contrast=0.06, scale_mm=4.0, seed=seed), name="table")
    bb_prims, bb = ball_bar((0.0, -45.0), yaw_deg=8.0, seed=seed)
    sb_prim, sb_targets, sb = scale_bar((0.0, 70.0), yaw_deg=-6.0, diameter_mm=diameter_mm)
    sc = Scene([table, *bb_prims, sb_prim], name="artefact", target=(0.0, 10.0, 15.0), radius=170.0,
               meta={"trajectory": {"distance": (230.0, 300.0), "elevation_deg": (50.0, 75.0), "sweep_deg_s": 20.0}})
    add_targets(sc, sb_targets)
    sb["target_ids"] = [t.id for t in sb_targets]
    keep = [(-121.0, 121.0, -72.0, -18.0), (-151.0, 151.0, 41.5, 98.5)]  # the two bars' footprints (yawed)
    xy = scatter_xy((-300.0, 300.0, -250.0, 250.0), seed=seed, keep_out=keep, clearance=ring_outer_mm(diameter_mm) / 2.0 + 2.0,
                    min_spacing=min_spacing_mm, avoid=[t.center[:2] for t in sb_targets])
    add_targets(sc, targets_on_table(xy, 0.0, diameter_mm))
    sc.meta.update({"ball_bar": bb, "scale_bars": [sb], "targets": {"diameter_mm": float(diameter_mm)}})
    return sc
