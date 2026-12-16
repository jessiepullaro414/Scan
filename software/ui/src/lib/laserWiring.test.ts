/**
 * Checks for the Wiring part of the Settings page (`npm test`): which wire lights each laser (config `[lasers]
 * channels`), shown only when every laser has its own wire, and choosing a wire another laser has swaps the two.
 * Plain TypeScript that Node runs as it is (type stripping), no test framework: a failed check throws.
 */
import { WIRES, chooseWire, wiringRows } from "./laserWiring.ts";
import { laserSettingsOf } from "./laserBrightness.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`laserWiring.test: ${what}`);
}

const FOUR = ["vertical", "horizontal", "vertical_2", "horizontal_2"];
const OWNER = { vertical: "v", vertical_2: "h", horizontal: "v2", horizontal_2: "h2" };
const key = (m: Record<string, string>) => JSON.stringify(Object.keys(m).sort().map((k) => [k, m[k]]));

// the four wires, in the words of the build guide's pins
check(WIRES.map((w) => w.value).join("|") === "v|h|v2|h2", "the four wires");
check(WIRES.map((w) => w.label).join("|") === "Wire 1 (pin 4)|Wire 2 (pin 5)|Wire 3 (pin 1)|Wire 4 (pin 2)", "wire labels");

// when it is shown
check(wiringRows(null) === null, "no settings");
check(wiringRows({ lines: FOUR }) === null, "an older engine: nothing");
check(wiringRows({ lines: FOUR, own_channels: false }) === null, "pairs on one wire: nothing to choose");
check(wiringRows({ lines: ["vertical", "horizontal"], own_channels: true }) === null, "two lasers: nothing new");

// the standard wires
const rows = wiringRows({ lines: FOUR, own_channels: true })!;
check(rows.map((r) => `${r.label}:${r.wire}`).join("|") === "Vertical:v|Horizontal:h|Vertical 2:v2|Horizontal 2:h2", "today's rule");

// the owner's wiring, read from a settings reply
const owner = laserSettingsOf({ lasers: { lines: FOUR, own_channels: true, brightness: {}, channels: OWNER } })!;
check(key(owner.channels ?? {}) === key(OWNER), "channels read from the settings");
check(wiringRows(owner)!.map((r) => r.wire).join("|") === "v|v2|h|h2", "the owner's wires");
check(laserSettingsOf({ lasers: { lines: FOUR, channels: { vertical: 3 } } })!.channels === undefined, "a bad map is ignored");

// choosing a wire another laser has swaps the two; the standard wires again send an empty map
const std = { lines: FOUR, own_channels: true };
const swapped = chooseWire(std, "vertical_2", "h");
check(key(swapped) === key(OWNER), `vertical_2 to wire 2 swaps with horizontal (${JSON.stringify(swapped)})`);
check(key(chooseWire({ ...std, channels: OWNER }, "vertical_2", "v2")) === "[]", "back to the standard wires: {}");
check(key(chooseWire({ ...std, channels: OWNER }, "vertical", "v")) === key(OWNER), "the same wire: no change");

console.log(`laserWiring.test: ${checks} checks passed`);
