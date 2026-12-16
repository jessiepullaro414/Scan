import numpy as np, meshfit as m, laserfit as l
from scipy.ndimage import uniform_filter1d
print("MESH, wall 1.2 mm, noise .08: wall | slot | corner error, mm (median of 6)")
def scan2(P, rng, drift, blur):
    F = []
    for a in np.radians(np.linspace(8, 172, 60)):
        o = np.array([20, 8]) + 300 * np.array([np.cos(a), np.sin(a)]); th = a + np.pi + np.arctan(np.arange(-90, 91) * .42 / 300)
        d = np.c_[np.cos(th), np.sin(th)]; t = m.cast(P, o, d)
        if blur:
            f = np.where(np.isfinite(t), t, 330.); g = uniform_filter1d(f, 7); t = np.where(np.isfinite(t), np.where(abs(g - f) < 3, g, t), np.inf)
        off = rng.normal(0, .05, 2) + drift * np.array([np.cos(a), 0]); F.append((o + off, d, t + rng.normal(0, .08, t.size)))
    return F
for name, dr, bl in (("shared drift: the two sides 0.2 mm apart", .1, 0), ("shared drift: the two sides 0.6 mm apart", .3, 0), ("stereo-like 7 px smoothing of the depth", 0, 1)):
    R = {"voxels": [], "polished": []}
    for s in range(6):
        F = scan2(m.part(1.2), np.random.default_rng(s), dr, bl); c = m.tsdf(F, 1., 4.); V = m.polish(c, F)
        for k, v in (("voxels", c[:-1]), ("polished", V)):
            R[k].append((np.nanmedian([m.width(v, y, 8, 20, 1) for y in np.arange(14, 22, .5)]) - 1.2, np.nanmedian([m.width(v, y, 22, 36, 0) for y in np.arange(5.5, 9, .25)]) - 6, m.corner(v, np.array([40., 10.]))))
    for k in R: print(f"{name:44s} {k:8s}", np.round(np.nanmedian(np.array(R[k]), 0), 2), flush=True)
print("LASER, 50 pictures, pose noise .05, the fit believes the wrong line width: centres | all pixels, rms mm")
true = l.SIG; src = open("laserfit.py").read().replace("s = np.exp(-.5 * ((x[::3] - ctr) / SIG) ** 2)", "s = np.exp(-.5 * ((x[::3] - ctr) / (SIG * WR)) ** 2)")
for wr in (.8, 1.25):
    ns = {"__name__": "x", "WR": wr}; exec(src, ns)
    for kind in ("machined marks", "glinting metal"):
        rng = np.random.default_rng(3); R = np.array([r for r in (ns["trial"](kind, 50, .05, rng) for _ in range(30)) if r]); print(f"width x{wr}  {kind:15s} {np.sqrt((R[:,0]**2).mean()):.3f} | {np.sqrt((R[:,1]**2).mean()):.3f}", flush=True)
