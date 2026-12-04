/**
 * Checks fmtShareAt (review of the fixes, 1, `npm test`): a share keeps the decimals its place showed before; only a
 * share that would read "100 %" while below 1, or "0 %" / "0.0 %" while above 0, changes.
 */
import { fmtShareAt } from "./check.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`shareAt.test: ${what}`);
}
const NN = String.fromCharCode(0x202f);
const eq = (got: string, want: string, what: string) => check(got === want.replaceAll(" %", `${NN}%`), `${what}: got ${JSON.stringify(got)}`);

// as before (the old forms, no decimal lost)
eq(fmtShareAt(0.866), "87 %", "0 decimals, as fmtPct");
eq(fmtShareAt(0.123, 1), "12.3 %", "1 decimal kept");
eq(fmtShareAt(0.5, 1), "50.0 %", "1 decimal kept, even .0");
eq(fmtShareAt(0.9973, 1), "99.7 %", "the deviation legend's near-all");
eq(fmtShareAt(1), "100 %", "all");
eq(fmtShareAt(0, 1), "0.0 %", "a true none keeps its form");
eq(fmtShareAt(0.92), "92 %", "the confidence legend");
// the false extremes
eq(fmtShareAt(0.996), "99.6 %", "0.996 at 0 decimals is not 100");
eq(fmtShareAt(0.9996), "over 99.9 %", "0.9996 is not 100");
eq(fmtShareAt(0.9996, 1), "over 99.9 %", "nor 100.0");
eq(fmtShareAt(0.004), "0.4 %", "0.004 at 0 decimals is not 0");
eq(fmtShareAt(0.0004, 1), "under 0.1 %", "0.0004 is not 0.0");
check(fmtShareAt(null) === "–" && fmtShareAt(Number.NaN) === "–", "no value");

console.log(`shareAt.test: ${checks} checks passed`);
