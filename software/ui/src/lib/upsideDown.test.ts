/**
 * Checks for the cameras mounted upside down (`npm test`): off, nothing changes; on, every picture coordinate the
 * overlays draw turns with the picture, the panes
 * and the words of left and right follow the person's view, and the 3D views turn about the line of sight.
 * Plain TypeScript that Node runs as it is (type stripping), no test framework: a failed check throws.
 */
import type { CalibLive } from "../api/types.ts";
import {
  clipNormal,
  cvToThreeXYZ,
  floorY,
  paneOrder,
  seenSide,
  sideWord,
  turnCalibLive,
  turnCells,
  turnDiversity,
  turnFlat,
  turnRegion,
  worldRotation,
} from "./upsideDown.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`upsideDown.test: ${what}`);
}
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

// points: (x, y) -> (w - 1 - x, h - 1 - y); twice is the identity
check(same(turnFlat([0, 0, 1279, 799, 640, 100], 1280, 800), [1279, 799, 0, 0, 639, 699]), "corners turn with the picture");
check(same(turnFlat(turnFlat([12.5, 33.25], 1280, 800), 1280, 800), [12.5, 33.25]), "twice: as before");
check(same(turnFlat([], 10, 10), []), "no points");

// a hint's region in fractions: the top-left third becomes the bottom-right third
check(same(turnRegion([0, 0, 0.3333, 0.3333]), [0.6667, 0.6667, 1, 1]), "a corner region");
check(same(turnRegion([0.3333, 0, 0.6667, 0.3333]), [0.3333, 0.6667, 0.6667, 1]), "the top edge becomes the bottom edge");

// the coverage map (row-major): cell (col 0, row 0) becomes the last
const grid = Array.from({ length: 64 }, (_, i) => i);
const turned = turnCells(grid);
check(turned[0] === 63 && turned[63] === 0 && turned[7] === 56, "cells backwards");
check(grid[0] === 0, "the input is not changed");

// the tilt counts: the camera's left is the person's right
const div = { flat: 1, tilt_left: 2, tilt_right: 3, tilt_up: 4, tilt_down: 5, near: 6, mid: 7, far: 8 };
check(same(turnDiversity(div), { ...div, tilt_left: 3, tilt_right: 2, tilt_up: 5, tilt_down: 4 }), "tilts swap");

// the live message: off, the very same object; on, every coordinate turned, nothing else
const live = {
  type: "calib",
  t: 1,
  kind: "stereo",
  state: "capturing",
  image_size: [1280, 800],
  fps: 10,
  left: { corners: [100, 50, 200, 60] },
  right: { corners: [110, 55] },
  common: 1,
  board_found: true,
  distance_mm: 300,
  tilt_deg: 5,
  outline: [100, 50, 200, 50, 200, 150, 100, 150],
  page: null,
  lines: { vertical: 1, horizontal: 1, vertical_uv: [400, 10], horizontal_uv: [10, 400], line_uv: { vertical_2: [5, 6] } },
  ready: true,
  reason: null,
  steady: 0.5,
  auto: true,
  hint: { text: "Move the board to the bottom-right corner of the picture", region: [0, 0, 0.3333, 0.3333], tilt: null, distance: null },
  coverage: { cols: 8, rows: 8, left: grid, right: null, left_pct: 10, right_pct: null },
  diversity: div,
  views: 3,
  target_views: [15, 25],
  imu: null,
} as unknown as CalibLive;
check(turnCalibLive(live, false) === live, "off: the message itself");
check(turnCalibLive(null, true) === null, "no message");
const t = turnCalibLive(live, true)!;
check(same(t.left!.corners, [1179, 749, 1079, 739]) && same(t.right!.corners, [1169, 744]), "corners");
check(same(t.outline, [1179, 749, 1079, 749, 1079, 649, 1179, 649]), "outline");
check(t.page === null, "no page stays none");
check(same(t.lines!.vertical_uv, [879, 789]) && same(t.lines!.horizontal_uv, [1269, 399]), "laser points");
check(same(t.lines!.line_uv, { vertical_2: [1274, 793] }), "named laser points");
check(t.coverage!.left[0] === 63 && t.coverage!.right === null && t.coverage!.left_pct === 10, "coverage");
check(same(t.hint!.region, [0.6667, 0.6667, 1, 1]) && t.hint!.text === live.hint!.text, "the hint's box turns, its words stay");
check(t.diversity!.tilt_left === 3, "tilts");
check(t.ready === live.ready && t.steady === live.steady && t.views === 3 && same(t.image_size, [1280, 800]), "the rest as it is");
check(same(live.left!.corners, [100, 50, 200, 60]), "the message is not changed");

// sides and panes
check(seenSide("left", false) === "left" && seenSide("left", true) === "right" && seenSide("right", true) === "left", "sides");
check(sideWord("left", true) === "Right" && sideWord("right", false) === "Right", "side words");
check(same(paneOrder(false), ["calib_left", "calib_right"]) && same(paneOrder(true), ["calib_right", "calib_left"]), "panes");

// 3D: off as before (180 degrees about X); on, about Y: up is the picture's down, left and right swap
check(same(worldRotation(false), [Math.PI, 0, 0]) && same(worldRotation(true), [0, Math.PI, 0]), "world rotation");
check(same(cvToThreeXYZ(1, 2, 3, false), [1, -2, -3]) && same(cvToThreeXYZ(1, 2, 3, true), [-1, 2, -3]), "points");
// the rotation and the point formula agree: R_y(pi) (x, y, z) = (-x, y, -z), R_x(pi) (x, y, z) = (x, -y, -z)
{
  const rot = (e: [number, number, number], p: [number, number, number]) => {
    const [ax, ay] = e;
    const cx = Math.cos(ax),
      sx = Math.sin(ax),
      cy = Math.cos(ay),
      sy = Math.sin(ay);
    const y1 = cx * p[1] - sx * p[2],
      z1 = sx * p[1] + cx * p[2];
    return [cy * p[0] + sy * z1, y1, -sy * p[0] + cy * z1].map((v) => Math.round(v * 1e9) / 1e9 + 0);
  };
  for (const on of [false, true]) check(same(rot(worldRotation(on), [1, 2, 3]), cvToThreeXYZ(1, 2, 3, on)), `rotation = formula (${on})`);
}
// the floor: under the model as the person sees it (upright: OpenCV y down; turned: OpenCV y up)
check(floorY(-50, 80, false, 0.5) === -80.5 && floorY(-50, 80, true, 0.5) === -50.5, "floor");
// a clipping plane hides the + side of the OpenCV plane in both
for (const on of [false, true]) {
  const n: [number, number, number] = [0.2, 0.5, -0.84];
  const nt = clipNormal(n, on);
  const p: [number, number, number] = [3, -7, 11];
  const c = n[0] * p[0] + n[1] * p[1] + n[2] * p[2];
  const keep = (q: [number, number, number]) => {
    const qt = cvToThreeXYZ(q[0], q[1], q[2], on);
    return nt[0] * qt[0] + nt[1] * qt[1] + nt[2] * qt[2] + c >= 0;
  };
  check(!keep([p[0] + n[0], p[1] + n[1], p[2] + n[2]]) && keep([p[0] - n[0], p[1] - n[1], p[2] - n[2]]), `clip (${on})`);
}

console.log(`upsideDown.test: ${checks} checks passed`);

// the offer: only with a hint, the setting off and not dismissed; never switches anything by itself
{
  const { upsideDownOffer } = await import("./upsideDown.ts");
  const hint = { source: "scan" as const, share: 0.93 };
  check(upsideDownOffer(null, false, false) === null, "no hint, no offer");
  check(upsideDownOffer(hint, true, false) === null, "on already: no offer");
  check(upsideDownOffer(hint, false, true) === null, "dismissed: no offer");
  const o = upsideDownOffer(hint, false, false)!;
  check(!!o && o.text.includes("the last scan") && o.action === "Show them upright", "the offer");
  check(upsideDownOffer({ source: "calibration", share: 1 }, false, false)!.text.includes("the calibration views"), "calibration");
  console.log(`upsideDown.test: ${checks} checks passed (with the offer)`);
}

// the places to look from, worked out in the upright view's axes, land where the turned view shows the same point
{
  const { fromUprightView } = await import("./upsideDown.ts");
  const p: [number, number, number] = [12, -40, 310];
  for (const on of [false, true]) check(same(fromUprightView(cvToThreeXYZ(...p, false), on), cvToThreeXYZ(...p, on)), `view place (${on})`);
  console.log(`upsideDown.test: ${checks} checks passed (with the view places)`);
}
