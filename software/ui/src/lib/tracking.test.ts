/**
 * Checks for the distance gauge's zones and the tracking words when the part is too close (`npm test`). The server
 * sends a distance under its too_close_mm (DIST_MIN when it sends none) while the part is too near (ohs/server/near.py).
 * Plain TypeScript that Node runs as it is (type stripping), no test framework: a failed check throws.
 */
import { DIST_MIN, TOO_CLOSE, ZONE_TEXT, describeReason, describeTracking, distanceZone } from "./tracking.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`tracking.test: ${what}`);
}

// the gauge: under the limit is "too close", never "good"
check(distanceZone(118) === "too-close", "118 mm is too close");
check(distanceZone(DIST_MIN - 1) === "too-close", "just under the limit is too close");
check(distanceZone(260) === "good", "260 mm is good");
check(distanceZone(null) === "none" && ZONE_TEXT.none === "No surface", "no number: No surface");
check(ZONE_TEXT["too-close"] === "Too close" && /back/i.test(TOO_CLOSE.hint ?? ""), "the gauge says Too close (two short lines), the badge says to move back");

// the server's line (status too_close_mm): the near end the scan's depth reaches plus 10 mm (about 114 in a markerless
// scan): a part at 120 mm is measured, the gauge says move back a little; at 110 mm Too close; without the field: 150
check(distanceZone(110, 113.6) === "too-close", "110 mm under a 113.6 mm line is too close");
check(distanceZone(120, 113.6) === "close" && ZONE_TEXT.close === "Move back a little", "120 mm over the line: move back a little");
check(distanceZone(155, 160) === "too-close", "a scan without the closer search: under 160 mm too close");
check(distanceZone(120, null) === "too-close" && distanceZone(120, undefined) === "too-close", "no line sent: 150 as before");
check(describeTracking("lost", "few_inliers", 120, 113.6).text === "Too little shape to follow", "lost at 120 mm with the line at 113.6: its reason");
check(describeTracking("lost", "few_inliers", 110, 113.6).text === "Too close", "lost at 110 mm with the line at 113.6: Too close");

// the badge: lost or weak while too close says so, with the plain hint
const lost = describeTracking("lost", "few_inliers", 118);
check(lost.text === TOO_CLOSE.text && lost.hint === TOO_CLOSE.hint, "lost while too close: Too close, move back");
const weak = describeTracking("weak", "low_fitness", 130);
check(weak.text === "Too close" && /move the scanner back/i.test(weak.hint ?? ""), "weak while too close");
// otherwise the reasons as before
const far = describeTracking("lost", "few_inliers", 260);
check(far.text === "Too little shape to follow", "lost at a good distance keeps its reason");
check(describeTracking("lost", "few_inliers").text === "Too little shape to follow", "no distance given: as before");
check(describeTracking("ok", null, 118).text === null, "tracking fine: the badge adds nothing (the gauge says it)");
// the result viewer's "Frames not tracked" (report.failures): the frames Make mesh left out have words of their own
const unproven = describeReason("relock_unproven");
check(unproven?.text === "Left out: the scanner found its place but lost it again within a second" &&
      unproven?.hint === "Scan that area again if surface is missing there.", "relock_unproven: its own words, not the key");

console.log(`tracking.test: ${checks} checks passed`);
