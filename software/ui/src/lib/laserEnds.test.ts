/**
 * Checks for the Lasers step's rows (`npm test`): the ends' ticks and the depth error's words. Plain TypeScript that
 * Node runs as it is (type stripping), no test framework: a failed check throws.
 */
import type { CalibLaserRow } from "../api/types.ts";
import { depthLine, endsRows } from "./laserEnds.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`laserEnds.test: ${what}`);
}

const need = { near: 2, mid: 1, far: 2 };
const row = (name: string, label: string, near: number, mid: number, far: number, mm: number | null): CalibLaserRow => ({
  name, label, near, mid, far, need, depth_mm: mm,
  depth_text: mm === null ? null : `about ${mm.toFixed(1)} mm at 300 mm`,
  depth_grade: mm === null ? null : mm <= 0.5 ? "good" : mm <= 0.8 ? "fair" : "weak",
  depth_note: mm === null ? "depth error after 4 views with its line" : null,
});

const rows = endsRows([row("vertical", "vertical", 2, 1, 1, 0.43), row("vertical_2", "second vertical", 0, 0, 0, null)]);
check(rows[0].label === "Vertical" && rows[1].label === "Vertical 2", "labels as the page shows them");
check(rows[0].ends.map((e) => `${e.label} ${e.n}/${e.need}`).join(", ") === "Near 2/2, Middle 1/1, Far 1/2", "ticks per end");
check(!rows[0].full && rows[0].ends[2].done === false, "an end short of its views is not done");
check(endsRows([row("h", "horizontal", 2, 1, 2, 1.2)])[0].full, "both ends and the middle: full");
check(endsRows([row("h", "horizontal", 5, 3, 4, null)])[0].ends.every((e) => e.n === e.need), "counted up to what is needed");
check(depthLine(rows[0]) === "about 0.4 mm at 300 mm: good", "the number with its word");
check(depthLine(rows[1]) === "depth error after 4 views with its line", "under 4 views: no number");
const lever = { ...row("v", "vertical", 2, 1, 2, null), depth_note: "its line passes close to a camera, so it measures depth poorly" };
check(depthLine(endsRows([lever])[0]) === lever.depth_note, "the true reason, not a count of views");
check(depthLine(endsRows([row("h", "horizontal", 2, 1, 2, 1.2)])[0]) === "about 1.2 mm at 300 mm: weak", "weak is said, not demanded");

console.log(`laserEnds.test: ${checks} checks passed`);
