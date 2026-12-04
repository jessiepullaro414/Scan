"""The fused mesh comes out in one fixed order.

Open3D's ``extract_triangle_mesh`` on the CPU lists the same vertices and faces in a different order on
every call, and later steps depend on the order (``resolve_params`` samples vertices by index). So
``MarkerlessTracker.extract_mesh`` and ``ConfidenceTsdf.extract_mesh`` put the mesh in the order of
:func:`ohs.mesh.order.order_mesh` straight after extracting it:

* the same grid extracted three times gives identical arrays (V, F and every per-vertex value);
* the order changes nothing else: the same positions, the same triangles (winding kept) and the same
  values on each vertex as Open3D's own listing;
* on a tiny mesh, two vertices at one position are told apart by their normals, then by their other
  values, then by their neighbours, whatever order the input lists them in.
"""
import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs.geometry import make_se3  # noqa: E402
from ohs.track.markerless import FusionParams, MarkerlessTracker  # noqa: E402
from ohs.track.recon_tsdf import ConfidenceTsdf  # noqa: E402

W, H, FX = 320, 200, 180.0
K = np.array([[FX, 0.0, (W - 1) / 2], [0.0, FX, (H - 1) / 2], [0.0, 0.0, 1.0]])


def bump_depth(T_wc: np.ndarray) -> np.ndarray:
    """Depth of a plane at z = 300 mm with a round bump 40 mm high (a curved surface, not only a plane)."""
    vs, us = np.mgrid[0:H, 0:W].astype(np.float64)
    r = np.stack([(us - K[0, 2]) / FX, (vs - K[1, 2]) / FX, np.ones_like(us)], axis=-1)
    d = r @ T_wc[:3, :3].T
    lam = (300.0 - T_wc[2, 3]) / d[..., 2]
    for _ in range(3):  # fixed-point: z of the surface under the hit
        P = T_wc[:3, 3] + lam[..., None] * d
        z = 300.0 - 40.0 * np.exp(-(P[..., 0] ** 2 + P[..., 1] ** 2) / (2 * 30.0 ** 2))
        lam = (z - T_wc[2, 3]) / d[..., 2]
    return lam.astype(np.float32)


def frames(n: int = 6) -> list:
    return [(bump_depth(T), T) for T in (make_se3(np.eye(3), np.array([k * 4.0, 0.0, 0.0])) for k in range(n))]


def tracker() -> MarkerlessTracker:
    m = MarkerlessTracker(K, (W, H), FusionParams(voxel_mm=2.0, depth_min_mm=150.0, depth_max_mm=450.0,
                                                  model_backend="open3d"))
    for d, T in frames():
        m.integrate(d, None, T)
    return m


def tsdf() -> ConfidenceTsdf:
    v = ConfidenceTsdf(K, (W, H), voxel_mm=2.0, trunc_mm=8.0, depth_min_mm=150.0, depth_max_mm=450.0, backend="cpu")
    for d, T in frames():
        v.integrate(d, None, T)
    return v


def _same(runs: list) -> None:
    assert len(runs[0][0]) > 1000
    for r in runs[1:]:
        assert len(r) == len(runs[0])
        for a, b in zip(runs[0], r):
            assert a.dtype == b.dtype and a.shape == b.shape
            assert np.array_equal(a, b), "the extraction's order changed between calls"


def test_the_tracking_model_extracts_in_one_order():
    m = tracker()
    _same([m.extract_mesh() for _ in range(3)])


def test_the_confidence_tsdf_extracts_in_one_order():
    v = tsdf()
    _same([v.extract_mesh(with_sigma=True, with_looks=True) for _ in range(3)])
    _same([v.extract_mesh() for _ in range(3)])


def test_asking_for_sigma_or_looks_keeps_the_order():
    v = tsdf()
    V, F, N = v.extract_mesh()
    V2, F2, N2, _, _ = v.extract_mesh(with_sigma=True, with_looks=True)
    assert np.array_equal(V, V2) and np.array_equal(F, F2) and np.array_equal(N, N2)


def _content(V: np.ndarray, F: np.ndarray, A: np.ndarray) -> tuple:
    """The mesh as sets: rows (position, values) sorted, and triangles as position triples, each rotated
    to start at its smallest position (so the winding counts), sorted."""
    rows = np.hstack([V, A])
    rows = rows[np.lexsort(rows.T[::-1])]
    P = V[F]  # (M, 3, 3)
    rows_ = np.arange(len(F))

    def lexmin(A, B):  # row by row, the lexicographically smaller of two (M, 9) arrays
        diff = A != B
        i = diff.argmax(axis=1)
        take_a = (A[rows_, i] < B[rows_, i]) | ~diff.any(axis=1)
        return np.where(take_a[:, None], A, B)

    # of the three rotations (each keeps the winding) the smallest: one key per triangle, ties included
    r0, r1, r2 = (np.roll(P, -k, axis=1).reshape(len(F), 9) for k in range(3))
    rot = lexmin(lexmin(r0, r1), r2)
    rot = rot[np.lexsort(rot.T[::-1])]
    return rows, rot


def _raw(vbg, thr: float) -> tuple:
    mesh = vbg.extract_triangle_mesh(weight_threshold=thr)
    V = mesh.vertex.positions.cpu().numpy().astype(np.float64)
    F = mesh.triangle.indices.cpu().numpy().astype(np.int64)
    N = mesh.vertex.normals.cpu().numpy().astype(np.float64)
    C = mesh.vertex.colors.cpu().numpy() if "colors" in mesh.vertex else np.zeros((len(V), 0), np.float32)
    return V, F, N, C


@pytest.mark.parametrize("which", ["tracker", "tsdf"])
def test_the_order_changes_nothing_but_the_order(which):
    from ohs.mesh.order import order_mesh

    if which == "tracker":
        m = tracker()
        vbg, thr = m._grid_for_extraction(), m._weight(None)
    else:
        import open3d as o3d
        import open3d.core as o3c

        m = tsdf()
        vbg, thr = m.to_open3d(o3d, o3c), m._threshold(None)
    V, F, N, C = _raw(vbg, thr)
    Vo, Fo, No, Co = order_mesh(V, F, N, C)
    assert Vo.dtype == V.dtype and Fo.dtype == F.dtype and No.dtype == N.dtype and Co.dtype == C.dtype
    assert Vo.shape == V.shape and Fo.shape == F.shape
    a = _content(V, F, np.hstack([N, C.astype(np.float64)]))
    b = _content(Vo, Fo, np.hstack([No, Co.astype(np.float64)]))
    assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])
    # and it is the order extract_mesh hands out
    got = m.extract_mesh()
    assert np.array_equal(got[0], Vo) and np.array_equal(got[1], Fo) and np.array_equal(got[2], No)


@pytest.mark.parametrize("which", ["tracker", "tsdf"])
def test_unordered_is_the_same_mesh_without_the_sort(which, monkeypatch):
    """``ordered=False`` (a snapshot only drawn): the same content, and the sort is not run."""
    import ohs.mesh.order as order

    m = tracker() if which == "tracker" else tsdf()
    kw = {} if which == "tracker" else {"with_sigma": False}
    V, F, N = m.extract_mesh(**kw)
    calls = []
    real = order.order_mesh
    monkeypatch.setattr(order, "order_mesh", lambda *a: calls.append(1) or real(*a))
    Vu, Fu, Nu = m.extract_mesh(ordered=False, **kw)
    assert calls == []
    assert Vu.dtype == V.dtype and Fu.dtype == F.dtype and Nu.dtype == N.dtype
    a, b = _content(V, F, N), _content(Vu, Fu, Nu)
    assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])
    m.extract_mesh()  # and the default still sorts
    assert calls == [1]
    if which == "tsdf":  # with sigma and looks unordered: the same values on the same vertices
        calls.clear()
        o = m.extract_mesh(with_sigma=True, with_looks=True)
        u = m.extract_mesh(with_sigma=True, with_looks=True, ordered=False)
        assert len(calls) == 1
        a = _content(o[0], o[1], np.column_stack([o[2], o[4]]))
        b = _content(u[0], u[1], np.column_stack([u[2], u[4]]))
        assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])


@pytest.mark.parametrize("ordered", [False, True])
def test_the_pipeline_passes_ordered_on(ordered):
    from types import SimpleNamespace

    from ohs.app.pipeline import FramePipeline as ScanPipeline

    got = []

    def extract_mesh(**kw):
        got.append(kw)
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 3))

    fake = SimpleNamespace(_check_open=lambda: None,
                           markerless=SimpleNamespace(n_integrated=3, extract_mesh=extract_mesh))
    ScanPipeline.mesh(fake, ordered=ordered)
    ScanPipeline.mesh(fake) if ordered else None
    assert got[0] == {"ordered": ordered} and all(g == {"ordered": True} for g in got[1:])


def test_ordering_a_tiny_mesh_with_two_vertices_at_one_point():
    from ohs.mesh.order import order_mesh

    # vertices 1 and 4 sit at one point; 1 has normal +z, 4 has -z (two sheets touching there)
    V = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [2, 1, 0], [1, 0, 0], [2, 0, 0]], float)
    N = np.array([[0, 0, 1], [0, 0, 1], [0, 0, 1], [0, 0, -1], [0, 0, -1], [0, 0, -1]], float)
    S = np.arange(6, dtype=np.float32)
    F = np.array([[0, 1, 2], [4, 5, 3]], np.int64)
    rng = np.random.default_rng(1)
    outs = []
    for _ in range(5):
        p = rng.permutation(6)  # new vertex i is old vertex p[i]
        inv = np.empty(6, np.int64)
        inv[p] = np.arange(6)
        Fp = inv[F][rng.permutation(2)]
        Fp = np.stack([np.roll(f, int(rng.integers(3))) for f in Fp])  # rotations keep the winding
        outs.append(order_mesh(V[p], Fp, N[p], S[p]))
    for o in outs[1:]:
        for a, b in zip(outs[0], o):
            assert np.array_equal(a, b)
    Vo, Fo, No, So = outs[0]
    # sorted by position, then normal: at x = 1 the -z vertex comes first
    assert np.array_equal(Vo, V[[0, 2, 4, 1, 5, 3]]) and np.array_equal(No, N[[0, 2, 4, 1, 5, 3]])
    assert np.array_equal(So, S[[0, 2, 4, 1, 5, 3]])
    # each face starts at its smallest index, winding kept, faces sorted
    assert np.array_equal(Fo, [[0, 3, 1], [2, 4, 5]])
    # vertices equal in position and every value are told apart by their neighbours
    V2 = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 0, 0], [2, 0, 0]], float)
    F2 = np.array([[0, 1, 2], [3, 4, 2]], np.int64)
    a = order_mesh(V2, F2)
    b = order_mesh(V2[[0, 3, 2, 1, 4]], np.array([[0, 3, 2], [1, 4, 2]], np.int64)[::-1])
    assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])
