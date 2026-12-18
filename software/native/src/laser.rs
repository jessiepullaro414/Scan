//! The laser line extraction's inner steps (`ohs/vision/laser.py`), the same arithmetic number for number.

/// `_row_candidates`: up to `n` ridge candidates per row among the columns `b .. w - b`: local maxima of the
/// response over `radius` columns either side, at least `thr`, the strongest first. `(row, column)` by row, then
/// column.
pub fn row_candidates(resp: &[f32], h: usize, w: usize, b: usize, thr: f32, n: usize, radius: i64) -> (Vec<i64>, Vec<i64>) {
    let (mut rows, mut cols) = (Vec::new(), Vec::new());
    let mut hot: Vec<(i64, f32)> = Vec::new(); // one row's samples at or above the threshold: (column, value)
    let mut top: Vec<(i64, f32)> = Vec::new();
    let mut cand: Vec<(i64, f32, bool)> = Vec::new();
    for r in 0..h {
        let line = &resp[r * w + b..r * w + w - b];
        hot.clear();
        for (c, &v) in line.iter().enumerate() {
            if v >= thr {
                hot.push((c as i64, v));
            }
        }
        if hot.is_empty() {
            continue;
        }
        // a local maximum has no larger sample within the radius in its row
        top.clear();
        for i in 0..hot.len() {
            let (c, v) = hot[i];
            let mut is_top = true;
            let mut k = i;
            while k > 0 && c - hot[k - 1].0 <= radius {
                k -= 1;
                if hot[k].1 > v {
                    is_top = false;
                    break;
                }
            }
            let mut k = i + 1;
            while is_top && k < hot.len() && hot[k].0 - c <= radius {
                if hot[k].1 > v {
                    is_top = false;
                }
                k += 1;
            }
            if is_top {
                top.push((c, v));
            }
        }
        // a flat top gives equal neighbours: the first of the candidates within the radius stays
        cand.clear();
        for i in 0..top.len() {
            if i == 0 || top[i].0 - top[i - 1].0 > radius {
                cand.push((top[i].0, top[i].1, false));
            }
        }
        // the n strongest (of equal ones the first)
        for _ in 0..n {
            let mut best: Option<usize> = None;
            for (i, &(_, v, taken)) in cand.iter().enumerate() {
                if !taken && best.map_or(true, |q| v > cand[q].1) {
                    best = Some(i);
                }
            }
            match best {
                Some(i) => cand[i].2 = true,
                None => break,
            }
        }
        for &(c, _, taken) in cand.iter() {
            if taken {
                rows.push(r as i64);
                cols.push(c + b as i64);
            }
        }
    }
    (rows, cols)
}

/// `_half_level_centres` for one window `img[t, j - W ..= j + W]`: `(centre, contrast, width, ok)`.
#[inline]
fn half_level(img: &[u8], w: usize, t: usize, j: i64, win: usize, p: &mut [f32]) -> (f64, f64, f64, bool) {
    let n = 2 * win + 1;
    let start = t * w + (j as usize - win);
    for (dst, &src) in p.iter_mut().zip(&img[start..start + n]) {
        *dst = src as f32;
    }
    // the first of the largest among the three middle samples
    let mut k0 = win - 1;
    for k in win..=win + 1 {
        if p[k] > p[k0] {
            k0 = k;
        }
    }
    let pk = p[k0];
    let big = 3.0e38_f32;
    let (mut m_left, mut m_right) = (big, big);
    for &v in &p[..k0] {
        if v < m_left {
            m_left = v;
        }
    }
    for &v in &p[k0 + 1..] {
        if v < m_right {
            m_right = v;
        }
    }
    let bkg = if m_left > m_right { m_left } else { m_right };
    let level = bkg + 0.5_f32 * (pk - bkg);
    // the run of samples at or above the level around k0
    let mut left_run = 0_i64;
    let mut k = k0 as i64;
    while k >= 0 && p[k as usize] >= level {
        left_run += 1;
        k -= 1;
    }
    let mut right_run = 0_i64;
    let mut k = k0;
    while k < n && p[k] >= level {
        right_run += 1;
        k += 1;
    }
    let a = k0 as i64 - left_run; // the last sample below the level on the left
    let bb = k0 as i64 + right_run; // the first sample below the level on the right
    let two_w = 2 * win as i64;
    let ok = a >= 0 && bb <= two_w && pk > bkg;
    let a = a.clamp(0, two_w - 1) as usize;
    let bb = bb.clamp(1, two_w) as usize;
    let (pa, pa1, pb, pb1) = (p[a], p[a + 1], p[bb], p[bb - 1]);
    let tiny = 1e-6_f32;
    let da = pa1 - pa;
    let db = pb1 - pb;
    let xl = a as f64 + ((level - pa) / if da > tiny { da } else { tiny }) as f64;
    let xr = bb as f64 - ((level - pb) / if db > tiny { db } else { tiny }) as f64;
    let centre = (j - win as i64) as f64 + 0.5 * (xl + xr);
    (centre, (pk - bkg) as f64, xr - xl, ok)
}

/// The centres of `_extract_axis`: each candidate's half-level centre, taken again where the first estimate moves
/// the window, then kept when it is sound, has `min_contrast` and lies within the window. `(t, c, contrast, width)`.
pub fn centres(img: &[u8], w: usize, t: &[i64], j: &[i64], win: usize, b: usize, min_contrast: f64) -> (Vec<i64>, Vec<f64>, Vec<f64>, Vec<f64>) {
    let mut p = vec![0.0_f32; 2 * win + 1];
    let (lo, hi) = (b as i64, (w - b - 1) as i64);
    let (mut to, mut co, mut cono, mut wido) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
    for (&ti, &ji) in t.iter().zip(j) {
        let (mut c, mut con, mut wid, mut ok) = half_level(img, w, ti as usize, ji, win, &mut p);
        let first = if ok { c } else { ji as f64 };
        let j2 = (first.round_ties_even() as i64).clamp(lo, hi);
        if j2 != ji {
            (c, con, wid, ok) = half_level(img, w, ti as usize, j2, win, &mut p);
        }
        if ok && con >= min_contrast && (c - j2 as f64).abs() <= (win as f64 - 1.0) {
            to.push(ti);
            co.push(c);
            cono.push(con);
            wido.push(wid);
        }
    }
    (to, co, cono, wido)
}

/// One followed line of `_link_rows`: its last row and centre, slope, points so far and its last `hist` points.
struct Track {
    t: i64,
    c: f64,
    slope: f64,
    label: i64,
    real: usize,
    recent: std::collections::VecDeque<(i64, f64)>,
}

/// `_link_rows`: the row-by-row linking of candidates into tracks (sorted by `t`, several per row). The label of
/// each candidate's track, -1 for a dropped one. The same decisions from the same floating-point operations.
pub fn link_rows(t: &[i64], c: &[f64], sep: f64, gap: i64, step: f64, hist: usize, rad: i64) -> Vec<i64> {
    use std::collections::{HashMap, HashSet};
    let n = t.len();
    let mut labs = vec![-1_i64; n];
    if n == 0 {
        return labs;
    }
    // one ridge: a row's candidates closer than the NMS radius
    let mut drop = vec![false; n];
    for k in 1..n {
        if t[k] == t[k - 1] && (c[k] - c[k - 1]).abs() < rad as f64 && !drop[k - 1] {
            drop[k] = true;
        }
    }
    let mut tracks: Vec<Track> = Vec::new();
    let mut n_tracks = 0_i64;
    let mut together: HashMap<(i64, i64), (i64, i64)> = HashMap::new(); // pair of labels -> (last row with both, rows with both)
    let mut merging: HashSet<(i64, i64)> = HashSet::new();
    let mut pred: Vec<f64> = Vec::new();
    let mut busy_t: Vec<bool> = Vec::new();
    let mut busy_c = vec![false; n];
    let mut pairs: Vec<(f64, usize, usize)> = Vec::new();
    let mut here: Vec<i64> = Vec::new();
    let mut cands: Vec<usize> = Vec::new();
    let mut i = 0;
    while i < n {
        let row = t[i];
        let mut k1 = i + 1;
        while k1 < n && t[k1] == row {
            k1 += 1;
        }
        cands.clear();
        cands.extend((i..k1).filter(|&k| !drop[k]));
        tracks.retain(|tr| row - tr.t <= gap);
        let nt = tracks.len();
        pred.clear();
        pred.extend(tracks.iter().map(|tr| tr.c + tr.slope * (row - tr.t) as f64));
        busy_t.clear();
        busy_t.resize(nt, false);
        // two lines closer than the separation: drop what is near them, carry both on
        let mut still: HashSet<(i64, i64)> = HashSet::new();
        for a in 0..nt {
            for b in a + 1..nt {
                if (pred[a] - pred[b]).abs() >= sep {
                    continue;
                }
                let (la, lb) = (tracks[a].label, tracks[b].label);
                let key = if la < lb { (la, lb) } else { (lb, la) };
                if !merging.contains(&key) {
                    if tracks[a].real < hist || tracks[b].real < hist {
                        continue;
                    }
                    match together.get(&key) {
                        Some(&(last, cnt)) if row - last <= gap && cnt >= 3 => {}
                        _ => continue,
                    }
                }
                still.insert(key);
                for q in [a, b] {
                    busy_t[q] = true;
                    for &k in &cands {
                        if (c[k] - pred[q]).abs() < sep {
                            busy_c[k] = true;
                        }
                    }
                }
            }
        }
        for q in 0..nt {
            if busy_t[q] {
                tracks[q].c = pred[q]; // coast
                tracks[q].t = row;
            }
        }
        merging = still;
        // the rest: best prediction first
        pairs.clear();
        for &k in &cands {
            if busy_c[k] {
                continue;
            }
            let ck = c[k];
            for q in 0..nt {
                if !busy_t[q] {
                    let e = (ck - pred[q]).abs();
                    if e <= step * (row - tracks[q].t) as f64 + 0.3 {
                        pairs.push((e, q, k));
                    }
                }
            }
        }
        if pairs.len() > 1 {
            pairs.sort_by(|x, y| x.0.partial_cmp(&y.0).unwrap_or(std::cmp::Ordering::Equal).then(x.1.cmp(&y.1)).then(x.2.cmp(&y.2)));
        }
        for &(_, q, k) in &pairs {
            if busy_t[q] || busy_c[k] {
                continue;
            }
            busy_t[q] = true;
            busy_c[k] = true;
            let tr = &mut tracks[q];
            tr.recent.push_back((row, c[k]));
            if tr.recent.len() > hist {
                tr.recent.pop_front();
            }
            let (t0, c0) = tr.recent[0];
            if row - t0 >= 3 {
                tr.slope = (c[k] - c0) / (row - t0) as f64;
            }
            tr.t = row;
            tr.c = c[k];
            tr.real += 1;
            labs[k] = tr.label;
        }
        here.clear();
        for &k in &cands {
            if !busy_c[k] {
                tracks.push(Track { t: row, c: c[k], slope: 0.0, label: n_tracks, real: 1, recent: std::collections::VecDeque::from([(row, c[k])]) });
                labs[k] = n_tracks;
                n_tracks += 1;
            }
            if labs[k] >= 0 {
                here.push(labs[k]);
            }
        }
        if here.len() > 1 {
            here.sort_unstable();
            for a in 0..here.len() {
                for b in a + 1..here.len() {
                    let e = together.entry((here[a], here[b])).or_insert((row, 0));
                    e.0 = row;
                    e.1 += 1;
                }
            }
        }
        i = k1;
    }
    labs
}

/// `_link_tracks` after the validation: the labels of `link_rows`, then every point dropped that lies in the same
/// row as a point of another track of `min_segment` points or more, closer than `sep`.
pub fn link_tracks(t: &[i64], c: &[f64], sep: f64, gap: i64, step: f64, hist: usize, rad: i64, min_segment: f64) -> Vec<i64> {
    let mut lab = link_rows(t, c, sep, gap, step, hist, rad);
    let n = lab.len();
    let mut count = vec![0_i64; lab.iter().copied().max().map_or(0, |m| (m + 1).max(0) as usize)];
    for &l in &lab {
        if l >= 0 {
            count[l as usize] += 1;
        }
    }
    let long: Vec<bool> = lab.iter().map(|&l| l >= 0 && count[l as usize] as f64 >= min_segment).collect();
    let mut close = vec![false; n];
    for k in 1..n {
        if t[k] == t[k - 1] && (c[k] - c[k - 1]).abs() < sep && long[k] && long[k - 1] && lab[k] != lab[k - 1] {
            close[k] = true;
            close[k - 1] = true;
        }
    }
    for k in 0..n {
        if close[k] {
            lab[k] = -1;
        }
    }
    lab
}

/// What `_extract_axis` holds between the linking and the end: one entry per point, all arrays the same length.
pub struct Axis {
    pub t: Vec<i64>,
    pub c: Vec<f64>,
    pub con: Vec<f64>,
    pub wid: Vec<f64>,
    pub seg: Vec<i64>,
    pub slope: Vec<f64>,
}

/// The numbers `refine` takes from `LaserParams`.
pub struct Refine {
    pub multi: bool,
    pub max_step: f64,
    pub max_gap: f64,
    pub min_segment: f64,
    pub width_tol: f64,
    pub rel_contrast: f64,
    pub smooth_half: i64,
    pub smooth: bool,
    pub outlier_px: f64,
    pub max_slope: f64,
    pub end_trim: i64, // -1: the ends are not trimmed
}

fn select<T: Copy>(v: &mut Vec<T>, keep: &[bool]) {
    let mut i = 0;
    v.retain(|_| {
        i += 1;
        keep[i - 1]
    });
}

impl Axis {
    fn filter_keep(&mut self, keep: &[bool]) {
        select(&mut self.t, keep);
        select(&mut self.c, keep);
        select(&mut self.con, keep);
        select(&mut self.wid, keep);
        select(&mut self.seg, keep);
    }

    fn filter(&mut self, keep: &[bool]) {
        select(&mut self.t, keep);
        select(&mut self.c, keep);
        select(&mut self.con, keep);
        select(&mut self.wid, keep);
        select(&mut self.slope, keep);
        select(&mut self.seg, keep);
    }

    /// `relink` of `_extract_axis`: the optional mask first, then the segments split (`multi`) or linked afresh,
    /// the ones under `min_segment` points dropped, the labels counted from 0 again. False when nothing is left.
    fn relink(&mut self, mask: Option<&[bool]>, p: &Refine) -> bool {
        if let Some(m) = mask {
            self.filter(m);
        }
        let n = self.t.len();
        let mut lab = vec![0_i64; n];
        for k in 1..n {
            let dt = self.t[k] - self.t[k - 1];
            let dc = (self.c[k] - self.c[k - 1]).abs();
            let brk = if p.multi {
                self.seg[k] != self.seg[k - 1] || dt as f64 > p.max_gap + 1.0 || dc > p.max_step * (dt.abs() as f64) + 0.3
            } else {
                dt as f64 > p.max_gap + 1.0 || dc > p.max_step * dt as f64 + 0.3
            };
            lab[k] = lab[k - 1] + brk as i64;
        }
        let mut size = vec![0_i64; if n == 0 { 0 } else { (lab[n - 1] + 1) as usize }];
        for &l in &lab {
            size[l as usize] += 1;
        }
        let keep: Vec<bool> = lab.iter().map(|&l| size[l as usize] as f64 >= p.min_segment).collect();
        self.filter(&keep);
        let mut kept_lab = lab;
        select(&mut kept_lab, &keep);
        // the labels left, counted from 0 (`np.unique(..., return_inverse=True)`; the labels only ever increase)
        let mut next = -1_i64;
        let mut prev = -1_i64;
        for (s, &l) in self.seg.iter_mut().zip(&kept_lab) {
            if l != prev {
                next += 1;
                prev = l;
            }
            *s = next;
        }
        !self.t.is_empty()
    }
}

/// `_seg_median`: the median of `values` over each point's segment (labels 0..K-1 in runs, ascending).
fn seg_median(values: &[f64], seg: &[i64]) -> Vec<f64> {
    let n = values.len();
    let mut out = vec![0.0; n];
    let mut i = 0;
    let mut buf: Vec<f64> = Vec::new();
    while i < n {
        let mut j = i + 1;
        while j < n && seg[j] == seg[i] {
            j += 1;
        }
        buf.clear();
        buf.extend_from_slice(&values[i..j]);
        buf.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        let m = buf.len();
        let med = 0.5 * (buf[(m - 1) / 2] + buf[m / 2]);
        out[i..j].fill(med);
        i = j;
    }
    out
}

/// `np.convolve(x, k, "same")` (k shorter, odd length) as NumPy does it for float64 on this kind of input: each
/// output a sum over the taps in order, from 0.0, one multiply and one add each, no fused multiply-add.
pub fn convolve_same(x: &[f64], k: &[f64], out: &mut [f64]) {
    let m = k.len();
    let off = (m - 1) / 2;
    let n = x.len();
    for i in 0..n {
        let mut s = 0.0_f64;
        // flipped kernel: tap q multiplies x[i - off + q] by k[m - 1 - q]
        let q0 = off.saturating_sub(i);
        let q1 = m.min(n + off - i);
        for q in q0..q1 {
            s += x[i + q - off] * k[m - 1 - q];
        }
        out[i] = s;
    }
}

/// `_local_linear_fit`: `(value, slope)` per point. `g`, `neg_dg` and `ddg` are the kernel `g`, `-d * g` and
/// `d * d * g` as Python computes them (`exp` is NumPy's own, so it is not redone here).
fn local_linear_fit(t: &[i64], c: &[f64], w: &[f64], seg: &[i64], half: usize, g: &[f64], neg_dg: &[f64], ddg: &[f64]) -> (Vec<f64>, Vec<f64>) {
    let n = t.len();
    let k = seg[n - 1] as usize + 1; // the labels are 0..K-1
    let mut t0 = vec![0_i64; n];
    for i in 0..n {
        t0[i] = if i == 0 || seg[i] != seg[i - 1] { t[i] } else { t0[i - 1] };
    }
    let mut span_end = vec![0_i64; k];
    for i in 0..n {
        let s = seg[i] as usize;
        span_end[s] = span_end[s].max(t[i] - t0[i]);
    }
    let pad = half as i64 + 1;
    let mut offsets = vec![0_i64; k];
    offsets[0] = pad;
    for s in 1..k {
        offsets[s] = offsets[s - 1] + span_end[s - 1] + 1 + pad;
    }
    let len = (offsets[k - 1] + span_end[k - 1] + 1 + pad) as usize;
    let pos: Vec<usize> = (0..n).map(|i| (offsets[seg[i] as usize] + (t[i] - t0[i])) as usize).collect();
    let mut wd = vec![0.0_f64; len];
    let mut cd = vec![0.0_f64; len];
    for i in 0..n {
        wd[pos[i]] = w[i];
        cd[pos[i]] = c[i] * w[i];
    }
    let mut buf = vec![0.0_f64; len];
    let mut conv = |x: &[f64], kern: &[f64]| -> Vec<f64> {
        convolve_same(x, kern, &mut buf);
        pos.iter().map(|&p| buf[p]).collect()
    };
    let s0 = conv(&wd, g);
    let s1 = conv(&wd, neg_dg);
    let s2 = conv(&wd, ddg);
    let t0v = conv(&cd, g);
    let t1v = conv(&cd, neg_dg);
    let mut value = vec![0.0; n];
    let mut slope = vec![0.0; n];
    for i in 0..n {
        let det = s0[i] * s2[i] - s1[i] * s1[i];
        let m = if s0[i].is_nan() || s0[i] > 1e-12 { s0[i] } else { 1e-12 };
        let ok = det > 1e-9 * (m * m);
        let lin = (s2[i] * t0v[i] - s1[i] * t1v[i]) / det;
        let sl = (s0[i] * t1v[i] - s1[i] * t0v[i]) / det;
        let cst = t0v[i] / s0[i];
        value[i] = if s0[i] > 0.0 {
            if ok {
                lin
            } else {
                cst
            }
        } else {
            c[i]
        };
        slope[i] = if ok { sl } else { 0.0 };
    }
    (value, slope)
}

/// `_trim_ends`: false for the `n` points at both ends of every segment.
fn trim_ends(seg: &[i64], n: usize) -> Vec<bool> {
    let len = seg.len();
    let mut keep = vec![false; len];
    let mut i = 0;
    while i < len {
        let mut j = i + 1;
        while j < len && seg[j] == seg[i] {
            j += 1;
        }
        for k in i..j {
            keep[k] = k - i >= n && (j - 1 - k) >= n;
        }
        i = j;
    }
    keep
}

/// `np.maximum(x, floor)`.
#[inline]
fn np_max(x: f64, floor: f64) -> f64 {
    if x.is_nan() || x > floor {
        x
    } else {
        floor
    }
}

/// The end of `_extract_axis`, from the first `relink` on: the segments checked, thinned by width and by strength,
/// fitted along, split again and trimmed. `None` where Python returns the empty result.
pub fn refine(mut a: Axis, p: &Refine, g: &[f64], neg_dg: &[f64], ddg: &[f64]) -> Option<Axis> {
    a.slope = vec![0.0; a.t.len()];
    if !a.relink(None, p) {
        return None;
    }
    if p.width_tol > 0.0 {
        let med_w = seg_median(&a.wid, &a.seg);
        let mask: Vec<bool> = a.wid.iter().zip(&med_w).map(|(&w, &m)| (w - m).abs() <= np_max(p.width_tol * m, 1.0)).collect();
        if !a.relink(Some(&mask), p) {
            return None;
        }
    }
    if p.rel_contrast > 0.0 {
        let strength = seg_median(&a.con, &a.seg);
        let top = strength.iter().copied().fold(f64::NEG_INFINITY, |m, v| if v > m || v.is_nan() { v } else { m });
        let mask: Vec<bool> = strength.iter().map(|&s| s >= p.rel_contrast * top).collect();
        if !a.relink(Some(&mask), p) {
            return None;
        }
    }
    let half = if p.smooth_half > 0 { p.smooth_half as usize } else { 3 };
    let mut wts = vec![1.0_f64; a.t.len()];
    let mut fit = Vec::new();
    for _ in 0..if p.smooth_half > 0 { 2 } else { 1 } {
        let (f, s) = local_linear_fit(&a.t, &a.c, &wts, &a.seg, half, g, neg_dg, ddg);
        fit = f;
        a.slope = s;
        if p.smooth_half > 0 {
            wts = a.c.iter().zip(&fit).map(|(&c, &f)| if (c - f).abs() < p.outlier_px { 1.0 } else { 0.0 }).collect();
        }
    }
    let good: Vec<bool> = wts.iter().zip(&a.slope).map(|(&w, &s)| w > 0.0 && s.abs() <= p.max_slope).collect();
    if p.smooth_half > 0 && p.smooth {
        a.c = fit;
    }
    if !a.relink(Some(&good), p) {
        return None;
    }
    if p.end_trim >= 0 {
        let keep = trim_ends(&a.seg, p.end_trim as usize);
        if !a.relink(Some(&keep), p) {
            return None;
        }
    }
    Some(a)
}

/// The numbers `axis_tail` takes from `LaserParams`.
pub struct Tail {
    pub family_sep: f64,
    pub nms_radius: i64,
    pub refine: Refine,
}

/// `_extract_axis` from the centres on: several candidates per row are linked into tracks (`link_tracks`), else
/// the isolated single-row jumps (dots) are dropped; then `refine`. `None` where Python returns the empty result.
pub fn axis_tail(t: Vec<i64>, c: Vec<f64>, con: Vec<f64>, wid: Vec<f64>, p: &Tail, g: &[f64], neg_dg: &[f64], ddg: &[f64]) -> Option<Axis> {
    let n = t.len();
    let r = &p.refine;
    let mut a = Axis { t, c, con, wid, seg: vec![0; n], slope: Vec::new() };
    if r.multi {
        // several candidates per row: link them into tracks, drop where two lines merge
        let lab = link_tracks(&a.t, &a.c, p.family_sep, r.max_gap.trunc() as i64 + 1, r.max_step, 8, p.nms_radius, r.min_segment);
        let keep: Vec<bool> = lab.iter().map(|&l| l >= 0).collect();
        a.seg = lab;
        a.filter_keep(&keep);
        // contiguous runs, one per track, along t (`np.lexsort((t, seg))`: stable)
        let mut order: Vec<usize> = (0..a.t.len()).collect();
        order.sort_by_key(|&i| (a.seg[i], a.t[i]));
        a.t = order.iter().map(|&i| a.t[i]).collect();
        a.c = order.iter().map(|&i| a.c[i]).collect();
        a.con = order.iter().map(|&i| a.con[i]).collect();
        a.wid = order.iter().map(|&i| a.wid[i]).collect();
        a.seg = order.iter().map(|&i| a.seg[i]).collect();
    } else {
        // isolated single-row jumps (dots) before linking
        let jump = 2.0 * r.max_step;
        let keep: Vec<bool> = (0..n)
            .map(|k| {
                let dprev = if k == 0 { f64::NAN } else { (a.c[k] - a.c[k - 1]).abs() };
                let dnext = if k + 1 == n { f64::NAN } else { (a.c[k + 1] - a.c[k]).abs() };
                !(dprev > jump && dnext > jump)
            })
            .collect();
        a.filter_keep(&keep);
    }
    refine(a, r, g, neg_dg, ddg)
}

/// `np.median` of float32 samples, as NumPy gives it: the middle one, or for an even count the float32 mean of the
/// two in the middle (their float32 sum, halved).
fn median_f32(v: &mut [f32]) -> f32 {
    v.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let n = v.len();
    if n % 2 == 1 {
        v[n / 2]
    } else {
        (v[n / 2 - 1] + v[n / 2]) / 2.0
    }
}

/// The adaptive floor of `_extract_axis`: a robust (median / MAD) noise estimate on about 5000 samples of the
/// response between the borders; `max(min_response, median + noise_k * noise)`. `None` for an empty sample.
pub fn noise_threshold(resp: &[f32], h: usize, w: usize, b: usize, min_response: f64, noise_k: f64) -> Option<f64> {
    let (iw, step_r, step_c) = (w - 2 * b, (h / 60).max(1), ((w - 2 * b) / 80).max(1));
    let mut sub: Vec<f32> = Vec::new();
    for r in (0..h).step_by(step_r) {
        for c in (0..iw).step_by(step_c) {
            sub.push(resp[r * w + b + c]);
        }
    }
    if sub.is_empty() {
        return None;
    }
    let med32 = median_f32(&mut sub.clone());
    let med = med32 as f64;
    let mut dev: Vec<f32> = sub.iter().map(|&s| (s - med32).abs()).collect();
    let noise = 1.4826 * median_f32(&mut dev) as f64;
    let thr = med + noise_k * noise;
    Some(if thr > min_response { thr } else { min_response })
}
