/**
 * The camera step's capture screen (calguide, 2026-12-17): when the screen may say "good". Pure; `calibChecklist.test.ts`
 * checks it (`npm test`).
 *
 * - A good spot is a usable frame that is a new view: the server's `ready` says only "usable" (enough corners in both
 *   pictures); `new` false means too close to a captured view, which is never taken, so no green and no ring then.
 * - The checklist is the grade's own rows (the server's calib_results.stereo_checks): every row green, the scale
 *   aside when it is not measured, is a good result. The height row must be measured: the grade needs it. A pending
 *   row (an estimate until the fit of exactly the views captured so far) is never green: the fit can still turn it red.
 */
import type { CalibCheck, CalibLive } from "../api/types";

export function goodSpot(live: Pick<CalibLive, "ready" | "new"> | null | undefined): boolean {
  return !!live && live.ready && live.new !== false;
}

/** A row shown and counted as green: good, and not an estimate waiting for the fit of exactly these views. */
export function rowGreen(r: CalibCheck): boolean {
  return r.ok === true && !r.pending;
}

/** How many rows are green ("5 of 7 green"): pending rows never count. */
export function greenCount(rows: readonly CalibCheck[] | null | undefined): number {
  return rows ? rows.filter(rowGreen).length : 0;
}

export function checklistGreen(rows: readonly CalibCheck[] | null | undefined): boolean {
  if (!rows || !rows.length) return false;
  return (
    rows.every((r) => r.ok !== false && !r.pending) &&
    rows.some((r) => r.key === "height" && r.ok === true) &&
    rows.every((r) => r.key === "scale" || r.ok === true)
  );
}
