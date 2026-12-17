"""Remove loose bits keeps what the laser lines measured (ENGINE_PLAN X24, ``keep_measured``).

The Default recipe removes loose pieces smaller than 5 mm or under 1 % of the mesh. The share rule took loose pieces
of real surface however large, also those the laser lines measured: a thin part standing apart went without a word.
With ``keep_measured`` (on in every built-in recipe) a piece the laser lines measured (``laser_points.ply`` beside the
base: 20 points or more lie within 1 mm of it, and they are at least half of those within 5 mm whose nearest surface
it is) is spared the share rule only; the size rule and ``min_triangles`` still apply, ``keep_largest_only`` ignores
it. Without the parameter, and without usable laser points, everything is as before.

The scene: a sheet 80 x 80 mm (12,800 triangles, with a 20 x 20 mm hole), a thin plate 0.5 mm thick standing apart
(12 triangles, under 1 % of the mesh), a ghost sheet 3 mm above the hole (where the lines measured the surface the
mesh lacks) and a small box 2 mm across.
"""
from __future__ import annotations

import numpy as np
import pytest

from ohs.mesh import clean
from ohs.mesh.clean import measured_pieces, piece_sizes, read_laser_points, remove_floaters
from ohs.server.protocol import ApiError
from ohs.server.processing import BUILTIN_RECIPES, ProcessManager, kept_measured, normalize_op
from ohs.track.export import save_points_ply

DEFAULT = {"min_size_mm": 5.0, "min_fraction": 0.01}
PLATE = (np.array([100.0, 0.0, 0.0]), np.array([120.0, 0.5, 10.0]))  # 0.5 mm thick, 20 x 10 mm, standing apart
SMALL = (np.array([150.0, 0.0, 0.0]), np.array([152.0, 2.0, 1.0]))  # 3 mm across


def _box(lo: np.ndarray, hi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    c = np.array([[i, j, k] for i in (0, 1) for j in (0, 1) for k in (0, 1)], dtype=float)
    V = lo + c * (hi - lo)
    F = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1],
                  [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    return V, F


def _sheet(x0: float, y0: float, w: float, h: float, step: float, z: float = 0.0,
           hole: tuple[float, float, float, float] | None = None) -> tuple[np.ndarray, np.ndarray]:
    nx, ny = round(w / step), round(h / step)
    xs, ys = np.meshgrid(x0 + step * np.arange(nx + 1), y0 + step * np.arange(ny + 1), indexing="ij")
    V = np.column_stack([xs.ravel(), ys.ravel(), np.full(xs.size, z)])
    i, j = np.meshgrid(np.arange(nx), np.arange(ny), indexing="ij")
    a = (i * (ny + 1) + j).ravel()
    F = np.vstack([np.column_stack([a, a + ny + 1, a + ny + 2]), np.column_stack([a, a + ny + 2, a + 1])])
    if hole is not None:
        c = V[F].mean(axis=1)
        F = F[~((c[:, 0] > hole[0]) & (c[:, 0] < hole[1]) & (c[:, 1] > hole[2]) & (c[:, 1] < hole[3]))]
    return V, F


def _join(parts: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    V, F, off = [], [], 0
    for v, f in parts:
        V.append(v)
        F.append(np.asarray(f) + off)
        off += len(v)
    return np.vstack(V), np.vstack(F).astype(np.int64)


def scene(ghost: bool = True) -> tuple[np.ndarray, np.ndarray]:
    parts = [_sheet(0, 0, 80, 80, 1.0, hole=(30, 50, 30, 50)), _box(*PLATE), _box(*SMALL)]
    if ghost:
        parts.append(_sheet(35, 35, 10, 10, 10.0, z=3.0))
    return _join(parts)


def on_plate(n: int, seed: int = 0, off_mm: float = 0.0) -> np.ndarray:
    """``n`` laser points on the plate's face (y = 0.5), or ``off_mm`` out from it (where nothing else is near)."""
    rng = np.random.default_rng(seed)
    return np.column_stack([rng.uniform(101, 119, n), np.full(n, 0.5 + off_mm + 0.02), rng.uniform(1, 9, n)])


def on_sheet(n: int, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.column_stack([rng.uniform(2, 28, n), rng.uniform(2, 78, n), rng.normal(0, 0.03, n)])


def ghost_points(n_on: int, n_below: int, seed: int = 2) -> np.ndarray:
    """``n_on`` points on the ghost sheet (z = 3) and ``n_below`` where the lines measured the real surface, 3 mm
    below it, in the sheet's hole (the mesh has no surface there; the ghost is their nearest)."""
    rng = np.random.default_rng(seed)
    a = np.column_stack([rng.uniform(36, 44, n_on), rng.uniform(36, 44, n_on), np.full(n_on, 3.0)])
    b = np.column_stack([rng.uniform(36, 44, n_below), rng.uniform(36, 44, n_below), np.zeros(n_below)])
    return np.vstack([a, b])


def piece_kept(V: np.ndarray, F: np.ndarray, kept: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> bool:
    """Whether the faces of the box ``lo``..``hi`` (or the sheet piece there) are among ``kept``."""
    c = V[F].mean(axis=1)
    inside = np.all((c >= lo - 1e-6) & (c <= hi + 1e-6), axis=1)
    assert inside.any()
    k = np.zeros(len(F), dtype=bool)
    k[kept] = True
    assert k[inside].all() or not k[inside].any()
    return bool(k[inside].all())


GHOST = (np.array([35.0, 35.0, 2.9]), np.array([45.0, 45.0, 3.1]))


def run(V, F, P, **kw):
    return remove_floaters(V, F, **{**DEFAULT, **kw}, return_kept=True, measured_points=P)


# --------------------------------------------------------------------------- the rule
def test_a_thin_plate_the_lasers_measured_stays_and_without_lines_goes():
    V, F = scene()
    lab, tri, diag = piece_sizes(V, F)
    p = lab[np.argmin(np.abs(V[F].mean(axis=1) - [110, 0.25, 5]).sum(axis=1))]
    assert tri[p] < 0.01 * len(F) and diag[p] >= 5  # the share rule alone took it
    P = np.vstack([on_plate(40), on_sheet(500)])
    _, _, kept = run(V, F, P)
    assert piece_kept(V, F, kept, *PLATE)
    _, _, kept0 = run(V, F, on_sheet(500))  # no lines on it: it goes, as before
    assert not piece_kept(V, F, kept0, *PLATE)
    _, _, kept1 = run(V, F, None)
    assert not piece_kept(V, F, kept1, *PLATE)


def test_a_ghost_sheet_the_lines_contradict_goes():
    V, F = scene()
    # 25 points lie on it, but 100 more near it lie on the real surface 3 mm below: a ghost
    _, _, kept = run(V, F, np.vstack([on_sheet(500), ghost_points(25, 100)]))
    assert not piece_kept(V, F, kept, *GHOST)
    # the same 25 points without the contradicting ones: it is measured (what decides is the share)
    _, _, kept = run(V, F, np.vstack([on_sheet(500), ghost_points(25, 0)]))
    assert piece_kept(V, F, kept, *GHOST)
    # the lines only below it: nothing on it at all
    _, _, kept = run(V, F, np.vstack([on_sheet(500), ghost_points(0, 100)]))
    assert not piece_kept(V, F, kept, *GHOST)


def test_19_points_go_and_20_stay():
    V, F = scene(ghost=False)
    assert clean.MEASURED_MIN_POINTS == 20
    assert not piece_kept(V, F, run(V, F, on_plate(19))[2], *PLATE)
    assert piece_kept(V, F, run(V, F, on_plate(20))[2], *PLATE)


def test_just_under_half_agreeing_goes():
    V, F = scene(ghost=False)
    assert clean.MEASURED_MIN_SHARE == 0.5
    # 20 on it, 21 near it (3 mm out, nearest to it): 20 < 0.5 * 41
    P = np.vstack([on_plate(20), on_plate(21, seed=5, off_mm=3.0)])
    assert not piece_kept(V, F, run(V, F, P)[2], *PLATE)
    P = np.vstack([on_plate(20), on_plate(20, seed=5, off_mm=3.0)])  # exactly half: measured
    assert piece_kept(V, F, run(V, F, P)[2], *PLATE)
    # points more than 5 mm out do not count against it
    P = np.vstack([on_plate(20), on_plate(200, seed=5, off_mm=5.5)])
    assert piece_kept(V, F, run(V, F, P)[2], *PLATE)


def test_under_5_mm_goes_and_min_triangles_still_applies():
    V, F = scene(ghost=False)
    rng = np.random.default_rng(3)
    on_small = np.column_stack([rng.uniform(150.2, 151.8, 60), np.full(60, 2.02), rng.uniform(0.1, 0.9, 60)])
    P = np.vstack([on_plate(40), on_small])
    _, _, kept = run(V, F, P)
    assert piece_kept(V, F, kept, *PLATE) and not piece_kept(V, F, kept, *SMALL)
    assert measured_pieces(V, F, P)[piece_sizes(V, F)[0][np.flatnonzero(np.all(V[F].mean(axis=1) > SMALL[0], axis=1))[0]]]
    _, _, kept = run(V, F, P, min_triangles=13)  # the plate has 12 triangles
    assert not piece_kept(V, F, kept, *PLATE)
    # keep_largest_only ignores it, as the other limits
    _, F2 = remove_floaters(V, F, keep_largest_only=True, measured_points=P)
    assert len(F2) == len(_sheet(0, 0, 80, 80, 1.0, hole=(30, 50, 30, 50))[1])


def test_without_points_it_is_the_call_before_bit_for_bit():
    V, F = scene()
    for kw in (DEFAULT, {"min_size_mm": 5.0}, {"min_fraction": 0.001}, {"min_triangles": 13}, {"keep_largest_only": True}):
        for bp in (False, True):
            a = remove_floaters(V, F, **kw, return_kept=True, by_position=bp)
            for pts in (None, np.zeros((0, 3))):
                b = remove_floaters(V, F, **kw, return_kept=True, by_position=bp, measured_points=pts)
                assert all(np.array_equal(x, y) and x.dtype == y.dtype for x, y in zip(a, b))
    # the edit without keep_measured is exactly as before: the params, the label, the call
    assert normalize_op("remove_floaters", DEFAULT) == ({**DEFAULT}, "Remove loose bits smaller than 5 mm or under 1 % of the mesh")
    assert normalize_op("remove_floaters", {"keep_measured": False, **DEFAULT})[0] == DEFAULT
    V2, F2, by = ProcessManager._apply(None, None, "remove_floaters", dict(DEFAULT), V, F)
    a = remove_floaters(V, F, **DEFAULT, return_kept=True)
    assert np.array_equal(V2, a[0]) and np.array_equal(F2, a[1]) and np.array_equal(by, a[2])


def test_a_missing_or_damaged_laser_file_is_no_points(tmp_path):
    assert read_laser_points(tmp_path / "laser_points.ply") is None
    (tmp_path / "bad.ply").write_bytes(b"ply\nformat binary_little_endian 1.0\nelement vertex 100\n")
    assert read_laser_points(tmp_path / "bad.ply") is None
    (tmp_path / "junk.ply").write_bytes(b"\x00\x01not a ply at all")
    assert read_laser_points(tmp_path / "junk.ply") is None
    save_points_ply(tmp_path / "empty.ply", np.zeros((0, 3)))
    assert read_laser_points(tmp_path / "empty.ply") is None
    save_points_ply(tmp_path / "nan.ply", np.full((5, 3), np.nan))
    assert read_laser_points(tmp_path / "nan.ply") is None
    P = on_plate(30)
    save_points_ply(tmp_path / "ok.ply", P)
    assert np.allclose(read_laser_points(tmp_path / "ok.ply"), P, atol=1e-4)


def test_by_position_keeps_the_same_pieces_whatever_the_order():
    V, F = scene()
    P = np.vstack([on_plate(40), on_sheet(500), ghost_points(25, 100)])
    V1, F1, k1 = run(V, F, P, by_position=True)
    rng = np.random.default_rng(7)
    pv, pf = rng.permutation(len(V)), rng.permutation(len(F))
    new = np.empty_like(pv)
    new[pv] = np.arange(len(pv))
    Vs, Fs = V[pv], new[F[pf]]
    V2, F2, k2 = run(Vs, Fs, P, by_position=True)
    assert len(k1) == len(k2)
    key = lambda VV, FF: sorted(map(tuple, np.round(np.sort(VV[FF].reshape(-1, 3, 3), axis=1).reshape(-1, 9), 6)))  # noqa: E731
    assert key(V1, F1) == key(V2, F2)
    assert piece_kept(V, F, k1, *PLATE) and not piece_kept(V, F, k1, *GHOST)
    assert np.array_equal(k1, run(V, F, P)[2])  # the same faces as without by_position here (no ties)


# --------------------------------------------------------------------------- the edit's params, label and words
def test_the_parameter_is_checked_and_kept_only_with_the_share_rule():
    p, label = normalize_op("remove_floaters", {**DEFAULT, "keep_measured": True})
    assert p == {**DEFAULT, "keep_measured": True}
    assert label == "Remove loose bits smaller than 5 mm or under 1 % of the mesh, but not what the lasers measured"
    for bad in ("yes", 1, 0, []):
        with pytest.raises(ApiError) as e:
            normalize_op("remove_floaters", {**DEFAULT, "keep_measured": bad})
        assert e.value.status == 422 and "lasers measured" in str(e.value)
    assert normalize_op("remove_floaters", {"min_size_mm": 5.0, "keep_measured": True}) == (
        {"min_size_mm": 5.0}, "Remove loose bits smaller than 5 mm")
    assert normalize_op("remove_floaters", {"keep_measured": True})[0] == {"min_size_mm": 5.0}  # the engine's default
    assert normalize_op("remove_floaters", {"keep_largest_only": True, "keep_measured": True})[0] == {"keep_largest_only": True}
    for r in BUILTIN_RECIPES:
        assert r["ops"][0] == {"op": "remove_floaters", "params": {**DEFAULT, "keep_measured": True}}, r["id"]
        assert normalize_op("remove_floaters", r["ops"][0]["params"])[0] == r["ops"][0]["params"]


def test_the_summary_says_what_the_lasers_kept():
    V, F = scene()
    params = {**DEFAULT, "keep_measured": True}
    P = np.vstack([on_plate(40), on_sheet(500), ghost_points(25, 100)])
    V2, F2, kept = run(V, F, P)
    k = kept_measured(V, F, kept, params)
    assert k == {"pieces": 1, "area_mm2": 430.0}  # the plate: 2 x (20 x 10 + 20 x 0.5 + 10 x 0.5) mm²
    s = ProcessManager._summary("remove_floaters", params, V, F, V2, F2, None, {"components": 2}, kept=kept)
    assert s == ("Removed 2 loose bits, the largest 14.1 mm across but under 1 % of the mesh (14 triangles); kept 1 "
                 "loose bit under 1 % of the mesh that the laser lines measured (4.3 cm²)")
    assert kept_measured(V, F, kept, DEFAULT) is None  # only with keep_measured
    # two kept, and nothing removed; a second large piece (over 1 % of the mesh) is no loose bit
    Vb, Fb = _join([_sheet(0, 0, 80, 80, 1.0), _box(*PLATE), _box(PLATE[0] + [0, 20, 0], PLATE[1] + [0, 20, 0]),
                    _sheet(0, 100, 20, 20, 1.0)])
    Pb = np.vstack([on_plate(40), on_plate(40, seed=3) + [0, 20, 0]])
    V2, F2, kept = run(Vb, Fb, Pb)
    assert len(F2) == len(Fb)
    s = ProcessManager._summary("remove_floaters", params, Vb, Fb, V2, F2, None, {"components": 4}, kept=kept)
    assert s == ("No loose bits matched: nothing was removed; kept 2 loose bits under 1 % of the mesh that the laser "
                 "lines measured (8.6 cm²)")
    # nothing spared: the sentence as before
    V2, F2, kept = run(V, F, None)
    s = ProcessManager._summary("remove_floaters", params, V, F, V2, F2, None, {"components": 1}, kept=kept)
    assert "laser" not in s and s.startswith("Removed 3 loose bits")


def test_the_measured_test_counts_as_its_docstring_says():
    V, F = scene(ghost=False)
    assert not measured_pieces(V, F, None).any() and not measured_pieces(V, F, np.zeros((0, 3))).any()
    m = measured_pieces(V, F, on_plate(20))
    assert m.sum() == 1
    lab = piece_sizes(V, F)[0]
    assert m[lab[len(_sheet(0, 0, 80, 80, 1.0, hole=(30, 50, 30, 50))[1])]]  # the plate's first face
    # points 1.2 mm out are not on it (n1 = 0)
    assert not measured_pieces(V, F, on_plate(50, off_mm=1.2)).any()


# --------------------------------------------------------------------------- through the real server
@pytest.fixture(scope="module")
def env(tmp_path_factory):
    pytest.importorskip("fastapi")
    pytest.importorskip("open3d")
    pytest.importorskip("requests")
    from ohs.app.config import Config
    from ohs.server.app import create_app
    from ohs.server.processing import _load_npz
    from ohs.server.testing import ServerThread
    from recordings import scan_recording
    from test_server_process_studio import add_scan, base_url, post, run_job

    root = tmp_path_factory.mktemp("measured")
    rec = scan_recording(root / "rec", n_frames=10, image_size=(640, 400), seed=3, depth_every=0)
    cfg = Config()
    cfg.paths.calibration = str(root / "no-calibration.json")
    app = create_app(cfg, projects_dir=root / "projects", demo_dir=root / "demo", static_dir=root / "static",
                     data_dir=root / "data", config_path=root / "config.toml")
    with ServerThread(app) as srv:
        e = {"srv": srv, "url": srv.url, "root": root, "studio": app.state.studio, "rec": rec}
        e["pid"], e["sid"] = add_scan(e, "Sphere on a table", rec)
        run_job(e, post(base_url(e) + "/process/track", {"quality": "preview"}), "process_track")
        sp = e["studio"].processing.scan(e["pid"], e["sid"])
        e["sp"] = sp
        e["sphere"] = _load_npz(sp.cache_path(0))[:2]  # the tracked base: a sphere on a table
        yield e


def set_base(env: dict, V: np.ndarray, F: np.ndarray, P: np.ndarray | None) -> None:
    """The scan's base becomes ``(V, F)`` (no history) and its laser points ``P`` (None: no file)."""
    from ohs.server.processing import _save_npz, _stats

    pm, sp = env["studio"].processing, env["sp"]
    with sp.lock:
        sp.drop_edits_after(0)
        _save_npz(sp.cache_path(0), V, F, M_normals(V, F))
        sp.state["base"].update(triangles=int(len(F)), vertices=int(len(V)), stats=_stats(V, F, None))
        lp = sp.result_dir / "laser_points.ply"
        if P is None:
            lp.unlink(missing_ok=True)
        else:
            save_points_ply(lp, P)
        pm._show_step(sp, 0)


def M_normals(V: np.ndarray, F: np.ndarray) -> np.ndarray:
    from ohs.mesh import vertex_normals

    return vertex_normals(V, F)


def mesh_now(env: dict) -> tuple[np.ndarray, np.ndarray]:
    """The current mesh, as the step the server shows (``result/mesh.ply``)."""
    from ohs.track.export import load_ply

    d = load_ply(env["sp"].result_dir / "mesh.ply")
    return d["vertices"], d["faces"]


def edit(env: dict, params: dict) -> dict:
    from test_server_process_studio import base_url, post, run_job

    j = run_job(env, post(base_url(env) + "/process/edits", {"op": "remove_floaters", "params": params}), "mesh_edit")
    return j["result"]["edit"]


def test_server_keeps_the_measured_plate_and_replays_it_bit_for_bit(env):
    from test_server_process_studio import base_url, get, post

    b = base_url(env)
    V, F = scene()
    set_base(env, V, F, np.vstack([on_plate(40), on_sheet(500), ghost_points(25, 100)]))
    V0, F0 = mesh_now(env)
    e = edit(env, {**DEFAULT, "keep_measured": True})
    assert e["params"] == {**DEFAULT, "keep_measured": True}
    assert e["label"] == "Remove loose bits smaller than 5 mm or under 1 % of the mesh, but not what the lasers measured"
    assert e["summary"].endswith("; kept 1 loose bit under 1 % of the mesh that the laser lines measured (4.3 cm²)")
    assert e["kept_measured"] == {"pieces": 1, "area_mm2": 430.0} and e["removed"]["pieces"] == 2
    s1 = get(b + "/process").json()
    assert s1["edits"][-1]["kept_measured"] == e["kept_measured"]
    V1, F1 = mesh_now(env)
    assert len(F1) == len(F0) - 14
    sel = env["sp"].selection_path(e["id"])
    assert sel.is_file() and len(np.load(sel)) == 14  # the faces it removed, as Remove the table keeps its own
    # undo, redo: the same meshes, bit for bit
    post(b + "/process/undo")
    Vu, Fu = mesh_now(env)
    assert np.array_equal(Vu, V0) and np.array_equal(Fu, F0)
    post(b + "/process/redo")
    Vr, Fr = mesh_now(env)
    assert np.array_equal(Vr, V1) and np.array_equal(Fr, F1)
    # the step rebuilt after the cache is cleared, also after the laser file changed (removed, then damaged)
    lp = env["sp"].result_dir / "laser_points.ply"
    for change in (lambda: lp.unlink(), lambda: lp.write_bytes(b"ply\nbroken")):
        change()
        post(b + "/process/undo")
        env["sp"].cache_path(1).unlink()
        post(b + "/process/redo")
        Vr, Fr = mesh_now(env)
        assert np.array_equal(Vr, V1) and np.array_equal(Fr, F1)
    # a later edit's replay goes through it too: the step after it rebuilt from the base
    e2 = edit(env, {"min_size_mm": 30.0})
    V2, F2 = mesh_now(env)
    post(b + "/process/undo")
    post(b + "/process/undo")
    for k in (1, 2):
        env["sp"].cache_path(k).unlink(missing_ok=True)
    post(b + "/process/redo")
    post(b + "/process/redo")
    Vr, Fr = mesh_now(env)
    assert np.array_equal(Vr, V2) and np.array_equal(Fr, F2) and e2["op"] == "remove_floaters"


def test_server_without_laser_points_works_as_before(env):
    V, F = scene()
    set_base(env, V, F, None)
    e = edit(env, {**DEFAULT, "keep_measured": True})
    assert "laser" not in e["summary"] and "kept_measured" not in e and e["removed"]["pieces"] == 3
    _, F1 = mesh_now(env)
    assert len(F1) == len(remove_floaters(V, F, **DEFAULT)[1])
    # a damaged file: the same
    set_base(env, V, F, on_plate(40))
    (env["sp"].result_dir / "laser_points.ply").write_bytes(b"\x00garbage")
    e = edit(env, {**DEFAULT, "keep_measured": True})
    assert "kept_measured" not in e and e["removed"]["pieces"] == 3
    # without the parameter the laser points change nothing
    set_base(env, V, F, np.vstack([on_plate(40), on_sheet(500)]))
    e = edit(env, dict(DEFAULT))
    assert e["params"] == DEFAULT and "kept_measured" not in e and e["removed"]["pieces"] == 3
    assert not env["sp"].selection_path(e["id"]).is_file()


def test_server_default_recipe_says_what_the_lasers_kept(env):
    from test_server_process_studio import base_url, post, run_job

    V, F = scene()
    set_base(env, V, F, np.vstack([on_plate(40), on_sheet(500), ghost_points(25, 100)]))
    j = run_job(env, post(base_url(env) + "/process/recipe", {"recipe_id": "default", "scope": "edits"}),
                "process_recipe")
    msg = j["result"]["message"] if isinstance(j.get("result"), dict) and "message" in j["result"] else str(j)
    assert "; kept 1 loose bit under 1 % of the mesh that the laser lines measured (4.3 cm²)" in msg, msg
    sp = env["sp"]
    assert sp.state["edits"][0]["params"] == {**DEFAULT, "keep_measured": True}
    assert sp.state["edits"][0]["kept_measured"] == {"pieces": 1, "area_mm2": 430.0}


def test_server_remove_the_table_still_takes_a_spared_piece_in_its_plane(env):
    """A loose patch of table (a 6 x 6 mm square in a hole cut in the table, lying in its plane) that the laser lines
    measured stays after Remove loose bits; Remove the table takes it with the table."""
    import base64

    from scipy.spatial import cKDTree

    from test_server_process_studio import base_url, post, run_job

    V, F = (np.asarray(x, dtype=np.float64) for x in env["sphere"])
    F = F.astype(np.int64)
    set_base(env, V, F, None)
    pv = post(base_url(env) + "/process/remove-table/preview", {}).json()
    table = np.frombuffer(base64.b64decode(pv["faces"]), dtype="<u4").astype(np.int64)
    n = np.asarray(pv["normal"], dtype=float)
    n /= np.linalg.norm(n)
    c = V[F].mean(axis=1)
    on = np.zeros(len(F), dtype=bool)
    on[table] = True
    d0 = float(np.median(c[table] @ n))
    # a spot on the table 25 mm and more from the part, with the most table round it
    cand = c[table]
    far = cKDTree(c[~on]).query(cand)[0]
    dense = np.array([len(x) for x in cKDTree(cand).query_ball_point(cand, 12.0)])
    i = int(np.argmax(np.where(far > 25, dense, -1)))
    assert far[i] > 25
    p0 = cand[i] - ((cand[i] @ n) - d0) * n
    u = np.cross(n, [1.0, 0, 0] if abs(n[0]) < 0.9 else [0, 1.0, 0])
    u /= np.linalg.norm(u)
    w = np.cross(n, u)

    def in_square(VV: np.ndarray, FF: np.ndarray, half: float) -> np.ndarray:
        r = VV[FF].mean(axis=1) - p0
        return (np.abs(r @ u) < half) & (np.abs(r @ w) < half)

    hole = on & in_square(V, F, 6.0)
    Vp, Fp = _sheet(-3, -3, 6, 6, 1.5)
    Vp = p0 + Vp[:, :1] * u + Vp[:, 1:2] * w
    if np.mean(np.cross(Vp[Fp[:, 1]] - Vp[Fp[:, 0]], Vp[Fp[:, 2]] - Vp[Fp[:, 0]]) @ n) < 0:
        Fp = Fp[:, ::-1]  # facing the table's way
    Vb, Fb = _join([(V, F[~hole]), (Vp, Fp)])
    assert in_square(Vb, Fb, 3.2).sum() == len(Fp)
    s = np.random.default_rng(9).uniform(-2.5, 2.5, (40, 2))
    set_base(env, Vb, Fb, p0 + s[:, :1] * u + s[:, 1:2] * w)
    e = edit(env, {**DEFAULT, "keep_measured": True})
    assert (e.get("kept_measured") or {}).get("pieces", 0) >= 1, e
    Vk, Fk = mesh_now(env)
    assert in_square(Vk, Fk, 3.2).sum() == len(Fp)  # the patch stayed
    j = run_job(env, post(base_url(env) + "/process/edits", {"op": "remove_table", "params": {}}), "mesh_edit")
    assert j["result"]["edit"]["op"] == "remove_table"
    Vt, Ft = mesh_now(env)
    assert in_square(Vt, Ft, 3.2).sum() == 0, "Remove the table left the spared patch of table"


def test_server_a_new_base_without_laser_points_drops_the_old_ones(env):
    """The laser points Remove loose bits reads are the base's: a new base from a stage without them leaves none in
    ``result/`` (before, the old base's file stayed)."""
    import shutil

    sp, pm = env["sp"], env["studio"].processing
    stage = sp.dir / "no-lasers"
    stage.mkdir()
    shutil.copy2(sp.dir / "track" / "mesh.ply", stage / "mesh.ply")
    save_points_ply(sp.result_dir / "laser_points.ply", on_plate(40))
    pm._new_base(sp, "track", stage, {}, "preview")
    assert not (sp.result_dir / "laser_points.ply").exists()
    save_points_ply(stage / "laser_points.ply", on_plate(30))
    pm._new_base(sp, "track", stage, {}, "preview")
    assert len(read_laser_points(sp.result_dir / "laser_points.ply")) == 30
