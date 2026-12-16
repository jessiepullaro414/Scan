"""Does the way the scanner is moved, plus a caliper reading, let it mend its own calibration?

Stereo rig (rev1 numbers) looks at natural points on an UNKNOWN 900 x 350 mm relief panel.
The assumed calibration is wrong.  Bundle adjustment over poses + points, with
  fixed   : the wrong calibration is believed
  self    : 16 calibration numbers are solved with the scan (weak priors)
  self+1c : the same, plus ONE 150 mm caliper reading (+-0.03 mm)
  self+3c : three caliper readings
for motion patterns with the same number of frames.  Errors after a RIGID fit to the truth.
"""
import os, sys
for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(k, "4")
import numpy as np, scipy.sparse as sp, scipy.linalg as sl
from scipy.spatial.transform import Rotation as Rot

W, H = 1280, 800
NF, NP = 60, 900
PX = 0.15                      # picture noise, px
CAL = 0.03                     # caliper, mm (1 sigma)
#            f     cx  cy  k1     k2     | right the same | rot (rad)            | t (mm)
PRIOR = np.array([1.5, 1., 1., .005, .005, 1.5, 1., 1., .005, .005,
                  9e-4, 9e-4, 9e-4, .06, .05, .05])


def truth(rng):
    c = np.array([720, 640, 400, -.05, .02, 722, 636, 404, -.052, .021, .002, -.003, .001, -60., .1, -.2])
    x = rng.uniform(-450, 450, NP); y = rng.uniform(-175, 175, NP)
    z = 25 * np.sin(x / 95.) * np.cos(y / 80.) + 12 * np.sin(y / 45. + x / 200.)
    return c, np.c_[x, y, z]


def motion(kind, rng):
    """Camera-to-world: looks along -z of the world from height h."""
    P = []
    for i in range(NF):
        s = i / (NF - 1) * 3; p = min(int(s), 2); a = s - p
        if p == 1: a = 1 - a
        x = -380 + 760 * a; y = (-90, 0, 90)[p]
        roll = tx = ty = 0.; h = 285 + rng.normal(0, 10)
        if kind in ("flip", "flip+tilt"):
            roll = (0, 90, 180)[p]
        if kind == "flip+tilt":
            tx, ty = 28 * np.sin(i * 1.9), 28 * np.cos(i * 1.3); h = 285 + 85 * np.sin(i * .9)
        tx += rng.normal(0, 4); ty += rng.normal(0, 4); roll += rng.normal(0, 3)
        Rcw = Rot.from_euler("xyz", [180 + tx, ty, roll], degrees=True)   # camera z points down
        look = Rcw.apply([0, 0, 1.]); C = np.array([x, y, 0]) - look / -look[2] * 0 - look * (h / abs(look[2]))
        C = np.array([x, y, 0]) - look * (h / abs(look[2]))
        # put the middle of the pair, not the left camera, on that axis
        P.append((Rcw.inv().as_matrix(), C - Rcw.apply([30, 0, 0])))
    R = np.array([p[0] for p in P]); C = np.array([p[1] for p in P])
    return R, -np.einsum("nij,nj->ni", R, C)


def proj(X, f, cx, cy, k1, k2):
    x = X[:, 0] / X[:, 2]; y = X[:, 1] / X[:, 2]; r = x * x + y * y; d = 1 + k1 * r + k2 * r * r
    return np.c_[f * x * d + cx, f * y * d + cy]


def model(c, R, t, X, dr, dt):
    """dr, dt: small per-observation pose changes."""
    Y = np.einsum("nij,nj->ni", R, X) + t
    Y = Y + np.cross(dr, Y) + dt
    Z = Rot.from_rotvec(c[10:13]).apply(Y) + c[13:16]
    return np.c_[proj(Y, *c[:5]), proj(Z, *c[5:10])], Y


def rigid(A, B):
    a, b = A.mean(0), B.mean(0); U, _, Vt = np.linalg.svd((A - a).T @ (B - b))
    D = np.diag([1, 1, np.sign(np.linalg.det(Vt.T @ U.T))]); R = Vt.T @ D @ U.T
    return (A - a) @ R.T + b


def solve(obs, fi, pi, c, R, t, X, selfcal, pairs, lens, prior, it=12):
    c = c.copy(); R = R.copy(); t = t.copy(); X = X.copy(); c0 = c.copy()
    n = len(fi); npar = 16 + 6 * NF + 3 * NP; rows = np.arange(4 * n).reshape(n, 4)
    z3 = np.zeros((n, 3))
    for k in range(it):
        base, _ = model(c, R[fi], t[fi], X[pi], z3, z3)
        r = (obs - base) / PX
        I, J, V = [], [], []

        def add(col, d):
            I.append(rows.ravel()); J.append(np.repeat(col, 4)); V.append((d / PX).ravel())
        if selfcal:
            for j in range(16):
                h = prior[j] * 1e-3; q = c.copy(); q[j] += h
                add(np.full(n, j), (model(q, R[fi], t[fi], X[pi], z3, z3)[0] - base) / h)
        for j in range(3):
            e = z3.copy(); e[:, j] = 1e-6
            add(16 + 6 * fi + j, (model(c, R[fi], t[fi], X[pi], e, z3)[0] - base) / 1e-6)
            e = z3.copy(); e[:, j] = 1e-4
            add(16 + 6 * fi + 3 + j, (model(c, R[fi], t[fi], X[pi], z3, e)[0] - base) / 1e-4)
            Xp = X[pi].copy(); Xp[:, j] += 1e-4
            add(16 + 6 * NF + 3 * pi + j, (model(c, R[fi], t[fi], Xp, z3, z3)[0] - base) / 1e-4)
        A = sp.csr_matrix((np.concatenate(V), (np.concatenate(I), np.concatenate(J))), (4 * n, npar))
        N = (A.T @ A).toarray(); g = A.T @ r.ravel()
        N[np.arange(16), np.arange(16)] += 1 / prior ** 2; g[:16] += (c0 - c) / prior ** 2
        ix = np.arange(16, 22); N[ix, ix] += 1e10                       # first pose held: the gauge
        for (a, b), L in zip(pairs, lens):
            d = X[a] - X[b]; l = np.linalg.norm(d); u = d / l; v = np.zeros(npar)
            o = 16 + 6 * NF; v[o + 3 * a:o + 3 * a + 3] = u; v[o + 3 * b:o + 3 * b + 3] = -u
            N += np.outer(v, v) / CAL ** 2; g += v * (L - l) / CAL ** 2
        F = sl.cho_factor(N + 1e-9 * np.eye(npar)); s = sl.cho_solve(F, g)
        if selfcal: c += s[:16]
        dp = s[16:16 + 6 * NF].reshape(NF, 6); dR = Rot.from_rotvec(dp[:, :3]).as_matrix()
        R = dR @ R; t = np.einsum("nij,nj->ni", dR, t) + dp[:, 3:]
        X += s[16 + 6 * NF:].reshape(NP, 3)
        if np.abs(s[16 + 6 * NF:]).max() < 1e-4: break
    chi = np.sqrt((r ** 2).mean())
    return c, X, F, chi


def run(kind, seed, worse=1.):
    rng = np.random.default_rng(seed); c, X = truth(rng); R, t = motion(kind, rng)
    F = np.repeat(np.arange(NF), NP); P = np.tile(np.arange(NP), NF)
    uv, Y = model(c, R[F], t[F], X[P], np.zeros((len(F), 3)), np.zeros((len(F), 3)))
    ok = (Y[:, 2] > 50) & np.all((uv > 5) & (uv < [W - 5, H - 5, W - 5, H - 5]), 1)
    ok &= rng.random(len(ok)) < .5                                       # half of them are found
    F, P, uv = F[ok], P[ok], uv[ok]
    obs = uv + rng.normal(0, PX, uv.shape)
    prior = PRIOR * worse; bad = c + rng.normal(0, 1, 16) * prior
    seen = np.bincount(P, minlength=NP) > 2
    # caliper readings: pairs 130-150 mm apart
    cand = []
    while len(cand) < 3:
        a, b = rng.integers(0, NP, 2); L = np.linalg.norm(X[a] - X[b])
        if 130 < L < 150 and seen[a] and seen[b]: cand.append((a, b))
    lens = [np.linalg.norm(X[a] - X[b]) + rng.normal(0, CAL) for a, b in cand]
    ends = [(int(np.argmin(X[:, 0])), int(np.argmax(X[:, 0])))]
    out = {}
    X0 = X + rng.normal(0, .5, X.shape)
    for name, sc, k in (("fixed", 0, 0), ("self", 1, 0), ("self+1c", 1, 1), ("self+3c", 1, 3)):
        ch, Xh, Fac, chi = solve(obs, F, P, bad, R, t, X0, sc, cand[:k], lens[:k], prior)
        E = rigid(Xh[seen], X[seen]) - X[seen]; e = np.linalg.norm(E, axis=1)
        a, b = ends[0]; dl = np.linalg.norm(Xh[a] - Xh[b]) - np.linalg.norm(X[a] - X[b])
        # the scan's own forecast of the length error
        v = np.zeros(16 + 6 * NF + 3 * NP); u = Xh[a] - Xh[b]; u /= np.linalg.norm(u); o = 16 + 6 * NF
        v[o + 3 * a:o + 3 * a + 3] = u; v[o + 3 * b:o + 3 * b + 3] = -u
        sig = np.sqrt(v @ sl.cho_solve(Fac, v))
        out[name] = (np.sqrt((e ** 2).mean()), abs(dl), sig, chi, dl / sig)
    return out, len(F)


if __name__ == "__main__":
    worse = float(sys.argv[1]) if len(sys.argv) > 1 else 1.
    seeds = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    print(f"calibration error x{worse:g}; {seeds} trials; {NF} frames; rms shape error | ~870 mm length error | its own 1-sigma forecast | fit (1 = noise only)")
    for kind in ("normal", "flip", "flip+tilt"):
        R = [run(kind, s, worse)[0] for s in range(seeds)]
        for m in ("fixed", "self", "self+1c", "self+3c"):
            q = np.array([r[m] for r in R])
            print(f"{kind:10s} {m:8s} shape {np.median(q[:,0]):6.3f} (max {q[:,0].max():6.3f})  length {np.median(q[:,1]):6.3f} (max {q[:,1].max():6.3f})"
                  f"  forecast {np.median(q[:,2]):6.3f}  fit {np.median(q[:,3]):.2f}  |z|<2: {np.mean(np.abs(q[:,4])<2)*100:3.0f}%", flush=True)
