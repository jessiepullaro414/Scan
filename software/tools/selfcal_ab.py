"""A/B of a mended calibration: selfcal_ab.py <recording> <out> <stored|mended> [stop]   (stop: use only the first so many frames, e.g. before a camera path known to be false; a folder that already holds a run is judged again without tracking; run from the repo's software folder or set PYTHONPATH)"""
import csv, json, sys, time
from dataclasses import replace
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from ohs.app.pipeline import PipelineParams
from ohs.app.process import ProcessParams, process_recording
from ohs.io.recording import RecordingReader
from ohs.track.curve_ba import laser_curve_adjustment


def thickness(P, la, names, n=20000, r=2.5):
    """Local scatter of the laser points across the surface (mm), and how far two lasers' points stand apart on it."""
    rng = np.random.default_rng(0); P = np.asarray(P, float); P, la = (P, la) if len(P) < 1_500_000 else (lambda i: (P[i], la[i]))(rng.choice(len(P), 1_500_000, replace=False))
    tree = cKDTree(P); th, ap = [], []
    for c in P[rng.choice(len(P), min(n, len(P)), replace=False)]:
        q = np.array(tree.query_ball_point(c, r));
        if len(q) < 30: continue
        X = P[q] - P[q].mean(0); w, v = np.linalg.eigh(X.T @ X / len(X))
        if w[1] < .15 * w[2]: continue                         # a single line, no surface
        h = X @ v[:, 0]; th.append(1.4826 * np.median(abs(h - np.median(h)))); m = [np.median(h[la[q] == k]) for k in np.unique(la[q]) if (la[q] == k).sum() >= 10]
        if len(m) > 1: ap.append(max(m) - min(m))
    f = lambda x: {"median": round(float(np.median(x)), 3), "p90": round(float(np.percentile(x, 90)), 3), "n": len(x)} if x else None
    return {"scatter_mm": f(th), "lasers_apart_mm": f(ap)}


def same_points(rd, cal, rows, stop):
    """Both calibrations on (nearly) the same line points: the scan's own rule drops a point more than 1.5 px off between the cameras, so a
    wrong calibration is judged only on the points that happen to fit it. Here the rule is 4 px, at the run's own camera path."""
    from ohs.track import curve_ba as cb
    n = stop or len(rd.indices); have = {int(i) for i in rd.indices[:n]}; T = {i: X for i, _, ok, X in rows if ok and i in have}; ids = sorted(T); ids = [ids[k] for k in np.unique(np.linspace(0, len(ids) - 1, 400).astype(int))]; orig = cb._curve_lasers
    cb._curve_lasers = lambda c: (lambda q: (q[0], replace(q[1], stereo_tol_px=4.0), q[2], q[3]))(orig(c))
    try: cv = cb.frame_curves(rd, cal, ids, cb.CurveParams())
    finally: cb._curve_lasers = orig
    cv = {f: [tuple(x if isinstance(x, str) else x[::3] for x in c) for c in q] for f, q in cv.items()}; names = sorted({c[0] for q in cv.values() for c in q}); P = np.concatenate([c[1] @ T[f][:3, :3].T + T[f][:3, 3] for f, q in cv.items() for c in q]); la = np.concatenate([np.full(len(c[1]), names.index(c[0])) for q in cv.values() for c in q]); X = cb.find_crossings(cv, T, cb.CurveParams(radius_mm=6.0)); r = np.abs(cb.crossing_residuals(T, X)[0])
    up = np.array([n.startswith("vertical") for n in names])[la]
    return {"points": len(P), "by_laser": {n: int((la == k).sum()) for k, n in enumerate(names)}, "thickness": thickness(P, la, names, r=4.0), "thickness_upright_lasers": thickness(P[up], la[up], names, r=4.0), "crossings": len(r), "miss_mm": {"median": round(float(np.median(r)), 3), "p90": round(float(np.percentile(r, 90)), 3)}}


if __name__ == "__main__":
    rec, out, which = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]; stop = int(sys.argv[4]) if len(sys.argv) > 4 else None; out.mkdir(parents=True, exist_ok=True); rd = RecordingReader(rec); cal = rd.calibration(); res = {"which": which, "stop": stop}
    if which == "mended" and not (out / "track" / "report.json").exists():
        from ohs.calib.selfcal import self_calibrate
        t = time.time(); cal, rep = self_calibrate(rd, cal); rep.pop("params"); res["self_calibration"] = rep; res["self_calibration_s"] = round(time.time() - t, 1); cal.save(out / "calibration_mended.json"); assert rep["used"], rep
    again = (out / "track" / "report.json").exists()            # an earlier run's folder: judged again, not tracked again
    if again and which == "mended": from ohs.types import ScannerCalibration; cal = ScannerCalibration.load(out / "calibration_mended.json")
    t = time.time(); r = json.loads((out / "track" / "report.json").read_text(encoding="utf-8")) if again else process_recording(rec, out / "track", calib=cal, params=ProcessParams(pipeline=PipelineParams(mode="markerless"), max_frame_rate=30.0, stop=stop, export=("ply",), clean_min_component=0.0))
    res["track_s"] = round(time.time() - t); res["frames"] = {k: r["frames"][k] for k in ("processed", "tracked", "tracked_fraction")}; res["failures"] = r["failures"]; res["mesh"] = {k: v for k, v in r["mesh"].items() if isinstance(v, (int, float))}
    z = np.load(out / "track" / "laser_lines.npz"); res["laser_points"] = len(z["points"]); res["thickness"] = thickness(z["points"], z["laser"], z["names"])
    rows = [(int(q["index"]), float(q["t"]), q["ok"] in ("1", "True", "true"), np.array([float(q[f"T{a}{b}"]) for a in range(4) for b in range(4)]).reshape(4, 4)) for q in csv.DictReader(open(out / "track" / "trajectory.csv"))]
    res["same_points"] = same_points(rd, cal, rows, stop)
    from ohs.server.processing import _read_stage_mesh
    V, F, _ = _read_stage_mesh(out / "track" / "mesh.ply"); poses, c = laser_curve_adjustment(rec, cal, rows, reference=(V, F)); res["crossings"] = {k: c.get(k) for k in ("frames", "crossings", "miss_mm", "holdout", "moved_mm", "changed", "reason")}
    if c.get("changed"):
        r = process_recording(rec, out / "fuse", calib=cal, params=ProcessParams(pipeline=PipelineParams(mode="markerless"), max_frame_rate=30.0, stop=stop, export=("ply",), clean_min_component=0.0), poses=poses); z = np.load(out / "fuse" / "laser_lines.npz"); res["after_crossings"] = {"laser_points": len(z["points"]), "thickness": thickness(z["points"], z["laser"], z["names"])}
    (out / "ab.json").write_text(json.dumps(res, indent=1, default=str)); print(json.dumps(res, default=str))
