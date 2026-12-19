/**
 * Checks for the 3D views' recovery from a lost WebGL context (a graphics driver reset; `npm test`): when the context
 * comes back, or when it has stayed lost for a while (5 s, then 10 s, then every 20 s while no new context can be had),
 * the view is rebuilt once; the check for a new context is one throwaway context, released at once and shared by all
 * the canvases of the page. Fake canvases and timers, plain TypeScript run by Node, no framework.
 */
import { canMakeContext, LOST_WAITS_MS, sharedCheck, watchContextLoss, type LossTarget, type Recovery, type Timers } from "./contextLoss.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`contextLoss.test: ${what}`);
}

/** A canvas as far as the helper sees it: listeners by event type. */
class FakeCanvas implements LossTarget {
  listeners = new Map<string, Set<(e: Event) => void>>();
  addEventListener(type: string, fn: (e: Event) => void): void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(fn);
  }
  removeEventListener(type: string, fn: (e: Event) => void): void {
    this.listeners.get(type)?.delete(fn);
  }
  count(): number {
    let n = 0;
    for (const s of this.listeners.values()) n += s.size;
    return n;
  }
  /** Fires an event; true when a listener called preventDefault. */
  fire(type: string): boolean {
    let prevented = false;
    const e = { type, preventDefault: () => (prevented = true) } as unknown as Event;
    for (const fn of [...(this.listeners.get(type) ?? [])]) fn(e);
    return prevented;
  }
}

/** Timers run by hand: `advance(ms)` runs what is due. */
class FakeTimers implements Timers {
  now = 0;
  private next = 1;
  pending = new Map<number, { at: number; fn: () => void }>();
  set(fn: () => void, ms: number): unknown {
    const id = this.next++;
    this.pending.set(id, { at: this.now + ms, fn });
    return id;
  }
  clear(id: unknown): void {
    this.pending.delete(id as number);
  }
  advance(ms: number): void {
    const end = this.now + ms;
    for (;;) {
      let due: [number, { at: number; fn: () => void }] | null = null;
      for (const e of this.pending) if (e[1].at <= end && (!due || e[1].at < due[1].at)) due = e;
      if (!due) break;
      this.pending.delete(due[0]);
      this.now = due[1].at;
      due[1].fn();
    }
    this.now = end;
  }
}

/** One watched canvas: its recoveries in order, with the fake time of each. */
function setup(answer: (how: Recovery) => boolean | void = () => undefined) {
  const canvas = new FakeCanvas();
  const timers = new FakeTimers();
  const log: string[] = [];
  const at: number[] = [];
  const stop = watchContextLoss(
    canvas,
    (how) => {
      log.push(how);
      at.push(timers.now);
      return answer(how);
    },
    { timers },
  );
  return { canvas, timers, log, at, stop };
}

const [W1, W2, W3] = LOST_WAITS_MS;
check(LOST_WAITS_MS.length === 3 && W1 === 5000 && W2 === 10000 && W3 === 20000, "the waits: 5 s, 10 s, 20 s");

// lost: preventDefault (three.js does it too; this does not rely on it), nothing rebuilt yet
{
  const t = setup();
  check(t.canvas.fire("webglcontextlost"), "lost: preventDefault is called");
  check(t.log.length === 0, "lost: nothing is rebuilt at once");
  t.stop();
}

// lost, then restored: rebuilt once; the wait is over
{
  const t = setup();
  t.canvas.fire("webglcontextlost");
  t.timers.advance(500);
  t.canvas.fire("webglcontextrestored");
  check(t.log.join(",") === "restored", `restored: one rebuild (got ${t.log.join(",")})`);
  t.timers.advance(W3 * 5);
  check(t.log.join(",") === "restored", "restored: the wait for a lost context does not fire as well");
  t.stop();
}

// lost and never restored: rebuilt after the first wait, once
{
  const t = setup();
  t.canvas.fire("webglcontextlost");
  t.timers.advance(W1 - 1);
  check(t.log.length === 0, "never restored: nothing before the first wait is over");
  t.timers.advance(1);
  check(t.log.join(",") === "timeout", `never restored: one rebuild after the wait (got ${t.log.join(",")})`);
  t.timers.advance(W3 * 5);
  check(t.log.join(",") === "timeout", "never restored: only once");
  t.stop();
}

// "not yet" (no new context to be had): tried again after 10 s, then every 20 s
{
  const t = setup(() => false);
  t.canvas.fire("webglcontextlost");
  t.timers.advance(W1 + W2 + W3 + W3 + W3);
  const gaps = t.at.map((a, i) => a - (i ? t.at[i - 1] : 0));
  check(gaps.join(",") === `${W1},${W2},${W3},${W3},${W3}`, `not yet: waits back off 5, 10, 20, 20 s (got ${gaps.join(",")})`);
  t.stop();
}
{
  let tries = 0;
  const t = setup(() => ++tries >= 2);
  t.canvas.fire("webglcontextlost");
  t.timers.advance(W1 + W2);
  check(tries === 2, "not yet, then taken: two tries");
  t.timers.advance(W3 * 5);
  check(tries === 2, "not yet, then taken: no more tries");
  t.stop();
}

// a timeout recovery taken: a late "restored" on the old canvas does nothing more
{
  const t = setup();
  t.canvas.fire("webglcontextlost");
  t.timers.advance(W1);
  t.canvas.fire("webglcontextrestored");
  check(t.log.join(",") === "timeout", `late restored after a taken timeout: nothing more (got ${t.log.join(",")})`);
  t.stop();
}

// restored after a "not yet": the wait stops, the view is rebuilt once
{
  const t = setup((how) => (how === "timeout" ? false : undefined));
  t.canvas.fire("webglcontextlost");
  t.timers.advance(W1);
  t.canvas.fire("webglcontextrestored");
  check(t.log.join(",") === "timeout,restored", `restored after a "not yet" (got ${t.log.join(",")})`);
  t.timers.advance(W3 * 5);
  check(t.log.join(",") === "timeout,restored", "restored after a \"not yet\": no more tries");
  t.stop();
}

// two losses in a row
{
  const t = setup();
  t.canvas.fire("webglcontextlost");
  check(t.canvas.fire("webglcontextlost"), "a second loss event: preventDefault again");
  t.timers.advance(W1);
  check(t.log.join(",") === "timeout", `two loss events: one wait, one rebuild (got ${t.log.join(",")})`);
  t.stop();
}
{
  const t = setup();
  t.canvas.fire("webglcontextlost");
  t.canvas.fire("webglcontextrestored");
  t.timers.advance(1000);
  check(t.canvas.fire("webglcontextlost"), "lost again: preventDefault again");
  t.canvas.fire("webglcontextrestored");
  check(t.log.join(",") === "restored,restored", `lost and restored twice: rebuilt twice, once each (got ${t.log.join(",")})`);
  t.timers.advance(W3 * 5);
  check(t.log.length === 2, "lost and restored twice: no rebuild after a wait");
  t.stop();
}
{
  // a second loss after "not yet"s starts again at the first wait
  const t = setup((how) => (how === "timeout" ? false : undefined));
  t.canvas.fire("webglcontextlost");
  t.timers.advance(W1 + W2);
  t.canvas.fire("webglcontextrestored");
  const restoredAt = t.timers.now;
  t.canvas.fire("webglcontextlost");
  t.timers.advance(W1);
  check(t.at[t.at.length - 1] === restoredAt + W1, "a new loss waits 5 s again");
  t.stop();
}

// a "restored" without a loss before it does nothing
{
  const t = setup();
  t.canvas.fire("webglcontextrestored");
  check(t.log.length === 0, "restored without a loss: nothing");
  t.stop();
}

// unmount: the listeners are removed and a running wait is dropped
{
  const t = setup();
  check(t.canvas.count() === 2, `watching: two listeners (got ${t.canvas.count()})`);
  t.canvas.fire("webglcontextlost");
  t.stop();
  check(t.canvas.count() === 0, "unmount: the listeners are removed");
  check(t.timers.pending.size === 0, "unmount: the wait is dropped");
  t.timers.advance(W3 * 5);
  check(!t.canvas.fire("webglcontextlost") && t.log.length === 0, "unmount: nothing happens afterwards");
}

// the check for a new context: a throwaway context, released at once
{
  const made: { lost: boolean; released: number }[] = [];
  const doc = (ok: boolean | null) => ({
    createElement: () => ({
      getContext: () => {
        if (ok === null) return null;
        const c = { lost: !ok, released: 0 };
        made.push(c);
        return {
          isContextLost: () => c.lost,
          getExtension: (name: string) => (name === "WEBGL_lose_context" ? { loseContext: () => c.released++ } : null),
        } as unknown as WebGL2RenderingContext;
      },
    }),
  });
  check(canMakeContext(doc(true)) === true, "a context to be had: yes");
  check(made[0].released === 1, "the throwaway context is released at once");
  check(canMakeContext(doc(false)) === false, "a context that comes lost: no");
  check(made[1].released === 1, "a lost throwaway context is released too");
  check(canMakeContext(doc(null)) === false, "no context at all: no");
  const throwing = {
    createElement: () => ({
      getContext: (): WebGL2RenderingContext | null => {
        throw new Error("blocked");
      },
    }),
  };
  check(canMakeContext(throwing) === false, "a context that throws: no");
}

// one check for all the canvases of the page
{
  let now = 0;
  let calls = 0;
  let answer = false;
  const shared = sharedCheck(() => (calls++, answer), () => now, 2000);
  const canvases = [setup(() => shared()), setup(() => shared()), setup(() => shared())];
  for (const t of canvases) t.canvas.fire("webglcontextlost");
  for (const t of canvases) t.timers.advance(W1); // the three waits end together
  check(calls === 1, `three canvases, one throwaway context (got ${calls})`);
  now = 2500;
  answer = true;
  check(shared() === true && calls === 2, "after the window a new check is made");
  check(shared() === true && calls === 2, "within the window the answer is reused");
  for (const t of canvases) t.stop();
}

console.log(`contextLoss.test: ${checks} checks passed`);
