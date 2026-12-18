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
    Ok(())
}
