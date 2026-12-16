/**
 * The Lasers step's rows, one per laser (X4r-11 3b): its views near, in the middle and far against what each end
 * needs, and the depth error its fit leaves so far with a plain word. The number is shown, never demanded.
 *
 * Plain TypeScript (no React, no icons) so `npm test` can check it.
 */
import type { CalibDepthGrade, CalibLaserRow } from "../api/types";
import { laserLabel } from "./laserSet.ts";

export type EndCell = { key: "near" | "mid" | "far"; label: string; n: number; need: number; done: boolean };
export type EndsRow = { key: string; label: string; ends: EndCell[]; full: boolean; depth: string | null; grade: CalibDepthGrade | null; note: string | null };

const ENDS = [
  { key: "near", label: "Near" },
  { key: "mid", label: "Middle" },
  { key: "far", label: "Far" },
] as const;

export function endsRows(rows: readonly CalibLaserRow[]): EndsRow[] {
  return rows.map((r) => {
    const ends = ENDS.map(({ key, label }) => {
      const need = r.need[key];
      const n = Math.min(r[key], need);
      return { key, label, n, need, done: n >= need };
    });
    return {
      key: r.name,
      label: laserLabel(r.name), // as the app's other laser rows say it

      ends,
      full: ends.every((e) => e.done),
      depth: r.depth_text,
      grade: r.depth_grade,
      note: r.depth_note ?? null,
    };
  });
}

/** "about 0.4 mm at 300 mm: good"; without a number the server's reason (under 4 views, a sheet that measures
 * depth poorly, ...): never a good one. */
export function depthLine(row: EndsRow): string {
  return row.depth && row.grade ? `${row.depth}: ${row.grade}` : (row.note ?? "depth error after 4 views with its line");
}
