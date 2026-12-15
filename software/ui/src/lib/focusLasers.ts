/**
 * Focus the lasers (FEATURE_PLAN X4m): the screen's words and small rules, plain TypeScript so `npm test` checks them.
 *
 * A laser's setting name need not match the direction its line runs (on the owner's scanner "vertical" draws a level
 * line): the direction shown comes from the reading's `family`, the way the line runs in the picture.
 * There is no pass/fail width: the owner does not believe the lasers focus to a fixed width, so the screen shows the
 * width now and the best so far, and the engine's own words for which way to turn.
 */
import type { FocusLaserSummary, FocusReading } from "../api/types";

/** "a level line" / "an upright line" from a reading's family; null when not known yet. */
export function lineWords(family: string | null | undefined): string | null {
  if (family === "horizontal") return "a level line";
  if (family === "vertical") return "an upright line";
  return null;
}

/** "Level line" / "Upright line" (a list row), or the laser's own label when its direction is not known yet. */
export function laserTitle(l: Pick<FocusLaserSummary, "label" | "name">, family: string | null | undefined): string {
  const w = lineWords(family);
  if (w) return w.replace(/^an? /, "").replace(/^./, (c) => c.toUpperCase());
  const label = l.label || l.name;
  return label.charAt(0).toUpperCase() + label.slice(1);
}

/** "Laser 2 of 4, a level line". */
export function laserHeading(index: number, count: number, family: string | null | undefined): string {
  const w = lineWords(family);
  return `Laser ${index + 1} of ${count}${w ? `, ${w}` : ""}`;
}

/** A width in pixels: "4.2"; "–" for none. */
export function fmtWidth(px: number | null | undefined): string {
  if (px === null || px === undefined || !Number.isFinite(px)) return "–";
  return px >= 100 ? px.toFixed(0) : px.toFixed(1);
}

/** The pitch of the tone for a width: higher as the line gets thinner (16 px: 220 Hz, 8 px: 440 Hz, 4 px: 880 Hz). */
export function toneHz(widthPx: number): number {
  const w = Math.max(0.5, widthPx);
  return Math.min(1600, Math.max(160, 3520 / w));
}

export type ReadingLook = {
  /** "hidden": no line in view (a hand in the beam, the scanner moved): never an error. */
  kind: "waiting" | "hidden" | "bright" | "width";
  /** The big line under the digits. */
  text: string;
  /** Smaller words under it (the engine's reason or note), or null. */
  detail: string | null;
  tone: "ok" | "warn" | "neutral";
};

const GOOD = new Set(["thinner", "done"]);
const TURN_BACK = new Set(["wider", "passed", "bowed"]);

/** What the screen says about the latest reading of the lit laser (`null`: none yet since it was lit). */
export function readingLook(r: FocusReading | null): ReadingLook {
  if (!r) return { kind: "waiting", text: "Hold on: reading", detail: null, tone: "neutral" };
  if (r.flooded || r.verdict === "flooded")
    return { kind: "bright", text: r.text || "Too bright for a reading", detail: "The camera is turned down by itself: give it a moment.", tone: "neutral" };
  if (!r.found || r.width_px === null)
    return { kind: "hidden", text: "Line hidden", detail: r.reason || r.text || null, tone: "neutral" };
  const tone = r.verdict && GOOD.has(r.verdict) ? "ok" : r.verdict && TURN_BACK.has(r.verdict) ? "warn" : "neutral";
  return { kind: "width", text: r.text || "Hold on: reading", detail: r.note || null, tone };
}

/** The laser after `current` in the list, or null on the last one (Next then ends the step). */
export function isLastLaser(lasers: Pick<FocusLaserSummary, "name">[], current: string | null): boolean {
  if (!lasers.length) return true;
  return current === lasers[lasers.length - 1].name;
}

/** How much thinner the best line is than the first reading, in percent (null without both). */
export function thinnerPct(l: Pick<FocusLaserSummary, "first_px" | "best_px">): number | null {
  if (!l.first_px || !l.best_px || l.first_px <= 0) return null;
  return Math.round((100 * (l.first_px - l.best_px)) / l.first_px);
}
