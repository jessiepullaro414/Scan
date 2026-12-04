/**
 * The automatic Make mesh after Stop (store/session.ts): which scan, at which quality. A second pass (`continues`) is
 * made by the engine itself; a scan without frames has nothing to mesh; Settings can turn it off.
 */
import type { ProcessQuality } from "../api/types.ts";

export type AutoMeshRequest = { sid: string; quality: ProcessQuality | undefined; name: string };

export function autoMeshRequest(scan: { id: string; name: string; n_frames: number; continues?: unknown }, autoMesh: boolean): AutoMeshRequest | null {
  if (scan.continues || !autoMesh || !(scan.n_frames > 0)) return null;
  // no quality: the engine uses the scan's preset's, else Standard (APP_API.md; review 1, F3)
  return { sid: scan.id, quality: undefined, name: scan.name };
}

/** The body of `POST .../process`: a quality left out is the scan's preset's on the engine (APP_API.md), else Standard. */
export function processBody(quality: ProcessQuality | undefined, fineWalls?: boolean): { quality?: ProcessQuality; fine_walls?: boolean } {
  return { ...(quality !== undefined ? { quality } : {}), ...(fineWalls !== undefined ? { fine_walls: fineWalls } : {}) };
}
