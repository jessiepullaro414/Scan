//! The calibration check (`ohs/calib/selfcal.py`): the search for the nearest pair of points of an upright and a level
//! line (`_crossing`), which is a distance table of N x M cells in NumPy.
//!
//! What is moved is only the part that has no exact order to keep: the search. It finds every cell whose squared
//! distance is within a small relative margin of the smallest one, in row-major order. Python then takes `np.hypot` of
//! just those cells, as before, and `np.argmin` picks the first smallest one, exactly as it picked it in the full
//! table. So the choice (and the distance that is compared with 30 px) are NumPy's own numbers; the margin only has
//! to be larger than the rounding of `dx*dx + dy*dy` against `hypot`, which is a few units of 1e-16.
//! A non-finite coordinate is handed back (`None`): NumPy's `argmin` treats NaN in its own way.

use numpy::{IntoPyArray, PyArray2, PyArrayMethods, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Relative margin on the squared distance: far above rounding (about 4e-16), far below any real spacing.
const MARGIN: f64 = 1e-9;

/// `a` (N,2), `b` (M,2) flat. The cells `(i, j)` (row-major) whose squared distance is within the margin of the
/// least; None when a number is not finite or a list is empty.
pub fn nearest_pairs(a: &[f64], b: &[f64]) -> Option<Vec<(usize, usize)>> {
    let (n, m) = (a.len() / 2, b.len() / 2);
    if n == 0 || m == 0 || !a.iter().chain(b.iter()).all(|v| v.is_finite()) {
        return None;
    }
    let mut least = f64::INFINITY;
    for i in 0..n {
        for j in 0..m {
            let dx = a[2 * i] - b[2 * j];
            let dy = a[2 * i + 1] - b[2 * j + 1];
            let d2 = dx * dx + dy * dy;
            if d2 < least {
                least = d2;
            }
        }
    }
    if !least.is_finite() {
        return None; // overflow: let NumPy say what it does there
    }
    let limit = least * (1.0 + MARGIN) + f64::MIN_POSITIVE;
    let mut out = Vec::new();
    for i in 0..n {
        for j in 0..m {
            let dx = a[2 * i] - b[2 * j];
            let dy = a[2 * i + 1] - b[2 * j + 1];
            if dx * dx + dy * dy <= limit {
                out.push((i, j));
            }
        }
    }
    Some(out)
}

/// `selfcal._crossing`'s search: the candidate cells as an (K, 2) int64 array, or None (see the module's note).
#[pyfunction]
fn crossing_candidates<'py>(
    py: Python<'py>,
    a: PyReadonlyArray2<'py, f64>,
    b: PyReadonlyArray2<'py, f64>,
) -> PyResult<Option<Bound<'py, PyArray2<i64>>>> {
    if a.shape()[1] != 2 || b.shape()[1] != 2 {
        return Err(PyValueError::new_err("the points must have two columns"));
    }
    let a = a.as_slice().map_err(|_| PyValueError::new_err("a is not contiguous"))?;
    let b = b.as_slice().map_err(|_| PyValueError::new_err("b is not contiguous"))?;
    let got = py.allow_threads(|| nearest_pairs(a, b));
    Ok(match got {
        None => None,
        Some(v) => {
            let k = v.len();
            let flat: Vec<i64> = v.iter().flat_map(|&(i, j)| [i as i64, j as i64]).collect();
            Some(flat.into_pyarray(py).reshape([k, 2])?)
        }
    })
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(crossing_candidates, m)?)?;
    Ok(())
}
