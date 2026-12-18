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
