//! The tracker's processor side (`ohs/app/pipeline.py`, `ohs/track/markerless.py`), number for number.
//!
//! What matches NumPy bit for bit, and why:
//!
//! * elementwise `+ - * /`, `np.abs`, comparisons, `np.sqrt`: IEEE operations, one rounding each, no fused
//!   multiply-add (Rust never contracts, and NumPy's own ufunc loops do not here);
//! * `np.cross` (a product minus a product per component) and `np.linalg.norm(.., axis=-1)` on 3-vectors, which is
//!   `sqrt((a0 a0 + a1 a1) + a2 a2)`;
//! * `np.einsum("ij,ij->i")` on 3-vectors, which NumPy's kernel sums as `(a0 b0 + a2 b2) + a1 b1` (found by trial
//!   and held by `tests/test_native_track.py`, which compares it on many sizes: it is the kernel's order on this
//!   build and CPU, not a documented one);
//! * `np.rint`, which rounds half to even.
//!
//! What it leaves to NumPy: the matrix products (`P @ R.T`: BLAS, whose order and fused multiply-adds depend on
//! the CPU) and everything solved by `np.linalg`.

/// `dot3` as NumPy's einsum kernel sums it for three components: `(a0 b0 + a2 b2) + a1 b1`.
#[inline(always)]
fn dot3(a: &[f64], b: &[f64]) -> f64 {
    (a[0] * b[0] + a[2] * b[2]) + a[1] * b[1]
}

/// `np.sign`: -1, 0 (either zero) or 1; NaN stays NaN.
#[inline(always)]
fn sign(x: f64) -> f64 {
    if x > 0.0 {
        1.0
    } else if x < 0.0 {
        -1.0
    } else if x == 0.0 {
        0.0
    } else {
        x
    }
}

/// `np.cross(a, b)` for 3-vectors.
#[inline(always)]
fn cross(a: &[f64], b: &[f64]) -> [f64; 3] {
    [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
}

/// `ohs.app.pipeline.with_raw_depth`: `filtered` with `raw` wherever `filtered <= 0` and `raw` is finite and
/// positive. `None` when no pixel changes (Python returns `filtered` itself then).
pub fn with_raw_depth(f: &[f32], r: &[f32]) -> Option<Vec<f32>> {
    // `&` and `|` (not `&&`): no early exits inside a block, so that the compiler can use vector instructions
    let hit = |a: f32, b: f32| (a <= 0.0) & b.is_finite() & (b > 0.0);
    let any_hit = |fc: &[f32], rc: &[f32]| fc.iter().zip(rc).fold(false, |acc, (&a, &b)| acc | hit(a, b));
    if !f.chunks(4096).zip(r.chunks(4096)).any(|(fc, rc)| any_hit(fc, rc)) {
        return None;
    }
    Some(f.iter().zip(r).map(|(&a, &b)| if hit(a, b) { b } else { a }).collect())
}

/// `MarkerlessTracker._clean_depth` after the dtype and shape checks: pixels that are not 0 and are not finite or
/// outside `[lo, hi]` become 0. `lo` and `hi` are compared in float32, as NumPy compares a float32 array with a
/// Python float. `None` when no pixel changes.
pub fn clean_depth(d: &[f32], lo: f32, hi: f32) -> Option<Vec<f32>> {
    // `&` and `|` (not `&&`): no early exits inside a block, so that the compiler can use vector instructions
    let bad = |x: f32| (x != 0.0) & (!x.is_finite() | (x < lo) | (x > hi));
    if !d.chunks(4096).any(|c| c.iter().fold(false, |acc, &x| acc | bad(x))) {
        return None;
    }
    Some(d.iter().map(|&x| if bad(x) { 0.0 } else { x }).collect())
}

/// One ICP level's source points: `MarkerlessTracker._source_points` for one `(o, s)`. `depth` is `h x w`; `rays` is
/// `((h - o + s - 1) / s) x ((w - o + s - 1) / s) x 3`, the level's pixel rays. Returns `(P, N)` flat, three per
/// point, in row order.
pub fn source_level(depth: &[f32], w: usize, o: usize, s: usize, rays: &[f64], gh: usize, gw: usize, fx: f64) -> (Vec<f64>, Vec<f64>) {
    let z = |i: usize, j: usize| depth[(o + i * s) * w + o + j * s] as f64;
    let x = |i: usize, j: usize, zz: f64| {
        let r = &rays[(i * gw + j) * 3..(i * gw + j) * 3 + 3];
        [r[0] * zz, r[1] * zz, r[2] * zz]
    };
    let (mut p, mut n) = (Vec::new(), Vec::new());
    if gh < 2 || gw < 2 {
        return (p, n);
    }
    let sf = s as f64;
    for i in 0..gh - 1 {
        for j in 0..gw - 1 {
            let (z0, zr, zd) = (z(i, j), z(i, j + 1), z(i + 1, j));
            let jump = 3.0 * sf * z0 / fx + 2.0; // allowed depth step between neighbours (grazing planes)
            if !((z0 > 0.0) && (zr > 0.0) && (zd > 0.0) && ((zr - z0).abs() < jump) && ((zd - z0).abs() < jump)) {
                continue;
            }
            let x0 = x(i, j, z0);
            let (xr, xd) = (x(i, j + 1, zr), x(i + 1, j, zd));
            let dx = [xr[0] - x0[0], xr[1] - x0[1], xr[2] - x0[2]];
            let dy = [xd[0] - x0[0], xd[1] - x0[1], xd[2] - x0[2]];
            let c = cross(&dx, &dy);
            let nn = ((c[0] * c[0] + c[1] * c[1]) + c[2] * c[2]).sqrt();
            if !(nn > 1e-9) {
                continue;
            }
            let mut nv = [c[0] / nn, c[1] / nn, c[2] / nn];
            let f = -sign(dot3(&nv, &x0)); // face the camera
            for v in nv.iter_mut() {
                *v *= f;
            }
            p.extend_from_slice(&x0);
            n.extend_from_slice(&nv);
        }
    }
    (p, n)
}

/// The model's maps an ICP step looks its correspondences up in (`_ModelView`).
pub enum Model<'a> {
    /// The GPU's: `maps` is `h*w x 4` float32 (depth along z, unit normal), `rays` `h*w x 3` float64.
    Maps { maps: &'a [f32], rays: &'a [f64] },
    /// Whole maps: `h*w x 3` vertices and unit normals, float64.
    Dense { v: &'a [f64], n: &'a [f64] },
}

/// What `associate` found before the normal gate.
pub struct Found {
    pub sel: Vec<i64>,
    pub q: Vec<f64>,
    pub vt: Vec<f64>,
    pub nt: Vec<f64>,
    pub near: Vec<bool>,
}

/// The first half of `MarkerlessTracker._icp.associate`: the points `q` (already in the model's camera frame,
/// `n x 3`) that fall inside the picture on a valid model pixel, their model vertices and normals, and which of
/// them lie within `dmax`. `k` is `[K00, K01, K02, K11, K12]`.
#[allow(clippy::too_many_arguments)]
pub fn associate(q: &[f64], k: [f64; 5], w: usize, h: usize, tvalid: &[bool], model: &Model, dmax: f64) -> Found {
    let n = q.len() / 3;
    let dd = dmax * dmax;
    let mut f = Found { sel: Vec::new(), q: Vec::new(), vt: Vec::new(), nt: Vec::new(), near: Vec::new() };
    let (wf, hf) = (w as f64, h as f64);
    for i in 0..n {
        let qi = &q[i * 3..i * 3 + 3];
        let z = qi[2];
        if !(z > 1e-6) {
            continue;
        }
        let u = (k[0] * qi[0] / z + k[1] * qi[1] / z + k[2]).round_ties_even();
        let v = (k[3] * qi[1] / z + k[4]).round_ties_even();
        if !(u >= 0.0 && u < wf && v >= 0.0 && v < hf) {
            continue;
        }
        let pix = (v as usize) * w + (u as usize);
        if !tvalid[pix] {
            continue;
        }
        let (vt, nt) = match model {
            Model::Maps { maps, rays } => {
                let m = &maps[pix * 4..pix * 4 + 4];
                let r = &rays[pix * 3..pix * 3 + 3];
                let d = m[0] as f64;
                ([r[0] * d, r[1] * d, r[2] * d], [m[1] as f64, m[2] as f64, m[3] as f64])
            }
            Model::Dense { v, n } => (
                [v[pix * 3], v[pix * 3 + 1], v[pix * 3 + 2]],
                [n[pix * 3], n[pix * 3 + 1], n[pix * 3 + 2]],
            ),
        };
        let diff = [qi[0] - vt[0], qi[1] - vt[1], qi[2] - vt[2]];
        f.sel.push(i as i64);
        f.q.extend_from_slice(qi);
        f.vt.extend_from_slice(&vt);
        f.nt.extend_from_slice(&nt);
        f.near.push(dot3(&diff, &diff) < dd);
    }
    f
}

/// The second half: `nr` is `N[sel] @ R.T` (BLAS, in Python). Keeps the points that are near and whose rotated source
/// normal and the model normal have a dot product above `cos`.
pub fn normal_gate(found: &Found, nr: &[f64], cos: f64) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let (mut q, mut v, mut n) = (Vec::new(), Vec::new(), Vec::new());
    for (i, &near) in found.near.iter().enumerate() {
        if near && dot3(&nr[i * 3..i * 3 + 3], &found.nt[i * 3..i * 3 + 3]) > cos {
            q.extend_from_slice(&found.q[i * 3..i * 3 + 3]);
            v.extend_from_slice(&found.vt[i * 3..i * 3 + 3]);
            n.extend_from_slice(&found.nt[i * 3..i * 3 + 3]);
        }
    }
    (q, v, n)
}

/// The rows of one Gauss-Newton step of `_icp`: the residuals `r = (Q - V) . N`, `J = [Q x N, N]` and the
/// Huber-weighted `Jw = J * w`, `w = 1` where `|r| <= huber`, else `huber / max(|r|, 1e-12)`.
pub fn icp_rows(q: &[f64], v: &[f64], nt: &[f64], huber: f64) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let n = q.len() / 3;
    let (mut r, mut j, mut jw) = (Vec::with_capacity(n), Vec::with_capacity(n * 6), Vec::with_capacity(n * 6));
    for i in 0..n {
        let (qi, vi, ni) = (&q[i * 3..i * 3 + 3], &v[i * 3..i * 3 + 3], &nt[i * 3..i * 3 + 3]);
        let diff = [qi[0] - vi[0], qi[1] - vi[1], qi[2] - vi[2]];
        let ri = dot3(&diff, ni);
        let ar = ri.abs();
        // np.maximum propagates a NaN; the comparison below then picks the else branch, as np.where does
        let m = if ar.is_nan() || ar > 1e-12 { ar } else { 1e-12 };
        let wg = if ar <= huber { 1.0 } else { huber / m };
        let c = cross(qi, ni);
        let row = [c[0], c[1], c[2], ni[0], ni[1], ni[2]];
        r.push(ri);
        j.extend_from_slice(&row);
        jw.extend(row.iter().map(|x| x * wg));
    }
    (r, j, jw)
}
