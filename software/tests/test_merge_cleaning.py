"""A merge's small-piece cleaning (``ohs.align.merge.clean_merged``) removes specks and left-over table, never a real
piece of meaningful size for being a small share of the merged mesh, and says what it removed (ENGINE_PLAN X24).

The defect it guards (2026-11-29): a merge of two scans of the simulated ball bar lost both balls (each a loose piece
of its own, about 1,100 mm², under 1 % of the triangles) without a word, in both of the merge's cases: a part that
was not moved (the tables in), and a part that was moved (each scan's table left out). The merge now cleans as a
single scan does (``ohs.track.export.clean_scan_mesh``: a piece of ``KEEP_AREA_MM2`` or more stays) with two rules of
its own for a moved part: a piece over a scan's thin part stays whatever its size (as before), and a piece that is
left-over table (wholly within ``TABLE_PIECE_MM`` of a moved scan's table plane, over where that scan found its
table, nowhere where the part stands) is not kept for its size: it goes by the share alone and is counted.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from ohs import geometry as G
from ohs.mesh.support import SupportMap
from test_mesh_cleaning import area, attrs, box, cap, grid, join, rect, speck

SPECKS = [speck(-140.0 + 7.0 * k, 160.0, 4.0 + (k % 3)) for k in range(20)]  # outside the map
BOX = ((-50.0, 5.0), (-15.0, 35.0))  # the part's footprint on the table (x, y)
DISC = (35.0, 20.0, 12.0)  # a thin part lying flat: centre x, y and radius


def _map(extra_stands=()) -> SupportMap:
    """A moved scan's table map (z = 0, 1 mm cells over -150..150 mm): the part stands on the box's footprint (its
    walls, grown by 3 mm), a thin part lies at DISC, the table everywhere else; ``extra_stands``: more boxes
    ``((x0, x1), (y0, y1))`` where the part stands."""
    n, cell = 300, 1.0
    origin = np.array([-150.0, -150.0])
    c = origin[None, None, :] + cell * (np.stack(np.meshgrid(np.arange(n), np.arange(n), indexing="ij"), axis=-1) + 0.5)
    X, Y = c[..., 0], c[..., 1]

    def outside(b):
        (x0, x1), (y0, y1) = b
        return np.maximum(np.maximum(x0 - X, X - x1), np.maximum(y0 - Y, Y - y1))

    out = outside(BOX)
    disc = np.hypot(X - DISC[0], Y - DISC[1]) <= DISC[2]
    core = (np.abs(out) <= 1.0) | disc
    stands = (np.abs(out) <= 3.0) | (np.hypot(X - DISC[0], Y - DISC[1]) <= DISC[2] + 2.0)
    for b in extra_stands:
        core |= outside(b) <= 0.0
        stands |= outside(b) <= 2.0
    table = ~((out < 0) | disc | stands)
    return SupportMap(normal=np.array([0.0, 0.0, 1.0]), d=0.0, e1=np.array([1.0, 0.0, 0.0]), e2=np.array([0.0, 1.0, 0.0]),
                      origin=origin, cell_mm=cell, stands=stands, core=core, table=table, thin=disc)


BALL = (-100.0, -100.0, 27.2)
GHOST = (80.0, -90.0, 3.5)  # a sheet 3.5 mm above the left-out table, 12 x 10 mm: what the fusion makes of the gap


_PART: list = []


def _part():
    """The part: a box on the footprint, gridded finely (137,404 triangles, so 1 % is 1,374), made once."""
    if not _PART:
        _PART.append(box((50.0, 46.0, 20.0), (-48.0, -13.0, 0.5), 0.35))
    V, F = _PART[0]
    return V.copy(), F.copy()


def _pieces():
    """The pieces of a merged mesh of a moved part, in the order their vertices come: specks, the left-over table
    sheet, the ball on its post, a small piece of the thin part (20 mm², under the keeping area), the part (a box,
    most of the triangles)."""
    return {"specks": SPECKS,
            "ghost": [grid(6, 5, 2.0, GHOST[2], GHOST[:2])],
            "ball": [cap(12.7, BALL)],
            "thin": [rect(33.0, 18.0, 0.8, 5.0, 4.0)],
            "part": [_part()]}


def _mesh(names=("specks", "ghost", "ball", "thin", "part")):
    p = _pieces()
    parts = [x for k in names for x in p[k]]
    V, F, spans = join(*parts)
    out, i = {}, 0
    for k in names:
        lo = spans[i][0]
        i += len(p[k])
        out[k] = (lo, spans[i - 1][1])
    vo, j = {}, 0
    for k in names:
        nv = sum(len(x[0]) for x in p[k])
        vo[k] = (j, j + nv)
        j += nv
    return V, F, out, vo


def _kept(Vc, Fc, centre, r):
    C = Vc[Fc].mean(axis=1)
    return area(Vc, Fc[np.linalg.norm(C - np.asarray(centre), axis=1) < r])


T_MOVED = G.make_se3(G.so3_exp(np.array([0.4, -1.1, 2.0])), [120.0, -40.0, 300.0])  # the scan's world in the merged one


# --------------------------------------------------------------------------- the guards: clean_merged itself
@pytest.mark.parametrize("T", [np.eye(4), T_MOVED], ids=["same-world", "moved"])
def test_a_moved_merge_keeps_a_ball_on_a_post_and_drops_left_over_table(T):
    """The part was moved: the ball (1,100 mm², a piece under 1 %) stays; the sheet of left-over table (120 mm²) goes
    and is counted as table; the piece over the thin part stays (as before); specks go."""
    from ohs.align.merge import clean_merged

    V, F, spans, _ = _mesh()
    assert spans["ball"][1] - spans["ball"][0] < 0.01 * len(F) and area(*_pieces()["ball"][0]) > 1000.0
    Vm = G.transform_points(T, V)
    F = np.vstack([[[0, 0, 1]], [[2, 3, 2]], F, [[5, 6, 6]]])  # degenerate faces: no pieces, and the flags stay aligned
    Vc, Fc, idx, info = clean_merged(Vm, F, [(_map(), T)], 0.01)
    Vs = G.transform_points(G.invert_se3(T), Vc)
    assert _kept(Vs, Fc, BALL, 14.0) == pytest.approx(area(*_pieces()["ball"][0]), rel=1e-9)  # the ball is kept
    assert _kept(Vs, Fc, (GHOST[0] + 6, GHOST[1] + 5, GHOST[2]), 10.0) == 0.0  # the table sheet went
    assert _kept(Vs, Fc, (35.5, 20.0, 0.8), 4.0) == pytest.approx(20.0)  # the thin part's piece stayed
    assert np.allclose(Vm[idx], Vc)
    assert info["thin_pieces_kept"] == 1 and info["pieces_kept_by_area"] == 1
    assert info["table_pieces_removed"] == 1 and info["area_table_removed_mm2"] == pytest.approx(120.0)
    assert info["pieces_removed"] == len(SPECKS) + 1
    assert info["pieces_removed_named"] == 0  # left-over table is no news; specks neither
    assert info["largest_removed"]["area_mm2"] < 50.0  # the largest that may have been a part: a speck, not the table


def test_a_merge_of_a_part_not_moved_keeps_a_ball_on_a_post():
    """No maps (the tables are in, as in a single scan): the ball stays, and so does the 120 mm² sheet (a scan keeps
    such a piece: the table is in the scan anyway); the small piece of the thin part goes by the share (no map says
    it is a thin part), and specks go."""
    from ohs.align.merge import clean_merged

    V, F, _, _ = _mesh()
    Vc, Fc, idx, info = clean_merged(V, F, [], 0.01)
    assert _kept(Vc, Fc, BALL, 14.0) == pytest.approx(area(*_pieces()["ball"][0]), rel=1e-9)
    assert _kept(Vc, Fc, (GHOST[0] + 6, GHOST[1] + 5, GHOST[2]), 10.0) == pytest.approx(120.0)
    assert _kept(Vc, Fc, (35.5, 20.0, 0.8), 4.0) == 0.0
    assert info["pieces_kept_by_area"] == 2 and info["thin_pieces_kept"] == 0 and info["table_pieces_removed"] == 0
    assert info["pieces_removed"] == len(SPECKS) + 1
    assert np.array_equal(V[idx], Vc)


def test_thin_parts_lose_nothing_in_a_moved_merge():
    """Thin standing walls (0.5, 1 and 2 mm thick, 40 mm long, 15 mm high) over the table, a low thin wall (5 mm high,
    lower than TABLE_PIECE_MM) where the part stands, a piece of a thin part lying flat, and a 12 mm ball on a post:
    each a piece under 1 % of the faces, none loses a triangle."""
    import ohs.align.merge as M

    walls = [box((40.0, t, 15.0), (-120.0, 40.0 + 30.0 * k, 0.5), 2.5) for k, t in enumerate((0.5, 1.0, 2.0))]
    low = box((30.0, 0.5, 5.0), (60.0, 70.0, 0.3), 1.0)  # stands where the map says the part stands
    assert 5.3 < getattr(M, "TABLE_PIECE_MM", 8.0)
    small_ball = cap(6.0, (100.0, -40.0, 22.0), n_theta=10, n_phi=16)
    thin = rect(30.0, 15.0, 0.8, 10.0, 6.0)  # 60 mm²: kept as a thin part, not counted as kept for its size
    part = _part()
    parts = [*walls, low, small_ball, thin]
    V, F, spans = join(part, *parts, *SPECKS)
    for lo, hi in spans[1:1 + len(parts)]:
        assert hi - lo < 0.01 * len(F)
    m = _map(extra_stands=[((59.0, 91.0), (69.0, 71.5))])
    Vc, Fc, _, info = M.clean_merged(V, F, [(m, np.eye(4))], 0.01)
    assert area(Vc, Fc) == pytest.approx(area(*part) + sum(area(*p) for p in parts), rel=1e-9)
    assert info["table_pieces_removed"] == 0 and info["pieces_removed"] == len(SPECKS)
    assert info["thin_pieces_kept"] == 1 and info["pieces_kept_by_area"] == len(parts) - 1
    # the largest piece lying over the thin part is no "small bit over a thin part"
    V2, F2, _ = join(grid(20, 20, 1.0, 0.8, (25.0, 10.0)), *SPECKS)
    assert M.clean_merged(V2, F2, [(m, np.eye(4))], 0.01)[3]["thin_pieces_kept"] == 0
    # the same low wall where the scan saw bare table would be taken for table: the map is what tells them apart
    Vc, Fc, _, info = M.clean_merged(V, F, [(_map(), np.eye(4))], 0.01)
    assert info["table_pieces_removed"] == 1


def test_a_low_part_the_table_finder_did_not_call_thin_is_never_treated_worse_than_today(monkeypatch):
    """The thin-part rule's worst case: a real low part lying on the table (a washer-sized block, 10 x 10 x 3 mm, lower
    than TABLE_PIECE_MM, 320 mm², a piece under 1 %) that the table finder did not class as a thin part.

    * Where the scan's map says the part stands (the finder took it for part): kept for its size (today: removed).
    * Where the map says table (the finder took it for table; the frames keep what lies above the 2 mm clip): it goes
      by the share alone, exactly as today, and is counted as left-over table in the report and its sentence.
    * Over one scan's bare table but where another scan saw it standing: kept for its size (today: removed)."""
    import ohs.align.merge as M
    import ohs.track.export as E

    part = _part()
    block = box((10.0, 10.0, 3.0), (60.0, -60.0, 0.2), 1.0)
    V, F, spans = join(part, block)
    assert spans[1][1] - spans[1][0] < 0.01 * len(F)
    a_block = area(*block)
    on_part = _map(extra_stands=[((59.0, 71.0), (-61.0, -49.0))])

    def today(maps):
        monkeypatch.setattr(E, "KEEP_AREA_MM2", None)
        try:
            return M.clean_merged(V, F, maps, 0.01)
        finally:
            monkeypatch.setattr(E, "KEEP_AREA_MM2", 50.0)

    for maps, kept in (([(on_part, np.eye(4))], True), ([(_map(), np.eye(4))], False),
                       ([(_map(), np.eye(4)), (on_part, np.eye(4))], True)):
        Vc, Fc, ic, info = M.clean_merged(V, F, maps, 0.01)
        Vt, Ft, it, ti = today(maps)
        assert ti["pieces_removed"] == 1  # today it always went
        if kept:
            assert area(Vc, Fc) == pytest.approx(area(*part) + a_block, rel=1e-9)
            assert info["pieces_kept_by_area"] == 1 and info["table_pieces_removed"] == 0
        else:  # never worse than today: the same mesh, and now said
            assert np.array_equal(ic, it) and np.array_equal(Fc, Ft)
            assert info["table_pieces_removed"] == 1 and info["area_table_removed_mm2"] == pytest.approx(a_block)
            assert f"1 loose piece of 50 mm² or more ({a_block:,.0f} mm²) was left out as left-over table" in \
                M._cleaning_summary(info, True)


def test_the_table_rule_on_its_limits():
    """A sheet wholly within TABLE_PIECE_MM is table, a hair above it is not; one face where the part stands makes it
    no table; half of its area over the table is enough, less is not; and it is a rule of a moved merge only."""
    import ohs.align.merge as M

    part = _pieces()["part"][0]
    H = float(M.TABLE_PIECE_MM)

    def sheet_info(sheet, m=None, maps=True):
        V, F, _ = join(part, sheet)
        return M.clean_merged(V, F, [(m or _map(), np.eye(4))] if maps else [], 0.01)[3]

    s = grid(6, 5, 2.0, 1.0, (80.0, -90.0))
    s[0][-1, 2] = H  # one corner exactly at the limit
    assert sheet_info(s)["table_pieces_removed"] == 1
    s[0][-1, 2] = H + 1e-6
    assert sheet_info(s)["table_pieces_removed"] == 0 and sheet_info(s)["pieces_kept_by_area"] == 1
    s = grid(6, 5, 2.0, -H, (80.0, -90.0))  # behind the plane, as far
    assert sheet_info(s)["table_pieces_removed"] == 1
    s = grid(6, 5, 2.0, -H - 0.5, (80.0, -90.0))  # further behind it: not table
    assert sheet_info(s)["table_pieces_removed"] == 0
    s = grid(6, 5, 2.0, 2.0, (80.0, -90.0))
    assert sheet_info(s, _map(extra_stands=[((91.0, 91.5), (-90.0, -89.0))]))["table_pieces_removed"] == 0
    # across the map's edge (x = 150): half of it over the table is enough, a column less is not
    half = grid(12, 5, 2.0, 2.0, (138.0, -90.0))  # x 138-162: 6 of its 12 columns over the map
    assert sheet_info(half)["table_pieces_removed"] == 1
    less = grid(12, 5, 2.0, 2.0, (139.5, -90.0))  # 5 of 12
    assert sheet_info(less)["table_pieces_removed"] == 0
    assert sheet_info(grid(6, 5, 2.0, 2.0, (80.0, -90.0)), maps=False)["table_pieces_removed"] == 0
    # a table piece under the keeping area goes by the share as any speck: not counted as table
    info = sheet_info(grid(2, 2, 2.0, 2.0, (80.0, -90.0)))
    assert info["pieces_removed"] == 1 and info["table_pieces_removed"] == 0 and info["area_table_removed_mm2"] == 0.0


def test_with_two_moved_scans_each_judges_by_its_own_plane():
    """Left-over table of scan A stays table when scan B (its world 50 mm higher: its plane far from A's) lists it
    after A, and also when B's map says its part stands in that column, far above B's plane: B's ``stands`` counts only
    within TABLE_PIECE_MM of B's plane."""
    from ohs.align.merge import clean_merged

    V, F, _, _ = _mesh(("ghost", "part"))
    up = G.make_se3(np.eye(3), [0.0, 0.0, 50.0])
    b = _map(extra_stands=[((78.0, 94.0), (-92.0, -78.0))])
    for maps in ([(_map(), np.eye(4)), (_map(), up)], [(_map(), np.eye(4)), (b, up)], [(b, up), (_map(), np.eye(4))]):
        info = clean_merged(V, F, maps, 0.01)[3]
        assert info["table_pieces_removed"] == 1, maps
    # where B's part stands near B's own plane (B in the same world), it is no table
    assert clean_merged(V, F, [(_map(), np.eye(4)), (b, np.eye(4))], 0.01)[3]["table_pieces_removed"] == 0


def _grid_xy():
    c = np.array([-150.0, -150.0])[None, None, :] + (np.stack(np.meshgrid(np.arange(300), np.arange(300), indexing="ij"), -1) + 0.5)
    return c[..., 0], c[..., 1]


def test_a_table_piece_kept_as_the_largest_is_not_said_as_removed():
    """Every piece under the share: 120 table specks of 25 mm² and one 120 mm² table sheet, the largest by its faces.
    The sheet stays as the merged scan (the largest piece always does) and is not counted as left-over table removed;
    what is said removed is what went (review R1)."""
    from ohs.align.merge import _cleaning_summary, clean_merged

    specks = [grid(5, 5, 1.0, 1.0, (-140.0 + 8 * (k % 15), -140.0 + 8 * (k // 15))) for k in range(120)]
    V, F, _ = join(grid(6, 5, 2.0, 2.0, (80.0, -90.0)), *specks)
    Vc, Fc, _, info = clean_merged(V, F, [(_map(), np.eye(4))], 0.01)
    assert info["largest_kept_anyway"] and area(Vc, Fc) == pytest.approx(120.0)
    assert info["table_pieces_removed"] == 0 and info["area_table_removed_mm2"] == 0.0
    assert info["pieces_removed"] == 120 and info["area_removed_mm2"] == pytest.approx(120 * 25.0)
    s = _cleaning_summary(info, True)
    assert "left-over table" not in s and "the largest piece, itself under the share, was kept as the scan" in s


def test_where_the_part_stands_includes_the_ring_round_it():
    """``stands`` is the part's footprint grown by the frames' scatter: a low sheet reaching into that ring (outside
    the core) is where the part stands, so it is no table and stays for its size (review R2)."""
    from ohs.align.merge import clean_merged

    m = _map()
    X, Y = _grid_xy()
    ring = m.stands & ~m.core
    assert ring[(X > 6.0) & (X < 8.0) & (Y > 0.0) & (Y < 10.0)].all()  # x 6-8 beside the box's wall at x = 5
    # x 6.5-20, y 0-10 (135 mm²): a strip of it in the ring, most of it over the table
    V, F, _ = join(_part(), grid(27, 20, 0.5, 2.0, (6.5, 0.0)))
    info = clean_merged(V, F, [(m, np.eye(4))], 0.01)[3]
    assert info["table_pieces_removed"] == 0 and info["pieces_kept_by_area"] == 1
    # the same sheet clear of the ring, over the table: table
    V, F, _ = join(_part(), grid(27, 20, 0.5, 2.0, (9.0, 0.0)))
    assert clean_merged(V, F, [(m, np.eye(4))], 0.01)[3]["table_pieces_removed"] == 1


def test_a_thin_part_over_table_cells_stays_as_a_thin_part():
    """A piece that is both over a thin part and, by the map, low over the table and away from where the part stands:
    the thin part wins with the size rule on: it stays and is counted as thin, not as table (review R2)."""
    from ohs.align.merge import clean_merged

    m = _map()
    X, Y = _grid_xy()
    zone = np.hypot(X - DISC[0], Y - DISC[1]) <= DISC[2] + 3.0
    m.stands = m.stands & ~zone
    m.table = m.table | zone
    V, F, _ = join(_part(), grid(10, 10, 1.0, 0.8, (30.0, 15.0)))  # 100 mm² over the disc
    Vc, Fc, _, info = clean_merged(V, F, [(m, np.eye(4))], 0.01)
    assert area(Vc, Fc) == pytest.approx(area(*_part()) + 100.0)
    assert info["thin_pieces_kept"] == 1 and info["table_pieces_removed"] == 0 and info["pieces_removed"] == 0


def test_no_large_table_piece_goes_unsaid_at_any_limits():
    """Keep limit 120 mm², warn limit 50 mm²: an 80 mm² table sheet goes (under the keeping area); it is counted as
    left-over table from the smaller limit and the sentence names that limit (review R3)."""
    from ohs.align.merge import _cleaning_summary, clean_merged
    from ohs.track.export import cleaning_warning

    V, F, _ = join(_part(), grid(5, 4, 2.0, 3.5, (80.0, -90.0)))  # 80 mm²
    info = clean_merged(V, F, [(_map(), np.eye(4))], 0.01, keep_area_mm2=120.0, warn_area_mm2=50.0)[3]
    assert info["pieces_removed"] == 1 and info["table_pieces_removed"] == 1
    assert info["area_table_removed_mm2"] == pytest.approx(80.0) and info["table_limit_mm2"] == 50.0
    assert cleaning_warning(info) is None  # table: counted, not named
    assert _cleaning_summary(info, True) == (
        "No loose bit was left out as too small; 1 loose piece of 50 mm² or more (80 mm²) was left out as left-over "
        "table (lying on a moved scan's table, where the merge leaves it out); 0 small bits over a thin part were kept.")
    # the other way round (keep 50, warn 120): counted from 50 as before
    info = clean_merged(V, F, [(_map(), np.eye(4))], 0.01, keep_area_mm2=50.0, warn_area_mm2=120.0)[3]
    assert info["table_pieces_removed"] == 1 and info["table_limit_mm2"] == 50.0


def test_the_largest_piece_always_stays_in_a_merge():
    """Two pieces of equal size at a share of 0.6: the share alone would leave the merged scan empty; the larger piece
    stays (as in a single scan), in both of the merge's cases."""
    from ohs.align.merge import clean_merged

    a, b = grid(4, 4, 1.0, 20.0), grid(4, 4, 1.0, 20.0, (100.0, 0.0))
    V, F, _ = join(a, b)
    for maps in ([], [(_map(), np.eye(4))]):
        Vc, Fc, _, info = clean_merged(V, F, maps, 0.6)
        assert len(Fc) == 32 and info["largest_kept_anyway"] and info["pieces_removed"] == 1


# --------------------------------------------------------------------------- the rule switched off
def test_with_the_rule_off_the_cleaning_is_todays(monkeypatch):
    """``ohs.track.export.KEEP_AREA_MM2 = None``: the merge's cleaning before the mend, exactly: with no maps,
    ``clean_mesh``'s vertices, faces and index; with maps, the pieces of the share and those over a thin part.
    ``TABLE_PIECE_MM = None`` alone: every piece of the keeping area stays, the left-over table too."""
    import ohs.align.merge as M
    import ohs.track.export as E

    V, F, spans, _ = _mesh()
    Vm = G.transform_points(T_MOVED, V)
    monkeypatch.setattr(E, "KEEP_AREA_MM2", None)
    Vo, Fo, io = E.clean_mesh(V, F, 0.01, return_index=True)
    Vc, Fc, ic, info = M.clean_merged(V, F, [], 0.01)
    assert np.array_equal(Vo, Vc) and np.array_equal(Fo, Fc) and np.array_equal(io, ic)
    assert info["pieces_removed"] == len(SPECKS) + 3 and info["table_pieces_removed"] == 0
    Vc, Fc, ic, info = M.clean_merged(Vm, F, [(_map(), T_MOVED)], 0.01)
    keep = np.zeros(len(F), bool)
    keep[spans["part"][0]:spans["part"][1]] = True
    keep[spans["thin"][0]:spans["thin"][1]] = True
    used = np.unique(F[keep])
    assert np.array_equal(ic, used) and np.array_equal(Vc, Vm[used])
    assert info["thin_pieces_kept"] == 1 and info["pieces_removed"] == len(SPECKS) + 2
    assert info["pieces_removed_named"] == 2  # the ball and the table sheet: with the rule off, every one is named
    monkeypatch.setattr(E, "KEEP_AREA_MM2", 50.0)
    monkeypatch.setattr(M, "TABLE_PIECE_MM", None)
    info = M.clean_merged(Vm, F, [(_map(), T_MOVED)], 0.01)[3]
    assert info["pieces_kept_by_area"] == 2 and info["table_pieces_removed"] == 0 and info["pieces_removed"] == len(SPECKS)


# --------------------------------------------------------------------------- the words
def test_the_merge_says_what_it_removed_and_kept():
    """The sentence of each case, to the letter."""
    from ohs.align.merge import _cleaning_summary, clean_merged
    from ohs.track.export import _mm2, cleaning_warning

    specks = sum(area(*s) for s in SPECKS)
    ball = area(*_pieces()["ball"][0])
    V, F, _, _ = _mesh()
    info = clean_merged(V, F, [(_map(), np.eye(4))], 0.01)[3]
    assert _cleaning_summary(info, True) == (
        f"20 small loose bits ({_mm2(specks, [])} mm²) were left out as too small (under 1 % of the triangles and "
        f"under 50 mm² each); 1 loose piece of 50 mm² or more ({ball:,.0f} mm²) was kept for its size; 1 loose piece of "
        "50 mm² or more (120 mm²) was left out as left-over table (lying on a moved scan's table, where the merge "
        "leaves it out); 1 small bit over a thin part was kept.")
    assert cleaning_warning(info) is None
    info = clean_merged(V, F, [], 0.01)[3]
    assert _cleaning_summary(info, False) == (
        f"21 small loose bits ({_mm2(specks + 20.0, [])} mm²) were left out as too small (under 1 % of the triangles "
        f"and under 50 mm² each); 2 loose pieces of 50 mm² or more ({ball + 120.0:,.0f} mm² in all) were kept for their "
        "size.")
    # nothing removed, nothing kept for its size
    V, F, _, _ = _mesh(("part",))
    info = clean_merged(V, F, [(_map(), np.eye(4))], 0.01)[3]
    assert _cleaning_summary(info, True) == "No loose bit was left out as too small; 0 small bits over a thin part were kept."
    assert _cleaning_summary(clean_merged(V, F, [], 0.01)[3], False) == "No loose bit was left out as too small."
    # only left-over table removed
    V, F, _, _ = _mesh(("ghost", "part"))
    info = clean_merged(V, F, [(_map(), np.eye(4))], 0.01)[3]
    assert _cleaning_summary(info, True) == (
        "No loose bit was left out as too small; 1 loose piece of 50 mm² or more (120 mm²) was left out as left-over "
        "table (lying on a moved scan's table, where the merge leaves it out); 0 small bits over a thin part were kept.")
    # two of them
    two = join(_pieces()["part"][0], grid(6, 5, 2.0, 3.5, (80.0, -90.0)), grid(6, 5, 2.0, 3.0, (80.0, -60.0)))
    info = clean_merged(two[0], two[1], [(_map(), np.eye(4))], 0.01)[3]
    assert "; 2 loose pieces of 50 mm² or more (240 mm² in all) were left out as left-over table" in _cleaning_summary(info, True)


def test_a_removed_piece_of_some_size_is_named(monkeypatch):
    """With the keeping limit set above the warning's, a removed piece between the two is named in a warning (the
    single scan's words); left-over table is not named however large."""
    import ohs.track.export as E
    from ohs.align.merge import clean_merged

    monkeypatch.setattr(E, "KEEP_AREA_MM2", 2000.0)
    V, F, _, _ = _mesh()
    info = clean_merged(V, F, [(_map(), np.eye(4))], 0.01)[3]
    assert info["pieces_removed_named"] == 1 and info["largest_removed"]["area_mm2"] == pytest.approx(area(*_pieces()["ball"][0]))
    w = E.cleaning_warning(info)
    assert w.startswith(f"A loose bit of the scan {area(*_pieces()['ball'][0]):,.0f} mm² in area") and "(-100, -100, 3" in w
    V, F, _, _ = _mesh(("ghost", "part"))
    info = clean_merged(V, F, [(_map(), np.eye(4))], 0.01)[3]
    assert info["pieces_removed"] == 1 and info["pieces_removed_named"] == 0 and E.cleaning_warning(info) is None


# --------------------------------------------------------------------------- through merge_scans
@pytest.fixture(scope="module")
def rec(tmp_path_factory):
    from ohs.io.recording import RecordingReader
    from recordings import scan_recording

    r = scan_recording(tmp_path_factory.mktemp("merge-cleaning") / "r0", n_frames=2, image_size=(640, 400),
                       realistic=False, seed=0, depth_every=0)
    gt = RecordingReader(r).ground_truth_poses()
    T0 = G.invert_se3(gt[min(gt)])
    return r, [(int(i), 0.0, True, T0 @ T) for i, T in sorted(gt.items())]


@pytest.mark.parametrize("moved", [False, True], ids=["not-moved", "moved"])
def test_merge_scans_writes_each_kept_vertex_its_own_attributes(rec, tmp_path, monkeypatch, moved):
    """Through ``merge_scans``, in both of its cases: the fused mesh is replaced by the pieces above (removed specks
    first); ``mesh.ply`` holds the kept pieces, each vertex with its own normal, sigma and looks, read back from the
    file; the report's block and sentence say what the cleaning did, and nothing is named in the warnings."""
    from ohs.align.merge import ScanInput, _cleaning_summary, merge_scans
    from ohs.app import pipeline as P
    from ohs.app.pipeline import PipelineParams
    from ohs.app.process import ProcessParams
    from ohs.track.export import load_ply

    r, rows = rec
    V, F, spans, vo = _mesh()
    N, S, L = attrs(V)
    S = np.asarray(S, dtype=np.float32)
    L = np.asarray(L, dtype=np.float32)

    def fake(self, with_looks=False):
        return (V.copy(), F.copy(), N.copy(), S.copy(), L.copy()) if with_looks else (V.copy(), F.copy(), N.copy(), S.copy())

    monkeypatch.setattr(P.FramePipeline, "mesh_with_sigma", fake)
    sup = _map() if moved else None
    rep = merge_scans([ScanInput(r, rows, name="Front", support=sup), ScanInput(r, rows, name="Back")], tmp_path / "m",
                      ProcessParams(pipeline=PipelineParams(), export=("ply",)))
    keep = ["ball", "thin", "part"] if moved else ["ghost", "ball", "part"]
    want = np.concatenate([np.arange(*vo[k]) for k in keep])
    d = load_ply(tmp_path / "m" / "mesh.ply")
    assert len(d["vertices"]) == len(want) == rep["mesh"]["n_vertices"]
    assert np.allclose(d["vertices"], V[want], atol=1e-4)
    assert np.allclose(d["normals"], N[want], atol=1e-6)
    assert np.allclose(d["quality"], S[want], atol=1e-6) and np.array_equal(d["looks"], L[want])
    c = rep["mesh"]["cleaning"]
    assert c["pieces_kept_by_area"] == (1 if moved else 2) and c["thin_pieces_kept"] == (1 if moved else 0)
    assert c["table_pieces_removed"] == (1 if moved else 0)
    assert c["summary"] == _cleaning_summary({k: v for k, v in c.items() if k != "summary"}, moved)
    assert "kept for" in c["summary"] and not any("loose bit" in w for w in rep["warnings"])
    on_disk = json.loads((tmp_path / "m" / "report.json").read_text(encoding="utf-8"))
    assert on_disk["mesh"]["cleaning"]["summary"] == c["summary"]


def test_merge_scans_names_a_removed_piece_of_some_size(rec, tmp_path, monkeypatch):
    """With the keeping limit raised above the ball's area, the merge removes the ball and says so in a warning (in
    the report and in report.json); the left-over table is not named."""
    import ohs.track.export as E
    from ohs.align.merge import ScanInput, merge_scans
    from ohs.app import pipeline as P
    from ohs.app.pipeline import PipelineParams
    from ohs.app.process import ProcessParams

    r, rows = rec
    V, F, _, _ = _mesh()
    N, S, L = attrs(V)
    monkeypatch.setattr(P.FramePipeline, "mesh_with_sigma",
                        lambda self, with_looks=False: (V.copy(), F.copy(), N.copy(), np.float32(S), np.float32(L)))
    monkeypatch.setattr(E, "KEEP_AREA_MM2", 2000.0)
    rep = merge_scans([ScanInput(r, rows, name="Front", support=_map())], tmp_path / "m",
                      ProcessParams(pipeline=PipelineParams(), export=("ply",)))
    named = [w for w in rep["warnings"] if "loose bit" in w]
    assert len(named) == 1 and named[0] == E.cleaning_warning(rep["mesh"]["cleaning"])
    assert f"{area(*_pieces()['ball'][0]):,.0f} mm² in area" in named[0]
    assert json.loads((tmp_path / "m" / "report.json").read_text(encoding="utf-8"))["warnings"] == rep["warnings"]
