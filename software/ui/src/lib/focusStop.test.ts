/**
 * Checks for stopping laser focusing (`npm test`): the stop is sent whatever else is in flight, a failed stop is tried
 * again, and the ending notice is read from the engine's own words. Plain TypeScript that Node runs as it is (type
 * stripping), no test framework: a failed check throws.
 */
import { endingNotice, stopFocusing } from "./focusStop.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`focusStop.test: ${what}`);
}

const noSleep = async () => {};

// another action in flight (a Next press not answered yet) must not drop the stop
{
  let inFlight = true; // what the store's `action` would say
  let sent = 0;
  const r = await stopFocusing({ send: async () => (sent++, "idle"), sleep: noSleep, busy: () => inFlight });
  check(sent === 1 && r === "idle", "the stop is sent while another action is in flight");
  inFlight = false;
}

// a failed stop is tried again, a few times
{
  let sent = 0;
  const r = await stopFocusing({
    send: async () => {
      sent++;
      if (sent < 3) throw new Error("network");
      return "idle";
    },
    sleep: noSleep,
  });
  check(r === "idle" && sent === 3, "retried until it went through");
}
{
  let sent = 0;
  const r = await stopFocusing({
    send: async () => {
      sent++;
      throw new Error("down");
    },
    sleep: noSleep,
    tries: 4,
  });
  check(r === null && sent === 4, "gives up after the tries, returning null");
}

// the ending notice: the engine's own words, never the screen's
{
  const logs = [
    { at: 100, level: "info", message: "Laser focusing ended. The lasers are off." },
    { at: 2000, level: "info", message: "Camera connected." },
  ];
  check(endingNotice(logs, 50)?.text === "Laser focusing ended. The lasers are off." && endingNotice(logs, 50)?.confirmed === true, "a confirmed off");
  check(endingNotice(logs, 500) === null, "an older session's notice is not this one's");
  const warn = [{ at: 900, level: "warn", message: "Every laser has been focused and laser focusing is over. The app could not confirm that the lasers are off: unplug the scanner's USB cable and look at it." }];
  const n = endingNotice(warn, 0);
  check(n !== null && n.confirmed === false && /unplug/.test(n.text), "an unconfirmed off says so");
}

console.log(`focusStop.test: ${checks} checks passed`);
