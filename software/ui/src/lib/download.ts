/**
 * Save a result file. With the real engine a large mesh file streams straight to disk through a link (the browser or
 * the pywebview window); a small file is fetched first and its answer checked, so a refusal is told in the engine's
 * words (lib/fileFetch.ts, review 1 F5). In demo mode every file comes from the in-browser mock, so it is fetched
 * into a blob first. A second click while a file is still being fetched does nothing; `useFetching` lets its button
 * show that it is busy.
 */
import { useCallback, useSyncExternalStore } from "react";
import { MOCK } from "../api/backend";
import { api } from "../api/http";
import { toast } from "../store/toasts";
import { fetchChecked, fetchingVersion, fetchOnce, isFetching, saveHow, watchFetching, type FileSize } from "./fileFetch";

function clickLink(url: string, filename: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** Save a file made in memory (a report made on request: a POST, so no link can fetch it). */
export function saveBlob(blob: Blob, filename: string): void {
  const obj = URL.createObjectURL(blob);
  clickLink(obj, filename);
  setTimeout(() => URL.revokeObjectURL(obj), 30_000);
}

/** `size` "small" (CAD files, sections, CSVs, reports): checked before it is saved; "large" (the mesh files): streamed. */
export async function downloadFile(url: string, filename: string, size: FileSize = "large"): Promise<void> {
  if (saveHow(MOCK, size) === "link") {
    clickLink(url, filename);
    return;
  }
  try {
    const blob = await fetchOnce(url, () => fetchChecked(api.rawFetch, url));
    if (blob) saveBlob(blob, filename);
  } catch (e) {
    toast.error(`Couldn't download ${filename}`, e);
  }
}

/** Whether a file at an address is being fetched now, for a download button's busy state (`loading`). */
export function useFetching(): (url: string | null | undefined) => boolean {
  const v = useSyncExternalStore(watchFetching, fetchingVersion);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useCallback((url: string | null | undefined) => !!url && isFetching(url), [v]);
}
