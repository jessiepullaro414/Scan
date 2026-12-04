/**
 * Checks the Check panel's start tolerance from a scan's preset (review 1, minor, `npm test`): the preset's tolerance
 * is set when its answer arrives, unless the user typed a tolerance while it was on its way.
 */
import { presetTolerance } from "./check.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`presetTolerance.test: ${what}`);
}

check(presetTolerance(0.05, 0.3, 0.3) === 0.05, "the preset names one, nothing typed meanwhile: it is set");
check(presetTolerance(undefined, 0.3, 0.3) === null, "the preset names none: nothing changes");
check(presetTolerance(0.05, 0.3, 0.1) === null, "the user typed 0.1 while the answer was on its way: it stays 0.1");

console.log(`presetTolerance.test: ${checks} checks passed`);
