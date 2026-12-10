"""Sections as lines, arcs and circles over the API, and a row of sections (FEATURE_PLAN.md X2b, the
server half; APP_API.md "Sections").

A cut's answer carries the fitted pieces (``ohs.mesh.section_fit.fit_section`` of the very cut the
answer holds) only when asked (``fitted``), with an optional ``tolerance_mm``; in the compact answer a
kept-as-measured piece names its points by index range into its line's points instead of repeating
them, and the pieces are sent for the lines sent while the counts are the whole cut's. The DXF and
SVG downloads take the same option as a query and are then the writers' fitted files under another
name. A row of sections (``section_row``, ``fit_row``, ``dxf_row_text``) is answered as numbers per
cut and downloaded as one DXF. Without the option every answer and file is what it was.

Uses the 10-frame ball-on-a-table scan of ``test_server_process_studio.py`` (its ``env``), tracked
once at preview quality, and the fixtures and helpers of ``test_server_section.py`` (imported, not
changed): its ``kept`` planes (``f-cut`` stands upright through the ball and across the table).
"""
from __future__ import annotations

import json

import numpy as np
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("open3d")
requests = pytest.importorskip("requests")

import ohs.measure.features as kf  # noqa: E402
import ohs.server.sections as server_sections  # noqa: E402
from dxf_reader import read_entities  # noqa: E402
from ohs.cad import dxf as cad_dxf  # noqa: E402
from ohs.cad.dxf import dxf_row_text, dxf_text  # noqa: E402
from ohs.cad.svg import svg_text  # noqa: E402
from ohs.mesh import section as sec  # noqa: E402
from ohs.mesh.section_fit import fit_row, fit_section, section_row  # noqa: E402
from test_server_process_studio import T, base_url, env, err, faces_b64, get, post, run_job  # noqa: E402,F401
from test_server_section import (arrays, centre, engine_cut, framed, kept, kept_fit, on_disk, plain,  # noqa: E402,F401
                                 same_cut, scan_dir, the_frame)

PIECE_ARC_KEYS = ("center", "radius_mm", "start_deg", "end_deg", "span_deg", "ccw", "radius_gain", "radius_change_mm",
                  "radius_uncertain", "note")
LINE_KEYS = ("closed", "n_points", "tolerance_mm", "tolerance_source", "tolerance_text", "detail_mm", "detail_width_mm",
             "spacing_mm")
#: today's answer's keys, exactly (a cut without the option)
ANSWER_KEYS = {"format_version", "units", "plane", "lines", "length_mm", "n_points", "bbox", "n_lines", "n_closed",
               "mesh_version", "definition", "stale_fit", "warnings", "compact", "truncated", "filenames", "kept"}


def qget(url: str, params: dict):
    return requests.get(url, params=params, timeout=T)


def upright(e: dict, offset: float = 0.0, frame=None):
    return sec.plane_from_fit({"name": "Upright", "fit": kept_fit(e, "f-cut")["shape"]}, offset, frame=frame)


def engine_arrays(e: dict):
    v, V, F, S, Fl = arrays(e)
    return v, np.asarray(V, dtype=np.float64), F, S, Fl


def check_compact_fit(af: dict, lines: list[dict], fs, s) -> None:
    """The compact fitted block: per line sent the engine's numbers (rounded), pieces without points
    whose drawing rebuilt from the line's points and the added ends is the engine's."""
    assert len(af["lines"]) == len(lines)
    for cf, cl, fl, ln in zip(af["lines"], lines, fs.lines, s.lines):
        assert cl["n_points"] == fl.n_points == len(ln.points)
        for k in LINE_KEYS:
            assert cf[k] == plain(fl.to_dict()[k]), k
        assert len(cf["pieces"]) == len(fl.pieces)
        P2 = np.asarray(cl["points"], dtype=np.float64).reshape(-1, 2)
        for cp, p in zip(cf["pieces"], fl.pieces):
            assert "points" not in cp
            for k in ("kind", "first", "last", "n_points", "closed"):
                assert cp[k] == plain(p.to_dict()[k]), k
            assert np.abs(np.asarray(cp["start"]) - p.start).max() <= 0.0005 + 1e-12
            assert np.abs(np.asarray(cp["end"]) - p.end).max() <= 0.0005 + 1e-12
            if p.kind in ("measured", "not_measured"):
                assert cp["max_mm"] is None and cp["rms_mm"] is None
                idx = p.indices(len(ln.points), bool(ln.closed))
                draw = [np.asarray(cp["start"])[None]] if cp["added_start"] else []
                draw.append(P2[idx])
                if cp["added_end"]:
                    draw.append(np.asarray(cp["end"])[None])
                draw = np.vstack(draw)
                want = np.asarray(p.points, dtype=np.float64).reshape(-1, 2)
                assert draw.shape == want.shape and np.abs(draw - want).max() <= 0.0005 + 1e-12
                continue
            assert cp["max_mm"] == pytest.approx(p.max_mm, abs=1e-4) and cp["rms_mm"] == pytest.approx(p.rms_mm, abs=1e-4)
            if p.kind == "line":
                assert cp["length_mm"] == pytest.approx(float(np.linalg.norm(p.end - p.start)), abs=1e-3)
            else:
                assert np.abs(np.asarray(cp["center"]) - p.center).max() <= 0.0005 + 1e-12
                assert cp["radius_mm"] == pytest.approx(p.radius_mm, abs=1e-4)
                for k in ("start_deg", "end_deg", "span_deg"):
                    assert cp[k] == pytest.approx(getattr(p, k), abs=1e-3), k
                assert cp["ccw"] == p.ccw and cp["radius_uncertain"] == p.radius_uncertain and cp["note"] == p.note
                assert cp["radius_gain"] == pytest.approx(p.radius_gain, abs=1e-3)


# --------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def tracked(env):  # noqa: F811 (the fixture imported above)
    """The sphere scan tracked at preview quality; with the option the routes still answer 409
    before there is a mesh (and a bad option is refused first, as a bad plane is)."""
    b = base_url(env)
    body = {"kind": "point_normal", "point": [0, 0, 250], "normal": [0, 0, 1]}
    err(post(b + "/section", {**body, "fitted": True}), 409, "mesh")
    err(post(b + "/section", {**body, "fitted": True, "tolerance_mm": 0.1}), 409, "mesh")
    err(post(b + "/section-row", {**body, "spacing_mm": 5}), 409, "mesh")
    err(post(b + "/section-row", {**body, "spacing_mm": 5, "fitted": True}), 409, "mesh")
    q = {"kind": "point_normal", "point": "0,0,250", "normal": "0,0,1"}
    err(qget(b + "/section/section.dxf", {**q, "fitted": "true"}), 409, "mesh")
    err(qget(b + "/section/section.svg", {**q, "fitted": "true"}), 409, "mesh")
    err(qget(b + "/section-row.dxf", {**q, "spacing_mm": "5"}), 409, "mesh")
    err(post(b + "/section", {**body, "fitted": True, "tolerance_mm": 50}), 422, "tolerance")
    run_job(env, post(b + "/process/track", {"quality": "preview"}), "process_track")
    return env


# --------------------------------------------------------------------------- without the option: as before
def test_without_the_option_the_answers_and_files_are_unchanged(framed):  # noqa: F811 (the fixture imported above)
    b = base_url(framed)
    pf = the_frame(framed)
    body = {"kind": "fit", "fit": "f-cut"}
    _, s = engine_cut(framed, upright(framed, frame=pf))
    for extra in ({}, {"compact": True}, {"compact": True, "max_points": 50}):
        r0 = post(b + "/section", {**body, **extra})
        r1 = post(b + "/section", {**body, **extra, "fitted": False})
        assert r0.status_code == r1.status_code == 200, r0.text
        assert r0.content == r1.content  # byte for byte
        a = r0.json()
        assert set(a) == ANSWER_KEYS
        if not extra:
            same_cut(a, s)
    # the files
    q = {"kind": "fit", "fit": "f-cut"}
    for name, text in (("section.dxf", dxf_text(s)), ("section.svg", svg_text(s))):
        for extra in ({}, {"fitted": "false"}, {"fitted": "0"}):
            r = qget(b + "/section/" + name, {**q, **extra})
            assert r.status_code == 200, r.text
            assert r.content.decode("ascii" if name.endswith("dxf") else "utf-8") == text
            assert "fitted" not in r.headers["content-disposition"]
    # a kept section, opened and downloaded without the option
    k = post(b + "/sections", {"kind": "fit", "fit": "f-cut"}).json()
    r0 = get(f"{b}/sections/{k['id']}")
    r1 = qget(f"{b}/sections/{k['id']}", {"fitted": "false"})
    assert r0.status_code == 200 and r0.content == r1.content and set(r0.json()) == ANSWER_KEYS
    d0 = get(f"{b}/sections/{k['id']}/section.dxf")
    assert d0.content.decode("ascii") == dxf_text(s)
    assert qget(f"{b}/sections/{k['id']}/section.dxf", {"fitted": "false"}).content == d0.content


# --------------------------------------------------------------------------- the fitted answer
def test_the_fitted_answer_in_full_is_the_engines_fit_of_the_same_cut(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    body = {"kind": "fit", "fit": "f-cut"}
    plain_answer = post(b + "/section", body).json()
    r = post(b + "/section", {**body, "fitted": True})
    assert r.status_code == 200, r.text
    a = r.json()
    _, s = engine_cut(kept, upright(kept))
    fs = fit_section(s)
    # everything else is the plain answer
    assert {k: v for k, v in a.items() if k != "fitted"} == plain_answer
    f = a["fitted"]
    want = plain(fs.to_dict())
    assert f["format_version"] == want["format_version"] and f["tolerance_asked_mm"] is None
    assert f["lines"] == want["lines"]  # every line, every piece, with the measured pieces' points
    assert f["counts"] == want["counts"] and f["n_lines"] == len(s.lines)
    # the known shapes: the ball's outline holds round pieces, the table's straight ones
    assert f["counts"]["arc"] + f["counts"]["circle"] >= 1, f["counts"]
    assert f["counts"]["line"] >= 1, f["counts"]
    for fl in f["lines"]:
        assert fl["tolerance_source"] in ("sigma", "estimated", "default") and fl["tolerance_text"]
    # the fitted downloads' names: not the plain ones
    assert set(f["filenames"]) == {"dxf", "svg"}
    assert f["filenames"]["dxf"] != a["filenames"]["dxf"] and f["filenames"]["dxf"].endswith("-fitted.dxf")
    assert f["filenames"]["svg"] != a["filenames"]["svg"] and f["filenames"]["svg"].endswith("-fitted.svg")
    # a given tolerance: used for every line, named
    r = post(b + "/section", {**body, "fitted": True, "tolerance_mm": 0.25})
    assert r.status_code == 200, r.text
    f = r.json()["fitted"]
    want = plain(fit_section(s, tolerance_mm=0.25).to_dict())
    assert f["tolerance_asked_mm"] == 0.25 and f["lines"] == want["lines"] and f["counts"] == want["counts"]
    assert all(fl["tolerance_mm"] == 0.25 and fl["tolerance_source"] == "given" for fl in f["lines"])


def test_the_fitted_compact_answer_names_points_by_index(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    body = {"kind": "fit", "fit": "f-cut", "compact": True}
    plain_answer = post(b + "/section", body).json()
    r = post(b + "/section", {**body, "fitted": True})
    assert r.status_code == 200, r.text
    a = r.json()
    assert {k: v for k, v in a.items() if k != "fitted"} == plain_answer
    _, s = engine_cut(kept, upright(kept))
    fs = fit_section(s)
    f = a["fitted"]
    assert f["counts"] == fs.counts and f["n_lines"] == len(s.lines)
    check_compact_fit(f, a["lines"], fs, s)
    # small: the fitted block adds less than the points themselves
    assert len(json.dumps(f)) < len(json.dumps(a["lines"])) + 2000 * len(a["lines"])
    # a cut sent in part: the pieces of the lines sent only, the counts still the whole cut's
    n0 = a["lines"][0]["n_points"]
    r = post(b + "/section", {**body, "fitted": True, "max_points": n0})
    a = r.json()
    assert r.status_code == 200 and a["n_lines"] == len(s.lines)
    f = a["fitted"]
    assert len(f["lines"]) == len(a["lines"]) and f["n_lines"] == len(s.lines) and f["counts"] == fs.counts
    check_compact_fit(f, a["lines"], fs, s)
    if len(s.lines) > len(a["lines"]):
        assert a["truncated"]["lines_shown"] == len(f["lines"])


def test_a_fit_made_on_an_earlier_mesh_still_says_so_with_the_option(kept):  # noqa: F811 (the fixture imported above)
    sd = scan_dir(kept)
    doc = kf.load(sd)
    v = arrays(kept)[0]
    doc["features"][0]["mesh_version"] = v - 1
    kf.save(sd, doc)
    r = post(base_url(kept) + "/section", {"kind": "fit", "fit": "f-cut", "offset_mm": 1.0, "fitted": True})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["stale_fit"] is True and len(a["warnings"]) == 1 and "earlier mesh" in a["warnings"][0]
    _, s = engine_cut(kept, upright(kept, 1.0))
    assert a["fitted"]["lines"] == plain(fit_section(s).to_dict())["lines"]


def test_the_options_refusals(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    body = {"kind": "fit", "fit": "f-cut"}
    for tol in (0, -1, 0.0005, 11, 1e9):
        r = err(post(b + "/section", {**body, "fitted": True, "tolerance_mm": tol}), 422, "tolerance")
        assert "0.001" in r["detail"] and "10 mm" in r["detail"]
    err(post(b + "/section", {**body, "tolerance_mm": 0.2}), 422, "lines and arcs")  # a tolerance, but no fit asked
    q = {"kind": "fit", "fit": "f-cut"}
    err(qget(b + "/section/section.dxf", {**q, "fitted": "maybe"}), 422, "lines and arcs")
    err(qget(b + "/section/section.dxf", {**q, "fitted": "true", "tolerance_mm": "far"}), 422, "tolerance")
    err(qget(b + "/section/section.svg", {**q, "fitted": "true", "tolerance_mm": "nan"}), 422, "tolerance")
    err(qget(b + "/section/section.dxf", {**q, "tolerance_mm": "0.2"}), 422, "lines and arcs")
    # the plane is still checked as before, with the option too
    err(post(b + "/section", {"kind": "fit", "fit": "f-nope", "fitted": True}), 404, "no longer in the scan")
    err(post(b + "/section", {"kind": "fit", "fit": "f-pin", "fitted": True}), 422, "plane")


# --------------------------------------------------------------------------- the fitted downloads
def test_the_fitted_downloads(framed):  # noqa: F811 (the fixture imported above)
    b = base_url(framed)
    before = on_disk(framed)
    pf = the_frame(framed)
    q = {"kind": "fit", "fit": "f-cut", "offset_mm": "1.5"}
    v, s = engine_cut(framed, upright(framed, 1.5, frame=pf))
    fs = fit_section(s)
    plain_dxf = qget(b + "/section/section.dxf", q)
    for flag in ("true", "1"):
        r = qget(b + "/section/section.dxf", {**q, "fitted": flag})
        assert r.status_code == 200, r.text
        text = r.content.decode("ascii")
        assert text == dxf_text(s, fitted=fs) and int(r.headers["x-ohs-mesh-version"]) == v
        cd, cd0 = r.headers["content-disposition"], plain_dxf.headers["content-disposition"]
        assert cd != cd0 and cd.rstrip('"').endswith("-fitted.dxf") and cd0.rstrip('"').endswith(".dxf")
    d = read_entities(text)
    assert cad_dxf.LAYER_FITTED in d["layers"] and cad_dxf.LAYER_CUT in d["layers"]
    fitted_entities = [x for x in d["lines"] + d["arcs"] + d["circles"] if x["layer"] == cad_dxf.LAYER_FITTED]
    assert len(fitted_entities) == fs.counts["line"] + fs.counts["arc"] + fs.counts["circle"] >= 1
    # the CUT layer holds the plain file's polylines, the same points
    plain_polys = read_entities(plain_dxf.content.decode("ascii"))["polylines"]
    cut_polys = [x for x in d["polylines"] if x["layer"] == cad_dxf.LAYER_CUT]
    assert len(cut_polys) == len(plain_polys) >= 1
    for got, want in zip(cut_polys, plain_polys):
        assert got["closed"] == want["closed"] and np.array_equal(got["points"], want["points"])
    # the SVG, and a given tolerance
    r = qget(b + "/section/section.svg", {**q, "fitted": "true", "tolerance_mm": "0.3"})
    assert r.status_code == 200, r.text
    assert r.content.decode("utf-8") == svg_text(s, fitted=fit_section(s, tolerance_mm=0.3))
    assert r.headers["content-disposition"].rstrip('"').endswith("-fitted.svg")
    r = qget(b + "/section/section.dxf", {**q, "fitted": "true", "tolerance_mm": "0.3"})
    assert r.content.decode("ascii") == dxf_text(s, fitted=fit_section(s, tolerance_mm=0.3))
    assert on_disk(framed) == before  # nothing written


def test_a_kept_section_opened_and_downloaded_with_the_fit(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    k = post(b + "/sections", {"kind": "fit", "fit": "f-cut", "offset_mm": 2.0, "name": "Across"}).json()
    _, s = engine_cut(kept, upright(kept, 2.0))
    fs = fit_section(s)
    r = qget(f"{b}/sections/{k['id']}", {"fitted": "true"})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["kept"]["id"] == k["id"] and a["fitted"]["lines"] == plain(fs.to_dict())["lines"]
    assert a["fitted"]["filenames"]["dxf"].endswith("Across-fitted.dxf")
    r = qget(f"{b}/sections/{k['id']}", {"fitted": "true", "compact": "true", "tolerance_mm": "0.2"})
    a = r.json()
    fs2 = fit_section(s, tolerance_mm=0.2)
    assert a["fitted"]["tolerance_asked_mm"] == 0.2 and a["fitted"]["counts"] == fs2.counts
    check_compact_fit(a["fitted"], a["lines"], fs2, s)
    err(qget(f"{b}/sections/{k['id']}", {"fitted": "true", "tolerance_mm": "20"}), 422, "tolerance")
    # its files
    r = qget(f"{b}/sections/{k['id']}/section.dxf", {"fitted": "true"})
    assert r.status_code == 200 and r.content.decode("ascii") == dxf_text(s, fitted=fs)
    assert r.headers["content-disposition"].rstrip('"').endswith("Across-fitted.dxf")
    r = qget(f"{b}/sections/{k['id']}/section.svg", {"fitted": "1"})
    assert r.content.decode("utf-8") == svg_text(s, fitted=fs)
    err(qget(f"{b}/sections/{k['id']}/section.dxf", {"fitted": "maybe"}), 422, "lines and arcs")


# --------------------------------------------------------------------------- a row of sections
def row_cut_numbers(c) -> dict:
    s = c.section
    return {"offset_mm": c.offset_mm, "missing": c.missing, "n_lines": len(s.lines),
            "n_closed": sum(bool(ln.closed) for ln in s.lines), "n_points": s.n_points, "length_mm": s.length}


def test_a_row_of_sections(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    before = on_disk(kept)
    c = centre(kept)
    body = {"kind": "point_normal", "point": c.tolist(), "normal": [0.0, 0.0, 1.0]}
    v, V, F, S, Fl = engine_arrays(kept)
    plane = sec.plane_from_point_normal(c.tolist(), [0.0, 0.0, 1.0])
    # over the whole part
    r = post(b + "/section-row", {**body, "spacing_mm": 4})
    assert r.status_code == 200, r.text
    a = r.json()
    row = section_row(V, F, plane, 4.0, sigma=S, filled=Fl)
    assert a["mesh_version"] == v and a["plane"] == plain(plane.to_dict()) and a["definition"]["kind"] == "point_normal"
    assert a["spacing_mm"] == 4.0 and a["first_mm"] == row.first_mm and a["last_mm"] == row.last_mm
    assert a["last_mm_asked"] == row.last_mm_asked and a["n_cuts"] == len(row.cuts) >= 3
    assert a["offsets_mm"] == [cc.offset_mm for cc in row.cuts] and a["missing_mm"] == row.missing == []
    assert a["cuts"] == [plain(row_cut_numbers(cc)) for cc in row.cuts]
    assert all("lines" not in x and "points" not in x for x in a["cuts"])  # numbers only
    assert "fitted" not in a and a["filenames"]["dxf"].endswith(".dxf") and "fitted" not in a["filenames"]["dxf"]
    # planes that miss the part are listed
    r = post(b + "/section-row", {**body, "spacing_mm": 250, "first_mm": -10, "last_mm": 1000})
    a = r.json()
    assert r.status_code == 200, r.text
    assert a["offsets_mm"] == [-10.0, 240.0, 490.0, 740.0, 990.0] and a["missing_mm"] == [240.0, 490.0, 740.0, 990.0]
    assert a["cuts"][0]["missing"] is False and a["cuts"][0]["n_points"] > 0
    assert all(x["missing"] and x["n_points"] == 0 for x in a["cuts"][1:])
    # with the fit: the counts per cut and for the whole row
    r = post(b + "/section-row", {**body, "spacing_mm": 4, "fitted": True})
    assert r.status_code == 200, r.text
    a = r.json()
    fits = fit_row(row)
    assert [x["counts"] for x in a["cuts"]] == [fs.counts for fs in fits]
    total = {k: sum(fs.counts[k] for fs in fits) for k in fits[0].counts}
    assert a["fitted"]["counts"] == total and a["fitted"]["tolerance_asked_mm"] is None
    assert a["fitted"]["filenames"]["dxf"].endswith("-fitted.dxf")
    assert a["fitted"]["filenames"]["dxf"] != a["filenames"]["dxf"]
    r = post(b + "/section-row", {**body, "spacing_mm": 4, "fitted": True, "tolerance_mm": 0.3})
    fits3 = fit_row(row, tolerance_mm=0.3)
    assert [x["counts"] for x in r.json()["cuts"]] == [fs.counts for fs in fits3]
    assert r.json()["fitted"]["tolerance_asked_mm"] == 0.3
    assert on_disk(kept) == before  # nothing written


def test_the_rows_dxf(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    c = centre(kept)
    q = {"kind": "point_normal", "point": ",".join(map(repr, c.tolist())), "normal": "0,0,1"}
    v, V, F, S, Fl = engine_arrays(kept)
    plane = sec.plane_from_point_normal(c.tolist(), [0.0, 0.0, 1.0])
    row = section_row(V, F, plane, 6.0, first_mm=-12.0, last_mm=600.0, sigma=S, filled=Fl)
    assert row.missing  # a plane past the part: listed, adds nothing to the file
    r = qget(b + "/section-row.dxf", {**q, "spacing_mm": "6", "first_mm": "-12", "last_mm": "600"})
    assert r.status_code == 200, r.text
    text = r.content.decode("ascii")
    assert text == dxf_row_text(row) and int(r.headers["x-ohs-mesh-version"]) == v
    assert r.headers["content-type"].startswith("application/dxf")
    cd = r.headers["content-disposition"]
    assert "attachment" in cd and "row" in cd and cd.rstrip('"').endswith(".dxf") and "fitted" not in cd
    d = read_entities(text)
    zs = sorted({float(p["elevation"]) for p in d["polylines"]})
    assert zs == sorted(cc.offset_mm for cc in row.cuts if not cc.missing)  # Z per cut, none for a missing one
    for p in d["polylines"]:
        assert np.all(p["points"][:, 2] == p["elevation"])
    # fitted
    r = qget(b + "/section-row.dxf", {**q, "spacing_mm": "6", "first_mm": "-12", "last_mm": "600", "fitted": "true"})
    assert r.status_code == 200, r.text
    fits = fit_row(row)
    assert r.content.decode("ascii") == dxf_row_text(row, fitted=fits)
    cdf = r.headers["content-disposition"]
    assert cdf != cd and cdf.rstrip('"').endswith("-fitted.dxf")
    d = read_entities(r.content.decode("ascii"))
    cut_z = sorted({float(p["elevation"]) for p in d["polylines"] if p["layer"] == cad_dxf.LAYER_CUT})
    assert cut_z == zs
    n_fit = sum(fs.counts["line"] + fs.counts["arc"] + fs.counts["circle"] for fs in fits)
    assert len([x for x in d["lines"] + d["arcs"] + d["circles"] if x["layer"] == cad_dxf.LAYER_FITTED]) == n_fit


def test_the_rows_refusals(kept, monkeypatch):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    c = centre(kept)
    body = {"kind": "point_normal", "point": c.tolist(), "normal": [0.0, 0.0, 1.0]}
    err(post(b + "/section-row", body), 422, "spacing")
    for sp in (0, -2):
        r = err(post(b + "/section-row", {**body, "spacing_mm": sp}), 422, "spacing")
        assert "more than 0 mm" in r["detail"]
    r = err(post(b + "/section-row", {**body, "spacing_mm": 1, "first_mm": 5, "last_mm": -5}), 422, "before the first")
    assert "5 mm" in r["detail"]
    r = err(post(b + "/section-row", {**body, "spacing_mm": 0.01, "first_mm": -10, "last_mm": 10}), 422, "too many")
    assert "500" in r["detail"]
    far = {"kind": "point_normal", "point": (c + [0, 0, 5000]).tolist(), "normal": [0.0, 0.0, 1.0]}
    err(post(b + "/section-row", {**far, "spacing_mm": 10000}), 422, "crosses the part")
    err(post(b + "/section-row", {**body, "spacing_mm": 5, "fitted": True, "tolerance_mm": 20}), 422, "tolerance")
    err(post(b + "/section-row", {**body, "spacing_mm": 5, "tolerance_mm": 0.2}), 422, "lines and arcs")
    err(post(b + "/section-row", {"kind": "fit", "fit": "f-pin", "spacing_mm": 5}), 422, "plane")
    err(post(b + "/section-row", {"kind": "fit", "fit": "f-nope", "spacing_mm": 5}), 404, "no longer in the scan")
    err(post(b + "/section-row", {"kind": "sideways", "spacing_mm": 5}), 422, "way of choosing the plane")
    q = {"kind": "point_normal", "point": ",".join(map(repr, c.tolist())), "normal": "0,0,1"}
    err(qget(b + "/section-row.dxf", q), 422, "spacing")
    err(qget(b + "/section-row.dxf", {**q, "spacing_mm": "wide"}), 422, "spacing")
    err(qget(b + "/section-row.dxf", {**q, "spacing_mm": "5", "first_mm": "x"}), 422, "first")
    err(qget(b + "/section-row.dxf", {**q, "spacing_mm": "5", "fitted": "maybe"}), 422, "lines and arcs")
    # too many points to fit in one go: refused in words, the plain row still answers
    monkeypatch.setattr(server_sections, "MAX_ROW_FIT_POINTS", 10)
    r = err(post(b + "/section-row", {**body, "spacing_mm": 4, "fitted": True}), 422, "too many points")
    assert "spacing" in r["hint"].lower()
    err(qget(b + "/section-row.dxf", {**q, "spacing_mm": "4", "fitted": "true"}), 422, "too many points")
    assert post(b + "/section-row", {**body, "spacing_mm": 4}).status_code == 200
    assert qget(b + "/section-row.dxf", {**q, "spacing_mm": "4"}).status_code == 200


# --------------------------------------------------------------------------- after an edit (last: it changes the mesh)
def test_a_kept_section_opened_with_the_fit_after_an_edit_says_the_mesh_changed(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    plane = upright(kept)
    k = post(b + "/sections", {"kind": "fit", "fit": "f-cut"}).json()
    v0, before = engine_cut(kept, plane)
    _, V, F, _, _ = arrays(kept)
    C = np.asarray(V, dtype=np.float64)[F].mean(axis=1)
    near = np.abs(plane.distance(C)) < 4.0
    cutaway = np.flatnonzero(near & (C[:, 1] < np.median(C[near, 1])))
    run_job(kept, post(b + "/process/edits", {"op": "delete_faces", "params": {"faces": faces_b64(cutaway)},
                                              "version": v0}), "mesh_edit")
    v1, after = engine_cut(kept, plane)
    assert v1 > v0 and after.n_points != before.n_points
    a = qget(f"{b}/sections/{k['id']}", {"fitted": "true"}).json()
    assert a["mesh_version"] == v1 and a["kept"]["mesh_changed"] is True
    assert len(a["warnings"]) == 1 and "changed" in a["warnings"][0]
    assert a["fitted"]["lines"] == plain(fit_section(after).to_dict())["lines"]
    r = qget(f"{b}/sections/{k['id']}/section.dxf", {"fitted": "true"})
    assert r.content.decode("ascii") == dxf_text(after, fitted=fit_section(after))
    assert int(r.headers["x-ohs-mesh-version"]) == v1


# --------------------------------------------------------------------------- review round 2
def test_extreme_row_numbers_are_refused_in_words(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    c = centre(kept)
    body = {"kind": "point_normal", "point": c.tolist(), "normal": [0.0, 0.0, 1.0]}
    q = {"kind": "point_normal", "point": ",".join(map(repr, c.tolist())), "normal": "0,0,1"}
    for kw in ({"spacing_mm": 1e-320}, {"spacing_mm": 1, "first_mm": -1e308, "last_mm": 1e308}):
        r = err(post(b + "/section-row", {**body, **kw}), 422, "too many")
        assert "500" in r["detail"]
        err(qget(b + "/section-row.dxf", {**q, **{k: repr(v) for k, v in kw.items()}}), 422, "too many")


def test_the_row_points_ceilings(kept, monkeypatch):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    c = centre(kept)
    body = {"kind": "point_normal", "point": c.tolist(), "normal": [0.0, 0.0, 1.0], "spacing_mm": 4}
    q = {"kind": "point_normal", "point": ",".join(map(repr, c.tolist())), "normal": "0,0,1", "spacing_mm": "4"}
    assert server_sections.MAX_ROW_POINTS == 500_000 and server_sections.MAX_ROW_FIT_POINTS == 100_000
    monkeypatch.setattr(server_sections, "MAX_ROW_POINTS", 10)
    r = err(post(b + "/section-row", body), 422, "too many points")
    assert "spacing" in r["hint"].lower() and "flat face" in r["hint"].lower()
    err(qget(b + "/section-row.dxf", q), 422, "too many points")
    monkeypatch.setattr(server_sections, "MAX_ROW_POINTS", 500_000)
    assert post(b + "/section-row", body).status_code == 200
    monkeypatch.setattr(server_sections, "MAX_ROW_FIT_POINTS", 10)
    r = err(post(b + "/section-row", {**body, "fitted": True}), 422, "too many points")
    assert "lines and arcs" in r["detail"] and "without lines and arcs" in r["hint"]
    err(qget(b + "/section-row.dxf", {**q, "fitted": "true"}), 422, "too many points")


def test_a_fitted_cut_has_a_points_ceiling(kept, monkeypatch):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    body = {"kind": "fit", "fit": "f-cut"}
    k = post(b + "/sections", body).json()
    assert server_sections.MAX_CUT_FIT_POINTS == 50_000
    assert post(b + "/section", {**body, "fitted": True}).status_code == 200
    monkeypatch.setattr(server_sections, "MAX_CUT_FIT_POINTS", 10)
    r = err(post(b + "/section", {**body, "fitted": True}), 422, "too many points")
    assert "move" in r["hint"].lower() and "without lines and arcs" in r["hint"]
    err(post(b + "/section", {**body, "fitted": True, "compact": True}), 422, "too many points")
    for name in ("section.dxf", "section.svg"):
        err(qget(b + "/section/" + name, {**body, "fitted": "true"}), 422, "too many points")
        err(qget(f"{b}/sections/{k['id']}/{name}", {"fitted": "true"}), 422, "too many points")
        assert qget(b + "/section/" + name, body).status_code == 200  # the plain cut and files stay
    err(qget(f"{b}/sections/{k['id']}", {"fitted": "true"}), 422, "too many points")
    assert post(b + "/section", body).status_code == 200
    assert get(f"{b}/sections/{k['id']}").status_code == 200


def test_a_boolean_is_no_tolerance(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    body = {"kind": "fit", "fit": "f-cut"}
    k = post(b + "/sections", body).json()
    for t in (True, False):
        err(post(b + "/section", {**body, "fitted": True, "tolerance_mm": t}), 422, "tolerance")
        err(post(b + "/section-row", {**body, "spacing_mm": 5, "fitted": True, "tolerance_mm": t}), 422, "tolerance")
    for t in ("true", "false"):
        err(qget(b + "/section/section.dxf", {**body, "fitted": "true", "tolerance_mm": t}), 422, "tolerance")
        err(qget(f"{b}/sections/{k['id']}", {"fitted": "true", "tolerance_mm": t}), 422, "tolerance")
        err(qget(f"{b}/sections/{k['id']}/section.svg", {"fitted": "true", "tolerance_mm": t}), 422, "tolerance")


def test_empty_query_values_are_absent(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    body = {"kind": "fit", "fit": "f-cut"}
    k = post(b + "/sections", body).json()
    empty = {"fitted": "", "tolerance_mm": ""}
    r0, r1 = get(f"{b}/sections/{k['id']}"), qget(f"{b}/sections/{k['id']}", empty)
    assert r1.status_code == 200, r1.text
    assert r0.content == r1.content
    r = qget(f"{b}/sections/{k['id']}", {"fitted": "true", "tolerance_mm": ""})
    assert r.status_code == 200 and r.json()["fitted"]["tolerance_asked_mm"] is None
    for url in (f"{b}/sections/{k['id']}/section.dxf", b + "/section/section.dxf"):
        extra = body if "/section/" in url else {}
        assert qget(url, {**extra, **empty}).content == qget(url, extra).content


def test_row_names_hold_the_range(kept):  # noqa: F811 (the fixture imported above)
    b = base_url(kept)
    c = centre(kept)
    body = {"kind": "point_normal", "point": c.tolist(), "normal": [0.0, 0.0, 1.0], "spacing_mm": 4}
    a = post(b + "/section-row", {**body, "first_mm": -8, "last_mm": 8}).json()
    z = post(b + "/section-row", {**body, "first_mm": 0, "last_mm": 12}).json()
    w = post(b + "/section-row", body).json()
    names = {a["filenames"]["dxf"], z["filenames"]["dxf"], w["filenames"]["dxf"]}
    assert len(names) == 3
    assert a["filenames"]["dxf"].endswith("-row-4mm-from-minus8-to-8mm.dxf"), a["filenames"]
    assert z["filenames"]["dxf"].endswith("-row-4mm-from-0-to-12mm.dxf"), z["filenames"]
    q = {"kind": "point_normal", "point": ",".join(map(repr, c.tolist())), "normal": "0,0,1", "spacing_mm": "4",
         "first_mm": "-8", "last_mm": "8"}
    r = qget(b + "/section-row.dxf", q)
    assert r.headers["content-disposition"].rstrip('"').endswith(a["filenames"]["dxf"])
    r = qget(b + "/section-row.dxf", {**q, "fitted": "true"})
    assert r.headers["content-disposition"].rstrip('"').endswith("-row-4mm-from-minus8-to-8mm-fitted.dxf")
