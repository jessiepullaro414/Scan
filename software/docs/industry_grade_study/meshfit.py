"""Cross-section test: voxel averaging (TSDF) against moving the outline until it explains the raw points.

Part: 40 x 10 mm block, a thin standing wall (T) on it, and a 6 mm slot.  Points as a hand scan gives them:
noise per point, plus a pose error per picture.  Both methods get the SAME points and poses.
"""
import numpy as np, scipy.sparse as sp, scipy.sparse.linalg as spl


def find_contours(D, level):
    """Zero line of a grid (each cell cut in two triangles), as ordered loops in grid units."""
    from collections import defaultdict
    nx, ny = D.shape; pts = {}; nb = defaultdict(list)
    def cut(a, b):
        k = (a, b) if a < b else (b, a)
        if k not in pts:
            u, v = D[k[0]], D[k[1]]; t = (level - u) / (v - u); pts[k] = np.array(k[0], float) + t * (np.array(k[1], float) - k[0])
        return k
    for i in range(nx - 1):
        for j in range(ny - 1):
            if (D[i:i + 2, j:j + 2] > level).all() or (D[i:i + 2, j:j + 2] <= level).all(): continue
            for tri in (((i, j), (i + 1, j), (i + 1, j + 1)), ((i, j), (i + 1, j + 1), (i, j + 1))):
                e = [cut(tri[a], tri[b]) for a, b in ((0, 1), (1, 2), (2, 0)) if (D[tri[a]] > level) != (D[tri[b]] > level)]
                if len(e) == 2: nb[e[0]].append(e[1]); nb[e[1]].append(e[0])
    out, left = [], set(nb)
    while left:
        s = k = left.pop(); loop = [pts[s]]
        while True:
            n = [m for m in nb[k] if m in left]
            if not n: break
            k = n[0]; left.discard(k); loop.append(pts[k])
        out.append(np.array(loop + [loop[0]]))
    return out


def part(T):
    return np.array([(0, 0), (40, 0), (40, 10), (32, 10), (32, 4), (26, 4), (26, 10), (12 + T, 10), (12 + T, 25), (12, 25), (12, 10), (0, 10)], float)


def cast(P, o, d):
    a = P; b = np.roll(P, -1, 0); e = b - a; best = np.full(len(d), np.inf)
    for p, q in zip(a, e):
        den = d[:, 0] * q[1] - d[:, 1] * q[0]; w = p - o
        with np.errstate(all="ignore"):
            t = (w[0] * q[1] - w[1] * q[0]) / den; s = (w[0] * d[:, 1] - w[1] * d[:, 0]) / den
        ok = (t > 0) & (s >= 0) & (s <= 1); best = np.where(ok & (t < best), t, best)
    return best


def scan(P, n, noise, pose, rng):
    F = []
    for a in np.radians(np.linspace(8, 172, n)):
        o = np.array([20, 8]) + 300 * np.array([np.cos(a), np.sin(a)]); th = a + np.pi + np.arctan(np.arange(-90, 91) * .42 / 300)
        d = np.c_[np.cos(th), np.sin(th)]; t = cast(P, o, d); off = rng.normal(0, pose, 2)
        F.append((o + off, d, t + rng.normal(0, noise, t.size)))
    return F


def tsdf(F, vox, trunc):
    xs = np.arange(-6, 46, vox); ys = np.arange(-6, 32, vox); X, Y = np.meshgrid(xs, ys, indexing="ij"); S = np.zeros_like(X); W = np.zeros_like(X)
    for o, d, t in F:
        vx, vy = X - o[0], Y - o[1]; r = np.hypot(vx, vy); ax = np.arctan2(d[90, 1], d[90, 0]); an = (np.arctan2(vy, vx) - ax + np.pi) % (2 * np.pi) - np.pi
        k = np.round(np.tan(an) * 300 / .42).astype(int) + 90; ok = (k >= 0) & (k < t.size); tt = np.where(ok, t[np.clip(k, 0, t.size - 1)], np.nan)
        tt = np.where(np.isinf(tt), 1e6, tt); s = tt - r; ok &= s > -trunc; S += np.where(ok, np.clip(s / trunc, -1, 1), 0); W += ok
    D = np.where(W > 0, S / np.maximum(W, 1), -1.)
    cs = [np.c_[xs[0] + c[:, 0] * vox, ys[0] + c[:, 1] * vox] for c in find_contours(D, 0)]
    return max(cs, key=len) if cs else None


def resample(c, h):
    if np.allclose(c[0], c[-1]): c = c[:-1]
    q = np.vstack([c, c[:1]]); s = np.r_[0, np.cumsum(np.hypot(*np.diff(q, axis=0).T))]; n = int(s[-1] / h); u = np.arange(n) * s[-1] / n
    return np.c_[np.interp(u, s, q[:, 0]), np.interp(u, s, q[:, 1])]


def polish(c, F, h=.4, it=25, lam=.6):
    """Move the outline to the raw points. A point only pulls on surface that FACED its camera."""
    V = resample(c, h); area = lambda V: .5 * np.sum(V[:, 0] * np.roll(V[:, 1], -1) - np.roll(V[:, 0], -1) * V[:, 1])
    if area(V) < 0: V = V[::-1]
    pts = np.vstack([o + d[np.isfinite(t)] * t[np.isfinite(t), None] for o, d, t in F]); dr = np.vstack([d[np.isfinite(t)] for o, d, t in F])
    m = (pts[:, 1] > .5); pts, dr = pts[m], dr[m]; n = len(V)
    for k in range(it):
        n = len(V)
        E = np.roll(V, -1, 0) - V; N = np.c_[E[:, 1], -E[:, 0]] / np.maximum(np.hypot(*E.T), 1e-9)[:, None]
        M = V + E / 2; D = ((pts[:, None] - M[None]) ** 2).sum(2); D = D + 1e3 * ((dr @ N.T) > -.15)         # facing only
        j = D.argmin(1); ok = D[np.arange(len(j)), j] < (2.5 if k < 8 else 1.2) ** 2; j = j[ok]; p = pts[ok]
        u = np.clip(((p - V[j]) * E[j]).sum(1) / np.maximum((E[j] ** 2).sum(1), 1e-9), 0, 1); r = ((p - V[j] - u[:, None] * E[j]) * N[j]).sum(1)
        w = 1 / (1 + (r / .25) ** 2); i = np.arange(len(j)); j2 = (j + 1) % n; s = np.sqrt(w)
        A = sp.csr_matrix((np.r_[s * (1 - u) * N[j, 0], s * u * N[j, 0], s * (1 - u) * N[j, 1], s * u * N[j, 1]], (np.r_[i, i, i, i], np.r_[j, j2, j + n, j2 + n])), (len(j), 2 * n))
        b = s * (p * N[j]).sum(1)
        a0 = np.arange(n); L = sp.csr_matrix((np.r_[np.ones(n), -2 * np.ones(n), np.ones(n)], (np.r_[a0, a0, a0], np.r_[(a0 - 1) % n, a0, (a0 + 1) % n])), (n, n))
        q = np.hypot(*(L @ V).T); wl = lam / np.maximum(q, .02) * .1; R = sp.diags(np.sqrt(wl)) @ L                 # straight or sharply bent, not round
        K = sp.block_diag([R, R]); G = .03 * sp.eye(2 * n)
        x = spl.spsolve((A.T @ A + K.T @ K + G).tocsc(), A.T @ b + .03 * np.r_[V[:, 0], V[:, 1]]); V = np.c_[x[:n], x[n:]]
        if k % 6 == 5 and k < 20: V = resample(V, h)
    return V


def width(V, y, lo, hi, inside):
    q = np.roll(V, -1, 0); z = (V[:, 1] - y) * (q[:, 1] - y) < 0; a, b = V[z], q[z]; x = np.sort(a[:, 0] + (y - a[:, 1]) / (b[:, 1] - a[:, 1]) * (b[:, 0] - a[:, 0])); x = x[(x > lo) & (x < hi)]
    return x[-1] - x[0] if len(x) >= 2 else np.nan


def corner(V, c):                                    # how far the outline stays from the true sharp corner
    q = np.roll(V, -1, 0); e = q - V; u = np.clip(((c - V) * e).sum(1) / np.maximum((e ** 2).sum(1), 1e-12), 0, 1); return np.hypot(*(V + u[:, None] * e - c).T).min()


if __name__ == "__main__":
    print("errors in mm (median of 8): wall thickness | slot width | missing at the sharp corner")
    for noise, pose in ((.08, .0), (.08, .05), (.08, .15)):
        for T in (.6, 1.2, 3.):
            R = {"voxels": [], "polished": []}
            for s in range(8):
                F = scan(part(T), 60, noise, pose, np.random.default_rng(s)); c = tsdf(F, 1., 4.)
                if c is None: continue
                V = polish(c, F)
                for k, v in (("voxels", c[:-1]), ("polished", V)):
                    w = np.nanmedian([width(v, y, 8, 20, 1) for y in np.arange(14, 22, .5)]) - T; g = np.nanmedian([width(v, y, 22, 36, 0) for y in np.arange(5.5, 9, .25)]) - 6
                    R[k].append((w, g, corner(v, np.array([40., 10.]))))
            for k in R:
                q = np.array(R[k]); print(f"noise {noise} pose {pose}  wall {T:3.1f}  {k:8s} {np.nanmedian(q[:,0]):+6.2f} (lost {np.isnan(q[:,0]).sum()}) | {np.nanmedian(q[:,1]):+6.2f} | {np.nanmedian(q[:,2]):5.2f}", flush=True)
