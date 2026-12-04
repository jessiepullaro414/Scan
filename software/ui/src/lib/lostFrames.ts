/**
 * The frames a recording lost (ENGINE_PLAN SR7; APP_API.md "Scan"): `camera_skipped`, the frames the camera skipped
 * while recording (the PC or the USB link was too slow to take them), and `frames_not_written`, the frames that could
 * not be saved (the disk). The engine keeps both on the scan's entry; a scan saved before it did has neither, and
 * nothing is said for it (absent means not known, not zero). Said only when a count is above zero, as a warning: the
 * scan is kept and can be made into a mesh as usual. The engine's "Scan saved" notice says the same words
 * (`_lost_frames_words` in ohs/server/studio.py). Pure; lostFrames.test.ts checks it.
 */
import type { Scan } from "../api/types.ts";

type Counts = Pick<Scan, "camera_skipped" | "frames_not_written">;

const frames = (n: number) => (n === 1 ? "1 frame" : `${n} frames`);
const count = (n: unknown) => (typeof n === "number" && Number.isFinite(n) && n > 0 ? Math.round(n) : 0);

/** The sentence, or null when nothing was lost (or it is not known). */
export function lostFramesText(scan: Counts | null | undefined): string | null {
  const notSaved = count(scan?.frames_not_written);
  const skipped = count(scan?.camera_skipped);
  const parts: string[] = [];
  if (notSaved) parts.push(`${frames(notSaved)} could not be saved (the disk may be full or unplugged)`);
  if (skipped) parts.push(`the camera skipped ${frames(skipped)} (the PC or the USB link may have been too slow)`);
  if (!parts.length) return null;
  const text = parts.join(", and ");
  return `${text[0].toUpperCase()}${text.slice(1)}.`;
}

/** The scan row's short warning (the sentence on hover), or null. */
export function lostFramesChip(scan: Counts | null | undefined): { text: string; title: string } | null {
  const title = lostFramesText(scan);
  if (!title) return null;
  const n = count(scan?.frames_not_written) + count(scan?.camera_skipped);
  return { text: `${frames(n)} lost`, title };
}

/** The counts of a scan as the "Scan saved" card has them: the project's fresh copy, else the stop answer's. */
export function lostCounts(fresh: Counts | null | undefined, stopped: Counts | null | undefined): Counts {
  return {
    camera_skipped: fresh?.camera_skipped ?? stopped?.camera_skipped,
    frames_not_written: fresh?.frames_not_written ?? stopped?.frames_not_written,
  };
}
