/**
 * Plain-language tracking messages. The engine reports machine reasons (see
 * ohs/track/markerless.py and markers.py); free-text reasons are shown as they are,
 * split at the first ":" into what happened and what to do.
 */
import type { TrackingState } from "../api/types";

type Reason = { text: string; hint: string };

const REASONS: Record<string, Reason> = {
  // markerless (ICP + TSDF)
  no_depth: { text: "No depth on the surface", hint: "Hold the scanner 200–350 mm from the part." },
  bad_depth: { text: "Unreliable depth", hint: "Avoid glare and turn the dots up." },
  model_not_visible: { text: "The model is out of view", hint: "Point back at an area you already scanned." },
  diverged: { text: "Tracking jumped", hint: "Move slower and keep overlap with the scanned area." },
  few_inliers: { text: "Too little shape to follow", hint: "Add tags or move closer." },
  low_fitness: { text: "Little overlap with the model", hint: "Slow down and keep the scanned area in view." },
  high_rmse: { text: "Surface doesn't match the live preview", hint: "Hold steady; check the part hasn't moved." },
  jump: { text: "Moved too fast", hint: "Slow down and return to the last good spot." },
  // a re-lock the tracker could not stand behind, and a view too flat to hold the position (the same words as the
  // server's LOST_HINTS, which the live badge shows)
  relock_contradicts: {
    text: "The scanner found a place that doesn't match what it has already seen",
    hint: "Move back over a part you scanned a moment ago.",
  },
  imu_disagrees: {
    text: "The scanner found a place that doesn't fit how it moved",
    hint: "Move back over a part you scanned a moment ago.",
  },
  relock_unjudged: { text: "The scanner can't check where it is", hint: "Point it at a part you have already scanned." },
  relock_unsure: {
    text: "This view fits more than one place",
    hint: "Move to a spot with an edge, a hole or a corner you scanned before.",
  },
  weak_view: { text: "This view is too flat to follow", hint: "Tilt the scanner so an edge or a corner is in view." },
  // Make mesh only (ohs.app.pipeline, "A re-lock on probation"): frames left out of the mesh, never a live reason
  relock_unproven: {
    text: "Left out: the scanner found its place but lost it again within a second",
    hint: "Scan that area again if surface is missing there.",
  },
  // markers (AprilTags)
  not_initialized: { text: "Waiting for tags", hint: "Show at least 2 AprilTags to start the map." },
  no_tags: { text: "No tags in view", hint: "Point at an area with AprilTag stickers." },
  few_tags: { text: "Too few tags", hint: "Keep 2 or more tags in view, or add stickers." },
  high_residual: { text: "Tags don't agree", hint: "A tag may have moved; hold steady." },
  high_reprojection: { text: "Tag positions are inconsistent", hint: "Move closer or reduce motion blur." },
};

export type TrackingInfo = { label: string; text: string | null; hint: string | null };

const LABELS: Record<TrackingState, string> = {
  idle: "Not tracking",
  ok: "Tracking OK",
  weak: "Tracking weak",
  lost: "Tracking lost",
};

export function describeReason(reason: string | null | undefined): Reason | null {
  if (!reason) return null;
  const known = REASONS[reason.trim().toLowerCase()];
  if (known) return known;
  const i = reason.indexOf(":");
  const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
  if (i > 0) return { text: cap(reason.slice(0, i).trim()), hint: cap(reason.slice(i + 1).trim()) };
  return { text: cap(reason.replace(/_/g, " ")), hint: "" };
}

/** What the badge says when the gauge says "Too close" (the server's distance_mm under its too_close_mm, ohs/server/near.py). */
export const TOO_CLOSE: Reason = { text: "Too close", hint: "Move the scanner back." };

/**
 * `distanceMm` (the status's distance_mm, optional): while it is too close, a weak or lost tracking is told as that,
 * since the part nearer than the depth can measure is what the tracker lost. `tooCloseMm`: the status's too_close_mm.
 */
export function describeTracking(
  state: TrackingState,
  reason: string | null | undefined,
  distanceMm?: number | null,
  tooCloseMm?: number | null,
): TrackingInfo {
  const near = (state === "weak" || state === "lost") && distanceZone(distanceMm, tooCloseMm) === "too-close";
  const r = state === "ok" || state === "idle" ? null : near ? TOO_CLOSE : describeReason(reason);
  return {
    label: LABELS[state] ?? "Tracking",
    text: r?.text ?? (state === "lost" ? "Tracking lost" : null),
    hint: r?.hint || (state === "lost" ? "Return to the dashed scanner: tracking resumes on its own." : null),
  };
}

// ------------------------------------------------------------------ distance zones
/** "Too close" under this when the server does not say where (status too_close_mm missing: an older server). */
export const DIST_MIN = 150;
/** The gauge bar's near end: the depth reaches about 104 mm in a markerless scan (ohs/server/near.py). */
export const BAR_MIN = 100;
export const DIST_MAX = 450;
export const SWEET_MIN = 200;
export const SWEET_MAX = 350;

export type DistanceZone = "none" | "too-close" | "close" | "good" | "far" | "too-far";

/** `tooCloseMm`: the status's too_close_mm, where "Too close" starts for this scan (the near end its depth reaches
 * plus 10 mm; DIST_MIN when missing). "Move back a little" from there to SWEET_MIN. */
export function distanceZone(d: number | null | undefined, tooCloseMm?: number | null): DistanceZone {
  if (d === null || d === undefined || !Number.isFinite(d) || d <= 0) return "none";
  const line = typeof tooCloseMm === "number" && Number.isFinite(tooCloseMm) && tooCloseMm > 0 ? tooCloseMm : DIST_MIN;
  if (d < line) return "too-close";
  if (d < SWEET_MIN) return "close";
  if (d <= SWEET_MAX) return "good";
  if (d <= DIST_MAX) return "far";
  return "too-far";
}

export const ZONE_TEXT: Record<DistanceZone, string> = {
  none: "No surface",
  "too-close": "Too close",
  close: "Move back a little",
  good: "Good distance",
  far: "Move closer",
  "too-far": "Too far",
};
