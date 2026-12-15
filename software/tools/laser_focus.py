"""The laser lines' sharpness and straightness, read by ``ohs.calib.laser_focus`` (a developer tool, X4m).

    python tools/laser_focus.py <Lasers-step recording folder> [--calibration path] [--json out.json]
    python tools/laser_focus.py <folder of pictures>              (PNG/JPG; a 2560 px wide picture: its left half)

A recording of the app's Lasers step (one laser lit at a time, ``meta["lit"]``): every lit frame is
rectified with the recording's own ``calibration.json`` (or ``--calibration``), its background is the
pixelwise MEDIAN of the other lasers' frames of the same view (no lasers-off frame is stored; at most
one of three others lights a pixel; the minimum, used with fewer than three, is darker than every
frame along every edge the frames jitter across, which left bright edge residuals on the margin), and
only the blank white margin around the board's pattern is read: :data:`MARGIN_CLEARANCE_MM` from the
pattern and the ink, :data:`EDGE_CLEARANCE_MM` from the paper's edge (the print sits a few mm off on
the sheet, so the edge and the table behind it reach into a narrower clearance). The board pose gives
where the margin is and, per pixel, the board plane's depth: the millimetre figures use the depth at
the line. A folder of pictures is read whole, in pixels.

Prints one row per laser (medians over its views) and, with ``--json``, writes every reading.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

SOFTWARE = Path(__file__).resolve().parents[1]
if str(SOFTWARE) not in sys.path:
    sys.path.insert(0, str(SOFTWARE))

from ohs.calib import laser_focus as F  # noqa: E402

MARGIN_CLEARANCE_MM = 3.0  # from the pattern and the printed ink
EDGE_CLEARANCE_MM = 8.0  # from the paper's edge


def _margin_mask(T, K, page, shape) -> tuple[np.ndarray, np.ndarray]:
    """``(margin mask, depth of the board plane per pixel in mm, NaN off it)``."""
    from ohs.geometry import pixels_to_rays, ray_plane_intersect

    h, w = shape
    gu, gv = np.meshgrid(np.arange(w, dtype=np.float64), np.arange(h, dtype=np.float64))
    rays = pixels_to_rays(np.column_stack([gu.ravel(), gv.ravel()]), K)
    n = T[:3, 2]
    P = ray_plane_intersect(rays, n, -float(n @ T[:3, 3]))
    fin = np.all(np.isfinite(P), axis=1) & (P[:, 2] > 0)
    m = np.zeros(len(P), bool)
    m[fin] = page.margin_mask(((P[fin] - T[:3, 3]) @ T[:3, :3])[:, :2], MARGIN_CLEARANCE_MM,
                              edge_clearance_mm=EDGE_CLEARANCE_MM)
    z = np.where(fin, P[:, 2], np.nan)
    return m.reshape(h, w), z.reshape(h, w)


def background(others: list[np.ndarray]) -> np.ndarray | None:
    """The other lasers' frames of a view as one background (module docstring)."""
    if not others:
        return None
    if len(others) >= 3:
        return np.median(np.stack(others), axis=0).astype(others[0].dtype)
    return np.minimum.reduce(others)


def from_recording(rec: Path, calibration: Path | None = None) -> list[dict]:
    from ohs.calib.board import CharucoSpec, charuco_page_layout, detect_charuco, estimate_board_pose
    from ohs.io.recording import RecordingReader
    from ohs.types import ScannerCalibration
    from ohs.vision.rectify import Rectifier

    reader = RecordingReader(rec)
    meta = reader.meta
    calib = ScannerCalibration.load(calibration or rec / "calibration.json")
    spec = CharucoSpec(**meta["board"]) if meta.get("board") else CharucoSpec()
    page = charuco_page_layout(spec, meta.get("paper", "letter"))
    rect = Rectifier(calib.stereo, 1.0)
    K = np.asarray(rect.K, np.float64)
    pos_of = {int(ix): p for p, ix in enumerate(reader.indices)}
    views: dict[int, dict[str, int]] = {}
    for ix, v in (meta.get("lit") or {}).items():
        if int(ix) in pos_of:
            views.setdefault(int(v["view"]), {})[str(v["laser"])] = pos_of[int(ix)]
    rows = []
    for view, lasers in sorted(views.items()):
        imgs = {n: rect.rectify_left(reader.frame(p).left) for n, p in lasers.items()}
        for name, img in imgs.items():
            bg = background([imgs[m] for m in imgs if m != name])
            corners, ids = detect_charuco(img, spec)
            ok, T = estimate_board_pose(corners, ids, spec, K)
            row = {"view": view, "laser": name}
            if not ok or T is None:
                row["reading"] = F.FocusReading(False, reason="no board pose").to_dict()
                rows.append(row)
                continue
            fam = name.split("_")[0] if name.split("_")[0] in ("vertical", "horizontal") else None
            mask, depth = _margin_mask(T, K, page, img.shape[:2])
            r = F.measure(img, bg, fam, mask=mask, distance_mm=depth, focal_px=float(K[0, 0]))
            row["reading"] = r.to_dict()
            rows.append(row)
    return rows


def from_pictures(folder: Path) -> list[dict]:
    rows = []
    for p in sorted([*folder.glob("*.png"), *folder.glob("*.jpg")]):
        img = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        if img.shape[1] >= 3 * img.shape[0]:  # side by side (2560 x 800): the left camera
            img = img[:, : img.shape[1] // 2]
        rows.append({"view": p.name, "laser": "?", "reading": F.measure(img).to_dict()})
    return rows


def table(rows: list[dict]) -> str:
    out = ["| laser | read / views | draws | FWHM px median (p90) | FWHM mm | sharpness | peak | saturated | bow px (mm) | straight rms px | wobble px (max) | angle deg | not read because |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r["laser"], []).append(r["reading"])
    med = lambda xs: float(np.median(xs)) if xs else float("nan")  # noqa: E731
    for name, rs in sorted(by.items()):
        ok = [r for r in rs if r["found"]]
        why = sorted({r["reason"] for r in rs if not r["found"] and r["reason"]})
        if not ok:
            out.append(f"| {name} | 0/{len(rs)} | | | | | | | | | | | {'; '.join(why)} |")
            continue
        fam = "/".join(sorted({r["family"] for r in ok}))
        mm = [r["fwhm_mm"] for r in ok if r["fwhm_mm"] is not None]
        sh = [r["sharpness"] for r in ok if r["sharpness"] is not None]
        bmm = [r["bow_mm"] for r in ok if r["bow_mm"] is not None]
        out.append(
            f"| {name} | {len(ok)}/{len(rs)} | {fam} | {med([r['fwhm_px'] for r in ok]):.1f} ({med([r['fwhm_p90_px'] for r in ok]):.1f}) | "
            f"{med(mm):.2f} | {med(sh):.0f} | {med([r['peak_dn'] for r in ok]):.0f} | {100 * med([r['saturated_share'] for r in ok]):.0f} % | "
            f"{med([r['bow_px'] for r in ok]):+.2f} ({med(bmm):+.2f}) | {med([r['straight_rms_px'] for r in ok]):.2f} | "
            f"{med([r['wobble_px'] for r in ok]):.2f} ({max(r['wobble_px'] for r in ok):.2f}) | "
            f"{med([r['angle_deg'] for r in ok]):+.2f} | {'; '.join(why)} |")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder")
    ap.add_argument("--calibration", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    folder = Path(a.folder)
    rows = (from_recording(folder, Path(a.calibration) if a.calibration else None)
            if (folder / "meta.json").is_file() else from_pictures(folder))
    print(f"## {folder.name}\n")
    print(table(rows))
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
