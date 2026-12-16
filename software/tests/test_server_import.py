"""Importing a scan made by another scanner (ohs/server/importing.py; APP_API.md "Import a scan").

A PLY, OBJ or STL file sent as the raw request body becomes a processed scan of the project (``result/mesh.ply`` and
``mesh.stl``, a small ``report.json``, ``imported`` in its entry), in mm whatever unit the file was in. The owner's
standing rule: a part can be a fraction of a millimetre thick, so the cleaning welds only exactly equal vertices and
drops only faces without area: a 0.3 mm plate keeps both its faces. What needs a recording (Make mesh, the stages,
a merge) refuses an imported scan in plain words.
"""
from __future__ import annotations

import base64
import struct

import numpy as np
import pytest

pytest.importorskip("fastapi")
requests = pytest.importorskip("requests")

from ohs.app.config import Config  # noqa: E402
from ohs.server.app import create_app  # noqa: E402
from ohs.server.testing import ServerThread  # noqa: E402
from ohs.track.export import load_ply  # noqa: E402

T = 60


@pytest.fixture()
def env(tmp_path):
    cfg = Config()
    cfg.paths.calibration = str(tmp_path / "no-calibration.json")
    app = create_app(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                     data_dir=tmp_path / "data", config_path=tmp_path / "config.toml")
    with ServerThread(app) as srv:
        pid = requests.post(srv.url + "/api/projects", json={"name": "Imported parts"}, timeout=T).json()["id"]
        yield {"url": srv.url, "root": tmp_path / "projects", "studio": app.state.studio, "app": app, "pid": pid,
               "base": f"{srv.url}/api/projects/{pid}"}


# --------------------------------------------------------------------------- files
def _box(sx: float, sy: float, sz: float) -> tuple[np.ndarray, np.ndarray]:
    """A closed box (8 vertices, 12 triangles wound outwards) from the origin to (sx, sy, sz)."""
    V = np.array([[x, y, z] for z in (0, sz) for y in (0, sy) for x in (0, sx)], dtype=np.float64)
    F = np.array([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
                  [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]], dtype=np.int64)
    return V, F


def _stl(V, F) -> bytes:
    """Binary STL: each corner repeated per triangle, as every STL is."""
    out = [b"\0" * 80, struct.pack("<I", len(F))]
    for f in F:
        out.append(struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *V[i]) for i in f) + b"\0\0")
    return b"".join(out)


def _obj(V, F) -> bytes:
    lines = [f"v {x:.9g} {y:.9g} {z:.9g}" for x, y, z in V] + [f"f {a + 1} {b + 1} {c + 1}" for a, b, c in F]
    return ("\n".join(lines) + "\n").encode("ascii")


def _ply(V, F=None, colors=None) -> bytes:
    head = ["ply", "format ascii 1.0", f"element vertex {len(V)}", "property float x", "property float y",
            "property float z"]
    if colors is not None:
        head += ["property uchar red", "property uchar green", "property uchar blue"]
    if F is not None:
        head += [f"element face {len(F)}", "property list uchar int vertex_indices"]
    rows = [" ".join(f"{v:.9g}" for v in p) + ("" if colors is None else " " + " ".join(str(int(c)) for c in colors[i]))
            for i, p in enumerate(V)]
    if F is not None:
        rows += [f"3 {a} {b} {c}" for a, b, c in F]
    return ("\n".join(head + ["end_header"] + rows) + "\n").encode("ascii")


def _import(env, data: bytes, name: str, unit: str | None = None):
    params = {"name": name, **({"unit": unit} if unit else {})}
    return requests.post(env["base"] + "/scans/import", params=params, data=data,
                         headers={"Content-Type": "application/octet-stream"}, timeout=T)


def _ok(r) -> dict:
    assert r.status_code == 200, r.text
    return r.json()


def _plain(r, status: int, *words: str) -> dict:
    assert r.status_code == status, r.text
    body = r.json()
    for k in ("detail", "hint"):
        assert body.get(k) and body[k][0].isupper() and body[k].rstrip("\"”").endswith((".", "?", "!")), body
        assert "/api" not in body[k] and "Traceback" not in body[k], body
    for w in words:
        assert w in body["detail"] + " " + body["hint"], body
    return body


def _until(get, ok, seconds: float = 30.0):
    import time

    end = time.monotonic() + seconds
    while not ok(v := get()):
        assert time.monotonic() < end, v
        time.sleep(0.05)
    return v


def _mesh(env, scan) -> dict:
    return load_ply(env["root"] / env["pid"] / "scans" / scan["id"] / "result" / "mesh.ply")


# --------------------------------------------------------------------------- the three formats
def test_an_stl_becomes_a_processed_scan(env):
    V, F = _box(40.0, 30.0, 20.0)
    scan = _ok(_import(env, _stl(V, F), "C:\\Users\\x\\Bracket.stl"))
    assert scan["name"] == "Bracket" and scan["status"] == "processed" and scan["has_recording"] is False
    imp = scan["imported"]
    text = imp.pop("size_text")
    assert imp == {"file": "Bracket.stl", "format": "stl", "unit": "mm", "unit_assumed": True, "points_only": False,
                   "size_mm": [40.0, 30.0, 20.0], "n_vertices": 8, "n_faces": 12}
    assert text.startswith("The part is 40 × 30 × 20 mm") and "read as millimetres" in text
    assert scan["result"]["report"]["warnings"] == [text]  # the size is always said, also when nothing is odd
    assert scan["result"]["mesh_url"].endswith("/files/mesh.ply") and scan["result"]["laser_points_url"] is None
    assert scan["result"]["report"]["source"] == "Imported from Bracket.stl"
    res = env["root"] / env["pid"] / "scans" / scan["id"] / "result"
    assert {p.name for p in res.iterdir()} >= {"mesh.ply", "mesh.stl", "report.json"}
    assert not (res.parent / "recording").exists()
    assert not (env["root"] / env["pid"] / ".import").exists()  # the work folder went
    m = _mesh(env, scan)
    assert len(m["vertices"]) == 8 and len(m["faces"]) == 12
    assert np.allclose(m["vertices"].max(axis=0) - m["vertices"].min(axis=0), [40, 30, 20])
    # served as a scan's files, and the project lists it
    for f in ("mesh.ply", "mesh.stl", "report.json"):
        assert requests.get(f"{env['base']}/scans/{scan['id']}/files/{f}", timeout=T).status_code == 200
    listed = requests.get(env["base"], timeout=T).json()["scans"]
    assert [s["imported"]["file"] for s in listed] == ["Bracket.stl"]
    # a second import of the same file takes the next free name
    assert _ok(_import(env, _stl(V, F), "Bracket.stl"))["name"] == "Bracket (2)"


def test_an_obj_and_a_ply_with_colours(env):
    V, F = _box(10.0, 10.0, 10.0)
    obj = _ok(_import(env, _obj(V, F), "part.obj"))
    assert obj["imported"]["format"] == "obj" and obj["imported"]["n_faces"] == 12
    # a PLY that repeats each corner per face (most exports) is welded where the numbers are equal, and keeps colours
    Vr = V[F.reshape(-1)]
    Fr = np.arange(len(Vr)).reshape(-1, 3)
    colors = np.tile(np.array([[200, 30, 10]]), (len(Vr), 1))
    ply = _ok(_import(env, _ply(Vr, Fr, colors), "coloured.ply"))
    assert ply["imported"]["n_vertices"] == 8 and ply["imported"]["n_faces"] == 12
    m = _mesh(env, ply)
    assert m["colors"] is not None and np.all(m["colors"] == [200, 30, 10])


def test_the_processing_studio_and_edits_take_an_imported_scan(env):
    V, F = _box(40.0, 30.0, 20.0)
    scan = _ok(_import(env, _stl(V, F), "block.stl"))
    state = requests.get(f"{env['base']}/scans/{scan['id']}/process", timeout=T)
    assert state.status_code == 200, state.text
    st = state.json()
    assert st["base"]["triangles"] == 12 and st["stages"]["track"]["summary"] == "Imported from a file"
    # an edit: a hole cut by hand, then undone
    url = f"{env['base']}/scans/{scan['id']}/process"
    r = requests.post(f"{url}/edits", json={"op": "delete_faces", "params": {"faces": base64.b64encode(np.array([0, 1], "<u4").tobytes()).decode()}}, timeout=T)
    assert r.status_code in (200, 202), r.text
    assert _until(lambda: requests.get(url, timeout=T).json(), lambda s: len(s["edits"]) == 1)["edits"]
    assert len(_mesh(env, scan)["faces"]) == 10
    r = requests.post(f"{url}/undo", json={}, timeout=T)
    assert r.status_code == 200, r.text
    assert len(_mesh(env, scan)["faces"]) == 12
    # it was made with no preset, and is not "made before presets"
    note = requests.get(f"{env['base']}/scans/{scan['id']}/preset", timeout=T).json()["note"]
    assert "imported from a file" in note and "before presets" not in note


# --------------------------------------------------------------------------- units
def test_units_are_converted_to_mm(env):
    V, F = _box(0.04, 0.03, 0.02)  # metres
    body = _plain(_import(env, _stl(V, F), "in-metres.stl"), 422, "does not say its unit", "0.04 mm if they are millimetres",
                  "40 mm if they are metres", "Choose the unit")  # not guessed: asked
    assert body["choose_unit"] is True
    big = _box(2500.0, 30.0, 20.0)  # 2.5 m if mm: asked too
    assert _plain(_import(env, _stl(*big), "long.stl"), 422, "2,500 mm if they are millimetres")["choose_unit"] is True
    assert _ok(_import(env, _stl(*big), "long.stl", unit="mm"))["imported"]["size_mm"][0] == 2500.0
    auto = _ok(_import(env, _stl(V, F), "in-metres.stl", unit="m"))
    assert auto["imported"]["unit"] == "m" and auto["imported"]["unit_assumed"] is False
    m = _mesh(env, auto)
    assert np.allclose(m["vertices"].max(axis=0) - m["vertices"].min(axis=0), [40, 30, 20], atol=1e-3)
    assert any("metres" in w for w in auto["result"]["report"]["warnings"])  # the user is told
    V2, F2 = _box(2.0, 1.0, 0.5)
    inch = _ok(_import(env, _stl(V2, F2), "in-inches.stl", unit="in"))
    assert inch["imported"]["unit"] == "in" and inch["imported"]["unit_assumed"] is False
    m = _mesh(env, inch)
    assert np.allclose(m["vertices"].max(axis=0) - m["vertices"].min(axis=0), [50.8, 25.4, 12.7], atol=1e-3)
    cm = _ok(_import(env, _stl(V2, F2), "in-cm.stl", unit="cm"))
    m = _mesh(env, cm)
    assert np.allclose(m["vertices"].max(axis=0) - m["vertices"].min(axis=0), [20, 10, 5], atol=1e-3)
    mm = _ok(_import(env, _stl(V, F), "taken-as-mm.stl", unit="mm"))  # as asked, even if small
    assert mm["imported"]["unit"] == "mm" and mm["imported"]["unit_assumed"] is False
    _plain(_import(env, _stl(V, F), "x.stl", unit="furlong"), 422, "unit")


# --------------------------------------------------------------------------- thin parts (the owner's standing rule)
def test_a_thin_plate_keeps_both_faces(env):
    """A 0.3 mm thick plate, 50 x 30 mm: both its faces and its 0.3 mm edges stay, in mm and in metres."""
    for data, name, unit in ((_stl(*_box(50.0, 30.0, 0.3)), "plate.stl", None),
                             (_stl(*_box(0.05, 0.03, 0.0003)), "plate-m.stl", "m"),
                             (_ply(*_box(50.0, 30.0, 0.3)), "plate.ply", "mm")):
        scan = _ok(_import(env, data, name, unit))
        assert scan["imported"]["n_vertices"] == 8 and scan["imported"]["n_faces"] == 12, scan["imported"]
        m = _mesh(env, scan)
        z = np.unique(np.round(m["vertices"][:, 2], 4))
        assert np.allclose(z, [0.0, 0.3], atol=1e-4), z
        # every face kept its area: the two big faces (2 x 750 mm² each side) and the thin edges
        a, b, c = (m["vertices"][m["faces"][:, k]] for k in range(3))
        area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
        assert np.isclose(area.sum(), 2 * 50 * 30 + 2 * 0.3 * (50 + 30), rtol=1e-3)


def test_a_thin_sheet_with_a_tiny_gap_is_not_welded(env):
    """Two parallel sheets 0.05 mm apart (each a single quad, open): no vertex of one is joined to the other."""
    V = np.array([[0, 0, 0], [20, 0, 0], [20, 20, 0], [0, 20, 0],
                  [0, 0, 0.05], [20, 0, 0.05], [20, 20, 0.05], [0, 20, 0.05]], dtype=np.float64)
    F = np.array([[0, 1, 2], [0, 2, 3], [4, 6, 5], [4, 7, 6]])
    scan = _ok(_import(env, _obj(V, F), "two-sheets.obj"))
    assert scan["imported"]["n_vertices"] == 8 and scan["imported"]["n_faces"] == 4


def test_small_real_faces_stay_beside_a_far_point(env):
    """No area limit that grows with the part: a 0.001 mm box (5e-7 mm² a face) beside a face 1.9 m away stays
    whole. A limit of 1e-12 of the span squared, 3.6e-6 mm² here, took it away."""
    V, F = _box(0.001, 0.001, 0.001)
    far = np.array([[1900.0, 0, 0], [1900.0, 10, 0], [1890.0, 0, 0]])
    scan = _ok(_import(env, _obj(np.vstack([V, far]), np.vstack([F, [[8, 9, 10]]])), "detail.obj"))
    assert scan["imported"]["n_faces"] == 13 and len(scan["result"]["report"]["warnings"]) == 1


def test_what_is_left_out_is_counted_by_its_reason(env):
    V, F = _box(40.0, 30.0, 20.0)
    V = np.vstack([V, [[5.0, 5.0, 5.0]]])  # a point of no face
    F = np.vstack([F, [[0, 0, 1]], [[0, 1, 99]], [[0, 1, 98]]])  # a line; two with a corner not in the file
    colors = np.tile(np.array([[200, 30, 10]]), (len(V), 1))
    said = _ok(_import(env, _ply(V, F, colors), "odd.ply"))["result"]["report"]["warnings"]
    assert any("3 of the file's 15 faces were left out: 1 had no area (a line or a point), 2 pointed to points not in "
               "the file." in w for w in said), said
    assert any("1 points that belong to no face" in w for w in said), said
    obj = b"".join(b"v %g %g %g 0.5 0.5 0.5\n" % tuple(p) for p in V[:8]) + b"".join(
        b"f %d %d %d\n" % tuple(f + 1) for f in F[:12])
    assert any("colours were not kept" in w for w in _ok(_import(env, obj, "c.obj"))["result"]["report"]["warnings"])


# --------------------------------------------------------------------------- a failure half way leaves nothing
@pytest.mark.parametrize("where", ["move", "save", "report"])
def test_a_failure_half_way_leaves_no_scan(env, monkeypatch, where):
    """A full disk at any step: plain words, no entry, no folder, also after the next start's check."""
    import errno

    from ohs.server import importing, projects

    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    store = env["studio"].projects
    data = _stl(*_box(40.0, 30.0, 20.0))
    with monkeypatch.context() as m:
        if where == "move":
            m.setattr(projects.shutil, "move", full)
        elif where == "save":
            m.setattr(store, "_save", full)
        else:
            m.setattr(importing.ImportManager, "_make", full)
        _plain(_import(env, data, "a.stl"), 507, "nothing was imported", "disk is full", "Free some space")
    store.recover_stale()
    assert requests.get(env["base"], timeout=T).json()["scans"] == []
    folder = env["root"] / env["pid"]
    assert not (folder / ".import").exists()
    assert not (folder / "scans").exists() or not list((folder / "scans").iterdir())
    assert _ok(_import(env, data, "a.stl"))["name"] == "a"  # and the next one works, under its own name


def test_work_folders_of_a_crash_are_removed_at_the_next_start(env):
    import os
    import time

    from ohs.server.importing import ImportManager

    old, new = (env["root"] / env["pid"] / ".import" / n for n in ("old", "new"))
    for d in (old, new):
        (d / "result").mkdir(parents=True)
    t = time.time() - 7200
    os.utime(old, (t, t))
    ImportManager(env["studio"])
    assert not old.exists() and new.exists()  # one in use now stays


# --------------------------------------------------------------------------- the report document
def test_the_report_says_imported_and_its_limits(env):
    scan = _ok(_import(env, _stl(*_box(40.0, 30.0, 20.0)), "Bracket.stl"))
    url = f"{env['base']}/scans/{scan['id']}"
    r = requests.post(f"{url}/report/report.html", json={}, timeout=T)
    assert r.status_code == 200, r.text
    for w in ("Imported from", "Bracket.stl", "40 × 30 × 20 mm", "read as millimetres"):
        assert w in r.text, w
    from ohs.report import html

    page = html._made({}, None, {**scan["imported"], "points_only": True, "n_points": 4000, "cell_mm": 0.17})
    assert "walls thinner than about 0.34 mm may be closed" in page


# --------------------------------------------------------------------------- a point cloud
def test_a_point_cloud_is_meshed(env):
    pytest.importorskip("open3d")
    rng = np.random.default_rng(0)
    P = rng.normal(size=(4000, 3))
    P = 20.0 * P / np.linalg.norm(P, axis=1, keepdims=True)  # a sphere 40 mm across
    scan = _ok(_import(env, _ply(P), "cloud.ply"))
    imp = scan["imported"]
    assert imp["points_only"] is True and imp["n_points"] == 4000 and imp["n_faces"] > 1000
    m = _mesh(env, scan)
    r = np.linalg.norm(m["vertices"], axis=1)
    assert abs(np.median(r) - 20.0) < 1.0
    said = " ".join(scan["result"]["report"]["warnings"])
    assert "only points" in said and f"{2 * imp['cell_mm']:.2g} mm may have come out closed" in said


def test_a_point_cloud_over_the_limit_is_refused_not_thinned(env, monkeypatch):
    from ohs.server import importing

    monkeypatch.setattr(importing, "POINTS_MAX", {False: 1000, True: 2000})
    P = np.random.default_rng(0).normal(size=(1500, 3)) * 20
    _plain(_import(env, _ply(P), "cloud.ply"), 422, "1,500 of them", "more than the 1,000", "as a mesh")
    assert requests.get(env["base"], timeout=T).json()["scans"] == []


def test_too_few_points_are_refused(env):
    _plain(_import(env, _ply(np.random.default_rng(1).normal(size=(5, 3)) * 10), "few.ply"), 422, "too few")


# --------------------------------------------------------------------------- refusals
def test_refusals_say_why(env):
    V, F = _box(10.0, 10.0, 10.0)
    _plain(_import(env, _stl(V, F), "part.step"), 422, "PLY, OBJ or STL")
    _plain(_import(env, _stl(V, F), "noextension"), 422, "PLY, OBJ or STL")
    _plain(_import(env, b"", "empty.stl"), 422, "empty")
    _plain(_import(env, b"ply\nformat nonsense 1.0\nend_header\n", "broken.ply"), 422, "could not be read")
    _plain(_import(env, b"solid x\nendsolid x\n", "nothing.stl"), 422, "nothing to import")
    flat = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], dtype=np.float64)  # a triangle that is a line
    _plain(_import(env, _obj(flat, np.array([[0, 1, 2]])), "line.obj"), 422, "no usable faces")
    _plain(_import(env, _stl(*_box(1e-7, 1e-7, 1e-7)), "speck.stl"), 422, "far too small")
    assert requests.get(env["base"], timeout=T).json()["scans"] == []  # nothing was added by any of these
    r = requests.post(f"{env['url']}/api/projects/nope-0000/scans/import", params={"name": "a.stl"}, data=_stl(V, F),
                      timeout=T)
    assert r.status_code == 404


def test_a_file_over_the_limit_is_refused(env):
    from ohs.server.importing import MAX_BYTES
    from ohs.server.reference import MAX_BYTES as CAD_MAX

    assert MAX_BYTES == CAD_MAX == 100 * 2**20  # the same limit as a CAD model's
    env["app"].state.imports.max_bytes = 1000  # a smaller one for the test
    V, F = _box(10.0, 10.0, 10.0)
    data = _stl(np.repeat(V[None], 4, axis=0).reshape(-1, 3), np.concatenate([F + 8 * k for k in range(4)]))
    assert len(data) > 1000
    _plain(_import(env, data, "big.stl"), 413, "larger than")
    assert requests.get(env["base"], timeout=T).json()["scans"] == []


# --------------------------------------------------------------------------- what needs a recording
def test_what_needs_a_recording_refuses_an_imported_scan(env):
    V, F = _box(40.0, 30.0, 20.0)
    a = _ok(_import(env, _stl(V, F), "a.stl"))
    b = _ok(_import(env, _stl(V + [5.0, 0, 0], F), "b.stl"))
    eye = np.eye(4).tolist()
    body = _plain(requests.post(env["base"] + "/merge", json={"target": a["id"], "source": b["id"], "T": eye}, timeout=T),
                  409, "imported from a file, it has no recording", "merge fuses")
    assert "“a”" in body["detail"] or "\"a\"" in body["detail"]
    _plain(requests.post(f"{env['base']}/scans/{a['id']}/process", json={}, timeout=T), 409,
           "imported from a file, it has no recording")
    for stage in ("track", "straighten", "fuse", "refine"):
        _plain(requests.post(f"{env['base']}/scans/{a['id']}/process/{stage}", json={}, timeout=T), 409,
               "imported from a file, it has no recording")
    plan = requests.get(f"{env['base']}/scans/{a['id']}/keep", params={"mode": "engineering"}, timeout=T).json()
    assert plan["ok"] is False and "imported from a file" in plan["refusal"]["detail"]
    # aligning works: it needs the meshes only
    r = requests.post(env["base"] + "/align", json={"target": a["id"], "source": b["id"], "same_setup": True}, timeout=T)
    assert r.status_code == 200, r.text
