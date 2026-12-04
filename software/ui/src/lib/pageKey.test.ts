/**
 * Checks the pages' keys (review 1, F1, `npm test`): the viewer of another scan is a new page, so nothing of the
 * previous scan (report pictures, laser cloud, a half-made measurement) is kept; the same scan keeps its page.
 */
import { pageKey } from "./pageKey.ts";
import type { Route } from "./router.tsx";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`check failed: ${what}`);
}

const viewerA: Route = { name: "viewer", pid: "p1", sid: "s1" };
const viewerB: Route = { name: "viewer", pid: "p1", sid: "s2" };
const viewerOtherProject: Route = { name: "viewer", pid: "p2", sid: "s1" };
check(pageKey(viewerA) !== undefined, "a viewer page has a key");
check(pageKey(viewerA) !== pageKey(viewerB), "viewer routes of two scans give different keys");
check(pageKey(viewerA) !== pageKey(viewerOtherProject), "the same scan id in another project is another page");
check(pageKey(viewerA) === pageKey({ name: "viewer", pid: "p1", sid: "s1" }), "the same scan gives the same key");

// the pages that had a key keep the same one
check(pageKey({ name: "process", pid: "p1", sid: "s1" }) === "p1/s1", "the processing page's key is unchanged");
const align = (target: string | null): Route => ({ name: "align", pid: "p1", target, source: null, more: [] });
check(pageKey(align("s1")) === "p1" && pageKey(align("s2")) === "p1", "the align page's key is the project, as before");

console.log(`pageKey: ${checks} checks passed`);
