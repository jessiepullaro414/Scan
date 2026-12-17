/**
 * Cameras mounted upside down (`[camera] upside_down`, the device state's `upside_down: true`): the app shows every
 * camera picture turned 180 degrees and the two panes swapped, so that the person sees the scene upright with left
 * and right as their hands know it, and the 3D views upright. Display only: the engine's pictures, coordinates,
 * recordings and calibration are unchanged; what turns is the `<img>` (a CSS transform, free per frame) and, here,
 * the overlay's coordinates, which follow the picture. Off, every function returns its input as it is.
 *
 * Pixel coordinates are OpenCV's (pixel centres at whole numbers): turning a picture of w x h by 180 degrees takes
 * (x, y) to (w - 1 - x, h - 1 - y). Fractions of the picture (a hint's region) take f to 1 - f. A grid of cells kept
 * row-major (the coverage map) turned by 180 degrees is the same list backwards.
 *
 * The 3D views: the engine's world frame is the first camera's (OpenCV axes, y down). The views put it under a group
 * turned 180 degrees about X so that the picture's up is up; for cameras mounted upside down the picture's up is
 * down, so the group is turned 180 degrees about Y instead, (x, y, z) -> (-x, y, -z): the same view turned about the
 * line of sight. Pure; `upsideDown.test.ts` checks it (`npm test`).
 */
import type { CalibCoverage, CalibDiversity, CalibHint, CalibLines, CalibLive } from "../api/types";

/** The class that turns a picture (`<img>`) by 180 degrees (tailwind `rotate-180`: a transform, no repaint of its own). */
export const TURN_CLASS = "rotate-180";

/** A flattened list of picture points [u0, v0, u1, v1, ...] turned with a w x h picture. */
export function turnFlat(xy: number[], w: number, h: number): number[] {
  const out = new Array<number>(xy.length);
  for (let i = 0; i + 1 < xy.length; i += 2) {
    out[i] = w - 1 - xy[i];
    out[i + 1] = h - 1 - xy[i + 1];
  }
  if (xy.length % 2) out[xy.length - 1] = xy[xy.length - 1];
  return out;
}

/** A region [x0, y0, x1, y1] in fractions of the picture, turned (still x0 <= x1, y0 <= y1). */
export function turnRegion(r: [number, number, number, number]): [number, number, number, number] {
  return [round4(1 - r[2]), round4(1 - r[3]), round4(1 - r[0]), round4(1 - r[1])];
}

const round4 = (v: number) => Math.round(v * 1e4) / 1e4;

/** A row-major grid of cells turned by 180 degrees: the same cells backwards. */
export function turnCells(cells: number[]): number[] {
  return cells.slice().reverse();
}

/** The tilt counts as the person sees them: the camera's "left" is their right, its "up" their down. */
export function turnDiversity(d: CalibDiversity): CalibDiversity {
  return { ...d, tilt_left: d.tilt_right, tilt_right: d.tilt_left, tilt_up: d.tilt_down, tilt_down: d.tilt_up };
}

function turnCoverage(c: CalibCoverage): CalibCoverage {
  return { ...c, left: turnCells(c.left), right: c.right ? turnCells(c.right) : c.right };
}

function turnLines(l: CalibLines, w: number, h: number): CalibLines {
  const out: CalibLines = { ...l, vertical_uv: turnFlat(l.vertical_uv ?? [], w, h), horizontal_uv: turnFlat(l.horizontal_uv ?? [], w, h) };
  if (l.line_uv) out.line_uv = Object.fromEntries(Object.entries(l.line_uv).map(([n, uv]) => [n, turnFlat(uv, w, h)]));
  return out;
}

function turnHint(hint: CalibHint): CalibHint {
  return hint.region ? { ...hint, region: turnRegion(hint.region) } : hint;
}

/**
 * The calibration's live message as the turned pictures show it: every picture coordinate (corners, outlines, laser
 * points, the coverage map, the hint's region) and the tilt counts turned; the words, numbers and states unchanged
 * (the engine says its words for the turned picture already). `on` false: the message itself.
 */
export function turnCalibLive<T extends CalibLive | null>(live: T, on: boolean): T {
  if (!on || !live || !live.image_size?.[0]) return live;
  const [w, h] = live.image_size;
  const l = live as CalibLive;
  const out: CalibLive = { ...l };
  if (l.left) out.left = { ...l.left, corners: turnFlat(l.left.corners ?? [], w, h) };
  if (l.right) out.right = { ...l.right, corners: turnFlat(l.right.corners ?? [], w, h) };
  if (l.outline) out.outline = turnFlat(l.outline, w, h);
  if (l.page) out.page = turnFlat(l.page, w, h);
  if (l.lines) out.lines = turnLines(l.lines, w, h);
  if (l.coverage) out.coverage = turnCoverage(l.coverage);
  if (l.hint) out.hint = turnHint(l.hint);
  if (l.diversity) out.diversity = turnDiversity(l.diversity);
  return out as T;
}

/** The engine's camera ("left" is camera C, the rectified left) as the person sees it: turned, the other side. */
export function seenSide(engine: "left" | "right", on: boolean): "left" | "right" {
  return on ? (engine === "left" ? "right" : "left") : engine;
}

/** "Left" / "Right" (capitalised) of the engine's camera as the person sees it. */
export function sideWord(engine: "left" | "right", on: boolean): "Left" | "Right" {
  return seenSide(engine, on) === "left" ? "Left" : "Right";
}

/** The two calibration panes from the person's left to their right. */
export function paneOrder(on: boolean): ["calib_left", "calib_right"] | ["calib_right", "calib_left"] {
  return on ? ["calib_right", "calib_left"] : ["calib_left", "calib_right"];
}

// ------------------------------------------------------------------ the 3D views
/** Euler rotation of the world-frame group: 180 degrees about X (upright cameras) or about Y (upside down). */
export function worldRotation(on: boolean): [number, number, number] {
  return on ? [0, Math.PI, 0] : [Math.PI, 0, 0];
}

/** A world-frame (OpenCV) point in three.js world coordinates, under {@link worldRotation}. */
export function cvToThreeXYZ(x: number, y: number, z: number, on: boolean): [number, number, number] {
  return on ? [-x, y, -z] : [x, -y, -z];
}

/** three.js height of a floor grid just under a model whose OpenCV y runs from `minY` to `maxY`. */
export function floorY(minY: number, maxY: number, on: boolean, gap: number): number {
  return on ? minY - gap : -maxY - gap;
}

/** The normal of a three.js clipping plane that hides the + side of the OpenCV plane with normal `n`. */
export function clipNormal(n: [number, number, number], on: boolean): [number, number, number] {
  return on ? [n[0], -n[1], n[2]] : [-n[0], n[1], n[2]];
}

// ------------------------------------------------------------------ the offer
/** Where a dismissed offer is remembered on this computer (it is shown once). */
export const OFFER_DISMISSED_KEY = "ohs.upsideDownOfferDismissed";

/**
 * The notice that offers to switch the setting on (the device state's `upside_down_hint`: the motion sensor says the
 * pictures were upside down for most of a scan or a calibration's views, and the setting is off), or null: none
 * offered, the setting on already, or dismissed before. The app never switches the setting by itself.
 */
export function upsideDownOffer(
  hint: { source: "scan" | "calibration"; share: number } | null | undefined,
  on: boolean,
  dismissed: boolean,
): { title: string; text: string; action: string } | null {
  if (!hint || on || dismissed) return null;
  const what = hint.source === "calibration" ? "the calibration views" : "the last scan";
  return {
    title: "The cameras seem to be mounted upside down",
    text:
      `The motion sensor says the pictures were upside down for most of ${what}. If both cameras are mounted upside ` +
      "down, the app can show the pictures and the 3D view upright, with left and right as you see them. Nothing is " +
      "measured differently and there is no need to calibrate again. If you only held the scanner upside down, close " +
      "this.",
    action: "Show them upright",
  };
}

/**
 * A point or a direction worked out in the upright 3D view's axes (OpenCV's with y and z changed in sign, as
 * lib/check.ts, lib/checkWhy.ts and lib/reference.ts give the places to look from) in the turned view's axes: the
 * upright view's (x, y, z) is the turned one's (-x, -y, z), 180 degrees about the line of sight.
 */
export function fromUprightView(v: ArrayLike<number>, on: boolean): [number, number, number] {
  return on ? [-v[0], -v[1], v[2]] : [v[0], v[1], v[2]];
}
