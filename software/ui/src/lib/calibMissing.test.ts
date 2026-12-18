/**
 * calkeep: the Scan page's warning when the lasers or the motion sensor are not calibrated (`npm test`).
 */
import type { DeviceState } from "../api/types.ts";
import { calibMissing, missingView } from "./calibMissing.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`check failed: ${what}`);
}

const LASERS = { part: "lasers" as const, step: "lasers" as const, text: "The lasers are not calibrated, so this scan gets no laser points: bare metal and plain surfaces may come out with holes." };
const IMU = { part: "imu" as const, step: "imu" as const, text: "The motion sensor is not calibrated, so this scan follows the part less surely on fast moves and plain surfaces." };
const dev = (missing: unknown, loaded = true, connected = true) =>
  ({ connected, calibration: { loaded, missing } }) as unknown as DeviceState;

check(calibMissing(null).length === 0, "no device: nothing");
check(calibMissing(dev(undefined)).length === 0, "an older engine: nothing");
check(calibMissing(dev([LASERS], false)).length === 0, "no calibration at all: said elsewhere");
check(calibMissing(dev([LASERS], true, false)).length === 0, "not connected: nothing");
check(calibMissing(dev([LASERS, IMU])).length === 2, "both missing");

check(missingView([]) === null, "nothing missing: no box");
const both = missingView([LASERS, IMU])!;
check(both.title === "The lasers and the motion sensor are not calibrated", `title: ${both.title}`);
check(both.lines.length === 2 && both.lines[0] === LASERS.text, "the engine's sentences, as they are");
check(both.actions.map((a) => a.step).join() === "lasers,imu", "a button per step");
check(both.actions[0].label === "Calibrate the lasers (step 5)", `label: ${both.actions[0].label}`);
check(both.then.includes("You can still scan"), "not a block");
check(both.chips.join() === "No laser points: lasers not calibrated,Motion sensor not calibrated", `chips: ${both.chips}`);
check(missingView([LASERS])!.title === "The lasers are not calibrated", "lasers only");
check(missingView([IMU])!.title === "The motion sensor is not calibrated", "motion sensor only");
const some = missingView([{ ...LASERS, text: "The second vertical laser is not calibrated, so its line gives no points in this scan." }])!;
check(some.title === "Part of the laser calibration is missing", `some lasers: ${some.title}`);
// review 2026-12-18: with some lasers calibrated the scan does get laser points
check(some.chips.join() === "Some lasers not calibrated", `some lasers chip: ${some.chips}`);
for (const v of [both, some]) {
  for (const t of [v.title, v.then, ...v.chips, ...v.actions.map((a) => a.label)]) check(!/\u2014| - /.test(t), `plain: ${t}`);
}

console.log(`calibMissing: ${checks} checks passed`);
