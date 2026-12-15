/**
 * Stopping laser focusing (FEATURE_PLAN X4m), plain TypeScript so `npm test` checks it.
 *
 * The store's other actions skip a press while one is in flight. A stop must never be skipped: a lit laser with no
 * screen stays on until the engine's 10-minute idle limit. So the stop is sent whatever else is in flight, and a
 * failed stop is tried again a few times. The screen never says by itself that the lasers are off: the engine says so
 * only when the control board confirmed it, and its notice is shown as it is (`endingNotice`).
 */

export type StopDeps<T> = {
  /** POST /api/calibration/cancel. */
  send: () => Promise<T>;
  sleep?: (ms: number) => Promise<void>;
  /** What else is in flight. Never consulted: a stop goes out whatever it says (kept to make that plain). */
  busy?: () => boolean;
  tries?: number;
  gapMs?: number;
};

/** Send the stop, trying again after a failure; the reply, or null when every try failed. */
export async function stopFocusing<T>({ send, sleep = (ms) => new Promise((r) => setTimeout(r, ms)), tries = 4, gapMs = 400 }: StopDeps<T>): Promise<T | null> {
  for (let i = 0; i < tries; i++) {
    try {
      return await send();
    } catch {
      if (i < tries - 1) await sleep(gapMs);
    }
  }
  return null;
}

export type EndingNotice = { text: string; confirmed: boolean };

const OFF = /the lasers are off\./i;
const NOT_OFF = /could not confirm that the lasers are off/i;

/** The engine's ending notice of laser focusing logged at or after `since` (ms), newest first; null before it came. */
export function endingNotice(logs: { at: number; level: string; message: string }[], since: number): EndingNotice | null {
  for (let i = logs.length - 1; i >= 0; i--) {
    const l = logs[i];
    if (l.at < since) break;
    if (NOT_OFF.test(l.message)) return { text: l.message, confirmed: false };
    if (OFF.test(l.message)) return { text: l.message, confirmed: true };
  }
  return null;
}
