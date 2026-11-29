"""Round retro-reflective targets and the ring lights in the simulator (ENGINE_PLAN X23 task 1, ``ohs.sim.targets``).

How a target images (size, centre, brightness against the table, the fall with tilt and with the observation
angle, the black ring, the other camera's ring, a tilted target's ellipse), the truth written to a recording,
the scatter helper's rules, the scenes with targets, determinism, and every existing scene unchanged byte for
byte when it has no targets. The probes render at 1280 x 800 (f = 720 px), ideal cameras, without noise unless
said."""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

SOFTWARE = Path(__file__).resolve().parents[1]
if str(SOFTWARE) not in sys.path:
    sys.path.insert(0, str(SOFTWARE))

from ohs.geometry import make_se3  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.sim.datasets import make_scan_recording  # noqa: E402
from ohs.sim.nominal import nominal_calibration  # noqa: E402
from ohs.sim.render import Renderer, RenderParams  # noqa: E402
from ohs.sim.scene import ConstantAlbedo, Rect, Scene, _table, make_scene  # noqa: E402
from ohs.sim.targets import (  # noqa: E402
    RetroTarget,
    RingLight,
    box_coverage,
    retro_coefficient,
    scatter_xy,
    spacing_stats,
    targets_in_view,
)
from ohs.sim.trajectory import HandheldTrajectory  # noqa: E402

SIZE = (1280, 800)
F = 720.0
CX, CY = (SIZE[0] - 1) / 2.0, (SIZE[1] - 1) / 2.0
CLEAN = dict(noise_sigma=0.0, shot_noise=0.0, speckle=0.0, dots_on=False, lines_on=False, seed=1)


def look_at(eye, at) -> np.ndarray:
    z = np.asarray(at, float) - np.asarray(eye, float)
    z /= np.linalg.norm(z)
    x = np.cross([0.0, 1.0, 0.0], z)
    x /= np.linalg.norm(x)
    return make_se3(np.column_stack([x, np.cross(z, x), z]), np.asarray(eye, float))


def table_scene(diameter: float = 6.0) -> Scene:
    sc = Scene([_table(0.0, 800.0, ConstantAlbedo(0.45))], name="probe")
    sc.targets = [RetroTarget(0, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), diameter)]
    return sc


_CACHE: dict = {}


def probe(dist: float = 250.0, tilt: float = 0.0, ring: RingLight | None = None, diameter: float = 6.0, **rp) -> dict:
    """A target on a matt table (albedo 0.45) at the left camera's image centre, ``dist`` mm away, the camera
    turned ``tilt`` degrees off the target's normal (in the world's x-z plane)."""
    key = (dist, tilt, ring, diameter, tuple(sorted(rp.items())))
    if key not in _CACHE:
        th = math.radians(tilt)
        T = look_at([dist * math.sin(th), 0.0, dist * math.cos(th)], [0.0, 0.0, 0.0])
        with Renderer(nominal_calibration(SIZE), None, table_scene(diameter), RenderParams(**{**CLEAN, **rp}), ring=ring) as r:
            left, right, _ = r.render(T)
            aux = r.render_aux(T)
        cov, rc = aux["target_cover"].astype(float), aux["target_ring_cover"].astype(float)
        _CACHE[key] = {
            "T": T, "left": left, "right": right, "cover": cov, "ring_cover": rc,
            "disc": float(left[cov > 0.999].mean()) if (cov > 0.999).any() else math.nan,
            "ring": float(left[rc > 0.999].mean()) if (rc > 0.999).any() else math.nan,
            "table": float(np.median(left[(aux["target_id"] < 0)][::97])),
        }
    return _CACHE[key]


def polygon_moments(P: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """Area, centroid and central second moments (2x2, per unit area) of a closed polygon (k, 2)."""
    x, y = P[:, 0], P[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    c = x * y1 - x1 * y
    A = c.sum() / 2.0
    cx = ((x + x1) * c).sum() / (6.0 * A)
    cy = ((y + y1) * c).sum() / (6.0 * A)
    ixx = ((x * x + x * x1 + x1 * x1) * c).sum() / (12.0 * A)
    iyy = ((y * y + y * y1 + y1 * y1) * c).sum() / (12.0 * A)
    ixy = ((x * y1 + 2 * x * y + 2 * x1 * y1 + x1 * y) * c).sum() / (24.0 * A)
    M = np.array([[ixx - cx * cx, ixy - cx * cy], [ixy - cx * cy, iyy - cy * cy]])
    return abs(A), np.array([cx, cy]), M


def projected_disc(T_wc: np.ndarray, center, normal, radius: float, n: int = 4096) -> np.ndarray:
    """The exact image (pinhole, f = 720, principal point at the centre) of a circle: (n, 2) px."""
    t = RetroTarget(0, center, normal, 2 * radius)
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    P = t.center + radius * (np.cos(a)[:, None] * t.u + np.sin(a)[:, None] * t.v)
    Pc = (P - T_wc[:3, 3]) @ T_wc[:3, :3]
    return np.column_stack([F * Pc[:, 0] / Pc[:, 2] + CX, F * Pc[:, 1] / Pc[:, 2] + CY])


def cover_moments(cov: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    v, u = np.mgrid[0:cov.shape[0], 0:cov.shape[1]]
    A = cov.sum()
    c = np.array([(cov * u).sum(), (cov * v).sum()]) / A
    du, dv = u - c[0], v - c[1]
    M = np.array([[(cov * du * du).sum(), (cov * du * dv).sum()], [(cov * du * dv).sum(), (cov * dv * dv).sum()]]) / A
    return A, c, M - np.eye(2) / 12.0  # Sheppard's correction: pixel-box averages at the pixels' centres


# --------------------------------------------------------------------------- the model's pieces
def test_retro_coefficient_fits_the_standards_points():
    """The fit against the EN ISO 20471 class-2 minima it was made from (quoted from memory, see the module):
    within 12 % at every point, and falling with the observation angle and with the entrance angle."""
    pts = {(0.2, 5): 330, (0.33, 5): 250, (1.0, 5): 25, (1.5, 5): 10, (0.2, 20): 290, (0.2, 30): 180, (0.2, 40): 65,
           (1.5, 20): 7, (1.5, 30): 5, (1.5, 40): 4}
    for (a, b), want in pts.items():
        assert abs(float(retro_coefficient(a, b)) / want - 1.0) < 0.12, (a, b)
    al = np.linspace(0.0, 20.0, 200)
    assert np.all(np.diff(retro_coefficient(al, 0.0)) < 0)
    be = np.linspace(5.0, 70.0, 100)
    assert np.all(np.diff(retro_coefficient(2.2, be)) <= 0)


def test_box_coverage_is_the_area_of_the_box_under_the_edge():
    rng = np.random.default_rng(0)
    for _ in range(50):
        a, b, t = rng.uniform(-2, 2), rng.uniform(-2, 2), rng.uniform(-2, 2)
        x, y = np.meshgrid((np.arange(400) + 0.5) / 400 - 0.5, (np.arange(400) + 0.5) / 400 - 0.5)
        want = float(np.mean(a * x + b * y < t))
        assert abs(float(box_coverage(t, a, b)) - want) < 3e-3


# --------------------------------------------------------------------------- how a target images
def test_a_facing_target_is_a_disc_of_its_size_centred_where_its_centre_projects():
    """6 mm at 250 mm: 6 x 720 / 250 = 17.28 px across. The dot's share of each pixel (the render's own
    coverage) has the exact projected disc's area and centre; the noise-free picture's centre (grey levels
    above the black ring's, in a window) is within 0.02 px of it."""
    p = probe()
    A, c, _ = cover_moments(p["cover"])
    Ae, ce, _ = polygon_moments(projected_disc(p["T"], (0, 0, 0), (0, 0, 1), 3.0))
    assert abs(2 * math.sqrt(A / math.pi) - 17.28) < 0.03
    assert abs(A / Ae - 1.0) < 1e-3
    assert np.hypot(*(c - ce)) < 0.005
    assert np.hypot(ce[0] - CX, ce[1] - CY) < 1e-6  # facing, on the axis: the disc's centre is the centre's image
    img = p["left"].astype(float)
    v0, u0 = int(round(CY)), int(round(CX))
    win = img[v0 - 20:v0 + 21, u0 - 20:u0 + 21]
    w = np.clip(win - (p["ring"] + p["disc"]) / 2.0, 0.0, None)  # above halfway between the ring and the disc
    vv, uu = np.mgrid[v0 - 20:v0 + 21, u0 - 20:u0 + 21]
    ci = np.array([(w * uu).sum(), (w * vv).sum()]) / w.sum()
    assert np.hypot(*(ci - ce)) < 0.02


def test_a_3mm_target_is_half_as_wide():
    A, _, _ = cover_moments(probe(diameter=3.0)["cover"])
    assert abs(2 * math.sqrt(A / math.pi) - 8.64) < 0.03


def test_an_off_axis_target_is_centred_on_its_projected_ellipse():
    """A target facing the camera centre but seen 300 px right and 180 px down of the image centre: the
    coverage's centre is the exact projected ellipse's (to 0.005 px), which itself lies off the image of
    the target's centre by the perspective bias: 0.062 px here, for 6 mm at 250 mm and 350 px off centre."""
    calib = nominal_calibration(SIZE)
    T = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])
    d_c = np.array([300.0 / F, 180.0 / F, 1.0])
    d_c /= np.linalg.norm(d_c)
    C = T[:3, :3] @ (250.0 * d_c) + T[:3, 3]
    n = -(T[:3, :3] @ d_c)
    t = RetroTarget(0, C, n, 6.0)
    host = Rect(make_se3(np.column_stack([t.v, t.u, -t.normal]), C), (-40, 40, -40, 40), ConstantAlbedo(0.45), name="plate")
    sc = Scene([host], targets=[t])
    with Renderer(calib, None, sc, RenderParams(**CLEAN)) as r:
        aux = r.render_aux(T)
    _, c, _ = cover_moments(aux["target_cover"].astype(float))
    _, ce, _ = polygon_moments(projected_disc(T, C, n, 3.0))
    centre_image = np.array([CX + 300.0, CY + 180.0])
    assert np.hypot(*(c - ce)) < 0.005
    assert 0.04 < np.hypot(*(ce - centre_image)) < 0.09


def test_a_tilted_target_images_as_an_ellipse_with_the_expected_axes():
    """Tilted 45 deg (the view turned in the x-z plane): an ellipse whose half axes are the exact projection's
    (to 0.3 %), about 8.64 px and 8.64 cos 45 = 6.11 px, the short one along the image's x."""
    p = probe(tilt=45.0)
    _, c, M = cover_moments(p["cover"])
    _, ce, Me = polygon_moments(projected_disc(p["T"], (0, 0, 0), (0, 0, 1), 3.0))
    ev, V = np.linalg.eigh(M)
    eve, _ = np.linalg.eigh(Me)
    axes, axes_e = 2.0 * np.sqrt(ev), 2.0 * np.sqrt(eve)  # a uniform ellipse: variance = half axis^2 / 4
    assert np.all(np.abs(axes / axes_e - 1.0) < 3e-3)
    assert abs(axes_e[1] - 8.64) < 0.1 and abs(axes_e[0] - 8.64 * math.cos(math.radians(45))) < 0.15
    assert abs(V[0, 0]) > 0.99  # the short axis along x
    assert np.hypot(*(c - ce)) < 0.005


def test_brightness_against_the_table_and_where_it_stays_below_saturation():
    """Default ring (10 DN at 250 mm on white), ambient 40: a 6 mm target facing the camera is a disc of about
    176 grey levels on a table of 24 at 250 mm, 191 at 150 mm and 155 at 400 mm (the observation angle grows as
    the distance falls, so the return hardly changes with distance), never saturated with the dots and lasers
    off.
    The brightness the film gets rests on ``ohs.sim.targets.retro_coefficient``, FITTED only at observation angles
    0.2 to 1.5 deg and entrance angles 5 to 40 deg (EN ISO 20471 figures quoted from memory); the ring (1.4 to
    3.6 deg) lies outside that range, so this pins an extrapolated value with no independent reference."""
    for d, lo, hi in ((150.0, 180, 205), (250.0, 165, 190), (400.0, 140, 170)):
        p = probe(d)
        assert lo < p["disc"] < hi, (d, p["disc"])
        assert p["disc"] > 5.0 * p["table"]
        assert p["left"][p["cover"] > 0].max() < 255


def test_the_return_falls_with_tilt():
    """0, 30, 45 and 60 deg at 250 mm.
    The brightness the film gets rests on ``ohs.sim.targets.retro_coefficient``, FITTED only at observation angles
    0.2 to 1.5 deg and entrance angles 5 to 40 deg (EN ISO 20471 figures quoted from memory); the ring (1.4 to
    3.6 deg) lies outside that range, so this pins an extrapolated value with no independent reference."""
    discs = [probe(tilt=t)["disc"] for t in (0.0, 30.0, 45.0, 60.0)]
    off = probe(ring=RingLight(on=False))["disc"]  # the film under the ambient light alone
    assert all(a > b for a, b in zip(discs, discs[1:]))
    retro = [d - off for d in discs]
    assert 0.6 < retro[1] / retro[0] < 0.8 and 0.4 < retro[2] / retro[0] < 0.6 and retro[3] / retro[0] < 0.25


def test_the_return_falls_with_the_observation_angle():
    """LEDs 5 mm off the lens axis (1.1 deg at 250 mm) return more than the default 9.5 mm (2.2 deg), which
    returns more than 20 mm (4.6 deg); the table hardly changes. (A dimmer ring, so that 5 mm stays unsaturated.)"""
    near = probe(ring=RingLight(radius_mm=5.0, power=4.0))
    far = probe(ring=RingLight(radius_mm=20.0, power=4.0))
    base = probe(ring=RingLight(power=4.0))
    assert near["disc"] > 1.5 * base["disc"] and base["disc"] > 2.0 * far["disc"]
    assert abs(near["table"] - far["table"]) <= 1.0


def test_the_black_ring_stays_dark():
    p = probe()
    assert p["ring"] < 12.0 and p["ring"] < 0.4 * p["table"]


def test_the_other_cameras_ring_adds_little():
    """The right camera's ring, 60 mm from the left lens (about 13.6 deg at 250 mm), adds 2.5 to 5 % of what the
    left camera's own ring returns (the model gives about 3.5 %: its wing's tail and its matt floor; measured
    3.7 %)."""
    both, own, off = probe()["disc"], probe(ring=RingLight(other_eye=False))["disc"], probe(ring=RingLight(on=False))["disc"]
    assert 0.025 * (own - off) < both - own < 0.05 * (own - off)


def test_dots_on_a_target_saturate_it_at_250mm():
    """The projector's dots fall on the film as on any surface (the film returns them toward the projector, about
    12 deg away, so facing, a dot there is as bright as on a matt surface of albedo about 0.9: ``film_gain`` at
    11.7 deg, an extrapolation of the fitted model, see the brightness test): on top of the disc they saturate."""
    p = probe(dots_on=True, lines_on=True)
    assert p["left"][p["cover"] > 0].max() == 255


# --------------------------------------------------------------------------- truth, scatter, scenes
def test_the_truth_is_written_to_the_recording(tmp_path):
    sc = make_scene("sphere_on_plane_targets", 0)
    rec = make_scan_recording(tmp_path / "rec", scene=sc, n_frames=2, image_size=(320, 200), seed=2, depth_every=0)
    truth = json.loads((rec / "ground_truth" / "targets.json").read_text(encoding="utf-8"))
    assert len(truth["targets"]) == len(sc.targets) > 0
    for got, t in zip(truth["targets"], sc.targets):
        assert got["id"] == t.id and np.allclose(got["center"], t.center) and np.allclose(got["normal"], t.normal)
        assert got["diameter_mm"] == 6.0 and got["ring_mm"] == 10.0
    meta = RecordingReader(rec).meta
    assert meta["targets"] == len(sc.targets) and meta["ring_light"]["radius_mm"] == 9.5
    plain = make_scan_recording(tmp_path / "plain", scene="sphere_on_plane", n_frames=1, image_size=(160, 100), seed=2)
    assert not (plain / "ground_truth" / "targets.json").exists()
    assert "targets" not in RecordingReader(plain).meta and "ring_light" not in RecordingReader(plain).meta


def test_scatter_keeps_its_rules_and_its_seed():
    keep = [(0.0, 0.0, 60.0), (100.0, 200.0, -40.0, 40.0)]
    xy = scatter_xy((-300.0, 300.0, -300.0, 300.0), seed=3, keep_out=keep, clearance=7.0)
    assert len(xy) > 40
    D = np.linalg.norm(xy[:, None] - xy[None], axis=2)
    np.fill_diagonal(D, np.inf)
    assert D.min() >= 50.0 and D.min(axis=1).max() <= 100.0
    assert np.all(np.abs(xy) <= 293.0)
    assert np.all(np.hypot(xy[:, 0], xy[:, 1]) >= 67.0)
    assert not np.any((xy[:, 0] > 93) & (xy[:, 0] < 207) & (np.abs(xy[:, 1]) < 47))
    # no three in a line: of every triangle of neighbours, the place put last is 2 mm or more off the other two's line
    n = len(xy)
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                if max(D[i, j], D[i, k], D[j, k]) >= 160.0:
                    continue
                e = xy[j] - xy[i]
                w = xy[k] - xy[i]
                assert abs(e[0] * w[1] - e[1] * w[0]) / np.hypot(*e) >= 2.0
    assert np.array_equal(xy, scatter_xy((-300.0, 300.0, -300.0, 300.0), seed=3, keep_out=keep, clearance=7.0))
    assert not np.array_equal(xy[:5], scatter_xy((-300.0, 300.0, -300.0, 300.0), seed=4, keep_out=keep, clearance=7.0)[:5])


def _whole_on_host(sc) -> list[int]:
    """Targets whose ring (plus 0.3 mm) does not lie whole on one surface square to it."""
    bad = []
    for t in sc.targets:
        a = np.linspace(0, 2 * np.pi, 24, endpoint=False)
        P = t.center + (t.ring_radius + 0.3) * (np.cos(a)[:, None] * t.u + np.sin(a)[:, None] * t.v)
        o = P + 30.0 * t.normal
        d = np.repeat(-t.normal[None], len(P), axis=0)
        hit = sc.cast(o, d)
        X = o + hit.t[:, None] * d
        if not (np.all(np.isfinite(hit.t)) and np.abs((X - t.center) @ t.normal).max() < 0.05
                and np.all(hit.normal @ t.normal > 0.99)):
            bad.append(t.id)
    return bad


def test_the_standing_walls_with_targets():
    from tools import preset_study as ps
    from tools import wall_thickness_study as W

    sc, plain = W.fins_dots_scene(0), ps.fins_scene(0)
    # the part and the walls are those of the plain scene
    assert [p.name for p in sc.primitives] == [p.name for p in plain.primitives]
    for a, b in zip(sc.primitives, plain.primitives):
        assert np.array_equal(a.T_wo, b.T_wo) and np.array_equal(getattr(a, "half", 0), getattr(b, "half", 0))
    hosts = {t.host for t in sc.targets}
    assert hosts <= {"base", "block", "table"} and "base" in hosts and "table" in hosts
    for t in sc.targets:  # none on or within 6 mm of a wall
        for x in ps.FIN_X:
            assert not (abs(t.center[0] - x) < ps.FIN_HALF[0] + 6.0 and abs(t.center[1]) < 6.0)
    assert spacing_stats(np.array([t.center for t in sc.targets]))["nn_min"] >= 50.0
    assert _whole_on_host(sc) == []
    assert len({t.id for t in sc.targets}) == len(sc.targets)


def test_the_long_panel_with_targets():
    from tools import large_part_study as L

    sc = L.panel_dots_scene(0)
    panel = [t for t in sc.targets if t.host == "panel"]
    table = [t for t in sc.targets if t.host == "table"]
    assert len(panel) > 50 and len(table) > 50
    for t in panel:
        assert min(abs(t.center[0] - L.HOLE_X), abs(t.center[0] + L.HOLE_X)) > 12.0 or abs(t.center[1]) > 12.0
    assert spacing_stats(np.array([t.center[:2] for t in sc.targets]))["nn_min"] >= 50.0
    assert _whole_on_host(sc) == []


def test_the_artefact_scene_holds_its_bars():
    sc = make_scene("artefact", 0)
    sb = sc.meta["scale_bars"][0]
    a, b = (next(t for t in sc.targets if t.id == i) for i in sb["target_ids"])
    assert abs(np.linalg.norm(a.center - b.center) - sb["length_mm"]) < 1e-9 and sb["length_mm"] == 250.0
    bb = sc.meta["ball_bar"]
    assert abs(bb["spacing_mm"] - 200.0) < 1e-9
    assert spacing_stats(np.array([t.center for t in sc.targets]))["nn_min"] >= 50.0
    assert _whole_on_host(sc) == []


def test_frames_see_many_targets_along_the_scan():
    sc = make_scene("sphere_on_plane_targets", 0)
    calib = nominal_calibration(SIZE, realistic=True)
    tr = HandheldTrajectory(target=sc.target, t0=0.0, duration=1.2, seed=0, baseline=calib.stereo.baseline, **sc.meta["trajectory"])
    counts = [len(targets_in_view(sc, T, calib.stereo)) for T in tr.poses(np.linspace(0.0, 1.2, 12))]
    assert min(counts) >= 8


def test_renders_with_targets_are_deterministic():
    sc = make_scene("sphere_on_plane_targets", 1)
    calib = nominal_calibration((320, 200), realistic=True)
    tr = HandheldTrajectory(target=sc.target, t0=0.0, duration=1.0, seed=1, baseline=calib.stereo.baseline, **sc.meta["trajectory"])
    T = tr.poses(np.array([0.5]))[0]
    outs = []
    for _ in range(2):
        with Renderer(calib, None, make_scene("sphere_on_plane_targets", 1), RenderParams(seed=4)) as r:
            outs.append(b"".join(np.ascontiguousarray(a).tobytes() for a in r.render(T)))
    assert outs[0] == outs[1]


# --------------------------------------------------------------------------- unchanged without targets
#: digests of renders of existing scenes (320 x 200, realistic calibration, raw and rectified, and the aux
#: layers) taken on the code before targets existed (2026-11-28, the owner's mini PC; they depend on the exact
#: floating point of numpy and OpenCV, see tests/test_sim_frames_in_turn.py)
BEFORE = {
    "car_panel": ("9c36e6e477ed1134da371c01ad6b2ddc6a0911e9974ea6172efa8fde09bd83d8",
                  "5694b39b1bfc026c908112f14918be14a035bf9939990067e627a133bc495857"),
    "fins": ("2407635c627cd4114111fa60b4f58fa906be73fa2f9b5878f6fda28fdc9e48ee",
             "bed6b236e3a53b09c83f3db74f85e1b5d6ff3afa78a9f7c055616ae1318700ac"),
    "panel1300_tags": ("c1bc2166178e3081a6d495705c26f8f034f9dc27dc89af55e3a23c64b661d04c",
                       "2559182952d78c0d0d4ff8c99c767ff6991387bc33a119a778fc0c7ec3df1e65"),
}


@pytest.mark.parametrize("name", sorted(BEFORE))
def test_scenes_without_targets_render_as_before(name):
    from tools import large_part_study as L
    from tools import preset_study as ps

    sc = {"car_panel": lambda: make_scene("car_panel", 2), "fins": lambda: ps.fins_scene(0),
          "panel1300_tags": lambda: L.panel_scene(0, "tags")}[name]()
    calib = nominal_calibration((320, 200), realistic=True)
    tr = HandheldTrajectory(target=sc.target, t0=0.0, duration=1.0, seed=3, baseline=calib.stereo.baseline,
                            **dict(sc.meta.get("trajectory", {})))
    T = tr.poses(np.array([0.4]))[0]
    with Renderer(calib, None, sc, RenderParams(seed=3)) as r:
        h = hashlib.sha256()
        for rect in (False, True):
            for a in r.render(T, rectified=rect):
                h.update(np.ascontiguousarray(a).tobytes())
        aux = r.render_aux(T)
    h2 = hashlib.sha256()
    for k in sorted(aux):
        h2.update(k.encode())
        h2.update(np.ascontiguousarray(aux[k]).tobytes())
    assert (h.hexdigest(), h2.hexdigest()) == BEFORE[name]


# --------------------------------------------------------------------------- review additions (2026-11-28)
def test_grazing_views_get_no_cover_and_no_id():
    """Seen 4 deg off its plane the target is not drawn and has no id or cover (the coverage does not hold within
    about 5 deg); seen 10 deg off it, it is drawn and its coverage is the exact projection's area to 3 %."""
    low = probe(tilt=86.0)
    assert low["cover"].sum() == 0.0 and low["ring_cover"].sum() == 0.0
    th = math.radians(80.0)
    T = look_at([250.0 * math.sin(th), 0.0, 250.0 * math.cos(th)], [0.0, 0.0, 0.0])
    with Renderer(nominal_calibration(SIZE), None, table_scene(), RenderParams(**CLEAN)) as r:
        aux = r.render_aux(T)
    A, _, _ = cover_moments(aux["target_cover"].astype(float))
    Ae, _, _ = polygon_moments(projected_disc(T, (0, 0, 0), (0, 0, 1), 3.0))
    assert abs(A / Ae - 1.0) < 0.03
    assert np.array_equal(aux["target_id"] >= 0, aux["target_cover"] + aux["target_ring_cover"] > 0)


def test_ids_only_where_the_sticker_is():
    with Renderer(nominal_calibration(SIZE), None, table_scene(), RenderParams(**CLEAN)) as r:
        aux = r.render_aux(probe()["T"])
    has = aux["target_cover"] + aux["target_ring_cover"] > 0
    assert has.sum() > 0 and np.array_equal(aux["target_id"] >= 0, has)


def test_rectified_and_supersampled_agree_with_raw():
    """Ideal cameras: the rectified picture and the picture rendered at 2 x 2 samples a pixel give the same disc
    (to 1 DN) as the raw one."""
    p = probe()
    T, inner = p["T"], p["cover"] > 0.999
    with Renderer(nominal_calibration(SIZE), None, table_scene(), RenderParams(**CLEAN)) as r:
        rect = r.render(T, rectified=True)[0]
    with Renderer(nominal_calibration(SIZE), None, table_scene(), RenderParams(**{**CLEAN, "supersample": 2})) as r:
        ss2 = r.render(T)[0]
    assert abs(float(rect[inner].mean()) - p["disc"]) < 1.0
    assert abs(float(ss2[inner].mean()) - p["disc"]) < 1.0
    assert np.abs(rect.astype(int) - p["left"].astype(int)).max() <= 1


def test_a_target_cut_by_the_image_border():
    """A target whose centre images 3 px inside the right border: a finite partial disc, the share of the disc inside
    the image (75 %), about as bright as a target seen 41 deg off its normal (it is, there: 99 DN against 89 for
    the 45 deg probe)."""
    T = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])  # the camera's x runs along the world's -x
    x_c = (SIZE[0] - 1 - 3.0 - CX) / F * 250.0
    sc = table_scene()
    sc.targets = [RetroTarget(0, (-x_c, 0.0, 0.0), (0.0, 0.0, 1.0), 6.0)]
    with Renderer(nominal_calibration(SIZE), None, sc, RenderParams(**CLEAN)) as r:
        left, _, _ = r.render(T)
        aux = r.render_aux(T)
    cov = aux["target_cover"].astype(float)
    r, d = 8.64, 3.5  # the disc's radius in px, its centre's distance to the image's outer edge (column 1279.5)
    share = 0.5 + (math.asin(d / r) + d / r * math.sqrt(1.0 - (d / r) ** 2)) / math.pi
    assert np.all(np.isfinite(cov)) and abs(cov.sum() / (234.5 * share) - 1.0) < 0.01
    assert 75 < float(left[cov > 0.999].mean()) < 130
    assert cov[:, -16:].sum() == cov.sum()  # all of it within its width plus 3.5 px of the border


def test_a_target_hidden_by_the_part():
    """A box between the camera and the target: no cover, no id, and the picture where the target would be is
    the box's."""
    from ohs.sim.scene import Box

    sc = table_scene()
    sc.primitives.append(Box(make_se3(np.eye(3), [0.0, 0.0, 30.0]), (15.0, 15.0, 5.0), ConstantAlbedo(0.45), name="lid"))
    T = probe()["T"]
    with Renderer(nominal_calibration(SIZE), None, sc, RenderParams(**CLEAN)) as r:
        left, _, _ = r.render(T)
        aux = r.render_aux(T)
    assert aux["target_cover"].sum() == 0 and np.all(aux["target_id"] < 0)
    v0, u0 = int(round(CY)), int(round(CX))
    assert left[v0 - 8:v0 + 9, u0 - 8:u0 + 9].max() < 60


def test_a_ring_on_a_scene_without_targets(tmp_path):
    """A ring passed to a scene without targets lights the surfaces (the diffuse term) and is written to the
    recording's meta, with no targets.json; ``RingLight(on=False)`` is written as off and changes no picture."""
    calib = nominal_calibration(SIZE)
    T = probe()["T"]
    sc = Scene([_table(0.0, 800.0, ConstantAlbedo(0.45))], name="plain")
    with Renderer(calib, None, sc, RenderParams(**CLEAN)) as r:
        plain = r.render(T)[0]
    with Renderer(calib, None, sc, RenderParams(**CLEAN), ring=RingLight()) as r:
        lit = r.render(T)[0]
        aux = r.render_aux(T)
    with Renderer(calib, None, sc, RenderParams(**CLEAN), ring=RingLight(on=False)) as r:
        off = r.render(T)[0]
    assert np.array_equal(off, plain)
    v0, u0 = int(round(CY)), int(round(CX))
    assert 3.0 < float(lit[v0, u0]) - float(plain[v0, u0]) < 12.0  # 0.45 x about 19 DN of both rings at 250 mm
    assert np.all(aux["target_id"] < 0) and aux["target_cover"].sum() == 0
    rec = make_scan_recording(tmp_path / "r", scene="bracket", n_frames=1, image_size=(160, 100), seed=1, ring=RingLight())
    m = RecordingReader(rec).meta
    assert m["targets"] == 0 and m["ring_light"]["on"] is True and not (rec / "ground_truth" / "targets.json").exists()
    rec = make_scan_recording(tmp_path / "o", scene="sphere_on_plane_targets", n_frames=1, image_size=(160, 100), seed=1,
                              ring=RingLight(on=False))
    assert RecordingReader(rec).meta["ring_light"]["on"] is False and (rec / "ground_truth" / "targets.json").exists()


def test_other_eye_off_leaves_only_the_own_ring():
    """With ``other_eye=False`` the rings' diffuse term at the target's centre, square to the camera at 250 mm, is
    the own ring's alone, the whole ring's power (10 DN); with both it gains the other ring's, 60 mm away."""
    T = probe()["T"]
    v0, u0 = int(round(CY)), int(round(CX))
    vals = []
    for ring in (RingLight(other_eye=False), RingLight()):
        with Renderer(nominal_calibration(SIZE), None, table_scene(), RenderParams(**CLEAN), ring=ring) as r:
            vals.append(float(r.render_aux(T)["E_ring"][v0, u0]))
    assert abs(vals[0] - 10.0) < 1e-2
    c = 250.0 / math.hypot(250.0, 60.0)
    assert abs(vals[1] - 10.0 - 10.0 * c ** 3) < 0.05


# --------------------------------------------------------------------------- the ring in frames in turn (task 1b)
def _ring_recording(tmp_path, light, **kw):
    """A small recording of the sphere with targets, its trajectory given, and the frames a fresh renderer gives
    for the same poses with the ring's shares ``ring_shares`` (the recording's ``meta.json``)."""
    from ohs.sim.nominal import nominal_emitters

    size = (320, 200)
    sc = make_scene("sphere_on_plane_targets", 0)
    calib = nominal_calibration(size)
    fps, n = 30.0, len(light)
    t_cam = 100.0 + np.arange(n) / fps + calib.imu.time_offset
    tr = HandheldTrajectory(target=sc.target, t0=float(t_cam[0]), duration=n / fps, seed=2, baseline=calib.stereo.baseline,
                            **sc.meta["trajectory"])
    rec = make_scan_recording(tmp_path / "rec", scene=sc, n_frames=n, fps=fps, image_size=size, seed=2, depth_every=0,
                              trajectory=tr, light=light, **kw)
    r = RecordingReader(rec)
    return r, tr.poses(t_cam), sc, calib, nominal_emitters(baseline=calib.stereo.baseline)


def test_the_ring_follows_the_lasers_in_frames_in_turn(tmp_path):
    """By default the ring is switched with the lasers: off in a dot frame, on in a laser frame, on for the lasers'
    share in a mixed frame, on in a frame of both; ``meta.json`` says so, and each picture is exactly what the
    renderer gives with those shares."""
    light = [(1.0, 0.0), (0.0, 1.0), (0.3, 0.7), (1.0, 1.0)]
    r, poses, sc, calib, em = _ring_recording(tmp_path, light)
    assert r.meta["ring_frames"] == "lasers" and r.meta["ring_shares"] == [0.0, 1.0, 0.7, 1.0]
    assert list(r.kinds()) == ["dots", "lasers", "mixed", "both"]
    with Renderer(calib, em, sc, RenderParams(seed=2)) as ren:
        for i, ((ds, ls), want) in enumerate(zip(light, r.meta["ring_shares"])):
            left, right, _ = ren.render(poses[i], dot_share=ds, line_share=ls, ring_share=want)
            f = r.frame(i)
            assert np.array_equal(f.left, left) and np.array_equal(f.right, right)


def test_targets_are_dark_in_a_dot_frame_without_the_ring():
    """A dot frame (ring off) against the same frame with the ring on: the targets' discs are dark without it."""
    calib = nominal_calibration(SIZE)
    T = probe()["T"]
    with Renderer(calib, None, table_scene(), RenderParams(**{**CLEAN, "dots_on": True, "lines_on": True})) as ren:
        dark = ren.render(T, dot_share=1.0, line_share=0.0, ring_share=0.0)[0]
        lit = ren.render(T, dot_share=0.0, line_share=1.0, ring_share=1.0)[0]
        aux = ren.render_aux(T)
    inner = aux["target_cover"] > 0.999
    assert float(dark[inner].mean()) < 40.0 < 150.0 < float(lit[inner].mean())


@pytest.mark.parametrize("mode,want", [("dots", [1.0, 0.0, 0.3]), ("all", [1.0, 1.0, 1.0]), ("off", [0.0, 0.0, 0.0])])
def test_the_ring_frames_setting(tmp_path, mode, want):
    r, *_ = _ring_recording(tmp_path, [(1.0, 0.0), (0.0, 1.0), (0.3, 0.7)], ring_frames=mode)
    assert r.meta["ring_frames"] == mode and r.meta["ring_shares"] == want


def test_the_ring_frames_setting_is_checked(tmp_path):
    with pytest.raises(ValueError):
        make_scan_recording(tmp_path / "a", scene="sphere_on_plane_targets", n_frames=1, image_size=(160, 100),
                            ring_frames="lasers")  # no frames in turn
    with pytest.raises(ValueError):
        make_scan_recording(tmp_path / "b", scene="sphere_on_plane_targets", n_frames=1, image_size=(160, 100),
                            light="in_turn", ring_frames="sometimes")
    rec = make_scan_recording(tmp_path / "c", scene="sphere_on_plane_targets", n_frames=1, image_size=(160, 100))
    m = RecordingReader(rec).meta
    assert m["ring_frames"] == "all" and "ring_shares" not in m


def test_frames_in_turn_without_targets_carry_no_ring(tmp_path):
    """A recording in turn of a scene without targets: no ring written, and its pictures are the renderer's
    without any ring (byte for byte; the digests in ``tests/test_sim_frames_in_turn.py`` pin the rest)."""
    from ohs.sim.nominal import nominal_emitters

    size = (160, 100)
    sc = make_scene("bracket", 1)
    calib = nominal_calibration(size)
    t_cam = 100.0 + np.arange(2) / 30.0 + calib.imu.time_offset
    tr = HandheldTrajectory(target=sc.target, t0=float(t_cam[0]), duration=2 / 30.0, seed=1, baseline=calib.stereo.baseline,
                            **sc.meta["trajectory"])
    rec = make_scan_recording(tmp_path / "r", scene=sc, n_frames=2, image_size=size, seed=1, trajectory=tr, light="in_turn")
    r = RecordingReader(rec)
    assert not {"ring_frames", "ring_shares", "ring_light", "targets"} & set(r.meta)
    with Renderer(calib, nominal_emitters(baseline=calib.stereo.baseline), sc, RenderParams(seed=1)) as ren:
        for i, (ds, ls) in enumerate([(1.0, 0.0), (0.0, 1.0)]):
            left, _, _ = ren.render(tr.poses(t_cam[i:i + 1])[0], dot_share=ds, line_share=ls)
            assert np.array_equal(r.frame(i).left, left)


def test_whole_ring_leaves_out_partly_hidden_targets():
    """``targets_in_view(whole_ring=True)`` is the default's list less the targets a nearer edge hides in part:
    a target hidden whole is in neither; one with its centre seen but its ring cut is in the default list only."""
    from ohs.sim.scene import Box

    sc = table_scene()
    calib = nominal_calibration(SIZE)
    T = probe()["T"]
    assert list(targets_in_view(sc, T, calib.stereo, whole_ring=True)) == [0]
    sc.primitives.append(Box(make_se3(np.eye(3), [14.0, 0.0, 30.0]), (10.0, 15.0, 5.0), ConstantAlbedo(0.45), name="edge"))
    assert list(targets_in_view(sc, T, calib.stereo)) == [0]  # the box (x 4 to 24 mm, on the side away from the right camera) cuts the ring, not the centre
    assert list(targets_in_view(sc, T, calib.stereo, whole_ring=True)) == []
