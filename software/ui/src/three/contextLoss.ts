/**
 * A lost WebGL context (the graphics driver reset, the browser restarted its GPU process): what every 3D view does.
 *
 * three.js itself asks the browser for the context back (preventDefault on "webglcontextlost") and, when it comes back,
 * makes its GPU objects again from what it still holds in memory (geometry arrays, texture data, shaders). What it
 * cannot make again is a picture held only on the GPU: the studio environment (a render target, Studio.tsx) and,
 * to be safe, the axis gizmo's labels (drawn on 2D canvases); those follow `useGlGeneration()` (ContextRecovery.tsx).
 * The clay matcap keeps its pixels in memory (materials.ts), so it needs nothing.
 *
 * `watchContextLoss` (used by ContextRecovery.tsx in every canvas of the app): on "webglcontextrestored" it calls
 * `onRecover("restored")` once; when the context has stayed lost for the first of `LOST_WAITS_MS` it calls
 * `onRecover("timeout")` (the view then makes a new canvas); `onRecover` returning false there means "not yet" and it
 * is tried again after the next wait (5 s, 10 s, then every 20 s). Once a timeout recovery is taken the loss is over
 * for this canvas: a late "restored" on it does nothing more.
 * No three.js and no React here, so that Node can test it (contextLoss.test.ts).
 */

/** The waits before a lost context is given up for a new canvas (ms): the first, then each "not yet"; the last repeats. */
export const LOST_WAITS_MS: readonly number[] = [5000, 10000, 20000];

export type LossTarget = {
  addEventListener(type: string, fn: (e: Event) => void): void;
  removeEventListener(type: string, fn: (e: Event) => void): void;
};

export type Timers = { set(fn: () => void, ms: number): unknown; clear(id: unknown): void };

/** "restored": the browser gave the context back; "timeout": it stayed lost for a wait of LOST_WAITS_MS. */
export type Recovery = "restored" | "timeout";

const realTimers: Timers = {
  set: (fn, ms) => setTimeout(fn, ms),
  clear: (id) => clearTimeout(id as ReturnType<typeof setTimeout>),
};

/**
 * Watches one canvas for a lost context; returns the stop (removes the listeners and any running wait).
 * `onRecover` is called once per loss: when the context is restored, or after a wait (again after each further wait
 * while it returns false, until it is restored or the stop is called).
 */
export function watchContextLoss(
  target: LossTarget,
  onRecover: (how: Recovery) => boolean | void,
  { waitsMs = LOST_WAITS_MS, timers = realTimers }: { waitsMs?: readonly number[]; timers?: Timers } = {},
): () => void {
  let lost = false;
  let stopped = false;
  let tries = 0;
  let timer: unknown = null;
  const wait = () => {
    timer = timers.set(
      () => {
        timer = null;
        if (stopped || !lost) return;
        tries++;
        if (onRecover("timeout") === false) {
          if (!stopped && lost) wait();
        } else {
          lost = false; // taken: a late "restored" on this canvas changes nothing
        }
      },
      waitsMs[Math.min(tries, waitsMs.length - 1)],
    );
  };
  const onLost = (e: Event) => {
    e.preventDefault(); // three.js does it too; kept here so that this does not depend on three's listener
    if (lost) return;
    lost = true;
    tries = 0;
    wait();
  };
  const onRestored = () => {
    if (!lost) return;
    lost = false;
    if (timer !== null) timers.clear(timer);
    timer = null;
    onRecover("restored");
  };
  target.addEventListener("webglcontextlost", onLost);
  target.addEventListener("webglcontextrestored", onRestored);
  return () => {
    stopped = true;
    if (timer !== null) timers.clear(timer);
    timer = null;
    target.removeEventListener("webglcontextlost", onLost);
    target.removeEventListener("webglcontextrestored", onRestored);
  };
}

type CanvasMaker = { createElement(tag: "canvas"): { getContext(kind: "webgl2"): WebGL2RenderingContext | null } };

/**
 * Whether a new WebGL context can be had now: a throwaway canvas whose context is released at once (WEBGL_lose_context),
 * so that it holds no place among the browser's live contexts.
 */
export function canMakeContext(doc: CanvasMaker = document): boolean {
  try {
    const gl = doc.createElement("canvas").getContext("webgl2");
    if (!gl) return false;
    const ok = !gl.isContextLost();
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return ok;
  } catch {
    return false;
  }
}

/**
 * One check serving every canvas of the page: its answer is reused for `windowMs` (all the views lose their contexts
 * together, so their waits end together and one throwaway context answers for all).
 */
export function sharedCheck(check: () => boolean, now: () => number = () => performance.now(), windowMs = 2000): () => boolean {
  let last: { at: number; ok: boolean } | null = null;
  return () => {
    const t = now();
    if (last && t - last.at < windowMs) return last.ok;
    last = { at: t, ok: check() };
    return last.ok;
  };
}

/** The page's check, shared by all its canvases (ContextRecovery.tsx). */
export const canMakeContextNow = sharedCheck(() => canMakeContext());
