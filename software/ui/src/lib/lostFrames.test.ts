/** Checks for the frames a recording lost (ENGINE_PLAN SR7, `lostFrames.ts`, `npm test`). Plain TypeScript run by Node. */
import { lostCounts, lostFramesChip, lostFramesText } from "./lostFrames.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`lostFrames.test: ${what}`);
}

// an older scan (no fields: not known), and a scan that lost nothing: nothing is said
check(lostFramesText({}) === null && lostFramesText(null) === null && lostFramesChip({}) === null, "an older scan: nothing");
check(lostFramesText({ camera_skipped: 0, frames_not_written: 0 }) === null, "nothing lost: nothing");

// each count alone, and both: the engine's own words (ohs/server/studio.py, "Scan saved")
const notSaved = lostFramesText({ frames_not_written: 2, camera_skipped: 0 });
check(notSaved === "2 frames could not be saved (the disk may be full or unplugged).", `not saved: ${notSaved}`);
const skipped = lostFramesText({ camera_skipped: 1 });
check(skipped === "The camera skipped 1 frame (the PC or the USB link may have been too slow).", `skipped: ${skipped}`);
const both = lostFramesText({ frames_not_written: 2, camera_skipped: 7 });
check(
  both === "2 frames could not be saved (the disk may be full or unplugged), and the camera skipped 7 frames (the PC or the USB link may have been too slow).",
  `both: ${both}`,
);
check(!/—/.test(both ?? ""), "no em dash");

// the scan row's chip: the total, the sentence on hover
const chip = lostFramesChip({ frames_not_written: 2, camera_skipped: 7 });
check(chip?.text === "9 frames lost" && chip.title === both, `the chip: ${JSON.stringify(chip)}`);

// the "Scan saved" card: the project's copy when it has the counts, else the stop answer's
check(lostCounts({}, { camera_skipped: 4 }).camera_skipped === 4, "the stop answer's when the project's copy has none");
check(lostCounts({ camera_skipped: 0 }, { camera_skipped: 4 }).camera_skipped === 0, "the project's copy first");

console.log(`lostFrames.test: ${checks} checks passed`);
