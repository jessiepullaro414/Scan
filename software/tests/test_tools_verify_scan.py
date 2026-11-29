"""``tools/verify_scan.py`` end to end: a description (TOML and JSON) and scans written as the app writes
them (a point cloud ``.ply`` and a ``mesh.ply`` with sigma and filled faces), in a temporary folder.

* A ball bar seen in a point cloud: both balls' probing form and size, the sphere spacing with the
  carbon bar's expansion (its formula in the report), the coat counted.
* A plate with a reamed hole and a gauge block on a mesh: flatness, the hole's diameter from its
  edge, the step height; filled faces are not used.
* The report reads like ``VALIDATION.md`` (a section heading, the tables, the notes, the limits),
  the JSON holds the same numbers; a shape that is not found is listed and the exit status is 1;
  a description that cannot be used gives exit status 2 and a plain message.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

SOFTWARE = Path(__file__).resolve().parents[1]
if str(SOFTWARE) not in sys.path:
    sys.path.insert(0, str(SOFTWARE))

from ohs.track.export import save_mesh, save_points_ply  # noqa: E402
from test_inspect_verify import cap, plate_with_hole  # noqa: E402
from tools import verify_scan as T  # noqa: E402

COAT = 0.010
BAR = 250.12  # mm, centre to centre at 20 °C


def make_scans(folder: Path) -> None:
    rng = np.random.default_rng(0)
    r = 12.7 + COAT  # a 25.4 mm ball with its coat, read true
    a = cap(rng, [0.0, 0.0, 300.0], r, cap_deg=150, view=(0, 0, -1))
    b = cap(rng, [BAR + 0.08, 0.0, 300.0], r + 0.03, cap_deg=150, view=(0, 0, -1))  # read 0.06 large; bar +0.08
    tube = np.c_[rng.uniform(15, BAR - 15, 3000), rng.normal(0, 0.02, 3000) + 5.0 * np.cos(rng.uniform(0, 6.3, 3000)),
                 300.0 + 0.0 * np.ones(3000)]
    (folder / "P1" / "s1" / "result").mkdir(parents=True)
    save_points_ply(folder / "P1" / "s1" / "result" / "laser_points.ply", np.r_[a, b, tube])

    V, F = plate_with_hole(radius=3.0, half=15.0)
    V = V + [0.0, 0.0, 0.0]
    g = np.arange(0.0, 6.01, 0.5)
    X, Y = np.meshgrid(g, g)
    top = np.c_[X.ravel() + 20.0, Y.ravel() - 3.0, np.full(X.size, 10.02)]  # a 10 mm block read 0.02 high
    from scipy.spatial import Delaunay

    Ft = Delaunay(top[:, :2]).simplices + len(V)
    V2, F2 = np.r_[V, top], np.r_[F, Ft]
    filled = np.zeros(len(F2), bool)
    corner = np.flatnonzero((V2[F2].mean(axis=1)[:, :2] < -13.0).all(axis=1))
    filled[corner] = True  # a few filled faces in a corner of the plate: never used
    sigma = np.full(len(V2), 0.02)
    (folder / "P1" / "s2" / "result").mkdir(parents=True)
    save_mesh(folder / "P1" / "s2" / "result" / "mesh.ply", V2, F2, quality=sigma, filled=filled)


DESCRIPTION = f"""
title = "Synthetic home kit"
date = "2026-11-28"
scanner = "a test"
surface = "matt coat {COAT} mm"
temperature_c = 24.0
temperature_u_c = 0.5

[limits]
sphere_spacing = 0.5

[artefacts.ball_a]
kind = "sphere"
diameter_mm = 25.400
diameter_u_mm = 0.0025
form_mm = 0.0006
form_u_mm = 0.005
coat_mm = {COAT}
coat_u_mm = 0.002

[artefacts.ball_b]
kind = "sphere"
diameter_mm = 25.400
diameter_u_mm = 0.0025
coat_mm = {COAT}
coat_u_mm = 0.002

[artefacts.bar]
kind = "ball_bar"
ends = ["ball_a", "ball_b"]
length_mm = {BAR}
length_u_mm = 0.002
measured_at_c = 20.0
material = "aluminium"

[artefacts.plate]
kind = "flat"
flatness_mm = 0.005
flatness_u_mm = 0.005

[artefacts.block]
kind = "step"
height_mm = 10.000
height_u_mm = 0.001
material = "steel"

[artefacts.hole6]
kind = "hole"
diameter_mm = 6.000
diameter_u_mm = 0.005

[[scans]]
name = "position 1"
file = "P1/s1/result/laser_points.ply"
[scans.shapes]
ball_a = {{ seed = [0.0, 0.0, 287.0], radius_mm = 15.0 }}
ball_b = {{ seed = [{BAR + 0.08}, 0.0, 287.0], radius_mm = 15.0 }}

[[scans]]
name = "position 2"
file = "P1/s2/result/mesh.ply"
[scans.shapes]
plate = {{ seed = [-8.0, 8.0, 0.0], radius_mm = 5.0 }}
block = {{ top = {{ seed = [23.0, 0.0, 10.02], radius_mm = 2.5 }}, base = {{ seed = [-8.0, -8.0, 0.0], radius_mm = 5.0 }} }}
hole6 = {{ seed = [3.5, 0.0, 0.0], radius_mm = 5.0 }}
"""


@pytest.fixture
def kit(tmp_path):
    make_scans(tmp_path)
    p = tmp_path / "kit.toml"
    p.write_text(DESCRIPTION, encoding="utf-8")
    return p


def _by(out, q, artefact):
    return next(r for r in out["results"] if r["quantity"] == q and r["artefact"] == artefact)


def test_the_tool_end_to_end(kit, capsys):
    assert T.main([str(kit)]) == 0
    md = (kit.parent / "kit_report.md").read_text(encoding="utf-8")
    out = json.loads((kit.parent / "kit_report.json").read_text(encoding="utf-8"))
    assert out["failures"] == []
    # the ball bar
    sd = _by(out, "sphere_spacing", "bar")
    ex = sd["details"]["expansion"]
    assert ex["length_mm"] == pytest.approx(BAR * (1 + 23.1e-6 * 4.0)) and ex["alpha_per_k"] == pytest.approx(23.1e-6)
    assert abs(sd["difference_mm"] - (0.08 - BAR * 23.1e-6 * 4.0)) < sd["u_mm"]
    assert sd["resolved"] and sd["conformity"] == "passes"
    size_a, size_b = _by(out, "probing_size", "ball_a"), _by(out, "probing_size", "ball_b")
    assert size_a["reference_mm"] == pytest.approx(25.42)
    assert abs(size_a["difference_mm"]) < size_a["u_mm"] and abs(size_b["difference_mm"] - 0.06) < size_b["u_mm"]
    form = _by(out, "probing_form", "ball_a")
    assert 0.06 < form["measured_mm"] < 0.2 and form["details"]["band"] == "all"
    assert not any("set aside" in n for n in form["notes"])  # the tube is not within the balls' regions here
    # the plate, the block and the hole
    fl = _by(out, "flatness", "plate")
    assert fl["measured_mm"] < 1e-6 and fl["resolved"] is False  # an exact plate: nothing the reference can resolve
    st = _by(out, "step_height", "block")
    assert abs(st["difference_mm"] - (0.02 - 10.0 * 11.5e-6 * 4.0)) < 1e-6 and st["resolved"]
    ho = _by(out, "diameter", "hole6")
    assert abs(ho["difference_mm"]) < 0.02
    assert not any("filled" in n for n in ho["notes"])
    # the write-up
    assert md.startswith("## Synthetic home kit (verification of the scanner, 2026-11-28)")
    for words in ("| quantity | artefact | position |", "Over the positions", "L = L0 (1 + α (T − T0))",
                  "not a claim of conformance", "Limits:", "within ±", "Temperature 24.0 °C"):
        assert words in md, words
    assert "Synthetic home kit" in capsys.readouterr().out
    assert {s["quantity"] for s in out["summaries"]} == {"probing_form", "probing_size", "sphere_spacing", "flatness",
                                                          "step_height", "diameter"}


def test_json_description_and_a_shape_not_found(kit, tmp_path):
    import tomllib

    doc = tomllib.loads(kit.read_text(encoding="utf-8"))
    doc["scans"][0]["shapes"]["ball_b"]["seed"] = [600.0, 0.0, 0.0]  # nothing there
    p = tmp_path / "kit2.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert T.main([str(p), "--out", str(tmp_path / "out"), "--name", "r", "--quiet"]) == 1
    out = json.loads((tmp_path / "out" / "r.json").read_text(encoding="utf-8"))
    why = {(f["artefact"], f["position"]): f["why"] for f in out["failures"]}
    assert "measured points within" in why[("ball_b", "position 1")]
    assert "both ends" in why[("bar", "position 1")]
    assert "**Not measured:** ball_b, position 1" in (tmp_path / "out" / "r.md").read_text(encoding="utf-8")
    assert any(r["artefact"] == "plate" for r in out["results"])  # the rest is measured


@pytest.mark.parametrize("text, message", [
    ("title = 'x'", "no [artefacts]"),
    ("[artefacts.a]\nkind = 'cube'\n[[scans]]\nfile = 'x.ply'", "kind must be one of"),
    ("[artefacts.a]\nkind = 'ball_bar'\nends = ['a']\n[[scans]]\nfile = 'x.ply'", "ends must name two"),
    ("not toml = = 1", "not valid TOML"),
])
def test_a_description_that_cannot_be_used(tmp_path, capsys, text, message):
    p = tmp_path / "bad.toml"
    p.write_text(text, encoding="utf-8")
    assert T.main([str(p)]) == 2
    assert message in capsys.readouterr().err


def test_the_docstring_example_is_valid_toml():
    import tomllib

    doc = T.__doc__
    start = doc.index("**A complete example**")
    block = doc[start:].split("::\n\n", 1)[1].split("\n\nWhat each kind gives", 1)[0]
    d = tomllib.loads("\n".join(line[4:] for line in block.splitlines()))
    assert set(d["artefacts"]) == {"ball_a", "ball_b", "bar", "plate", "block", "hole6"}
    assert len(d["scans"]) == 2 and math.isclose(d["temperature_c"], 21.5)


def test_filled_faces_of_a_result_mesh_are_never_used(tmp_path):
    from ohs.inspect.verify import fit_shape, load_scan

    make_scans(tmp_path)
    sc = load_scan(tmp_path / "P1" / "s2" / "result" / "mesh.ply")
    s = fit_shape(sc, "plane", [-13.5, -13.5, 0.0], 3.0)
    assert s.set_aside.get("not measured", 0) > 0 and any("not measured" in n for n in s.notes)
    assert s.n_used + s.set_aside["not measured"] == len(sc.tree().query_ball_point([-13.5, -13.5, 0.0], 3.0))
