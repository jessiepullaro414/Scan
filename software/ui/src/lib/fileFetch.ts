/**
 * How a file from the engine is saved (lib/download.ts). A large mesh file streams straight to disk through a link;
 * a small file (CAD files, a section's DXF or SVG, a flush CSV, a report) is fetched first, so an answer that is not
 * the file (409 "keep a fit first", 422, 404) is told in the engine's words instead of a failed or wrong download.
 * In demo mode every file comes from the in-browser mock, so it is always fetched.
 */
import { ApiError, sentence, UNREACHABLE_HINT } from "../api/http.ts";

/** "small": generated or report files, checked before saving; "large": the mesh files, streamed. */
export type FileSize = "small" | "large";

export function saveHow(mock: boolean, size: FileSize): "fetch" | "link" {
  return mock || size === "small" ? "fetch" : "link";
}

// ---------------------------------------------------------------- one fetch per address at a time
const inFlight = new Set<string>();
const watchers = new Set<() => void>();
let version = 0;
const told = () => {
  version++;
  watchers.forEach((w) => w());
};

/** Goes up whenever a fetch starts or ends (a snapshot for React). */
export function fetchingVersion(): number {
  return version;
}

/** A file at this address is being fetched now. */
export function isFetching(url: string): boolean {
  return inFlight.has(url);
}

/** Called whenever a fetch starts or ends; returns the way to stop watching. */
export function watchFetching(w: () => void): () => void {
  watchers.add(w);
  return () => void watchers.delete(w);
}

/** `run` for this address, unless it is already being fetched: then nothing is done (undefined), so a second click on
 * a download does not start a second one. */
export async function fetchOnce<T>(url: string, run: () => Promise<T>): Promise<T | undefined> {
  if (inFlight.has(url)) return undefined;
  inFlight.add(url);
  told();
  try {
    return await run();
  } finally {
    inFlight.delete(url);
    told();
  }
}

/** The file's bytes, or an ApiError in the route's own words (else the usual reason). */
export async function fetchChecked(fetcher: (url: string) => Promise<Response>, url: string): Promise<Blob> {
  let res: Response;
  try {
    res = await fetcher(url);
  } catch {
    throw new ApiError(0, "Can't reach the OpenHandScan engine", UNREACHABLE_HINT, url);
  }
  if (!res.ok) {
    // the route's own words when it gives them (e.g. the CAD files without kept fits), else the usual reason
    const body = (await res.json().catch(() => null)) as { detail?: string; hint?: string } | null;
    if (body?.detail) throw new ApiError(res.status, sentence(body.detail), body.hint ? sentence(body.hint) : null, url);
    if (res.status === 404) throw new ApiError(404, "The file isn't available (404)", "Make the mesh first.", url);
    throw new ApiError(res.status, `The engine could not make the file (status ${res.status}).`, null, url);
  }
  return res.blob();
}
