/**
 * Checks for the camera step's "good" on the capture screen (calibChecklist.ts, `npm test`): a usable frame too close
 * to a captured view is not a good spot, and the checklist is green only when every row the grade judges is.
 * Plain TypeScript run by Node.
 */
import type { CalibCheck } from "../api/types";
import { checklistGreen, goodSpot, greenCount, rowGreen } from "./calibChecklist.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`calibChecklist.test: ${what}`);
}

check(goodSpot({ ready: true, new: true }), "usable and new: a good spot");
check(!goodSpot({ ready: true, new: false }), "usable but too close to a view: not a good spot (the owner's 25 presses of Space)");
check(goodSpot({ ready: true }), "an older server without `new`: as before");
check(!goodSpot({ ready: false, new: null }), "not usable");
check(!goodSpot(null), "no message");

const KEYS = ["fit", "coverage_left", "coverage_right", "views", "tilt", "height", "scale"] as const;
const rows = (ok: Partial<Record<(typeof KEYS)[number], boolean | null>>): CalibCheck[] =>
  KEYS.map((key) => ({ key, label: key, value: "", ok: key in ok ? (ok[key] as boolean | null) : true, help: "", pending: false }));
check(checklistGreen(rows({})), "every row green");
check(checklistGreen(rows({ scale: null })), "the scale not measured: still good (as the grade)");
check(!checklistGreen(rows({ height: null })), "the height not measured: not good (the grade needs it)");
check(!checklistGreen(rows({ tilt: false })), "tonight: everything green but the tilt is not good");
check(!checklistGreen(rows({ fit: null })), "the fit not worked out yet: not good yet");
check(!checklistGreen([]), "no rows");
// review 1: between a capture and the fit of exactly these views every row is an estimate: never "good" then
const stale = rows({}).map((r) => ({ ...r, pending: true }));
check(!checklistGreen(stale), "every row green but still being worked out: not good yet");
check(!checklistGreen(rows({}).map((r) => (r.key === "views" ? { ...r, pending: true } : r))), "one pending row: not good yet");
const swappedRow: CalibCheck = { key: "swapped", label: "Left and right cameras", value: "swapped", ok: false, help: "", pending: false };
check(!checklistGreen([...rows({}), swappedRow]), "review 2: swapped cameras are never good");
// re-check 2: a pending row is not counted or drawn as green anywhere
check(greenCount(stale) === 0 && greenCount(rows({})) === 7, `pending rows are not counted green: ${greenCount(stale)}`);
check(!rowGreen({ ...stale[0] }) && rowGreen(rows({})[0]), "a pending row's dot is not green");

console.log(`calibChecklist.test: ${checks} checks passed`);
