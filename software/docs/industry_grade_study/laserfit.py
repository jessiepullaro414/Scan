"""Laser line: centre per picture (today's way) against fitting height + brightness map to ALL pixels.

Cross-section of a flat surface (true height 0).  Rev1-like numbers: 0.42 mm per pixel at 300 mm,
line sigma 0.45 mm, 14 degrees between laser and camera.  Same pictures for both methods.
"""
import numpy as np
from scipy.ndimage import gaussian_filter1d
PX, SIG, HALF = 0.42, 0.45, 2.0             # mm per px, line sigma mm, half width of the patch judged
dx = 0.03; x = np.arange(-9, 9, dx)         # fine surface grid
gx = np.arange(-7, 7.01, 0.35)              # brightness unknowns


def surface(kind, rng):
    rho = np.ones_like(x)
    if kind == "bright/dark edge": rho = np.where(x < rng.uniform(-.8, .8), 1., .2)
    if kind in ("machined marks", "glinting metal"):
        rho = np.exp(.6 * gaussian_filter1d(rng.normal(size=x.size), .25 / dx) * np.sqrt(2 * np.sqrt(np.pi) * .25 / dx))
    return rho


def trial(kind, n, pose, rng):
    rho = surface(kind, rng); tex = [gaussian_filter1d(rng.normal(size=x.size), .3 / dx) * np.sqrt(2 * np.sqrt(np.pi) * .3 / dx) for _ in range(6)]
    obs = []; pts = []
    for _ in range(n):
        x0 = rng.uniform(-5, 5); cam = np.radians(rng.uniform(-20, 20)); las = cam + np.radians(14) * rng.choice([-1, 1])
        r = rho
        if kind == "glinting metal":                       # sparkle that changes with the viewing angle
            p = cam / np.radians(8); r = rho * np.exp(.7 * sum(t * np.cos(p * (k + 1) * .5 + k) for k, t in enumerate(tex)) / np.sqrt(3))
        sp = np.maximum(gaussian_filter1d(rng.exponential(size=x.size), .05 / dx), 0); sp = 1 + .5 * (sp / sp.mean() - 1)
        light = r * sp * np.exp(-.5 * ((x - x0) / SIG) ** 2)
        u = np.arange(-12, 12) * PX + rng.uniform(0, PX) + x0; W = np.exp(-.5 * ((u[:, None] - x[None]) / (.45 * PX)) ** 2)
        im = W @ light; im = im / im.max() * 150 + rng.normal(0, 1.5, u.size)
        im = np.round(im)
        e = rng.normal(0, pose)                            # where the sheet really was, mm in height
        k = np.tan(las) - np.tan(cam)                      # sideways shift per mm of height
        # a point at height z is seen at u = X - z tan(cam); the sheet crosses height z at x0 + z tan(las)
        j = int(np.argmax(im)); sl = slice(max(j - 4, 0), j + 5); w = np.maximum(im[sl] - 6, 0)
        c = (w * u[sl]).sum() / w.sum(); z = (c - x0) / k + e
        pts.append((x0 + z * np.tan(las), z)); obs.append((u, im, x0, np.tan(cam), np.tan(las), e, k))
    pts = np.array(pts); m = np.abs(pts[:, 0]) < HALF
    if m.sum() < 3: return None
    a = np.median(pts[m, 1])

    def cost(h):
        A, b = [], []
        for u, im, x0, tc, tl, e, k in obs:
            # assumed sheet is shifted by the pose error; a surface point X at height h is seen at X - h tan(cam)
            hh = h - e; ctr = x0 + hh * tl
            s = np.exp(-.5 * ((x[::3] - ctr) / SIG) ** 2); P = np.exp(-.5 * ((u[:, None] + hh * tc - x[None, ::3]) / (.45 * PX)) ** 2)
            B = np.maximum(1 - np.abs(x[::3, None] - gx[None]) / .35, 0)
            M = P @ (s[:, None] * B); pred = M.sum(1)
            # free gain per picture (glint, exposure): matched first on the sum
            g = im.sum() / max(pred.sum(), 1e-9); sg = 1 / np.sqrt(4 + (.12 * np.maximum(im, 0)) ** 2)
            A.append(M * g * sg[:, None]); b.append(im * sg)
        A = np.vstack(A); b = np.concatenate(b); R = .15 * np.eye(gx.size)
        N = A.T @ A + R; q = np.linalg.solve(N, A.T @ b + .15 * np.ones(gx.size)); d = A @ q - b
        return np.minimum(d * d, 25).sum()
    H = np.linspace(a - 1.2, a + 1.2, 25); C = [cost(h) for h in H]; i = int(np.clip(np.argmin(C), 1, 23))
    H2 = np.linspace(H[i - 1], H[i + 1], 11); C2 = np.array([cost(h) for h in H2]); i = int(np.clip(np.argmin(C2), 1, 9))
    y0, y1, y2 = C2[i - 1:i + 2]; f = H2[i] + .5 * (y0 - y2) / (y0 - 2 * y1 + y2 + 1e-12) * (H2[1] - H2[0])
    return a, f, pts[m, 1].std()


if __name__ == "__main__":
    print("rms height error of a 4 mm patch, mm | one picture's scatter | line centres | all pixels together")
    for pose in (0., .05):
        for n in (25, 100):
            for kind in ("plain", "bright/dark edge", "machined marks", "glinting metal"):
                rng = np.random.default_rng(7); R = [r for r in (trial(kind, n, pose, rng) for _ in range(40)) if r]
                R = np.array(R)
                print(f"pose noise {pose:.2f}  {n:3d} pictures  {kind:17s} {np.median(R[:,2]):.3f} | {np.sqrt((R[:,0]**2).mean()):.3f} | {np.sqrt((R[:,1]**2).mean()):.3f}", flush=True)
