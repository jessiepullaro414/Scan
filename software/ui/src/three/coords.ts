/**
 * Coordinates. The engine's world frame is the camera frame of the first tracked frame,
 * OpenCV axes (x right, y down, z forward), in mm. three.js is y-up: everything in the world
 * frame goes under a group rotated 180° about X (x, y, z) → (x, −y, −z), so poses and meshes
 * are used unchanged inside it (see ARCHITECTURE.md §2 and APP_API.md "Coordinates").
 *
 * Cameras mounted upside down (`[camera] upside_down`): the first camera's picture-up is down, so the group turns
 * 180° about Y instead, (x, y, z) → (−x, y, −z): the same view turned about the line of sight, upright (view only;
 * lib/upsideDown.ts). The device store sets it (`setWorldTurned`); every conversion here follows it.
 */
import { Box3, Matrix4, Sphere, Vector3 } from "three";
import { cvToThreeXYZ, floorY, worldRotation } from "../lib/upsideDown.ts";

/** Euler rotation of the world-frame group for cameras the right way up: 180° about X. */
export const CV_TO_THREE_ROTATION: [number, number, number] = [Math.PI, 0, 0];

let turned = false;

/** The cameras are mounted upside down: the 3D views turn (set by the device store). */
export function setWorldTurned(on: boolean): void {
  turned = on;
}

export function worldTurned(): boolean {
  return turned;
}

/** Euler rotation of the world-frame group now: {@link CV_TO_THREE_ROTATION}, or 180° about Y when turned. */
export function cvRotation(on: boolean = turned): [number, number, number] {
  return on ? worldRotation(true) : CV_TO_THREE_ROTATION;
}

/** The world-frame group's rotation as a matrix. */
export function cvMatrix(on: boolean = turned, out = new Matrix4()): Matrix4 {
  return on ? out.makeRotationY(Math.PI) : out.makeRotationX(Math.PI);
}

/** three.js height of a floor grid `gap` under a model whose OpenCV y runs from `minY` to `maxY`. */
export function gridYUnder(minY: number, maxY: number, gap: number): number {
  return floorY(minY, maxY, turned, gap);
}

/** A world-frame (OpenCV) point in three.js world coordinates. */
export function cvToThree(v: Vector3, out = new Vector3()): Vector3 {
  if (!turned) return out.set(v.x, -v.y, -v.z);
  const [x, y, z] = cvToThreeXYZ(v.x, v.y, v.z, true);
  return out.set(x, y, z);
}

/** `T_wc` (16 numbers, row-major) into a Matrix4. */
export function matrixFromRowMajor(T: ArrayLike<number>, out = new Matrix4()): Matrix4 {
  return out.set(T[0], T[1], T[2], T[3], T[4], T[5], T[6], T[7], T[8], T[9], T[10], T[11], T[12], T[13], T[14], T[15]);
}

/** Axis-aligned bounds of the first `count` points of an xyz array. */
export function boundsOf(pos: ArrayLike<number>, count: number): { box: Box3; sphere: Sphere } | null {
  if (count <= 0) return null;
  let minX = Infinity,
    minY = Infinity,
    minZ = Infinity,
    maxX = -Infinity,
    maxY = -Infinity,
    maxZ = -Infinity;
  for (let i = 0, n = count * 3; i < n; i += 3) {
    const x = pos[i],
      y = pos[i + 1],
      z = pos[i + 2];
    if (!(x === x && y === y && z === z)) continue; // skip NaN
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (z < minZ) minZ = z;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
    if (z > maxZ) maxZ = z;
  }
  if (minX === Infinity) return null;
  const box = new Box3(new Vector3(minX, minY, minZ), new Vector3(maxX, maxY, maxZ));
  const center = box.getCenter(new Vector3());
  // Tight radius: the farthest point from the box centre.
  let r2 = 0;
  for (let i = 0, n = count * 3; i < n; i += 3) {
    const dx = pos[i] - center.x,
      dy = pos[i + 1] - center.y,
      dz = pos[i + 2] - center.z;
    const d = dx * dx + dy * dy + dz * dz;
    if (d > r2) r2 = d;
  }
  return { box, sphere: new Sphere(center, Math.sqrt(r2)) };
}

/** Nominal scanner optics (ARCHITECTURE.md §7): fx ≈ 720 at 1280×800 → tan of the half angles. */
export const FRUSTUM_TAN = { x: 640 / 720, y: 400 / 720 };
