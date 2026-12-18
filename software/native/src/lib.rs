//! Compiled parts of the OpenHandScan engine.
//!
//! Every function here gives the same numbers as the Python function it stands in for, bit for bit: the same
//! operations in the same order and the same number types (`tests/test_native.py` holds them against each other).
//! What it adds is that the work runs without Python's lock, so the engine's threads no longer wait for each other.
//!
//! The Python side (`ohs/vision/laser.py`) checks the array types before it calls in; anything else stays in Python.

use numpy::{IntoPyArray, PyArray1, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

mod laser;
mod points;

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

#[pymodule]
fn ohs_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_function(wrap_pyfunction!(row_candidates, m)?)?;
    m.add_function(wrap_pyfunction!(centres, m)?)?;
    register_points(m)?;
    Ok(())
}

// ---- laser points (`points.rs`; `ohs/vision/laser.py`: stereo_residual, triangulate_right, depth_check) ----

use numpy::{PyArray2, PyArrayMethods};

fn k5(k: &[f64]) -> PyResult<[f64; 5]> {
    <[f64; 5]>::try_from(k).map_err(|_| PyValueError::new_err("k wants f, skew, cx, fy, cy"))
}

fn flat<'a, T: numpy::Element>(a: &'a PyReadonlyArray2<'_, T>, cols: usize, what: &str) -> PyResult<&'a [T]> {
    if a.shape()[1] != cols {
        return Err(PyValueError::new_err(format!("{what} wants {cols} columns")));
    }
    a.as_slice().map_err(|_| PyValueError::new_err(format!("{what} is not contiguous")))
}

/// `ohs.vision.laser.stereo_residual` (without a tree). `k`: `[K00, K01, K02, K11, K12]`. None where Python must
/// answer (a prediction that is not finite).
#[pyfunction]
fn stereo_residual<'py>(
    py: Python<'py>,
    p: PyReadonlyArray2<'py, f64>,
    r: PyReadonlyArray2<'py, f64>,
    k: PyReadonlyArray1<'py, f64>,
    baseline: f64,
    tol: f64,
) -> PyResult<Option<Bound<'py, PyArray1<f64>>>> {
    let k = k5(k.as_slice().map_err(|_| PyValueError::new_err("k is not contiguous"))?)?;
    let (p, r) = (flat(&p, 3, "p")?, flat(&r, 2, "r")?);
    Ok(py.allow_threads(|| points::stereo_residual(p, r, &k, baseline, tol)).map(|v| v.into_pyarray(py)))
}

/// The first half of `ohs.vision.laser.triangulate_right`: `(indices, right u)` or None where Python must answer.
#[pyfunction]
fn right_candidates<'py>(
    py: Python<'py>,
    uv: PyReadonlyArray2<'py, f64>,
    pl: PyReadonlyArray2<'py, f64>,
    r: PyReadonlyArray2<'py, f64>,
    seg: PyReadonlyArray1<'py, i64>,
    k: PyReadonlyArray1<'py, f64>,
    baseline: f64,
    tol: f64,
) -> PyResult<Option<(Bound<'py, PyArray1<i64>>, Bound<'py, PyArray1<f64>>)>> {
    let k = k5(k.as_slice().map_err(|_| PyValueError::new_err("k is not contiguous"))?)?;
    let (uv, pl, r) = (flat(&uv, 2, "uv")?, flat(&pl, 3, "pl")?, flat(&r, 2, "r")?);
    let seg = seg.as_slice().map_err(|_| PyValueError::new_err("seg is not contiguous"))?;
    if uv.len() / 2 != pl.len() / 3 || seg.len() != r.len() / 2 || r.is_empty() {
        return Err(PyValueError::new_err("the arrays differ in length"));
    }
    Ok(py
        .allow_threads(|| points::right_candidates(uv, pl, r, seg, &k, baseline, tol))
        .map(|(i, u)| (i.into_pyarray(py), u.into_pyarray(py))))
}

/// The second half of `triangulate_right`: `(fine, Q)` from the rays and `rays @ normal`.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn right_finish<'py>(
    py: Python<'py>,
    rays: PyReadonlyArray2<'py, f64>,
    den: PyReadonlyArray1<'py, f64>,
    u_left: PyReadonlyArray1<'py, f64>,
    n0: f64,
    d: f64,
    k: PyReadonlyArray1<'py, f64>,
    baseline: f64,
    tol: f64,
) -> PyResult<(Bound<'py, PyArray1<bool>>, Bound<'py, PyArray2<f64>>)> {
    let k = k5(k.as_slice().map_err(|_| PyValueError::new_err("k is not contiguous"))?)?;
    let rays = flat(&rays, 3, "rays")?;
    let den = den.as_slice().map_err(|_| PyValueError::new_err("den is not contiguous"))?;
    let u_left = u_left.as_slice().map_err(|_| PyValueError::new_err("u_left is not contiguous"))?;
    if rays.len() != 3 * den.len() || u_left.len() != den.len() {
        return Err(PyValueError::new_err("the arrays differ in length"));
    }
    let n = den.len();
    let (fine, q) = py.allow_threads(|| points::right_finish(rays, den, u_left, n0, d, &k, baseline, tol));
    let q = q.into_pyarray(py).reshape([n, 3])?;
    Ok((fine.into_pyarray(py), q))
}

/// `ohs.vision.laser.depth_check` for a float32 depth (and sigma) map; `o` the sample offset in pixels.
#[pyfunction]
#[pyo3(signature = (p, depth, sigma, k, kk, min_mm, o, rel))]
#[allow(clippy::too_many_arguments)]
fn depth_check<'py>(
    py: Python<'py>,
    p: PyReadonlyArray2<'py, f64>,
    depth: PyReadonlyArray2<'py, f32>,
    sigma: Option<PyReadonlyArray2<'py, f32>>,
    k: PyReadonlyArray1<'py, f64>,
    kk: f64,
    min_mm: f64,
    o: i64,
    rel: f64,
) -> PyResult<Bound<'py, PyArray1<bool>>> {
    let k = k5(k.as_slice().map_err(|_| PyValueError::new_err("k is not contiguous"))?)?;
    let p = flat(&p, 3, "p")?;
    let (h, w) = (depth.shape()[0], depth.shape()[1]);
    let dep = depth.as_slice().map_err(|_| PyValueError::new_err("depth is not contiguous"))?;
    let sig = match &sigma {
        Some(s) => {
            if s.shape() != [h, w] {
                return Err(PyValueError::new_err("sigma and depth differ in shape"));
            }
            Some(s.as_slice().map_err(|_| PyValueError::new_err("sigma is not contiguous"))?)
        }
        None => None,
    };
    let ok = py.allow_threads(|| points::depth_check(p, dep, sig, h, w, &k, kk, min_mm, o, rel));
    Ok(ok.into_pyarray(py))
}

fn register_points(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(stereo_residual, m)?)?;
    m.add_function(wrap_pyfunction!(right_candidates, m)?)?;
    m.add_function(wrap_pyfunction!(right_finish, m)?)?;
    m.add_function(wrap_pyfunction!(depth_check, m)?)?;
    Ok(())
}
