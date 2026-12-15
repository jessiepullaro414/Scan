/**
 * Checks for Focus the lasers' words and rules (`npm test`): the direction from the reading's family, the widths, the
 * tone's pitch, a hidden line that is never an error, and the last laser. Plain TypeScript that Node runs as it is
 * (type stripping), no test framework: a failed check throws.
 */
import type { FocusReading } from "../api/types";
import { fmtWidth, isLastLaser, laserHeading, laserTitle, lineWords, readingLook, thinnerPct, toneHz } from "./focusLasers.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`focusLasers.test: ${what}`);
}

const reading = (r: Partial<FocusReading>): FocusReading => ({
  found: true,
  reason: null,
  width_px: 4.2,
  best_px: 4.0,
  verdict: "thinner",
  text: "Thinner: keep turning",
  note: null,
  held: false,
  restarted: null,
  sharpness: null,
  saturated_share: null,
  flooded: false,
  family: "horizontal",
  angle_deg: 0,
  background_used: true,
  ...r,
});

// the direction comes from the way the line runs, not from the setting's name
check(lineWords("horizontal") === "a level line", "horizontal is a level line");
check(lineWords("vertical") === "an upright line", "vertical is an upright line");
check(lineWords(null) === null, "no family, no words");
check(laserHeading(1, 4, "horizontal") === "Laser 2 of 4, a level line", "heading with the direction");
check(laserHeading(0, 4, null) === "Laser 1 of 4", "heading before the first reading");
check(laserTitle({ name: "vertical", label: "vertical" }, "horizontal") === "Level line", "a 'vertical' laser drawing a level line");
check(laserTitle({ name: "vertical_2", label: "second vertical" }, null) === "Second vertical", "the label until a reading");

// widths
check(fmtWidth(4.24) === "4.2", "one decimal");
check(fmtWidth(null) === "–", "no width");
check(fmtWidth(123.4) === "123", "wide lines without decimals");

// the tone rises as the line gets thinner, within limits
check(toneHz(4) > toneHz(8), "thinner is higher");
check(Math.abs(toneHz(8) - 440) < 1e-9, "8 px is 440 Hz");
check(toneHz(0.1) === 1600 && toneHz(100) === 160, "clamped");

// a hidden line is never an error
check(readingLook(null).kind === "waiting" && readingLook(null).tone === "neutral", "waiting for the first reading");
const hidden = readingLook(reading({ found: false, width_px: null, verdict: "no_reading", text: null, reason: "No laser line in view" }));
check(hidden.kind === "hidden" && hidden.text === "Line hidden" && hidden.detail === "No laser line in view" && hidden.tone === "neutral", "a hand in the beam");
check(readingLook(reading({ flooded: true, verdict: "flooded", text: "Too bright for a reading" })).kind === "bright", "flooded");
check(readingLook(reading({})).tone === "ok", "thinner is good");
const back = readingLook(reading({ verdict: "passed", text: "You passed the best: turn back a little" }));
check(back.tone === "warn" && back.text === "You passed the best: turn back a little", "the engine's words to turn back");

// the last laser and the gain
const l = [{ name: "vertical" }, { name: "horizontal" }];
check(!isLastLaser(l, "vertical") && isLastLaser(l, "horizontal"), "the last laser");
check(thinnerPct({ first_px: 12, best_px: 4 }) === 67, "67 % thinner");
check(thinnerPct({ first_px: null, best_px: 4 }) === null, "no first reading");

console.log(`focusLasers.test: ${checks} checks passed`);
