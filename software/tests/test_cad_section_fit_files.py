"""``ohs.cad.dxf`` and ``ohs.cad.svg`` with fitted sections and rows of sections (FEATURE_PLAN X2a).

First the guard: without the new option, ``dxf_text`` and ``svg_text`` give byte for byte what they
gave before X2 (SHA-256 digests taken from the code before the change). Then the fitted drawing read
back: lines, arcs and circles as LINE, ARC and CIRCLE entities (SVG: line and arc paths, circles)
with the fitted numbers, pieces kept as measured as polylines, not-measured stretches on their
layer; and a row of sections as one DXF, each cut at its distance along the normal as Z.
"""
from __future__ import annotations

import hashlib
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dxf_reader import read as read_dxf  # noqa: E402
from dxf_reader import read_entities  # noqa: E402
from test_cad_section_files import l_section, plate_section  # noqa: E402
from test_mesh_section import cylinder  # noqa: E402
from test_mesh_section_fit import cut, slot_loop, square_loop  # noqa: E402

from ohs.cad import dxf, svg  # noqa: E402
from ohs.mesh import section as sec  # noqa: E402
from ohs.mesh import section_fit as sf  # noqa: E402

TOL = 1e-6
SVG = "{http://www.w3.org/2000/svg}"

# digests of dxf_text / svg_text before X2 (D:/OpenHandScan-work/scratch/x2/hashes-before.txt)
BEFORE = {
    "plate": ("4bc438a465145bd91d6527051f2148be48b247e5f25ff3295eaa8835087a3f0c",
              "6ed926ef195019ffe6f436623723390af59f721fb4f377f59b3c06c4c708c5e5"),
    "l": ("4b5832c2a1e7b188939fae488ff32677b7b3b214d919e4dc27b4a9c622eb5a1e",
          "f5063dccf956c4be0a37bedb1688b244e03bf7e4d11ea5e0167ff44ec9edb75d"),
    "cyl": ("21947d6662752f3677b69f99a80bf9201d452e30056a4ffbd696ece71c017d39",
            "ecda9bb5b0a8ef4ff7b12fe728948641c84577c857157957774cee5827c2be41"),
}


def _cyl_section() -> sec.Section:
    V, F = cylinder()
    return sec.section(V, F, sec.plane_from_point_normal([0, 0, 50.3], [0, 0.3, 1]))


def _sha(text: str, enc: str) -> str:
    return hashlib.sha256(text.encode(enc)).hexdigest()


# --------------------------------------------------------------------------- the guard
@pytest.mark.parametrize("name", sorted(BEFORE))
def test_default_output_is_byte_for_byte_as_before(name):
    s = {"plate": lambda: plate_section("t"), "l": l_section, "cyl": _cyl_section}[name]()
    want_dxf, want_svg = BEFORE[name]
    assert _sha(dxf.dxf_text(s), "ascii") == want_dxf
    assert _sha(svg.svg_text(s), "utf-8") == want_svg


def test_no_option_is_the_default():
    s = plate_section("t")
    assert dxf.dxf_text(s, fitted=None) == dxf.dxf_text(s)
    assert svg.svg_text(s, fitted=None) == svg.svg_text(s)


# --------------------------------------------------------------------------- fitted DXF
def _angle_point(c, r, deg):
    a = math.radians(deg)
    return np.array([c[0] + r * math.cos(a), c[1] + r * math.sin(a)])


def test_fitted_dxf_reads_back_lines_arcs_and_circles():
    s = cut([slot_loop(20, 5)])
    fs = sf.fit_section(s)
    text = dxf.dxf_text(s, fitted=fs)
    assert text.isascii() and text == dxf.dxf_text(s, fitted=sf.fit_section(s))  # the same bytes again
    d = read_entities(text)
    assert d["header"]["$ACADVER"] == "AC1009"
    assert dxf.LAYER_FITTED in d["layers"] and d["layers"][dxf.LAYER_FITTED]["linetype"] in d["linetypes"]
    pieces = fs.lines[0].pieces
    lines = [p for p in pieces if p.kind == "line"]
    arcs = [p for p in pieces if p.kind == "arc"]
    assert len(d["lines"]) == len(lines) == 2 and len(d["arcs"]) == len(arcs) == 2
    assert _not_cut(d["polylines"]) == [] and d["circles"] == []  # (layer CUT: the measured cut, round 3)
    for got, p in zip(d["lines"], lines):
        assert got["layer"] == dxf.LAYER_FITTED
        assert np.abs(got["start"][:2] - p.start).max() <= TOL and np.abs(got["end"][:2] - p.end).max() <= TOL
        assert got["start"][2] == 0.0 and got["end"][2] == 0.0
    for got, p in zip(d["arcs"], arcs):
        assert got["layer"] == dxf.LAYER_FITTED
        assert np.abs(got["center"][:2] - p.center).max() <= TOL and abs(got["radius"] - p.radius_mm) <= TOL
        # DXF arcs run counter-clockwise from the start angle to the end angle
        a0, a1 = (p.start, p.end) if p.ccw else (p.end, p.start)
        assert np.abs(_angle_point(p.center, p.radius_mm, got["start_deg"]) - a0).max() < 1e-6
        assert np.abs(_angle_point(p.center, p.radius_mm, got["end_deg"]) - a1).max() < 1e-6
        assert 0.0 <= got["start_deg"] < 360.0 and 0.0 <= got["end_deg"] < 360.0
    # the default reader still refuses what it does not know: today's files never hold these
    with pytest.raises(ValueError):
        read_dxf(text)


def test_fitted_dxf_circle_and_kept_as_measured():
    V, F = cylinder(r=10.0, n=512)
    s = sec.section(V, F, sec.plane_from_point_normal([0, 0, 50.3], [0, 0, 1]))
    fs = sf.fit_section(s)
    d = read_entities(dxf.dxf_text(s, fitted=fs))
    assert len(d["circles"]) == 1 and d["lines"] == d["arcs"] == _not_cut(d["polylines"]) == []
    c = d["circles"][0]
    assert abs(c["radius"] - fs.lines[0].pieces[0].radius_mm) <= TOL and c["layer"] == dxf.LAYER_FITTED
    # an ellipse is kept as measured: one closed polyline of the cut's own points
    s = sec.section(V, F, sec.plane_from_point_normal([0, 0, 50], [0, 0.5, math.sqrt(0.75)]))
    fs = sf.fit_section(s)
    d = read_entities(dxf.dxf_text(s, fitted=fs))
    assert d["lines"] == d["arcs"] == d["circles"] == [] and len(_not_cut(d["polylines"])) == 1
    pl = _not_cut(d["polylines"])[0]
    assert pl["closed"] and pl["layer"] == dxf.LAYER_MEASURED
    assert np.abs(pl["points"][:, :2] - fs.lines[0].pieces[0].points).max() <= TOL


def test_fitted_dxf_keeps_not_measured_on_its_layer():
    s = cut([slot_loop(20, 5)], filled_if=lambda C: C[:, 0] > 10.0)
    fs = sf.fit_section(s)
    d = read_entities(dxf.dxf_text(s, fitted=fs))
    nm = [p for p in fs.lines[0].pieces if p.kind == "not_measured"]
    got = [pl for pl in d["polylines"] if pl["layer"] == dxf.LAYER_NOT_MEASURED]
    assert len(got) == len(nm) == 1 and not got[0]["closed"]
    assert np.abs(got[0]["points"][:, :2] - nm[0].points).max() <= TOL
    assert d["lines"] and d["arcs"]
    assert d["layers"][dxf.LAYER_NOT_MEASURED]["linetype"] == "DASHED"


def test_fitted_must_belong_to_the_section():
    a = cut([slot_loop(20, 5)])
    b = cut([square_loop(10, 10), square_loop(3, 3) + 20])
    with pytest.raises(ValueError):
        dxf.dxf_text(a, fitted=sf.fit_section(b))
    with pytest.raises(ValueError):
        svg.svg_text(a, fitted=sf.fit_section(b))


# --------------------------------------------------------------------------- fitted SVG
def _arc_path(d: str):
    t = d.replace(",", " ").split()
    assert t[0] == "M" and t[3] == "A", d
    return (np.array([float(t[1]), float(t[2])]), float(t[4]), float(t[5]), int(t[7]), int(t[8]),
            np.array([float(t[9]), float(t[10])]))


def test_fitted_svg_draws_lines_arcs_and_circles():
    s = cut([slot_loop(20, 5)])
    fs = sf.fit_section(s)
    text = svg.svg_text(s, fitted=fs)
    assert text == svg.svg_text(s, fitted=sf.fit_section(s))
    root = ET.fromstring(text)
    # the transform from the drawing to the page: the same as for the measured points
    plain = ET.fromstring(svg.svg_text(s))
    m = [p for p in plain.iter(SVG + "path") if p.get("class") == "measured"][0].get("d").split()
    x0, y0 = float(m[1]), float(m[2])
    u0, v0 = s.lines[0].points[0]

    def page(p):
        return np.array([p[0] - u0 + x0, -(p[1] - v0) + y0])

    fitted = [p for p in root.iter(SVG + "path") if p.get("class") == "fitted"]
    assert sorted(p.get("data-kind") for p in fitted) == ["arc", "arc", "line", "line"]
    pieces = [p for p in fs.lines[0].pieces]
    for el, p in zip(fitted, pieces):
        assert el.get("data-kind") == p.kind and el.get("stroke") != "#000000"
        if p.kind == "line":
            t = el.get("d").split()
            assert t[0] == "M" and t[3] == "L"
            assert np.abs(np.array([float(t[1]), float(t[2])]) - page(p.start)).max() < 1e-3
            assert np.abs(np.array([float(t[4]), float(t[5])]) - page(p.end)).max() < 1e-3
        else:
            a, rx, ry, large, sweep, b = _arc_path(el.get("d"))
            assert np.abs(a - page(p.start)).max() < 1e-3 and np.abs(b - page(p.end)).max() < 1e-3
            assert abs(rx - p.radius_mm) < 1e-3 and rx == ry
            assert large == (1 if p.span_deg > 180 else 0)
            # counter-clockwise in the drawing (v up) is counter-clockwise on the page too: sweep 0
            assert sweep == (0 if p.ccw else 1)
    assert not [p for p in root.iter(SVG + "path") if p.get("class") in ("measured", "not-measured")]
    # a circle
    V, F = cylinder(r=10.0, n=512)
    s = sec.section(V, F, sec.plane_from_point_normal([0, 0, 50.3], [0, 0, 1]))
    root = ET.fromstring(svg.svg_text(s, fitted=sf.fit_section(s)))
    (c,) = [e for e in root.iter(SVG + "circle") if e.get("class") == "fitted"]
    assert abs(float(c.get("r")) - 10.0) < 1e-3


# --------------------------------------------------------------------------- a row of sections
def test_row_dxf_puts_each_cut_at_its_distance():
    V, F = cylinder(r=10.0, h=100.0, n=128)
    plane = sec.plane_from_point_normal([0, 0, 0], [0, 0, 1])
    row = sf.section_row(V, F, plane, 25.0, first_mm=-25.0, last_mm=60.0)
    assert [c.offset_mm for c in row.cuts] == pytest.approx([-25, 0, 25, 50])
    text = dxf.dxf_row_text(row)
    assert text == dxf.dxf_row_text(row)
    d = read_entities(text)
    z = sorted({round(float(pl["points"][0, 2]), 9) for pl in d["polylines"]})
    assert z == [0.0, 25.0, 50.0]  # the plane at -25 mm misses the part: nothing drawn there
    for pl in d["polylines"]:
        assert np.all(pl["points"][:, 2] == pl["points"][0, 2]) and pl["elevation"] == pl["points"][0, 2]
        assert pl["layer"] == dxf.LAYER_MEASURED
    # fitted: one circle per cut that meets the part, at its height
    fits = sf.fit_row(row)
    d = read_entities(dxf.dxf_row_text(row, fitted=fits))
    zs = sorted(float(c["center"][2]) for c in d["circles"])
    assert zs == pytest.approx([0.0, 25.0, 50.0])  # at z = 0 the cut is the bottom cap's outline
    assert d["lines"] == d["arcs"] == _not_cut(d["polylines"]) == []
    for c in d["circles"]:
        assert abs(c["radius"] - 10.0) < 1e-2 and np.abs(c["center"][:2]).max() < 1e-6
    with pytest.raises(ValueError):
        dxf.dxf_row_text(row, fitted=fits[:2])


# --------------------------------------------------------------------------- round 3: the measured cut is kept
def _not_cut(items):
    return [x for x in items if x["layer"] != dxf.LAYER_CUT]


def _cut_polylines(text: str) -> list[dict]:
    return [pl for pl in read_entities(text)["polylines"] if pl["layer"] == dxf.LAYER_CUT]


def test_fitted_dxf_also_holds_the_whole_measured_cut():
    """Round 3: a fit may smooth over detail below ``detail_mm``, so the fitted file also carries the
    cut as measured, on layer CUT: line for line the polylines of the plain file, at the same Z."""
    s = cut([slot_loop(20, 5), square_loop(3, 3) + 20], filled_if=lambda C: C[:, 0] > 10.0)
    fs = sf.fit_section(s)
    text = dxf.dxf_text(s, fitted=fs)
    plain = read_dxf(dxf.dxf_text(s))["polylines"]
    got = _cut_polylines(text)
    assert len(got) == len(plain) > 0
    for g, p in zip(got, plain):
        assert g["closed"] == p["closed"] and np.array_equal(g["points"][:, :2], p["points"])
        assert np.all(g["points"][:, 2] == 0.0)
    d = read_entities(text)
    assert d["layers"][dxf.LAYER_CUT] == {"color": 8, "linetype": "CONTINUOUS"}
    # the other layers' entities are those of the fitted pieces alone, as before
    before = {"polylines": []}
    for fl in fs.lines:
        for p in fl.pieces:
            if p.kind in ("measured", "not_measured"):
                before["polylines"].append({"layer": dxf.LAYER_NOT_MEASURED if p.kind == "not_measured"
                                            else dxf.LAYER_MEASURED, "closed": p.closed,
                                            "points": np.column_stack([np.asarray(p.points, float),
                                                                       np.zeros(len(p.points))])})
    after = {k: _not_cut(d[k]) for k in ("polylines", "lines", "arcs", "circles")}
    assert len(after["polylines"]) == len(before["polylines"])
    for x, y in zip(after["polylines"], before["polylines"]):
        assert x["layer"] == y["layer"] and x["closed"] == y["closed"]
        assert np.abs(x["points"] - y["points"]).max() <= TOL
    assert sum(p.kind in ("line", "arc", "circle") for fl in fs.lines for p in fl.pieces) == \
        len(d["lines"]) + len(d["arcs"]) + len(d["circles"])
    # without fitted: byte for byte the old file (the guard above), and no CUT layer
    assert dxf.LAYER_CUT not in read_dxf(dxf.dxf_text(s))["layers"]


def test_row_dxf_with_fitted_also_holds_each_measured_cut_at_its_height():
    V, F = cylinder(r=10.0, h=100.0, n=128)
    row = sf.section_row(V, F, sec.plane_from_point_normal([0, 0, 0], [0, 0, 1]), 25.0, first_mm=-25.0, last_mm=60.0)
    text = dxf.dxf_row_text(row, fitted=sf.fit_row(row))
    plain = read_entities(dxf.dxf_row_text(row))["polylines"]
    got = _cut_polylines(text)
    assert len(got) == len(plain) == 3
    for g, p in zip(got, plain):
        assert g["closed"] == p["closed"] and np.array_equal(g["points"], p["points"])
        assert g["elevation"] == p["elevation"]
    assert _not_cut(read_entities(text)["polylines"]) == []


def test_fitted_files_say_the_tolerance_and_the_detail():
    s = cut([slot_loop(20, 5)], sigma=0.03)
    fs = sf.fit_section(s)
    fl = fs.lines[0]
    assert fl.detail_mm > 0
    text = dxf.dxf_text(s, fitted=fs)
    comments = [v for c, v in ((int(a), b) for a, b in zip(text.splitlines()[::2], text.splitlines()[1::2]))
                if c == 999]
    assert comments and any(f"{fl.detail_mm:.2g} mm" in c for c in comments)
    assert " ".join(comments).count(fl.tolerance_text.split(".")[0]) >= 1
    assert text.splitlines()[0].strip() == "999" and "999" not in dxf.dxf_text(s).splitlines()[0]
    page = svg.svg_text(s, fitted=fs)
    root = ET.fromstring(page)
    words = " ".join(t.text or "" for t in root.iter(SVG + "text"))
    assert f"{fl.detail_mm:.2g} mm" in words and "tolerance" in words.lower()


def test_fitted_svg_draws_the_measured_cut_under_the_fit():
    s = cut([slot_loop(20, 5)], filled_if=lambda C: C[:, 0] > 10.0)
    fs = sf.fit_section(s)
    root = ET.fromstring(svg.svg_text(s, fitted=fs))
    paths = list(root.iter(SVG + "path"))
    under = [p for p in paths if p.get("class") == "cut"]
    plain = [p for p in ET.fromstring(svg.svg_text(s)).iter(SVG + "path")
             if p.get("class") in ("measured", "not-measured")]
    assert len(under) == len(plain) > 0
    for a, b in zip(under, plain):
        assert a.get("d") == b.get("d")  # the same points, in the same place
        assert a.get("stroke") not in ("#000000", svg.COLORS["fitted"])
        assert float(a.get("stroke-width")) < svg.LINE_MM
    first_fit = min(i for i, p in enumerate(paths) if p.get("class") == "fitted")
    assert max(i for i, p in enumerate(paths) if p.get("class") == "cut") < first_fit  # drawn first, under


def test_dxf_comments_carry_the_whole_sentence_in_short_lines():
    """Review 3, item D: the 999 comment was cut near 190 characters. Each comment line is under 200
    characters and ends on a whole word; together they hold the whole sentence."""
    s = cut([slot_loop(20, 5)], sigma=0.03)
    fs = sf.fit_section(s)
    lines = dxf.dxf_text(s, fitted=fs).splitlines()
    comments = [lines[i + 1] for i in range(0, len(lines), 2) if lines[i].strip() == "999"]
    assert len(comments) >= 3 and all(len(c) < 190 for c in comments)
    assert " ".join(comments[1:]).split() == f"Tolerance {fs.lines[0].tolerance_text}. Promised detail: " \
        f"{fs.lines[0].detail_mm:.2g} mm high, {fs.lines[0].detail_width_mm:.2g} mm wide.".split()
