"""``ohs.mesh.support``: finding the surface a part stands on and removing it ("Remove the table").

The scenes are swept surfaces with known truth: a flat grid is folded onto a profile that runs
across the part's top, down its wall, round a blend at its foot (the rounding a scan's surface
has where the part meets the table) and out over the table, so every face knows whether it lies
on the table, on the blend or on the part. Noise along the normals at the scan's level (0.1 mm,
as the simulated bracket's table: 0.11 mm RMS).

* a box on a table: the table goes, the box's walls stay right down to where the blend turns
  more than 45° from the table, its top stays; the numbers of the result;
* a ball on a table (the sphere's lower side turns away from the table: kept to the crevice);
* a low dome meeting the table at a shallow angle (30°): the hard case; what it costs is the
  margin: the dome is kept from ``margin_mm`` up;
* a box whose flat top is larger than what is seen of the table: the top stays, the table goes
  (the top is the largest plane, but nothing stands on it: the next plane is the table);
* no table (a box alone, a dome alone) and a part's own face with a block standing on it (the
  maintenance plan's F11): refused in words;
* a tilted table at a random pose; a table with a hole and a loose patch of table, and a loose
  bit of the part above the table (left for Remove floaters).
"""
from __future__ import annotations

import math
import re

import numpy as np
import pytest

from ohs.mesh.support import (MARGIN_MM, SupportParams, SupportRefused, find_support, remove_support, support_map,
                              table_left)
from ohs.mesh.topology import compact, face_areas, face_normals, vertex_normals

TABLE, PART, BLEND = 0, 1, 2
NOISE_MM = 0.1
RIM_MM = 1.0  # a thin part kept loses at most this width of its rim, on average
WARN_MM = 0.3  # a thin part this high above a table of NOISE_MM scatter is found but not kept: warned


# --------------------------------------------------------------------------- swept scenes
def _rounded_rect(Q: np.ndarray, hx: float, hy: float, rho: float):
    """Signed distance of 2-D points from a rounded rectangle (outside +), the closest point on its
    border and the outward normal there."""
    k = np.array([hx - rho, hy - rho])
    s = np.where(Q < 0, -1.0, 1.0)
    qa = np.abs(Q) - k
    out = np.maximum(qa, 0.0)
    corner = (qa[:, 0] > 0) & (qa[:, 1] > 0)
    m = np.zeros_like(Q)
    ln = np.linalg.norm(out, axis=1)
    m[corner] = out[corner] / ln[corner, None]
    xs = ~corner & (qa[:, 0] >= qa[:, 1])
    m[xs, 0] = 1.0
    m[~corner & ~xs, 1] = 1.0
    a = np.where(corner, ln, np.max(qa, axis=1)) - rho
    m = m * s
    return a, Q - a[:, None] * m, m


def _disk(Q: np.ndarray, r0: float = 0.0):
    r = np.linalg.norm(Q, axis=1)
    m = np.divide(Q, r[:, None], out=np.tile([1.0, 0.0], (len(Q), 1)), where=r[:, None] > 0)
    return r - r0, m * r0, m


def _box_profile(H: float, rf: float):
    """Box of height ``H`` with a blend of radius ``rf`` at its foot: ``a`` (arc length, 0 at the
    top edge) -> (outward offset, height, label)."""
    def prof(a):
        w, z, lab = np.empty_like(a), np.empty_like(a), np.empty(len(a), dtype=np.int8)
        top = a <= 0
        w[top], z[top], lab[top] = a[top], H, PART
        wall = (a > 0) & (a <= H - rf)
        w[wall], z[wall], lab[wall] = 0.0, H - a[wall], PART
        a1 = H - rf + 0.5 * math.pi * rf
        bl = (a > H - rf) & (a <= a1)
        th = (a[bl] - (H - rf)) / max(rf, 1e-9)
        w[bl], z[bl], lab[bl] = rf - rf * np.cos(th), rf - rf * np.sin(th), BLEND
        tb = a > a1
        w[tb], z[tb], lab[tb] = rf + a[tb] - a1, 0.0, TABLE
        return w, z, lab
    return prof


def _sphere_profile(R: float, zc: float):
    """A sphere of radius ``R`` centred ``zc`` above the table, from its top down to the table, then
    the table: ``a`` (arc length from the top) -> (radius from the axis, height, label)."""
    phi_r = math.acos(-zc / R)  # where it meets the table
    a_r = R * phi_r

    def prof(a):
        w, z, lab = np.empty_like(a), np.empty_like(a), np.empty(len(a), dtype=np.int8)
        cap = a <= a_r
        phi = a[cap] / R
        w[cap], z[cap], lab[cap] = R * np.sin(phi), zc + R * np.cos(phi), PART
        tb = ~cap
        w[tb], z[tb], lab[tb] = R * math.sin(phi_r) + a[tb] - a_r, 0.0, TABLE
        return w, z, lab
    return prof


def _swept(footprint, profile, half: float, step: float = 1.0, seed: int = 0, noise: float = NOISE_MM):
    """A grid over ``[-half, half]^2`` folded onto ``profile`` about ``footprint``: ``(V, F, face
    labels)``, faces wound so that the normals face up and out (to where it is seen from)."""
    xs = np.arange(-half, half + 0.5 * step, step)
    n = len(xs)
    X, Y = np.meshgrid(xs, xs, indexing="ij")
    Q = np.column_stack([X.ravel(), Y.ravel()])
    a, P, M = footprint(Q)
    w, z, lab = profile(a)
    V = np.column_stack([P + w[:, None] * M, z])
    i, j = np.meshgrid(np.arange(n - 1), np.arange(n - 1), indexing="ij")
    v00 = (i * n + j).ravel()
    v10, v01, v11 = v00 + n, v00 + 1, v00 + n + 1
    F = np.concatenate([np.stack([v00, v10, v11], 1), np.stack([v00, v11, v01], 1)])
    labs = lab[F]  # a face is the part's or the table's when two of its corners are, else the blend's
    flab = np.where((labs == PART).sum(axis=1) >= 2, PART, np.where((labs == TABLE).sum(axis=1) >= 2, TABLE, BLEND))
    if noise > 0:
        V = V + _noise(V, noise, seed)[:, None] * vertex_normals(V, F)
    return V, F, flab


def _noise(P: np.ndarray, sigma: float, seed: int, k: int = 24) -> np.ndarray:
    """A smooth random field of standard deviation ``sigma`` (waves of 3 to 8 mm): a fused scan's
    noise is correlated over a voxel or two, and the folded grid packs vertices closely at the
    corners, where noise drawn per vertex would turn tiny triangles every way."""
    rng = np.random.default_rng(seed)
    d = rng.normal(size=(k, 3))
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    w = 2.0 * math.pi / rng.uniform(3.0, 8.0, k)
    ph = rng.uniform(0.0, 2.0 * math.pi, k)
    return sigma * math.sqrt(2.0 / k) * np.cos(P @ (d * w[:, None]).T + ph).sum(axis=1)


def box_on_table(hx=40.0, hy=25.0, H=30.0, rf=1.0, half=110.0, seed=0, step=1.0):
    return _swept(lambda Q: _rounded_rect(Q, hx, hy, 3.0), _box_profile(H, rf), half, step, seed)


def ball_on_table(R=40.0, zc=36.0, half=120.0, seed=1):
    return _swept(_disk, _sphere_profile(R, zc), half, 1.0, seed)


def _moved(V, R, t):
    return V @ R.T + t


def _random_pose(seed: int):
    rng = np.random.default_rng(seed)
    q = rng.normal(size=4)
    q /= np.linalg.norm(q)
    a, b, c, d = q
    R = np.array([[a * a + b * b - c * c - d * d, 2 * (b * c - a * d), 2 * (b * d + a * c)],
                  [2 * (b * c + a * d), a * a - b * b + c * c - d * d, 2 * (c * d - a * b)],
                  [2 * (b * d - a * c), 2 * (c * d + a * b), a * a - b * b - c * c + d * d]])
    return R, rng.uniform(-300, 300, 3)


def _area(V, F, mask):
    return float(face_areas(V, F)[mask].sum())


def _removed_mask(r, m):
    out = np.zeros(m, dtype=bool)
    out[r.faces] = True
    return out


# --------------------------------------------------------------------------- a box on a table
@pytest.fixture(scope="module")
def box_scene():
    V, F, lab = box_on_table()
    return V, F, lab, find_support(V, F)


def test_a_box_on_a_table_loses_its_table_and_keeps_its_walls(box_scene):
    V, F, lab, r = box_scene
    gone = _removed_mask(r, len(F))
    table, part, blend = lab == TABLE, lab == PART, lab == BLEND
    # the table goes (a stray face the noise turned is a loose crumb within the band: it goes too)
    assert _area(V, F, gone & table) >= 0.999 * _area(V, F, table)
    # the box's walls and top stay, right down to the blend
    assert not (gone & part).any()
    # the blend at the foot (a 1 mm rounding): what faces the table's way within 45° goes, the rest stays
    fn = face_normals(V, F)[0]
    up = fn[:, 2] >= math.cos(math.radians(45))
    assert _area(V, F, gone & blend & ~up) <= 0.1 * _area(V, F, blend & ~up)
    assert _area(V, F, gone & blend & up) >= 0.8 * _area(V, F, blend & up)
    # what is left: the part, from just above the table
    C = V[F].mean(axis=1)
    assert -0.4 < r.lowest_mm <= 0.6 and r.lowest_mm == pytest.approx(float(V[np.unique(F[~gone])][:, 2].min()), abs=0.05)
    assert C[~gone][:, 2].max() > 29.0


def test_the_result_says_what_it_found_and_did(box_scene):
    V, F, lab, r = box_scene
    assert abs(float(r.normal @ [0, 0, 1])) > math.cos(math.radians(0.2)) and r.normal[2] > 0  # towards the part
    assert abs(r.d) < 0.05  # the table is z = 0
    assert r.flatness_mm == pytest.approx(NOISE_MM, rel=0.4)
    assert 0.25 <= r.band_mm <= 0.6 and r.margin_mm == MARGIN_MM
    assert 0.5 < r.share < 0.95 and r.front_share > 0.05 and r.behind_share < 0.01
    gone = _removed_mask(r, len(F))
    assert np.array_equal(r.faces, np.flatnonzero(gone)) and r.n_faces == len(r.faces)
    assert np.array_equal(r.kept, np.flatnonzero(~gone))
    assert r.area_mm2 == pytest.approx(_area(V, F, gone), rel=1e-9)
    assert r.area_left_mm2 == pytest.approx(_area(V, F, ~gone), rel=1e-9)
    d = r.to_dict()
    assert d["n_faces"] == r.n_faces and d["normal"] == pytest.approx(list(r.normal)) and isinstance(d["rule"], str)
    assert d["warnings"] == [] and "faces" not in d  # the face list is the caller's to send
    assert "45" in r.rule and f"{MARGIN_MM:g} mm" in r.rule
    # the same mesh gives the same faces (the preview and the edit must agree)
    assert np.array_equal(find_support(V, F).faces, r.faces)


def test_remove_support_applies_it(box_scene):
    V, F, lab, r = box_scene
    V2, F2, r2 = remove_support(V, F)
    assert np.array_equal(r2.faces, r.faces) and len(F2) == len(F) - r.n_faces
    V3, F3, _ = compact(V, F[r.kept])
    assert np.array_equal(V2, V3) and np.array_equal(F2, F3)


def test_the_margin_trades_table_left_for_part_kept():
    """On a low dome that meets the table at 30° (its foot faces the table's way) the dome is kept
    from the margin up; with a larger margin more of it goes."""
    zc = -40.0 * math.cos(math.radians(30))  # the dome meets the table 30° from the table's plane
    V, F, lab = _swept(_disk, _sphere_profile(40.0, zc), 110.0, 1.0, 2)
    C = V[F].mean(axis=1)
    part = lab == PART
    lost = []
    for m in (0.5, 1.0, 2.0):
        r = find_support(V, F, params=SupportParams(margin_mm=m))
        gone = _removed_mask(r, len(F))
        assert _area(V, F, gone & (lab == TABLE)) >= 0.999 * _area(V, F, lab == TABLE)
        assert not (gone & part & (C[:, 2] > m + 0.5)).any()  # nothing of the dome above the margin
        lost.append(_area(V, F, gone & part))
        assert r.lowest_mm == pytest.approx(m, abs=0.6)
    assert lost[0] < lost[1] < lost[2]


def test_a_ball_on_a_table():
    """A ball sunk 4 mm into the table (as a scan's surface closes the crevice): below its equator
    the ball turns away from the table, so it is kept right down to the crevice."""
    V, F, lab = ball_on_table()
    r = find_support(V, F)
    gone = _removed_mask(r, len(F))
    part, table = lab == PART, lab == TABLE
    # the folded grid meets the table in a sharp crevice of slivers 0.1 mm wide, turned every way:
    # some stay (20 mm²; a fused scan rounds the crevice instead)
    assert _area(V, F, gone & table) >= 0.995 * _area(V, F, table)
    assert _area(V, F, gone & part) <= 1e-3 * _area(V, F, part)
    assert r.lowest_mm < 0.5


def test_a_large_flat_top_stays():
    """The box's top is larger than the table seen around it, so it is the largest plane; nothing
    stands on it and the part lies behind it: it is not the table. The next plane is."""
    V, F, lab = box_on_table(hx=60.0, hy=60.0, H=20.0, half=95.0, seed=3)
    A = face_areas(V, F)
    C = V[F].mean(axis=1)
    top = (lab == PART) & (C[:, 2] > 19.0)
    assert A[top].sum() > A[lab == TABLE].sum()
    r = find_support(V, F)
    gone = _removed_mask(r, len(F))
    assert abs(r.d) < 0.05 and not (gone & top).any() and not (gone & (lab == PART)).any()
    assert _area(V, F, gone & (lab == TABLE)) >= 0.999 * _area(V, F, lab == TABLE)
    assert any("largest" in w for w in r.warnings)  # it says the largest plane was not taken


@pytest.mark.parametrize("what", ["box", "dome", "plate"])
def test_no_table_is_refused_in_words(what):
    if what == "box":  # the box's own top and walls, no table
        V, F, lab = box_on_table(seed=4)
        V, F, _ = compact(V, F[lab == PART])
    elif what == "dome":  # nothing flat at all
        V, F, lab = ball_on_table(seed=5)
        V, F, _ = compact(V, F[lab == PART])
    else:  # a plate's top with a block standing on it, the plate's sides behind: the part's own face (F11)
        Vp, Fp, lp = box_on_table(hx=45.0, hy=30.0, H=8.0, rf=0.5, half=60.0, seed=6)
        Vp, Fp, _ = compact(Vp, Fp[lp == PART])
        Vb, Fb, lb = box_on_table(hx=20.0, hy=15.0, H=25.0, rf=0.5, half=60.0, seed=7)
        Vb, Fb, _ = compact(Vb, Fb[lb == PART])
        V, F = np.vstack([Vp, Vb + [15.0, 0.0, 8.0]]), np.vstack([Fp, Fb + len(Vp)])
    with pytest.raises(SupportRefused) as e:
        find_support(V, F)
    msg = str(e.value)
    assert msg[0].isupper() and msg.endswith(".") and "table" in msg and len(msg) > 40
    assert "Nothing was removed" in msg
    with pytest.raises(SupportRefused):
        remove_support(V, F)


def test_a_tilted_table_at_a_random_pose(box_scene):
    V, F, lab, r0 = box_scene
    R, t = _random_pose(11)
    V2 = _moved(V, R, t)
    r = find_support(V2, F)
    assert float(r.normal @ (R @ [0, 0, 1])) > math.cos(math.radians(0.2))
    assert abs(float(r.normal @ t) + r.d) < 0.05  # the plane passes through the moved origin
    assert np.array_equal(r.faces, r0.faces) or len(np.setxor1d(r.faces, r0.faces)) <= 1e-3 * len(F)


def test_a_table_with_a_hole_and_a_loose_patch_and_a_loose_bit_of_the_part():
    V, F, lab = box_on_table(seed=8)
    C = V[F].mean(axis=1)
    hole = np.linalg.norm(C[:, :2] - [-62.0, 0.0], axis=1) <= 12.0  # a hole in the table
    assert (lab[hole] == TABLE).all()
    V, F, _ = compact(V, F[~hole])
    lab = lab[~hole]
    # a loose patch of table beside it, and a loose bit of the part (a blob above the table)
    Vt, Ft, _ = _swept(lambda Q: _rounded_rect(Q, 1.0, 1.0, 0.5), _box_profile(0.0, 0.0), 10.0, 1.0, 9)
    Vt = Vt + [150.0, 0.0, 0.0]
    Vt[:, 2] = _noise(Vt, NOISE_MM, 10)
    Vs, Fs, _ = box_on_table(hx=3.0, hy=3.0, H=3.0, rf=0.5, half=6.0, seed=12)
    Vs, Fs, _ = compact(Vs, Fs[Vs[Fs].mean(axis=1)[:, 2] > 1.0])
    Vs = Vs + [0.0, 80.0, 20.0]
    n_main, n_patch, nv = len(F), len(Ft), len(V)
    V = np.vstack([V, Vt, Vs])
    F = np.vstack([F, Ft + nv, Fs + nv + len(Vt)])
    r = find_support(V, F)
    gone = _removed_mask(r, len(F))
    assert gone[n_main:n_main + n_patch].all()  # the loose patch of table goes with it
    assert not gone[n_main + n_patch:].any()  # the part's loose bit stays (Remove floaters takes it, or not)
    Fm = F[:n_main]
    assert _area(V, Fm, gone[:n_main] & (lab == TABLE)) >= 0.999 * _area(V, Fm, lab == TABLE)
    assert not (gone[:n_main] & (lab == PART)).any()
    assert r.loose_left == 1  # the blob, said in the result


# --------------------------------------------------------------------------- thin parts lying flat
def raise_disc(V: np.ndarray, n, d: float, centre, radius: float, t: float, smear: float = 1.5) -> np.ndarray:
    """``V`` with a disc of the table raised by ``t`` along the plane's normal ``n`` (``n . x + d = 0``):
    a thin part lying flat, its edge smeared over ``smear`` mm as a scan smears a step (a half cosine
    from ``radius - smear / 2`` to ``radius + smear / 2``). Only vertices on the table (within 1 mm of
    the plane) move, so the scan's own noise and pits stay in it."""
    n = np.asarray(n, dtype=np.float64)
    h = V @ n + d
    X = V - h[:, None] * n - np.asarray(centre, dtype=np.float64)
    r = np.linalg.norm(X - (X @ n)[:, None] * n, axis=1)
    u = np.clip((r - (radius - smear / 2)) / smear, 0.0, 1.0)
    lift = t * 0.5 * (1.0 + np.cos(math.pi * u)) * (np.abs(h) < 1.0)
    return V + lift[:, None] * n


def flat_table(half=80.0, seed=20, noise=NOISE_MM):
    """A bare table (z = 0) with the scan's noise."""
    return _swept(lambda Q: _rounded_rect(Q, 1.0, 1.0, 0.5), _box_profile(0.0, 0.0), half, 1.0, seed, noise)[:2]


def _plate(V, F, centre, radius):
    """The faces of a disc's plate (centre inside its true edge, the middle of the smear) on a z = 0 table."""
    C = V[F].mean(axis=1)
    return np.linalg.norm(C[:, :2] - centre[:2], axis=1) <= radius


@pytest.mark.parametrize("t,diameter", [(0.5, 30.0), (0.8, 10.0), (0.8, 100.0), (1.5, 30.0)])
def test_a_thin_part_lying_flat_is_kept(t, diameter):
    """A shim, a gasket, a sheet: a plateau at a steady height clearly above the table's scatter, with a
    rim. It stays (its rim to within RIM_MM of its true edge); the table round it goes."""
    V, F = flat_table(half=max(80.0, diameter / 2 + 30.0))
    c = np.array([0.0, 0.0, 0.0])
    V = raise_disc(V, [0, 0, 1], 0.0, c, diameter / 2, t)
    small = t < MARGIN_MM and diameter < 20.0  # under 20 mm across a thin part is drawn and listed, not kept
    if small:  # alone on the table, nothing is kept on it: refused, naming it (nothing is removed)
        with pytest.raises(SupportRefused, match="may be a thin part"):
            find_support(V, F)
        return
    r = find_support(V, F)
    gone = _removed_mask(r, len(F))
    plate = _plate(V, F, c, diameter / 2)
    lost = _area(V, F, gone & plate)
    assert lost <= RIM_MM * math.pi * diameter, f"{lost:.1f} mm² of the plate lost at its rim"
    assert _area(V, F, gone & ~plate) >= 0.98 * _area(V, F, ~plate)  # the table still goes
    kept = [x for x in r.raised if x["kept"]]
    if t < MARGIN_MM:  # thicker than the margin, its top was never the table's: kept as any part
        assert len(kept) == 1 and kept[0]["height_mm"] == pytest.approx(t, abs=0.1)
        assert kept[0]["size_mm"] == pytest.approx(diameter, rel=0.2)


def test_thinner_than_the_limit_is_not_removed_silently(box_scene):
    """Below the thickness the rule can stand behind, the raised area goes with the table, and the
    finding says where it is, how large and how high, before anything is removed. Alone on the
    table there is nothing it can stand behind: refused, and the refusal names the raised area."""
    V0, F, lab, r0 = box_scene
    V = raise_disc(V0, [0, 0, 1], 0.0, [-62.0, 0.0, 0.0], 12.0, WARN_MM)
    r = find_support(V, F)
    unsure = [x for x in r.raised if not x["kept"]]
    assert unsure, r.raised
    x = unsure[0]
    assert np.linalg.norm(np.asarray(x["centre"])[:2] - [-62.0, 0.0]) < 3.0 and x["size_mm"] == pytest.approx(24.0, rel=0.3)
    assert x["height_mm"] == pytest.approx(WARN_MM, abs=0.1)
    w = [w for w in r.warnings if "thin part" in w]
    assert w and "mm above the table" in w[0] and "select it by hand" in w[0], r.warnings
    assert any(x["kept"] is False for x in r.to_dict()["raised"])
    V, F2 = flat_table()
    V = raise_disc(V, [0, 0, 1], 0.0, [20.0, -10.0, 0.0], 15.0, WARN_MM)
    with pytest.raises(SupportRefused, match="may be a thin part"):
        find_support(V, F2)


def test_a_thick_part_beside_a_thin_one_loses_no_more_than_before(box_scene):
    V0, F, lab, r0 = box_scene
    V = raise_disc(V0, [0, 0, 1], 0.0, [-62.0, 0.0, 0.0], 10.0, 0.5)
    r = find_support(V, F)
    g0, g = _removed_mask(r0, len(F)), _removed_mask(r, len(F))
    foot = lab != TABLE
    assert np.array_equal(g[foot], g0[foot])  # the box and its foot as before
    plate = _plate(V, F, np.array([-62.0, 0.0]), 10.0)
    assert _area(V, F, g & plate) <= RIM_MM * math.pi * 20.0
    # and the table that is not the plate still goes
    assert np.array_equal(g[(lab == TABLE) & ~_plate(V, F, np.array([-62.0, 0.0]), 13.0)],
                          g0[(lab == TABLE) & ~_plate(V, F, np.array([-62.0, 0.0]), 13.0)])


PLATE_AT = np.array([-62.0, 0.0, 0.0])


def _plate_kept_in_a_merge(V, F, r, radius):
    """The share of a disc's plate (within 2 mm of its edge) a merge keeps: a frame's points on its top
    (at its faces' centres) that the moved-part map (``support_map``) lets through."""
    inner = _plate(V, F, PLATE_AT, radius - 2.0)
    return float(support_map(V, F, r).keep(V[F].mean(axis=1)[inner]).mean())


def _names_a_place_near(w: str, p, reach: float) -> bool:
    """Whether the sentence ``w`` names a place "at (x, y, z) mm" within ``reach`` mm of ``p`` (across the table)."""
    m = re.search(r"at \((-?\d+), (-?\d+), (-?\d+)\) mm", w)
    return m is not None and math.hypot(float(m[1]) - p[0], float(m[2]) - p[1]) <= reach


@pytest.mark.parametrize("t", [1.1, 1.15])
def test_a_plate_about_the_margin_thick_beside_a_part_is_not_lost_without_a_word(box_scene, t):
    """A plate a little thicker than the margin (1 mm) beside a larger part: its top straddles the margin.
    What of it goes must be listed (a raised area, drawn, that the user may keep); the rest, a loose piece
    lying wholly within the margin and the band but not on the plane, is not a crumb of table: it stays,
    and the finding says so. A merge of a moved part keeps it."""
    V0, F, lab, r0 = box_scene
    V = raise_disc(V0, [0, 0, 1], 0.0, PLATE_AT, 15.0, t)
    r = find_support(V, F)
    gone = _removed_mask(r, len(F))
    named = np.zeros(len(F), dtype=bool)
    for x in r.raised:
        named[x["faces"]] = True
    plate = _plate(V, F, PLATE_AT, 15.0)
    unnamed = _area(V, F, gone & plate & ~named)
    assert unnamed <= RIM_MM * math.pi * 30.0, f"{unnamed:.0f} mm² of the plate removed without a word"
    left = plate & ~gone
    if _area(V, F, left) > 25.0:  # a piece of it stays: the finding names it (or keeps it as a thin part)
        assert any(_names_a_place_near(w, PLATE_AT, 8.0) and "mm across" in w and "mm above the table" in w
                   for w in r.warnings), r.warnings
    assert _plate_kept_in_a_merge(V, F, r, 15.0) >= 0.99
    foot = lab != TABLE  # the box and its foot as before
    assert np.array_equal(gone[foot], _removed_mask(r0, len(F))[foot])


def test_a_piece_kept_and_named_survives_the_merges_table_left(box_scene):
    """The 1.1 mm plate's top, kept and named by Remove the table, is in the moved-part map as a thin part, so
    the merged mesh does not lose it again as a crumb of this scan's table (``table_left``), and what the
    merge's report says of it ("kept") can be true."""
    V0, F, lab, r0 = box_scene
    V = raise_disc(V0, [0, 0, 1], 0.0, PLATE_AT, 15.0, 1.1)
    r = find_support(V, F)
    m = support_map(V, F, r)
    kept = ~_removed_mask(r, len(F))
    piece = _plate(V, F, PLATE_AT, 15.0) & kept
    assert _area(V, F, piece) > 400.0
    # the merged mesh as the fusion leaves it, the table clipped: the box and the plate's top
    Vm, Fm, _ = compact(V, F[kept])
    tl = table_left(Vm, Fm, m)
    taken = np.zeros(len(F), dtype=bool)
    taken[np.flatnonzero(kept)[tl.faces]] = True
    lost = _area(V, F, taken & piece)
    assert lost <= 0.02 * _area(V, F, piece), f"{lost:.0f} mm² of the kept piece taken in the merge"
    said = [x for x in m.info["thin_parts"] if _names_a_place_near(x["where"], PLATE_AT, 8.0)]
    assert said and said[0]["in_merge"] == "kept", m.info["thin_parts"]


def _unnamed_loss(V, F, r, mask):
    gone = _removed_mask(r, len(F))
    named = np.zeros(len(F), dtype=bool)
    for x in r.raised:
        named[x["faces"]] = True
    return _area(V, F, gone & mask & ~named)


def test_a_plate_cut_in_three_is_one_plate_not_a_crowd(box_scene):
    """A 1.1 mm plate cut across by two grooves down to the table: three pieces within 80 mm of each other, on a
    flat table. They are one plate (pieces this close together are one), and each rises clearly above the flat
    table round it: crowding must not remove it."""
    V0, F, lab, r0 = box_scene
    V = raise_disc(V0, [0, 0, 1], 0.0, PLATE_AT, 15.0, 1.1)
    on = (np.linalg.norm(V[:, :2] - PLATE_AT[:2], axis=1) < 16.0) & (V[:, 2] > 0.5)
    groove = on & ((np.abs(V[:, 0] + 67.0) < 1.2) | (np.abs(V[:, 0] + 57.0) < 1.2))
    V[groove, 2] -= 1.0
    C = V[F].mean(axis=1)
    in_groove = (np.abs(C[:, 0] + 67.0) < 2.2) | (np.abs(C[:, 0] + 57.0) < 2.2)
    plate = _plate(V, F, PLATE_AT, 15.0) & ~in_groove
    lost = _unnamed_loss(V, F, find_support(V, F), plate)
    assert lost <= RIM_MM * math.pi * 30.0, f"{lost:.0f} mm² of the plate removed without a word"


def test_three_shims_near_each_other_are_kept(box_scene):
    """Three 1.1 mm shims 20 mm across, 35 mm apart, on a flat table beside the box: real parts, each rising
    clearly above the flat table round it. Lying near each other does not make them the table's unevenness."""
    V0, F, lab, r0 = box_scene
    V = V0
    at = [np.array([-62.0, y, 0.0]) for y in (-35.0, 0.0, 35.0)]
    for c in at:
        V = raise_disc(V, [0, 0, 1], 0.0, c, 10.0, 1.1)
    r = find_support(V, F)
    for c in at:
        lost = _unnamed_loss(V, F, r, _plate(V, F, c, 10.0))
        assert lost <= RIM_MM * math.pi * 20.0, f"{lost:.0f} mm² of the shim at {c[:2]} removed without a word"
    assert not any("crumbs" in w and "uneven" in w for w in r.warnings), r.warnings


def test_the_table_round_a_piece_is_the_plane_not_the_plate():
    """A plate 50 mm across, 1.02 mm thick: much of its top dips into the 1 mm margin and goes with the table rule.
    The table round a piece of it left is measured on the plane's own faces, not on that dipped top, so the piece
    is not taken for a crumb of an uneven table."""
    V0, F, lab = box_on_table(seed=2, half=140.0)
    c = np.array([-78.0, 0.0, 0.0])
    V = raise_disc(V0, [0, 0, 1], 0.0, c, 25.0, 1.02)
    r = find_support(V, F)
    assert not any("crumbs" in w for w in r.warnings), r.warnings
    assert _unnamed_loss(V, F, r, _plate(V, F, c, 25.0)) <= RIM_MM * math.pi * 50.0


def test_the_crumbs_and_more_pieces_sentences_agree_in_number():
    from ohs.mesh.support import _crumbs_sentence, _more_pieces_sentence

    assert _more_pieces_sentence(1) == "1 more loose piece like these is kept."
    assert _more_pieces_sentence(3) == "3 more loose pieces like these are kept."
    one = _crumbs_sentence({"n": 1, "hi": 1.06, "unmeasured": 1}, 4.0)
    assert one.startswith("1 loose piece lying flat, its median height up to 1.06 mm above the table, goes with it as crumbs: "
                          "no table round it could be measured, and it rises less than 4 times the table's own scatter.")
    assert "uneven" not in one
    many = _crumbs_sentence({"n": 5, "hi": 1.9, "uneven": 1, "low": 1, "crowded": 1, "unmeasured": 2}, 4.0)
    assert many.startswith("5 loose pieces lying flat, their median height up to 1.90 mm above the table, go with it as crumbs: ")
    for part in ("the table round 1 of them is uneven", "1 of them rises less than 4 times the scatter of the table round it",
                 "1 of them lies among many such pieces close by, where no table round it could be measured",
                 "for 2 of them no table round them could be measured, and they rise less than 4 times"):
        assert part in many, many
    several = _crumbs_sentence({"n": 4, "hi": 1.5, "low": 3, "crowded": 1}, 4.0)
    assert "3 of them rise less than 4 times the scatter of the table round them" in several


def test_the_limit_says_the_heights_the_rule_judges(box_scene):
    """The limit names the median heights a loose piece is judged at: from the noise band to the margin plus the
    band, for any margin."""
    import dataclasses

    r = box_scene[3]
    for margin in (1.0, 20.0):
        x = dataclasses.replace(r, margin_mm=margin)
        top = max(margin, x.band_mm)
        assert f"from {x.band_mm:.2f} to {top + x.band_mm:.2f} mm above the table" in x.limit, x.limit
        assert f"near the margin ({top:g} mm)" in x.limit


_FINE: dict = {}


def _fine_box(seed: int):
    """The box on a table meshed at 0.5 mm (a fine voxel, the thin preset)."""
    if seed not in _FINE:
        _FINE[seed] = box_on_table(step=0.5, seed=seed)
    return _FINE[seed]


@pytest.mark.parametrize("seed,t", [(0, 0.8), (1, 1.0)])
def test_a_thin_plate_with_a_steep_rim_beside_a_part_stays(seed, t):
    """A plate 0.8 or 1 mm thick on a 0.5 mm mesh, its edge smeared over 0.2 mm: its rim is steeper than 45°,
    so its top is not joined to the table through faces that face the table's way. It is a thin part lying
    flat: it stays and the finding names it (how large, how high, where), not removed as a crumb of table;
    a merge of a moved part keeps it. (On seed 1 the 1 mm plate was lost whole, without a word.)"""
    V0, F, lab = _fine_box(seed)
    V = raise_disc(V0, [0, 0, 1], 0.0, PLATE_AT, 15.0, t, smear=0.2)
    r = find_support(V, F)
    gone = _removed_mask(r, len(F))
    plate = _plate(V, F, PLATE_AT, 15.0)
    lost = _area(V, F, gone & plate)
    assert lost <= RIM_MM * math.pi * 30.0, f"{lost:.0f} mm² of the plate lost"
    assert any(_names_a_place_near(w, PLATE_AT, 8.0) and "mm across" in w and "mm above the table" in w
               for w in r.warnings), r.warnings
    assert _plate_kept_in_a_merge(V, F, r, 15.0) >= 0.99
    assert _area(V, F, gone & (lab == TABLE) & ~_plate(V, F, PLATE_AT, 17.0)) >= 0.999 * _area(
        V, F, (lab == TABLE) & ~_plate(V, F, PLATE_AT, 17.0))  # the table round it still goes


def _wide_scene(noise=0.07, seed=31):
    """A 60 x 40 x 30 mm box on a table 320 mm across, the table flat to ``noise``."""
    return _swept(lambda Q: _rounded_rect(Q, 30.0, 20.0, 3.0), _box_profile(30.0, 1.0), 160.0, 1.0, seed, noise)


DISC_AT = np.array([-95.0, 0.0, 0.0])


def test_a_thin_part_is_judged_against_the_table_round_it_not_the_scans_sigma():
    """The table is flat to 0.07 mm but the scan's own sigma on it is 0.2 mm (as on the simulated
    bracket's front view, 75 mm from the part): a 0.3 mm disc 30 mm across is at least warned, and the
    finding carries this scan's own limit."""
    V, F, lab = _wide_scene()
    V = raise_disc(V, [0, 0, 1], 0.0, DISC_AT, 15.0, 0.3)
    r = find_support(V, F, sigma=np.full(len(V), 0.2))
    mine = [x for x in r.raised if np.linalg.norm(np.asarray(x["centre"])[:2] - DISC_AT[:2]) < 5.0]
    assert mine and mine[0]["verdict"] in ("kept", "warned"), r.raised
    assert r.thin_limit_mm == pytest.approx(2.5 * r.flatness_mm, rel=1e-6)
    assert r.thin_keep_mm == pytest.approx(4.0 * r.flatness_mm, rel=1e-6)
    d = r.to_dict()
    assert d["thin_limit_mm"] == pytest.approx(r.thin_limit_mm) and f"{r.thin_limit_mm:.2f} mm" in d["limit"]


def test_keep_this_keeps_exactly_that_area():
    """A 0.2 mm disc goes with the table, warned; a point on it ("Keep this") keeps it, and only it."""
    V, F, lab = _wide_scene()
    V = raise_disc(V, [0, 0, 1], 0.0, DISC_AT, 15.0, 0.2)
    r = find_support(V, F)
    mine = [x for x in r.raised if np.linalg.norm(np.asarray(x["centre"])[:2] - DISC_AT[:2]) < 5.0]
    assert mine and mine[0]["verdict"] == "warned", r.raised
    area = np.zeros(len(F), dtype=bool)
    area[mine[0]["faces"]] = True
    assert _removed_mask(r, len(F))[area].all()
    k = find_support(V, F, keep=[DISC_AT + [3.0, 2.0, 0.2]])
    g0, g1 = _removed_mask(r, len(F)), _removed_mask(k, len(F))
    assert not g1[area].any() and np.array_equal(g1[~area], g0[~area])  # that area, and nothing else
    km = [x for x in k.raised if x["by_user"]]
    assert len(km) == 1 and km[0]["kept"] and km[0]["verdict"] == "kept"
    assert any("as you chose" in w for w in k.warnings)
    far = find_support(V, F, keep=[[120.0, 120.0, 0.0]])  # a point on no raised area keeps nothing
    assert np.array_equal(_removed_mask(far, len(F)), g0)


def test_a_table_that_rises_in_many_places_gives_no_false_thin_part():
    """Where the table itself rises in steady patches close together (a scan's far edge), none of them
    is kept or listed one by one: one warning says the table is uneven there and how thin a part cannot
    be told from it. A real thin part elsewhere is still kept."""
    V, F, lab = _wide_scene()
    rng = np.random.default_rng(32)
    bumps = np.column_stack([rng.uniform(60.0, 140.0, 12), rng.uniform(-60.0, 60.0, 12)])
    on_table = np.abs(V[:, 2]) < 1.0
    far = on_table * np.clip((V[:, 0] - 50.0) / 10.0, 0.0, 1.0)  # the far side is wavy all over (0.15 mm) ...
    V[:, 2] += far * _noise(V, 0.15, 33)
    for b in bumps:  # ... and rises in smooth domes 0.3-0.45 mm high, 6-12 mm wide
        r2 = np.sum((V[:, :2] - b) ** 2, axis=1)
        V[:, 2] += on_table * rng.uniform(0.3, 0.45) * np.exp(-r2 / (2 * rng.uniform(3.0, 6.0) ** 2))
    V = raise_disc(V, [0, 0, 1], 0.0, DISC_AT, 15.0, 0.4)
    r = find_support(V, F, sigma=np.full(len(V), 0.6))
    at_bumps = [x for x in r.raised if x["centre"][0] > 50.0]
    assert at_bumps and all(x["verdict"] == "uneven" for x in at_bumps), [(x["centre"], x["verdict"]) for x in at_bumps]
    assert sum("uneven" in w for w in r.warnings) == 1
    mine = [x for x in r.raised if np.linalg.norm(np.asarray(x["centre"])[:2] - DISC_AT[:2]) < 5.0]
    assert mine and mine[0]["kept"]


def test_sigma_and_normals_are_optional_and_filled_vertices_do_not_make_a_table(box_scene):
    V, F, lab, r0 = box_scene
    S = np.full(len(V), 0.1, np.float32)
    r = find_support(V, F, normals=vertex_normals(V, F), sigma=S)
    assert np.array_equal(r.faces, r0.faces)
    # a table that is all made up (filled, sigma 50 mm) is not measured: no table to stand behind
    S2 = S.copy()
    S2[np.unique(F[lab == TABLE])] = 50.0
    with pytest.raises(SupportRefused):
        find_support(V, F, sigma=S2)
    with pytest.raises(ValueError):
        find_support(V, F, sigma=S[:10])
    with pytest.raises(ValueError):
        SupportParams(margin_mm=-1.0)
