//! Compiled parts of the OpenHandScan engine.
//!
//! Every function here gives the same numbers as the Python function it stands in for, bit for bit: the same
//! operations in the same order and the same number types (`tests/test_native.py` holds them against each other).
//! What it adds is that the work runs without Python's lock, so the engine's threads no longer wait for each other.
//!
//! The Python side (`ohs/vision/laser.py`) checks the array types before it calls in; anything else stays in Python.

use numpy::{IntoPyArray, PyArray1, PyArray2, PyArrayMethods, PyReadonlyArray1, PyReadonlyArray2, PyReadonlyArray3, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

mod laser;
mod track;

type Centres<'py> = (
    Bound<'py, PyArray1<i64>>,
    Bound<'py, PyArray1<f64>>,
    Bound<'py, PyArray1<f64>>,
    Bound<'py, PyArray1<f64>>,
);

/// `ohs.vision.laser._row_candidates` on the columns `b .. w - b` of `resp`; the columns returned count from 0 of
/// `resp` (the Python function's, plus `b`).
#[pyfunction]
fn row_candidates<'py>(
    py: Python<'py>,
    resp: PyReadonlyArray2<'py, f32>,
    b: usize,
    thr: f32,
    n: usize,
    radius: i64,
) -> PyResult<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<i64>>)> {
    let (h, w) = (resp.shape()[0], resp.shape()[1]);
    if 2 * b >= w {
        return Err(PyValueError::new_err("the border is wider than the picture"));
    }
    let data = resp.as_slice().map_err(|_| PyValueError::new_err("resp is not contiguous"))?;
    let (t, j) = py.allow_threads(|| laser::row_candidates(data, h, w, b, thr, n, radius));
    Ok((t.into_pyarray(py), j.into_pyarray(py)))
}

/// The sub-pixel centres of `ohs.vision.laser._extract_axis`: `_half_level_centres` at `(t, j)`, once more where the
/// first estimate moves the window, then the selection by contrast and distance. Returns `(t, c, contrast, width)`.
#[pyfunction]
#[pyo3(signature = (img, t, j, window, b, min_contrast))]
fn centres<'py>(
    py: Python<'py>,
    img: PyReadonlyArray2<'py, u8>,
    t: PyReadonlyArray1<'py, i64>,
    j: PyReadonlyArray1<'py, i64>,
    window: usize,
    b: usize,
    min_contrast: f64,
) -> PyResult<Centres<'py>> {
    let (h, w) = (img.shape()[0], img.shape()[1]);
    let data = img.as_slice().map_err(|_| PyValueError::new_err("img is not contiguous"))?;
    let t = t.as_slice().map_err(|_| PyValueError::new_err("t is not contiguous"))?;
    let j = j.as_slice().map_err(|_| PyValueError::new_err("j is not contiguous"))?;
    if t.len() != j.len() {
        return Err(PyValueError::new_err("t and j differ in length"));
    }
    if window < 1 || b < window + 1 || w < 2 * b + 1 {
        return Err(PyValueError::new_err("the window does not fit in the picture"));
    }
    for (&ti, &ji) in t.iter().zip(j) {
        if ti < 0 || ti as usize >= h || ji < b as i64 || ji as usize > w - b - 1 {
            return Err(PyValueError::new_err("a candidate lies outside the picture"));
        }
    }
    let (to, c, con, wid) = py.allow_threads(|| laser::centres(data, w, t, j, window, b, min_contrast));
    Ok((to.into_pyarray(py), c.into_pyarray(py), con.into_pyarray(py), wid.into_pyarray(py)))
}

// ---------------------------------------------------------------------------------------------------------------
// The tracker's processor side (`track.rs`; `tests/test_native_track.py`).

fn flat1<'a, T: numpy::Element>(a: &'a PyReadonlyArray1<'a, T>, what: &str) -> PyResult<&'a [T]> {
    a.as_slice().map_err(|_| PyValueError::new_err(format!("{what} is not contiguous")))
}

fn flat2<'a, T: numpy::Element>(a: &'a PyReadonlyArray2<'a, T>, what: &str) -> PyResult<&'a [T]> {
    a.as_slice().map_err(|_| PyValueError::new_err(format!("{what} is not contiguous")))
}

fn mat<'py>(py: Python<'py>, v: Vec<f64>, cols: usize) -> PyResult<Bound<'py, PyArray2<f64>>> {
    let rows = v.len() / cols;
    v.into_pyarray(py).reshape([rows, cols])
}

/// `ohs.app.pipeline.with_raw_depth` on contiguous float32 maps of one shape. None: no pixel changes.
#[pyfunction]
fn with_raw_depth<'py>(
    py: Python<'py>,
    filtered: PyReadonlyArray2<'py, f32>,
    raw: PyReadonlyArray2<'py, f32>,
) -> PyResult<Option<Bound<'py, PyArray2<f32>>>> {
    if filtered.shape() != raw.shape() {
        return Err(PyValueError::new_err("the maps differ in shape"));
    }
    let (h, w) = (filtered.shape()[0], filtered.shape()[1]);
    let (f, r) = (flat2(&filtered, "filtered")?, flat2(&raw, "raw")?);
    let out = py.allow_threads(|| track::with_raw_depth(f, r));
    out.map(|v| v.into_pyarray(py).reshape([h, w])).transpose()
}

/// `MarkerlessTracker._clean_depth`'s masking of a float32 map; `lo` and `hi` as float32. None: no pixel changes.
#[pyfunction]
fn clean_depth<'py>(
    py: Python<'py>,
    depth: PyReadonlyArray2<'py, f32>,
    lo: f32,
    hi: f32,
) -> PyResult<Option<Bound<'py, PyArray2<f32>>>> {
    let (h, w) = (depth.shape()[0], depth.shape()[1]);
    let d = flat2(&depth, "depth")?;
    let out = py.allow_threads(|| track::clean_depth(d, lo, hi));
    out.map(|v| v.into_pyarray(py).reshape([h, w])).transpose()
}

/// One level of `MarkerlessTracker._source_points`: `(P, N)`, both `n x 3`.
#[pyfunction]
fn source_level<'py>(
    py: Python<'py>,
    depth: PyReadonlyArray2<'py, f32>,
    o: usize,
    s: usize,
    rays: PyReadonlyArray3<'py, f64>,
    fx: f64,
) -> PyResult<(Bound<'py, PyArray2<f64>>, Bound<'py, PyArray2<f64>>)> {
    let (h, w) = (depth.shape()[0], depth.shape()[1]);
    let (gh, gw) = (rays.shape()[0], rays.shape()[1]);
    if s < 1 || rays.shape()[2] != 3 || o >= h.max(1) || o >= w.max(1) || gh != (h - o).div_ceil(s) || gw != (w - o).div_ceil(s) {
        return Err(PyValueError::new_err("the rays do not fit the depth map and the level"));
    }
    let d = flat2(&depth, "depth")?;
    let r = rays.as_slice().map_err(|_| PyValueError::new_err("rays is not contiguous"))?;
    let (p, n) = py.allow_threads(|| track::source_level(d, w, o, s, r, gh, gw, fx));
    Ok((mat(py, p, 3)?, mat(py, n, 3)?))
}

type Gate<'py> = (
    Bound<'py, PyArray1<i64>>,
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray2<f64>>,
    Bound<'py, PyArray1<bool>>,
);

/// The first half of `_icp`'s `associate` (before `N[sel] @ R.T`); with the GPU model's `maps` and `rays`, or
/// with whole maps (`maps` None: `rays` is then the vertices and `dense_n` the normals). Returns
/// `(sel, Q[sel], V, N, near)`.
#[pyfunction]
#[pyo3(signature = (q, k, w, h, tvalid, rays, dmax, maps=None, dense_n=None))]
#[allow(clippy::too_many_arguments)]
fn associate<'py>(
    py: Python<'py>,
    q: PyReadonlyArray2<'py, f64>,
    k: PyReadonlyArray1<'py, f64>,
    w: usize,
    h: usize,
    tvalid: PyReadonlyArray1<'py, bool>,
    rays: PyReadonlyArray2<'py, f64>,
    dmax: f64,
    maps: Option<PyReadonlyArray2<'py, f32>>,
    dense_n: Option<PyReadonlyArray2<'py, f64>>,
) -> PyResult<Gate<'py>> {
    let qs = flat2(&q, "q")?;
    if q.shape()[1] != 3 || rays.shape() != [h * w, 3] || tvalid.len() != h * w {
        return Err(PyValueError::new_err("the arrays do not fit the picture"));
    }
    let kk = flat1(&k, "k")?;
    if kk.len() != 5 {
        return Err(PyValueError::new_err("k is [K00, K01, K02, K11, K12]"));
    }
    let tv = flat1(&tvalid, "tvalid")?;
    let rs = flat2(&rays, "rays")?;
    let ms = match &maps {
        Some(m) => {
            if m.shape() != [h * w, 4] {
                return Err(PyValueError::new_err("maps do not fit the picture"));
            }
            Some(flat2(m, "maps")?)
        }
        None => None,
    };
    let dn = match &dense_n {
        Some(m) => {
            if m.shape() != [h * w, 3] {
                return Err(PyValueError::new_err("dense_n does not fit the picture"));
            }
            Some(flat2(m, "dense_n")?)
        }
        None => None,
    };
    let model = match (ms, dn) {
        (Some(maps), None) => track::Model::Maps { maps, rays: rs },
        (None, Some(n)) => track::Model::Dense { v: rs, n },
        _ => return Err(PyValueError::new_err("give maps or dense_n")),
    };
    let kf = [kk[0], kk[1], kk[2], kk[3], kk[4]];
    let f = py.allow_threads(|| track::associate(qs, kf, w, h, tv, &model, dmax));
    Ok((f.sel.into_pyarray(py), mat(py, f.q, 3)?, mat(py, f.vt, 3)?, mat(py, f.nt, 3)?, f.near.into_pyarray(py)))
}

/// The second half of `associate`: `nr = N[sel] @ R.T`; returns `(Q, V, N)` of the points that are near and agree in
/// normal (`dot > cos`).
#[pyfunction]
fn normal_gate<'py>(
    py: Python<'py>,
    q: PyReadonlyArray2<'py, f64>,
    vt: PyReadonlyArray2<'py, f64>,
    nt: PyReadonlyArray2<'py, f64>,
    near: PyReadonlyArray1<'py, bool>,
    nr: PyReadonlyArray2<'py, f64>,
    cos: f64,
) -> PyResult<(Bound<'py, PyArray2<f64>>, Bound<'py, PyArray2<f64>>, Bound<'py, PyArray2<f64>>)> {
    let m = near.len();
    for a in [&q, &vt, &nt, &nr] {
        if a.shape() != [m, 3] {
            return Err(PyValueError::new_err("the arrays differ in length"));
        }
    }
    let found = track::Found {
        sel: Vec::new(),
        q: flat2(&q, "q")?.to_vec(),
        vt: flat2(&vt, "vt")?.to_vec(),
        nt: flat2(&nt, "nt")?.to_vec(),
        near: flat1(&near, "near")?.to_vec(),
    };
    let nrs = flat2(&nr, "nr")?;
    let (a, b, c) = py.allow_threads(|| track::normal_gate(&found, nrs, cos));
    Ok((mat(py, a, 3)?, mat(py, b, 3)?, mat(py, c, 3)?))
}

/// The rows of one Gauss-Newton step: `(r, J, Jw)` from `Q`, the model vertices `V` and normals `N` of the inliers.
#[pyfunction]
fn icp_rows<'py>(
    py: Python<'py>,
    q: PyReadonlyArray2<'py, f64>,
    vt: PyReadonlyArray2<'py, f64>,
    nt: PyReadonlyArray2<'py, f64>,
    huber: f64,
) -> PyResult<(Bound<'py, PyArray1<f64>>, Bound<'py, PyArray2<f64>>, Bound<'py, PyArray2<f64>>)> {
    let m = q.shape()[0];
    for a in [&q, &vt, &nt] {
        if a.shape() != [m, 3] {
            return Err(PyValueError::new_err("the arrays differ in shape"));
        }
    }
    let (qs, vs, ns) = (flat2(&q, "q")?, flat2(&vt, "vt")?, flat2(&nt, "nt")?);
    let (r, j, jw) = py.allow_threads(|| track::icp_rows(qs, vs, ns, huber));
    Ok((r.into_pyarray(py), mat(py, j, 6)?, mat(py, jw, 6)?))
}

fn register_track(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(with_raw_depth, m)?)?;
    m.add_function(wrap_pyfunction!(clean_depth, m)?)?;
    m.add_function(wrap_pyfunction!(source_level, m)?)?;
    m.add_function(wrap_pyfunction!(associate, m)?)?;
    m.add_function(wrap_pyfunction!(normal_gate, m)?)?;
    m.add_function(wrap_pyfunction!(icp_rows, m)?)?;
    Ok(())
}

#[pymodule]
fn ohs_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_function(wrap_pyfunction!(row_candidates, m)?)?;
    m.add_function(wrap_pyfunction!(centres, m)?)?;
    register_track(m)?;
    Ok(())
}
