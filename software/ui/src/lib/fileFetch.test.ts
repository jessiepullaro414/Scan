/**
 * Checks how files are saved (review 1, F5, `npm test`): with the real engine a small file (CAD, a section's DXF or
 * SVG, a CSV, a report) is fetched and its answer checked, so a refusal is told in the engine's words; the large mesh
 * files still stream through a link.
 */
import { ApiError } from "../api/http.ts";
import { fetchChecked, fetchOnce, isFetching, saveHow, watchFetching } from "./fileFetch.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`fileFetch.test: ${what}`);
}

check(saveHow(false, "small") === "fetch", `the real engine: a small file is fetched and checked (${saveHow(false, "small")})`);
check(saveHow(false, "large") === "link", "the real engine: a mesh file streams to disk");
check(saveHow(true, "small") === "fetch" && saveHow(true, "large") === "fetch", "the demo: every file is fetched");

const answer = (status: number, body: string | null, type = "application/json") => async () => new Response(body, { status, headers: { "Content-Type": type } });

const blob = await fetchChecked(answer(200, "ISO-10303-21;", "application/step"), "/x/cad/part.step");
check((await blob.text()) === "ISO-10303-21;", "a file that is there is saved as it came");

let err: unknown = null;
try {
  await fetchChecked(answer(409, JSON.stringify({ detail: "no fit is kept yet", hint: "keep a fit first" })), "/x/cad/part.step");
} catch (e) {
  err = e;
}
check(err instanceof ApiError && err.status === 409 && err.detail === "No fit is kept yet" && err.hint === "Keep a fit first", `the engine's words: ${JSON.stringify(err)}`);

err = null;
try {
  await fetchChecked(answer(404, null), "/x/frame/mesh.stl");
} catch (e) {
  err = e;
}
check(err instanceof ApiError && err.status === 404 && /isn't available \(404\)/.test(err.detail), `no words: the usual reason: ${String(err)}`);

// review of the fixes, 4: "Make the mesh first." only for a 404; other empty answers say the engine could not make it
err = null;
try {
  await fetchChecked(answer(500, null), "/x/cad/part.step");
} catch (e) {
  err = e;
}
check(
  err instanceof ApiError && err.status === 500 && err.detail === "The engine could not make the file (status 500)." && err.hint === null,
  `an empty 500: the engine could not make it, no mesh hint: ${JSON.stringify(err)} ${String(err)}`,
);
const notFound = await fetchChecked(answer(404, null), "/a").catch((e: unknown) => e);
check(notFound instanceof ApiError && /isn't available \(404\)/.test(notFound.detail) && notFound.hint === "Make the mesh first.", "a 404 keeps its words and hint");
// a network failure reads like the app's other "can't reach the engine" messages, not a raw TypeError
const down = await fetchChecked(async () => {
  throw new TypeError("Failed to fetch");
}, "/x/cad/part.step").catch((e: unknown) => e);
check(down instanceof ApiError && down.status === 0 && down.detail === "Can't reach the OpenHandScan engine" && !!down.hint, `the engine is down: ${String(down)}`);

// review of the fixes, 3: a second click on the same file while the first fetch is under way does nothing
let runs = 0;
let release: () => void = () => undefined;
const slow = () => {
  runs++;
  return new Promise<string>((res) => (release = () => res("done")));
};
const first = fetchOnce("/x/a.step", slow);
check(isFetching("/x/a.step"), "the first fetch is under way");
const seen: boolean[] = [];
const stop = watchFetching(() => seen.push(isFetching("/x/a.step")));
const second = await fetchOnce("/x/a.step", slow);
check(second === undefined && runs === 1, `a second request for the same address is a no-op (runs ${runs})`);
const other = fetchOnce("/x/b.step", async () => "b");
check(runs === 1 && (await other) === "b", "another address is fetched as usual");
release();
check((await first) === "done" && !isFetching("/x/a.step"), "the first ends, the address is free again");
check(seen.includes(false), "watchers hear when it ends");
stop();
const third = fetchOnce("/x/a.step", slow);
release();
await third;
check(runs === 2, "a click after it ended fetches again");
// a failure frees the address too
const failed = await fetchOnce("/x/c.step", async () => {
  throw new Error("no");
}).catch((e: Error) => e.message);
check(failed === "no" && !isFetching("/x/c.step"), "a failed fetch frees the address");

console.log(`fileFetch.test: ${checks} checks passed`);
