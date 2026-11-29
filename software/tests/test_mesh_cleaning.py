"""A single scan's small-piece cleaning (``ohs.track.export.clean_scan_mesh``) removes specks, never a real piece of
meaningful size for being a small share of the mesh, and says what it removed.

The defect it guards (2026-11-29): a ball on a post is a loose piece of its own (its underside, where it meets the
post, is not seen), and with 1 % of the faces as the only rule a scan with much table around the ball lost it
silently. Thin parts (a 0.5 mm plate, thin standing walls) are tested the same way: none of these loses surface.
A piece under ``KEEP_AREA_MM2`` still goes when it is under the share, whatever it is; it is counted in the report.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from ohs.track.export import (
    KEEP_AREA_MM2,
    WARN_AREA_MM2,
    _mm2,
    clean_mesh,
    clean_scan_mesh,
    cleaning_summary,
    cleaning_warning,
)


# --------------------------------------------------------------------------- meshes
def grid(nx: int, ny: int, step: float, z: float = 0.0, origin=(0.0, 0.0)):
    """A flat grid of ``nx`` x ``ny`` cells of ``step`` mm at height ``z``, counter-clockwise seen from +z."""
    xs = origin[0] + step * np.arange(nx + 1)
    ys = origin[1] + step * np.arange(ny + 1)
    X, Y = np.meshgrid(xs, ys, indexing="xy")
    V = np.stack([X.ravel(), Y.ravel(), np.full(X.size, float(z))], axis=1)
    idx = np.arange(V.shape[0]).reshape(ny + 1, nx + 1)
    a, b, c, d = idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel(), idx[1:, 1:].ravel(), idx[1:, :-1].ravel()
    return V, np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])


def cap(radius: float, centre, max_polar_deg: float = 100.0, n_theta: int = 14, n_phi: int = 20):
    """The part of a sphere a scan sees of a ball on a post: from near its top down past its equator."""
    th = np.radians(np.linspace(5.0, max_polar_deg, n_theta + 1))
    ph = np.linspace(0.0, 2 * math.pi, n_phi, endpoint=False)
    T, P = np.meshgrid(th, ph, indexing="ij")
    V = np.asarray(centre) + radius * np.stack([np.sin(T) * np.cos(P), np.sin(T) * np.sin(P), np.cos(T)], -1).reshape(-1, 3)
    idx = np.arange(V.shape[0]).reshape(n_theta + 1, n_phi)
    nxt = np.roll(idx, -1, axis=1)
    a, b, c, d = idx[:-1].ravel(), nxt[:-1].ravel(), nxt[1:].ravel(), idx[1:].ravel()
    return V, np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])


def box(size, origin, step: float):
    """A closed box surface ``size`` (x, y, z) mm from ``origin``, its faces gridded at about ``step`` mm, all its
    vertices shared (one piece)."""
    sx, sy, sz = size
    nx, ny, nz = (max(1, int(round(s / step))) for s in size)
    pts: dict[tuple, int] = {}
    V: list = []
    F: list = []

    def vid(p):
        key = tuple(np.round(p, 6))
        if key not in pts:
            pts[key] = len(V)
            V.append(p)
        return pts[key]

    def face(o, u, v, nu, nv):
        for i in range(nu):
            for j in range(nv):
                p = [np.asarray(o) + u * (i + di) / nu + v * (j + dj) / nv for di, dj in ((0, 0), (1, 0), (1, 1), (0, 1))]
                q = [vid(x) for x in p]
                F.extend([[q[0], q[1], q[2]], [q[0], q[2], q[3]]])

    o = np.asarray(origin, dtype=float)
    X, Y, Z = np.array([sx, 0, 0.0]), np.array([0, sy, 0.0]), np.array([0, 0, sz])
    face(o, Y, X, ny, nx)
    face(o + Z, X, Y, nx, ny)
    face(o, X, Z, nx, nz)
    face(o + Y, Z, X, nz, nx)
    face(o, Z, Y, nz, ny)
    face(o + X, Y, Z, ny, nz)
    return np.asarray(V, dtype=float), np.asarray(F, dtype=np.int64)


def join(*parts):
    """One mesh of several pieces; also each piece's face range."""
    Vs, Fs, spans, n, m = [], [], [], 0, 0
    for V, F in parts:
        Vs.append(V)
        Fs.append(F + n)
        spans.append((m, m + len(F)))
        n += len(V)
        m += len(F)
    return np.vstack(Vs), np.vstack(Fs), spans


def area(V, F):
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    return float(0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1).sum())


def speck(x, y, z, size=1.0):
    """Two triangles ``size`` mm across: a speck of noise."""
    V = np.array([[x, y, z], [x + size, y, z], [x + size, y + size, z + 0.3], [x, y + size, z]], dtype=float)
    return V, np.array([[0, 1, 2], [0, 2, 3]])


def rect(x, y, z, w, h):
    """A flat rectangle of two triangles, ``w`` x ``h`` mm (its area is ``w * h`` to the last bit for whole sizes)."""
    V = np.array([[x, y, z], [x + w, y, z], [x + w, y + h, z], [x, y + h, z]], dtype=float)
    return V, np.array([[0, 1, 2], [0, 2, 3]])


def table():
    """400 x 400 mm of table at 2 mm (the voxel of a 640-wide scan): 80,000 triangles, so 1 % is 800."""
    return grid(200, 200, 2.0, 0.0, (-200.0, -200.0))


def kept_area_near(Vc, Fc, centre, r):
    C = Vc[Fc].mean(axis=1)
    sel = np.linalg.norm(C - np.asarray(centre), axis=1) < r
    return area(Vc, Fc[sel])


SPECKS = [speck(-150.0 + 7.0 * k, 150.0, 4.0 + (k % 3)) for k in range(20)]


# per-vertex attributes that can be told from the vertex they belong to (normals, sigma, looks)
def attrs(V):
    N = np.stack([np.cos(V[:, 0]), np.sin(V[:, 0]), np.zeros(len(V))], axis=1)
    S = 0.05 + 0.001 * (V[:, 0] + 300.0) + 0.0001 * (V[:, 1] + 300.0)
    L = np.round(V[:, 1] + 300.0)
    return N, S, L


# --------------------------------------------------------------------------- the guard
def test_a_ball_on_a_post_is_not_cleaned_away():
    """The defect: the ball's cap is a piece of its own, under 1 % of the faces, 1,000 mm² and more; today's share
    rule removes it (shown first), the single scan's cleaning keeps it, and the specks still go."""
    ball = cap(12.7, (0.0, -45.0, 27.2))
    V, F, spans = join(table(), ball, *SPECKS)
    lo, hi = spans[1]
    assert hi - lo < 0.01 * len(F)  # under the share: what made it go
    assert area(*ball) > 1000.0

    Vo, Fo = clean_mesh(V, F, min_component_fraction=0.01)
    assert kept_area_near(Vo, Fo, (0.0, -45.0, 27.2), 14.0) == 0.0  # the old rule: the ball is gone

    Vc, Fc, idx, info = clean_scan_mesh(V, F, 0.01)
    assert kept_area_near(Vc, Fc, (0.0, -45.0, 27.2), 14.0) == pytest.approx(area(*ball), rel=1e-9)
    assert np.allclose(Vc, V[idx])
    assert info["pieces_kept_by_area"] == 1 and info["area_kept_by_area_mm2"] == pytest.approx(area(*ball))
    assert info["pieces_removed"] == len(SPECKS)  # every speck still goes
    assert info["faces_removed"] == 2 * len(SPECKS)
    assert info["area_removed_mm2"] == pytest.approx(sum(area(*s) for s in SPECKS))
    assert cleaning_warning(info) is None  # specks are no news


def test_thin_parts_lose_no_surface():
    """A 0.5 mm plate lying loose over the table (its rim not joined to it), thin standing walls (0.5, 1 and 2 mm
    thick, 40 mm long, 15 mm high, standing free) and a small ball on a post: each a piece under 1 % of the faces,
    none loses a triangle."""
    plate = box((30.0, 20.0, 0.5), (60.0, 60.0, 0.2), 2.0)
    walls = [box((40.0, t, 15.0), (-120.0, 40.0 + 30.0 * k, 0.5), 2.5) for k, t in enumerate((0.5, 1.0, 2.0))]
    ball = cap(6.0, (100.0, -100.0, 22.0), n_theta=10, n_phi=16)  # a 12 mm ball: about 255 mm² seen
    parts = [plate, *walls, ball]
    V, F, spans = join(table(), *parts, *SPECKS)
    for lo, hi in spans[1:1 + len(parts)]:
        assert hi - lo < 0.01 * len(F)
    Vc, Fc, _, info = clean_scan_mesh(V, F, 0.01)
    assert area(Vc, Fc) == pytest.approx(area(*table()) + sum(area(*p) for p in parts), rel=1e-9)
    assert info["pieces_kept_by_area"] == len(parts)
    assert info["pieces_removed"] == len(SPECKS)
    # the old rule removed every one of them
    Vo, Fo = clean_mesh(V, F, 0.01)
    assert area(Vo, Fo) == pytest.approx(area(*table()), rel=1e-9)


def test_without_small_pieces_nothing_changes():
    """A mesh with nothing under the share: the same vertices and faces as clean_mesh, and nothing said."""
    V, F, _ = join(table(), box((30.0, 20.0, 10.0), (0.0, 0.0, 0.0), 0.25))
    Vo, Fo, io = clean_mesh(V, F, 0.01, return_index=True)
    Vc, Fc, ic, info = clean_scan_mesh(V, F, 0.01)
    assert np.array_equal(Vo, Vc) and np.array_equal(Fo, Fc) and np.array_equal(io, ic)
    assert info["pieces_removed"] == 0 and info["pieces_kept_by_area"] == 0 and info["largest_removed"] is None
    assert cleaning_summary(info) == "No loose bit was left out as too small."
    assert cleaning_warning(info) is None


def test_specks_only_give_the_same_mesh_as_before():
    """Specks are removed exactly as the share rule removed them: the same mesh as clean_mesh."""
    V, F, _ = join(table(), *SPECKS)
    Vo, Fo, io = clean_mesh(V, F, 0.01, return_index=True)
    Vc, Fc, ic, info = clean_scan_mesh(V, F, 0.01)
    assert np.array_equal(Vo, Vc) and np.array_equal(Fo, Fc) and np.array_equal(io, ic)
    assert info["pieces_removed"] == len(SPECKS)


# --------------------------------------------------------------------------- the index and the attributes
def test_removed_pieces_before_kept_ones_carry_their_attributes():
    """The vertices of removed specks come first, then a kept ball, then the table: the returned index picks each
    kept vertex's own normal, sigma and looks, and nothing of a removed one."""
    ball = cap(12.7, (0.0, -45.0, 27.2))
    V, F, _ = join(*SPECKS, ball, table())
    N, S, L = attrs(V)
    Vc, Fc, idx, info = clean_scan_mesh(V, F, 0.01)
    assert info["pieces_removed"] == len(SPECKS) and info["pieces_kept_by_area"] == 1
    assert idx[0] == 4 * len(SPECKS)  # the first kept vertex is the ball's first
    assert np.array_equal(Vc, V[idx])
    Nc, Sc, Lc = attrs(Vc)
    assert np.array_equal(N[idx], Nc) and np.array_equal(S[idx], Sc) and np.array_equal(L[idx], Lc)
    assert np.allclose(Vc[Fc], V[F[2 * len(SPECKS):]])  # the kept faces, in their order


def test_degenerate_faces_and_unused_vertices_are_no_pieces():
    """A face with a vertex twice is dropped and is no piece of its own, nor is a vertex no face uses; nothing
    removed but them: the same vertices as clean_mesh, the unused ones left out of the index."""
    V0, F0 = table()
    lone = np.array([[500.0, 500.0, 500.0], [501.0, 500.0, 500.0], [600.0, 0.0, 0.0]])  # two of a degenerate face, one unused
    V = np.vstack([lone, V0])
    F = np.vstack([F0 + 3, [[0, 0, 1]], [[3, 3, 4]]])  # a degenerate face alone, and one inside the table
    Vo, Fo, io = clean_mesh(V, F, 0.01, return_index=True)
    Vc, Fc, ic, info = clean_scan_mesh(V, F, 0.01)
    assert np.array_equal(Vo, Vc) and np.array_equal(Fo, Fc) and np.array_equal(io, ic)
    assert len(Fc) == len(F0) and np.all((Fc[:, 0] != Fc[:, 1]) & (Fc[:, 1] != Fc[:, 2]) & (Fc[:, 0] != Fc[:, 2]))
    assert np.array_equal(ic, np.arange(3, 3 + len(V0)))
    assert info["pieces_removed"] == 0 and info["largest_removed"] is None
    # with specks and unused vertices both: only the specks count
    V2, F2, _ = join((V, F), *SPECKS)
    info = clean_scan_mesh(V2, F2, 0.01)[3]
    assert info["pieces_removed"] == len(SPECKS) and info["faces_removed"] == 2 * len(SPECKS)


def test_one_shared_vertex_makes_one_piece():
    """A flap that shares one vertex with the table is part of the table's piece (pieces are joined by vertices, as
    clean_mesh joins them): it stays with it."""
    V0, F0 = table()
    k = 100 * 201 + 100  # a vertex in the middle of the table
    flap = np.array([[V0[k, 0] + 1.0, V0[k, 1] + 1.0, 5.0], [V0[k, 0] + 2.0, V0[k, 1], 5.0]])
    V = np.vstack([V0, flap])
    F = np.vstack([F0, [[k, len(V0), len(V0) + 1]]])
    Vc, Fc, _, info = clean_scan_mesh(V, F, 0.01)
    assert len(Fc) == len(F) and info["pieces_removed"] == 0


# --------------------------------------------------------------------------- the limits
def test_the_limits_keep_what_is_on_them():
    """A piece of exactly the keeping area is kept; a hair over the limit it goes. A piece of exactly the share is
    kept by the share alone. A removed piece of exactly the warning's area is named."""
    V, F, _ = join(table(), rect(150.0, -150.0, 3.0, 10.0, 5.0))  # 50.0 mm², two faces
    assert area(*rect(0, 0, 0, 10.0, 5.0)) == 50.0
    info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=50.0)[3]
    assert info["pieces_kept_by_area"] == 1 and info["pieces_removed"] == 0
    info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=50.000001)[3]
    assert info["pieces_kept_by_area"] == 0 and info["pieces_removed"] == 1
    info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=100.0, warn_area_mm2=50.0)[3]
    assert info["pieces_removed"] == 1 and info["pieces_removed_named"] == 1 and cleaning_warning(info) is not None
    info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=100.0, warn_area_mm2=50.000001)[3]
    assert info["pieces_removed_named"] == 0 and cleaning_warning(info) is None
    # the share: 198 + 2 triangles, the 2 are exactly 1 %
    V, F, _ = join(grid(9, 11, 2.0), rect(50.0, 50.0, 3.0, 1.0, 1.0))
    assert len(F) == 200
    Vc, Fc, _, info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=None)
    assert len(Fc) == 200 and info["pieces_removed"] == 0
    assert len(clean_scan_mesh(V, F, 0.0101, keep_area_mm2=None)[1]) == 198


def test_a_removed_piece_of_some_size_is_named():
    """With the keeping limit set above the warning's (the default has them equal, so nothing of that size goes), a
    piece between the two is removed and named in a warning: its area, size, distance to the rest of the scan and
    where it was; the largest is named, not the first removed; the summary counts it."""
    assert KEEP_AREA_MM2 == WARN_AREA_MM2 == 50.0  # the defaults: nothing that large is removed, nothing is named
    keep = 100.0
    side = math.sqrt(75.0)
    n = 4
    patch = grid(n, n, side / n, 3.0, (150.0, -150.0))  # its corner 3 mm above a vertex of the table
    V, F, _ = join(table(), *SPECKS, patch)  # the specks are removed first
    assert clean_scan_mesh(V, F, 0.01)[3]["pieces_kept_by_area"] == 1  # by default it is kept
    Vc, Fc, _, info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=keep)
    assert info["pieces_removed"] == len(SPECKS) + 1
    big = info["largest_removed"]
    assert big["area_mm2"] == pytest.approx(side * side)
    assert big["faces"] == 2 * n * n
    assert big["centre_mm"] == pytest.approx([150.0 + side / 2, -150.0 + side / 2, 3.0])
    assert big["from_scan_mm"] == pytest.approx(3.0, abs=1e-9)  # to the nearest kept vertex
    w = cleaning_warning(info)
    assert w == (f"A loose bit of the scan 75 mm² in area and {side * math.sqrt(2):.0f} mm across, 3 mm from the rest "
                 f"of the scan, at (154, -146, 3) mm, was left out as too small (under 1 % of the triangles and under "
                 f"100 mm²). If it was a small part you wanted, scan it again closer or from more sides.")
    assert info["pieces_removed_named"] == 1
    s = cleaning_summary(info)
    assert s == (f"{len(SPECKS) + 1} small loose bits ({_mm2(info['area_removed_mm2'], [])} mm²) were left out as too "
                 "small (under 1 % of the triangles and under 100 mm² each).")
    # the rest of the scan is all that is kept, not only the largest piece: a kept 100 mm² sheet 1 mm over its corner
    V, F, _ = join(table(), patch, rect(140.0, -160.0, 4.0, 10.0, 10.0))
    info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=keep)[3]
    assert info["pieces_kept_by_area"] == 1 and info["largest_removed"]["from_scan_mm"] == pytest.approx(1.0, abs=1e-9)
    # two of them: counted, the largest named
    small = grid(n, n, 0.9 * side / n, 3.0, (150.0, 100.0))
    V, F, _ = join(table(), small, patch, *SPECKS)
    info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=keep)[3]
    assert info["pieces_removed_named"] == 2 and info["largest_removed"]["area_mm2"] == pytest.approx(side * side)
    w = cleaning_warning(info)
    assert w.startswith(f"2 loose bits of the scan of {WARN_AREA_MM2:g} mm² or more were left out as too small (under "
                        "1 % of the triangles and under 100 mm² each); the largest is 75 mm² in area")


def test_the_words_follow_the_numbers():
    """The singular and plural, another share than 1 %, the kept pieces' sentence, and a centre just under 0."""
    one = rect(-0.7, 150.0, 3.0, 0.4, 0.5)  # a speck centred at x = -0.5
    V, F, _ = join(table(), one)
    s = cleaning_summary(clean_scan_mesh(V, F, 0.02)[3])
    assert s == "1 small loose bit (0 mm²) was left out as too small (under 2 % of the triangles and under 50 mm²)."
    ball = cap(12.7, (0.0, -45.0, 27.2))
    V, F, _ = join(table(), ball)
    s = cleaning_summary(clean_scan_mesh(V, F, 0.01)[3])
    assert s == (f"No loose bit was left out as too small; 1 loose piece of 50 mm² or more ({area(*ball):,.0f} mm²) "
                 "was kept for its size.")
    ball2 = cap(12.7, (100.0, -45.0, 27.2))
    V, F, _ = join(table(), ball, ball2)
    s = cleaning_summary(clean_scan_mesh(V, F, 0.01)[3])
    assert s.endswith(f"2 loose pieces of 50 mm² or more ({area(*ball) + area(*ball2):,.0f} mm² in all) were kept for "
                      "their size.")
    # a named piece centred at x = -0.3: "0", never "-0"
    V, F, _ = join(table(), rect(-5.3, 150.0, 3.0, 10.0, 7.5))
    w = cleaning_warning(clean_scan_mesh(V, F, 0.01, keep_area_mm2=100.0)[3])
    assert "at (0, 154, 3) mm" in w and "-0" not in w


def test_an_area_never_contradicts_its_limit():
    """An area next to a limit in the same sentence is written so that it reads on the right side of it."""
    assert _mm2(99.7, [100.0, 50.0]) == "99.7"
    assert _mm2(99.97, [100.0, 50.0]) == "99.9"
    assert _mm2(49.6, [50.0]) == "49.6"
    assert _mm2(50.0, [50.0]) == "50" and _mm2(50.4, [50.0]) == "50"
    assert _mm2(75.4, [100.0, 50.0]) == "75" and _mm2(1234.5, []) == "1,234"
    V, F, _ = join(table(), rect(150.0, -150.0, 3.0, 10.0, 9.97))  # 99.7 mm²
    w = cleaning_warning(clean_scan_mesh(V, F, 0.01, keep_area_mm2=100.0)[3])
    assert "A loose bit of the scan 99.7 mm² in area" in w and "under 100 mm²" in w


def test_when_the_share_would_take_everything():
    """Two pieces of equal size at a share of 0.6: the share alone removes both and the mesh is empty, which the
    report says; the keeping rule keeps the largest piece as the scan (never an empty mesh), and says so."""
    a, b = grid(4, 4, 1.0), grid(4, 4, 1.0, 0.0, (100.0, 0.0))  # 16 mm² each, under the keeping area
    V, F, _ = join(a, b)
    Vc, Fc, ic, info = clean_scan_mesh(V, F, 0.6, keep_area_mm2=None)
    assert len(Fc) == 0 and len(Vc) == 0 and len(ic) == 0 and len(clean_mesh(V, F, 0.6)[1]) == 0
    assert info["nothing_left"] and info["pieces_removed"] == 2 and info["largest_removed"]["from_scan_mm"] is None
    assert cleaning_summary(info).endswith("; nothing of the scan was left.")
    info["warn_area_mm2"], info["pieces_removed_named"] = 10.0, 2
    w = cleaning_warning(info)
    assert "from the rest of the scan" not in w and "Nothing of the scan was left." in w
    Vc, Fc, _, info = clean_scan_mesh(V, F, 0.6)
    assert len(Fc) == 32 and info["largest_kept_anyway"] and not info["nothing_left"]
    assert info["pieces_removed"] == 1 and info["largest_removed"]["from_scan_mm"] == pytest.approx(96.0)
    assert cleaning_summary(info).endswith("; the largest piece, itself under the share, was kept as the scan.")


def test_the_share_alone_when_asked():
    """``keep_area_mm2=None`` is the share rule alone: clean_mesh's mesh, and the removed ball is counted."""
    ball = cap(12.7, (0.0, -45.0, 27.2))
    V, F, _ = join(table(), ball, *SPECKS)
    Vo, Fo, io = clean_mesh(V, F, 0.01, return_index=True)
    Vc, Fc, ic, info = clean_scan_mesh(V, F, 0.01, keep_area_mm2=None)
    assert np.array_equal(Vo, Vc) and np.array_equal(Fo, Fc) and np.array_equal(io, ic)
    assert info["largest_removed"]["area_mm2"] == pytest.approx(area(*ball))
    assert cleaning_warning(info) is not None


def test_an_empty_mesh():
    Vc, Fc, ic, info = clean_scan_mesh(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64))
    assert len(Vc) == len(Fc) == len(ic) == 0 and info["pieces_removed"] == 0


# --------------------------------------------------------------------------- the callers
def _small_recording(tmp_path):
    from recordings import scan_recording

    return scan_recording(tmp_path / "rec", n_frames=3, image_size=(640, 400), realistic=True, seed=4, depth_every=0)


def test_process_recording_writes_each_vertex_its_own_sigma_and_looks(tmp_path, monkeypatch):
    """Through ``process_recording``: the fused mesh is replaced by one whose removed specks come first, a kept ball
    and the table after; ``mesh.ply`` holds each kept vertex's own normal, sigma and looks (a scan's mesh has no
    filled faces: those come from Fill holes), and the report says what the cleaning did."""
    pytest.importorskip("open3d")
    from ohs.app import pipeline as P
    from ohs.app.process import ProcessParams, process_recording
    from ohs.io.recording import RecordingReader
    from ohs.track.export import load_ply

    ball = cap(12.7, (0.0, -45.0, 27.2))
    V, F, _ = join(*SPECKS, ball, table())
    N, S, L = attrs(V)

    def fake(self, with_looks=False):
        return (V.copy(), F.copy(), N.copy(), S.copy(), L.copy()) if with_looks else (V.copy(), F.copy(), N.copy(), S.copy())

    monkeypatch.setattr(P.FramePipeline, "mesh_with_sigma", fake)
    rec = _small_recording(tmp_path)
    rep = process_recording(rec, tmp_path / "out", params=ProcessParams(export=("ply",), health=False),
                            poses=RecordingReader(rec).ground_truth_poses())
    d = load_ply(tmp_path / "out" / "mesh.ply")
    Vf = d["vertices"].astype(np.float64)
    assert len(Vf) == len(V) - 4 * len(SPECKS) and d["quality"] is not None and d["looks"] is not None
    assert d["normals"] is not None and d["filled"] is None
    assert np.allclose(Vf, V[4 * len(SPECKS):], atol=1e-4)
    assert np.allclose(d["quality"], S[4 * len(SPECKS):], atol=1e-6) and np.array_equal(d["looks"], L[4 * len(SPECKS):])
    assert np.allclose(d["normals"], N[4 * len(SPECKS):], atol=1e-6)
    c = rep["mesh"]["cleaning"]
    assert c["pieces_removed"] == len(SPECKS) and c["pieces_kept_by_area"] == 1
    assert c["summary"] == cleaning_summary({k: v for k, v in c.items() if k != "summary"})
    assert rep["mesh"]["n_faces"] == len(F) - 2 * len(SPECKS)
    assert not any("loose bit" in w for w in rep["warnings"])


def test_the_bench_cleans_as_a_scan_does():
    """``ohs.app.bench``'s timed tail cleans with the single scan's rule: the ball is kept there too."""
    from types import SimpleNamespace

    from ohs.app.bench import _tail
    from ohs.app.process import ProcessParams

    ball = cap(12.7, (0.0, -45.0, 27.2))
    V, F, _ = join(table(), ball, *SPECKS)
    N, S, _ = attrs(V)
    pipe = SimpleNamespace(mesh_with_sigma=lambda: (V, F, N, S),
                           laser_cloud=lambda: SimpleNamespace(save_ply=lambda path, voxel_mm=None: None))
    out = _tail(pipe, ProcessParams(export=("ply",)))
    assert "error" not in out, out
    assert out["faces"] == len(clean_scan_mesh(V, F, 0.01)[1]) == len(F) - 2 * len(SPECKS)
    assert out["faces"] != len(clean_mesh(V, F, 0.01)[1])


@pytest.mark.slow
def test_a_scan_of_the_ball_bar_keeps_its_balls(tmp_path):
    """Through ``process_recording``: a short scan of the ball bar (``ohs.sim.targets.artefact_scene``) at 640 x 400,
    fused at the true poses. Each ball is a loose piece under 1 % of the faces; both are in ``mesh.ply``, each vertex
    with its own sigma, and the report says what the cleaning did."""
    pytest.importorskip("open3d")
    from recordings import scan_recording

    from ohs.app.process import ProcessParams, process_recording
    from ohs.io.recording import RecordingReader
    from ohs.track.export import load_ply

    rec = scan_recording(tmp_path / "rec", scene="artefact", n_frames=BALL_FRAMES, fps=60.0, image_size=(640, 400),
                         realistic=True, seed=0, depth_every=0)
    reader = RecordingReader(rec)
    truth = json.loads((rec / "ground_truth" / "targets.json").read_text())["ball_bar"]
    rep = process_recording(rec, tmp_path / "out", params=ProcessParams(export=("ply",)), poses=reader.ground_truth_poses())
    d = load_ply(tmp_path / "out" / "mesh.ply")
    V, F = d["vertices"], d["faces"]
    c = rep["mesh"]["cleaning"]
    assert c["pieces_kept_by_area"] >= 2, c
    for centre in truth["centers"]:
        r = np.linalg.norm(V - np.asarray(centre), axis=1)
        on = np.abs(r - truth["ball_mm"] / 2.0) < 1.5
        assert on.sum() >= 100, f"ball at {centre}: {int(on.sum())} vertices on its surface"
    assert "kept for their size" in c["summary"]
    named = [w for w in rep["warnings"] if "loose bit" in w]
    assert len(named) == (1 if c["pieces_removed_named"] else 0) and c["pieces_removed_named"] == 0  # keep = warn
    assert len(F) == rep["mesh"]["n_faces"]
    for key in ("quality", "looks"):  # what the model gives (Open3D's keeps no looks) is written for every vertex
        assert d[key] is None or len(d[key]) == len(V), key


BALL_FRAMES = 60
