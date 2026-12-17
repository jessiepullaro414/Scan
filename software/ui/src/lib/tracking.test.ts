/**
 * Checks for the distance gauge's zones and the tracking words when the part is too close (`npm test`). The server
 * sends a distance under DIST_MIN while the part is nearer than the live depth can measure (ohs/server/near.py).
 * Plain TypeScript that Node runs as it is (type stripping), no test framework: a failed check throws.
 */
import { DIST_MIN, TOO_CLOSE, ZONE_TEXT, describeTracking, distanceZone } from "./tracking.ts";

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

console.log(`tracking.test: ${checks} checks passed`);
