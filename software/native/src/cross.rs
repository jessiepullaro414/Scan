//! The crossing step of `extract_laser_lines` (`ohs/vision/laser.py`): points found by both families, and points of one
//! family near a line of the other. The same arithmetic as the Python code, number for number.
//!
//! The Python code asks scipy's `cKDTree` for the nearest point within a radius. Where two points are equally near
//! (to rounding), which one the tree names depends on how it is built, and that is not copied here: such a query,
//! or one that lies on the edge of the radius, makes the function give up (`Err(Ambiguous)`) and Python does the
//! step with its own tree. Everywhere else the nearest point is unique, and so is the answer.

use std::collections::HashMap;

/// A query whose answer depends on the order of scipy's tree: the caller falls back to Python.
#[derive(Debug)]
pub struct Ambiguous;

type P = (f64, f64);

/// The nearest points of a set within a radius, found through a grid of cells one radius wide.
struct Grid<'a> {
    pts: &'a [P],
    cell: f64,
    map: HashMap<(i64, i64), Vec<usize>>,
    ub2: f64,
}

/// What a nearest-point query found.
enum Found {
    None,
    /// The nearest point, with the others as near as it, to rounding.
    Hit(usize, Vec<usize>),
}

const EDGE: f64 = 1e-9; // how close to the radius counts as on its edge
const TIE: f64 = 1e-12; // how close two distances are to be one

impl<'a> Grid<'a> {
    fn new(pts: &'a [P], radius: f64) -> Self {
        let cell = radius * 1.001;
        let mut map: HashMap<(i64, i64), Vec<usize>> = HashMap::new();
        for (i, &(x, y)) in pts.iter().enumerate() {
            map.entry(((x / cell).floor() as i64, (y / cell).floor() as i64)).or_default().push(i);
        }
        Grid { pts, cell, map, ub2: radius * radius }
    }

    fn nearest(&self, q: P) -> Result<Found, Ambiguous> {
        let (cx, cy) = ((q.0 / self.cell).floor() as i64, (q.1 / self.cell).floor() as i64);
        let reach = self.ub2 * (1.0 + EDGE);
        let mut cand: Vec<(f64, usize)> = Vec::new();
        for gx in cx - 1..=cx + 1 {
            for gy in cy - 1..=cy + 1 {
                if let Some(v) = self.map.get(&(gx, gy)) {
                    for &i in v {
                        let (dx, dy) = (self.pts[i].0 - q.0, self.pts[i].1 - q.1);
                        let d2 = dx * dx + dy * dy;
                        if d2 <= reach {
                            cand.push((d2, i));
                        }
                    }
                }
            }
        }
        if cand.is_empty() {
            return Ok(Found::None);
        }
        let mut best = cand[0];
        for &c in &cand[1..] {
            if c.0 < best.0 || (c.0 == best.0 && c.1 < best.1) {
                best = c;
            }
        }
        if best.0 >= self.ub2 * (1.0 - EDGE) {
            return if best.0 > reach { Ok(Found::None) } else { Err(Ambiguous) };
        }
        let lim = best.0 + best.0 * TIE + 1e-24;
        let ties: Vec<usize> = cand.iter().filter(|c| c.1 != best.1 && c.0 <= lim).map(|c| c.1).collect();
        Ok(Found::Hit(best.1, ties))
    }
}

/// `_unit`: the direction `(dx, dy)` scaled to length 1 as NumPy does it.
#[inline]
fn unit(dx: f64, dy: f64) -> P {
    let n = (dx * dx + dy * dy).sqrt();
    (dx / n, dy / n)
}

#[inline]
fn cross2(a: P, b: P) -> f64 {
    a.0 * b.1 - a.1 * b.0
}

/// `_family_duplicates`: `(dup_v, dup_h)`, points found by both families (one line near 45 degrees).
pub fn family_duplicates(vert: &[P], slope_v: &[f64], horz: &[P], slope_h: &[f64], tol: f64) -> Result<(Vec<bool>, Vec<bool>), Ambiguous> {
    let mut dup_v = vec![false; vert.len()];
    let mut dup_h = vec![false; horz.len()];
    let grid = Grid::new(horz, tol);
    for (i, &q) in vert.iter().enumerate() {
        if let Found::Hit(j, ties) = grid.nearest(q)? {
            if !ties.is_empty() {
                return Err(Ambiguous);
            }
            if slope_v[i].abs() > slope_h[j].abs() {
                dup_v[i] = true;
            } else {
                dup_h[j] = true;
            }
        }
    }
    Ok((dup_v, dup_h))
}

/// `_near_other_line`: the mask of `pts` within `radius` of the other line where the two cross. A point is `(u, v)`;
/// the other line is a function `u(v)` (`other_vertical`) or `v(u)`.
#[allow(clippy::too_many_arguments)]
pub fn near_other_line(pts: &[P], dirs: &[P], other: &[P], other_dirs: &[P], other_vertical: bool, radius: f64, sin_cross: f64) -> Result<Vec<bool>, Ambiguous> {
    let mut near = vec![false; pts.len()];
    if pts.is_empty() || other.is_empty() {
        return Ok(near);
    }
    let grid = Grid::new(other, radius);
    for (i, &q) in pts.iter().enumerate() {
        if let Found::Hit(k, ties) = grid.nearest(q)? {
            let crosses = |k: usize| cross2(dirs[i], other_dirs[k]).abs() >= sin_cross;
            let c = crosses(k);
            if ties.iter().any(|&t| crosses(t) != c) {
                return Err(Ambiguous);
            }
            near[i] = c;
        }
    }
    if other.len() < 2 {
        return Ok(near);
    }
    let (ot, oc): (Vec<f64>, Vec<f64>) = if other_vertical { (other.iter().map(|p| p.1).collect(), other.iter().map(|p| p.0).collect()) } else { (other.iter().map(|p| p.0).collect(), other.iter().map(|p| p.1).collect()) };
    let mut order: Vec<usize> = (0..ot.len()).collect();
    order.sort_by(|&a, &b| ot[a].partial_cmp(&ot[b]).unwrap_or(std::cmp::Ordering::Equal)); // stable
    let ot: Vec<f64> = order.iter().map(|&i| ot[i]).collect();
    let oc: Vec<f64> = order.iter().map(|&i| oc[i]).collect();
    for (i, &q) in pts.iter().enumerate() {
        let (qt, qc) = if other_vertical { (q.1, q.0) } else { (q.0, q.1) };
        let at = ot.partition_point(|&x| x < qt).clamp(1, ot.len() - 1);
        let (t0, t1, c0, c1) = (ot[at - 1], ot[at], oc[at - 1], oc[at]);
        let span = t1 - t0;
        let bridge = qt >= t0 && qt <= t1 && span > 0.0 && span <= 4.0 * radius;
        let slope = (c1 - c0) / if span > 0.0 { span } else { 1.0 };
        let dperp = (qc - (c0 + slope * (qt - t0))).abs() / (1.0 + slope * slope).sqrt();
        let chord = if other_vertical { unit(slope, 1.0) } else { unit(1.0, slope) };
        let crossing = cross2(dirs[i], chord).abs() >= sin_cross;
        near[i] = near[i] || (bridge && dperp < radius && crossing);
    }
    Ok(near)
}

/// `_chains`: the point indices of each line of one family (several lines).
fn chains(t: &[f64], c: &[f64], slope: &[f64], seg: &[i64], max_bridge: f64) -> Vec<Vec<usize>> {
    let n_pts = seg.len();
    if n_pts == 0 {
        return Vec::new();
    }
    let mut first = vec![0_usize];
    for k in 1..n_pts {
        if seg[k] != seg[k - 1] {
            first.push(k);
        }
    }
    let n = first.len();
    let last: Vec<usize> = (0..n).map(|a| if a + 1 < n { first[a + 1] - 1 } else { n_pts - 1 }).collect();
    let mut links: Vec<(f64, usize, usize)> = Vec::new();
    for a in 0..n {
        let ea = last[a];
        for b in 0..n {
            let sb = first[b];
            let dt = t[sb] - t[ea];
            if b == a || dt <= 0.0 || dt > max_bridge {
                continue;
            }
            let miss = (c[sb] - (c[ea] + slope[ea] * dt)).abs();
            let lim = if 0.05 * dt > 3.0 { 0.05 * dt } else { 3.0 };
            if miss <= lim {
                links.push((miss, a, b));
            }
        }
    }
    links.sort_by(|x, y| x.0.partial_cmp(&y.0).unwrap_or(std::cmp::Ordering::Equal).then(x.1.cmp(&y.1)).then(x.2.cmp(&y.2)));
    let mut nxt = vec![usize::MAX; n];
    let mut has_prev = vec![false; n];
    for &(_, a, b) in &links {
        if nxt[a] == usize::MAX && !has_prev[b] {
            nxt[a] = b;
            has_prev[b] = true;
        }
    }
    let mut out = Vec::new();
    for a in 0..n {
        if has_prev[a] {
            continue;
        }
        let mut idx = Vec::new();
        let mut s = a;
        while s != usize::MAX {
            idx.extend(first[s]..=last[s]);
            s = nxt[s];
        }
        out.push(idx);
    }
    out
}

/// `_near_other_lines`: `near_other_line` for a family holding several lines, line by line.
#[allow(clippy::too_many_arguments)]
pub fn near_other_lines(pts: &[P], dirs: &[P], other: &[P], other_dirs: &[P], other_slope: &[f64], other_seg: &[i64], other_vertical: bool, radius: f64, sin_cross: f64) -> Result<Vec<bool>, Ambiguous> {
    let mut near = vec![false; pts.len()];
    if pts.is_empty() || other.is_empty() {
        return Ok(near);
    }
    let ot: Vec<f64> = other.iter().map(|p| if other_vertical { p.1 } else { p.0 }).collect();
    let oc: Vec<f64> = other.iter().map(|p| if other_vertical { p.0 } else { p.1 }).collect();
    let qt: Vec<f64> = pts.iter().map(|p| if other_vertical { p.1 } else { p.0 }).collect();
    let qc: Vec<f64> = pts.iter().map(|p| if other_vertical { p.0 } else { p.1 }).collect();
    for idx in chains(&ot, &oc, other_slope, other_seg, 4.0 * radius) {
        let t: Vec<f64> = idx.iter().map(|&i| ot[i]).collect();
        let c: Vec<f64> = idx.iter().map(|&i| oc[i]).collect();
        let mut reach = radius;
        if idx.len() > 1 {
            let mut order: Vec<usize> = (0..t.len()).collect();
            order.sort_by(|&a, &b| t[a].partial_cmp(&t[b]).unwrap_or(std::cmp::Ordering::Equal));
            let mut top: Option<f64> = None; // the steepest chord
            for w in order.windows(2) {
                let (dt, dc) = (t[w[1]] - t[w[0]], c[w[1]] - c[w[0]]);
                if dt > 0.0 && dt <= 4.0 * radius {
                    let s = (dc / dt).abs();
                    top = Some(match top {
                        Some(m) if !(s > m || s.is_nan()) => m,
                        _ => s,
                    });
                }
            }
            if let Some(m) = top {
                reach *= (1.0 + m * m).sqrt();
            }
        }
        reach = 1.001 * reach + 1e-6;
        let (tmin, tmax) = (t.iter().copied().fold(f64::INFINITY, f64::min), t.iter().copied().fold(f64::NEG_INFINITY, f64::max));
        let (cmin, cmax) = (c.iter().copied().fold(f64::INFINITY, f64::min), c.iter().copied().fold(f64::NEG_INFINITY, f64::max));
        let sel: Vec<usize> = (0..pts.len()).filter(|&i| qt[i] >= tmin - reach && qt[i] <= tmax + reach && qc[i] >= cmin - reach && qc[i] <= cmax + reach).collect();
        if sel.is_empty() {
            continue;
        }
        let sp: Vec<P> = sel.iter().map(|&i| pts[i]).collect();
        let sd: Vec<P> = sel.iter().map(|&i| dirs[i]).collect();
        let op: Vec<P> = idx.iter().map(|&i| other[i]).collect();
        let od: Vec<P> = idx.iter().map(|&i| other_dirs[i]).collect();
        let m = near_other_line(&sp, &sd, &op, &od, other_vertical, radius, sin_cross)?;
        for (&i, &hit) in sel.iter().zip(&m) {
            near[i] = near[i] || hit;
        }
    }
    Ok(near)
}

/// What `extract_laser_lines` does between the two families' lines and `_revalidate`: `(keep_v, keep_h)`.
#[allow(clippy::too_many_arguments)]
pub fn cross_stage(vert: &[P], slv: &[f64], segv: &[i64], horz: &[P], slh: &[f64], segh: &[i64], multi: bool, cross_radius: f64, sin_cross: f64, tol: f64) -> Result<(Vec<bool>, Vec<bool>), Ambiguous> {
    let (dup_v, dup_h) = family_duplicates(vert, slv, horz, slh, tol)?;
    let mut keep_v: Vec<bool> = dup_v.iter().map(|d| !d).collect();
    let mut keep_h: Vec<bool> = dup_h.iter().map(|d| !d).collect();
    if cross_radius > 0.0 {
        let dir_v: Vec<P> = slv.iter().map(|&s| unit(s, 1.0)).collect(); // (du, dv) of the vertical line
        let dir_h: Vec<P> = slh.iter().map(|&s| unit(1.0, s)).collect();
        let (nv, nh) = if multi {
            (
                near_other_lines(vert, &dir_v, horz, &dir_h, slh, segh, false, cross_radius, sin_cross)?,
                near_other_lines(horz, &dir_h, vert, &dir_v, slv, segv, true, cross_radius, sin_cross)?,
            )
        } else {
            (
                near_other_line(vert, &dir_v, horz, &dir_h, false, cross_radius, sin_cross)?,
                near_other_line(horz, &dir_h, vert, &dir_v, true, cross_radius, sin_cross)?,
            )
        };
        for (k, n) in keep_v.iter_mut().zip(&nv) {
            *k = *k && !n;
        }
        for (k, n) in keep_h.iter_mut().zip(&nh) {
            *k = *k && !n;
        }
    }
    Ok((keep_v, keep_h))
}
