/**
 * Which wire of the control board lights each laser (config `[lasers] channels`, the Settings page's "Wiring").
 *
 * The board has four laser wires: wire 1 and 2 are the first vertical and horizontal lasers' (pins 4 and 5), wire 3
 * and 4 the second ones' (pins 1 and 2), the same pins on a Pico and on the ESP32-S3-Pico. Without a map each laser
 * is on the wire its name gives (the engine's `LasersConfig.channel_of`): within a family, in the order of the list,
 * the first on the family's first wire, the second on its second. A laser that draws the other kind of line after it
 * was turned in its holder is set here instead of swapping two leads. Only shown when every laser has its own wire.
 */
import type { LaserSettings } from "../api/types";
import { laserFamilies, laserFamily, laserLabel } from "./laserSet.ts";

export type Wire = "v" | "h" | "v2" | "h2";

/** The four wires, in the board's order, with the pins of the build guide. */
export const WIRES: readonly { value: Wire; label: string }[] = [
  { value: "v", label: "Wire 1 (pin 4)" },
  { value: "h", label: "Wire 2 (pin 5)" },
  { value: "v2", label: "Wire 3 (pin 1)" },
  { value: "h2", label: "Wire 4 (pin 2)" },
];
const WIRE_SET = new Set<string>(WIRES.map((w) => w.value));

export function isWire(v: unknown): v is Wire {
  return typeof v === "string" && WIRE_SET.has(v);
}

/** The wire a laser's name gives (no map): "v"/"h" for the first of its family, "v2"/"h2" for the second. */
export function standardWire(lines: readonly string[], name: string): Wire | null {
  const fam = laserFamily(name);
  if (!fam) return null;
  const i = laserFamilies(lines)[fam].indexOf(name);
  const first: Wire = fam === "vertical" ? "v" : "h";
  return i === 0 ? first : i === 1 ? (`${first}2` as Wire) : null;
}

/** Each listed laser's wire: the map's, else the standard one. */
function wiresOf(l: LaserSettings): Record<string, Wire | null> {
  const out: Record<string, Wire | null> = {};
  for (const n of l.lines) {
    const m = l.channels?.[n];
    out[n] = isWire(m) ? m : standardWire(l.lines, n);
  }
  return out;
}

export type WiringRow = { name: string; label: string; wire: Wire };

/**
 * One row per laser that has a wire, in the order of the list; null when there is nothing to choose: an older
 * engine (no `own_channels`), each pair on one wire, or no family with two lasers (as the brightness sliders).
 */
export function wiringRows(l: LaserSettings | null): WiringRow[] | null {
  if (!l || l.own_channels !== true) return null;
  const groups = laserFamilies(l.lines);
  if (groups.vertical.length < 2 && groups.horizontal.length < 2) return null;
  const wires = wiresOf(l);
  const rows: WiringRow[] = [];
  for (const n of l.lines) {
    const w = wires[n];
    if (w) rows.push({ name: n, label: laserLabel(n), wire: w });
  }
  return rows;
}

/**
 * The whole map after laser `name` is put on `wire`: a laser that had that wire takes `name`'s old one (the two
 * swap). Every laser is listed; the standard wires give an empty map (no map in the settings file).
 */
export function chooseWire(l: LaserSettings, name: string, wire: Wire): Record<string, string> {
  const wires = wiresOf(l);
  const old = wires[name];
  if (old === undefined) return { ...(l.channels ?? {}) };
  for (const n of Object.keys(wires)) if (n !== name && wires[n] === wire) wires[n] = old;
  wires[name] = wire;
  const out: Record<string, string> = {};
  let standard = true;
  for (const n of l.lines) {
    const w = wires[n];
    if (!w) continue;
    out[n] = w;
    if (w !== standardWire(l.lines, n)) standard = false;
  }
  return standard ? {} : out;
}
