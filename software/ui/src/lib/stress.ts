/**
 * The stress check and lighter parts as the viewer shows them (FEATURE_PLAN X5b; APP_API.md "Stress check and lighter
 * parts"), the pure part: whether the setting is on, the held and pushed faces picked on the part and the request built
 * from them, the material's values changed by hand, the "Make it lighter" choices, the colour maps' colours and the
 * numbers in words.
 *
 * The colour maps: the stress (von Mises, MPa) and the displacement (mm) on a sequential scale from a neutral grey (none)
 * to the largest value of the map (deep red for the stress, deep blue for the displacement), each step lighter to darker
 * as well as changing hue, so it reads without colour too. The safety factor in three bands: red under 1 (it yields),
 * orange from 1 to the target, green at the target and above (the target is the "Make it lighter" one, 2 unless changed).
 *
 * Imports nothing at run time, so `npm test` checks it with plain node (`stress.test.ts`).
 */
import type { LightenBody, LightSummary, StressBody, StressLoadBody, StressMaterial, StressOverrides, StressPickBody, StressQuantity, StressRequestEcho, StressSummary } from "../api/types";

export type StressTheme = "light" | "dark";
type Vec3 = [number, number, number];

// ---------------------------------------------------------------- the setting
/** `process.stress_check` of `GET /api/settings`: the tool and its panel show only when it is true. */
export function stressCheckOn(settings: unknown): boolean {
  const p = settings && typeof settings === "object" ? (settings as { process?: unknown }).process : undefined;
  return !!p && typeof p === "object" && (p as { stress_check?: unknown }).stress_check === true;
}

// ---------------------------------------------------------------- the picked faces
export type PickRole = "hold" | "load";
/** Which way a pushed face is pushed: straight into the face, or along one of the scan's own axes. */
export type PushDirection = "into" | "+x" | "-x" | "+y" | "-y" | "+z" | "-z";
export type StressPick = {
  id: number;
  role: PickRole;
  /** The point clicked, in the scan's frame (mm). */
  point: Vec3;
  /** "flat": the flat face the point is on; "smooth": a face that curves (a bore, a fillet). */
  kind: "flat" | "smooth";
  /** Only the part of the face this close to the point (mm); null: the whole face. */
  radius_mm: number | null;
  /** A pushed face's force (N). */
  force_n: number;
  direction: PushDirection;
};

/** The engine takes at most this many held and this many pushed faces. */
export const MAX_PICKS = 16;
export const DEFAULT_FORCE_N = 100;
/** The engine's ceiling on one force (N). */
export const MAX_FORCE_N = 1e7;

const MINUS = "−";
export const DIRECTIONS: readonly { value: PushDirection; label: string; title: string }[] = [
  { value: "into", label: "Into the face", title: "Pressing straight into the face" },
  { value: "+x", label: "+X", title: "Along the scan's own X axis" },
  { value: "-x", label: `${MINUS}X`, title: "Against the scan's own X axis" },
  { value: "+y", label: "+Y", title: "Along the scan's own Y axis" },
  { value: "-y", label: `${MINUS}Y`, title: "Against the scan's own Y axis" },
  { value: "+z", label: "+Z", title: "Along the scan's own Z axis" },
  { value: "-z", label: `${MINUS}Z`, title: "Against the scan's own Z axis" },
];

/** The direction sent to the engine: none for "into the face" (the engine presses straight into it). */
export function directionVector(d: PushDirection): Vec3 | null {
  if (d === "into") return null;
  const v: Vec3 = [0, 0, 0];
  v["xyz".indexOf(d[1])] = d[0] === "-" ? -1 : 1;
  return v;
}

/** The choice for a direction the engine kept: "into" for none, an axis for a vector along one, null for any other. */
export function directionOf(v: ArrayLike<number> | null | undefined): PushDirection | null {
  if (!v) return "into";
  const n = Math.hypot(v[0], v[1], v[2]);
  if (!(n > 0)) return null;
  for (let k = 0; k < 3; k++) {
    if (Math.abs(Math.abs(v[k]) / n - 1) < 1e-6) return `${v[k] > 0 ? "+" : "-"}${"xyz"[k]}` as PushDirection;
  }
  return null;
}

/** Whether another face of this kind can be added (the engine's ceiling). */
export function canAdd(picks: readonly StressPick[], role: PickRole): boolean {
  return picks.filter((p) => p.role === role).length < MAX_PICKS;
}

/** A new pick at `point`, numbered after the others; a pushed face starts with 100 N into the face. */
export function newPick(picks: readonly StressPick[], role: PickRole, point: Vec3): StressPick {
  const id = picks.reduce((m, p) => Math.max(m, p.id), 0) + 1;
  return { id, role, point, kind: "flat", radius_mm: null, force_n: DEFAULT_FORCE_N, direction: "into" };
}

/** "Held 1", "Pushed 2": its number among the faces of its kind, in the order they were picked. */
export function pickName(picks: readonly StressPick[], pick: StressPick): string {
  const n = picks.filter((p) => p.role === pick.role).findIndex((p) => p.id === pick.id) + 1;
  return `${pick.role === "hold" ? "Held" : "Pushed"} ${n}`;
}

/** A pick as the engine reads a face: the point, the kind, and the radius when one is given. */
export function pickBody(p: StressPick): StressPickBody {
  return p.radius_mm !== null && p.radius_mm > 0 ? { point: p.point, kind: p.kind, radius_mm: p.radius_mm } : { point: p.point, kind: p.kind };
}

/** A pushed face as the engine reads it: the face, its force, and its direction unless it presses into the face. */
export function loadBody(p: StressPick): StressLoadBody {
  const d = directionVector(p.direction);
  return d ? { ...pickBody(p), force_n: p.force_n, direction: d } : { ...pickBody(p), force_n: p.force_n };
}

/** What stops the check from being run, in the engine's words (null: it can run). */
export function picksProblem(picks: readonly StressPick[]): string | null {
  const holds = picks.filter((p) => p.role === "hold");
  const loads = picks.filter((p) => p.role === "load");
  if (!holds.length) return "The part is not held anywhere. Pick at least one face where it is held.";
  if (!loads.length) return "Nothing pushes on the part. Pick at least one face where it is pushed, with a force.";
  if (holds.length > MAX_PICKS || loads.length > MAX_PICKS) return `At most ${MAX_PICKS} held and ${MAX_PICKS} pushed faces. Pick fewer, larger faces.`;
  if (loads.some((p) => !(Number.isFinite(p.force_n) && p.force_n > 0 && p.force_n <= MAX_FORCE_N)))
    return "A force is zero, negative or not a number. Give each force in newtons, above zero.";
  return null;
}

// ---------------------------------------------------------------- the material
export type MaterialField = "E_mpa" | "yield_mpa" | "poisson" | "density_g_cm3";
export const MATERIAL_FIELDS: readonly { key: MaterialField; label: string; unit: string; title: string }[] = [
  { key: "yield_mpa", label: "Yield strength", unit: "MPa", title: "The stress at which it starts to bend for good. The safety factor is this over the stress." },
  { key: "E_mpa", label: "Stiffness", unit: "MPa", title: "How hard it is to stretch (Young's modulus). The displacement depends on it." },
  { key: "poisson", label: "Poisson's ratio", unit: "", title: "How much it gets thinner as it is stretched: 0 to under 0.5." },
  { key: "density_g_cm3", label: "Density", unit: "g/cm³", title: "For the mass." },
];

/** The values changed by hand that differ from the material's own (finite ones only); null when none does. */
export function materialOverrides(m: StressMaterial, edits: StressOverrides): StressOverrides | null {
  const out: StressOverrides = {};
  for (const { key } of MATERIAL_FIELDS) {
    const v = edits[key];
    if (typeof v === "number" && Number.isFinite(v) && v !== m[key]) out[key] = v;
  }
  return Object.keys(out).length ? out : null;
}

/** The request of `POST .../stress`: the material (with its values changed by hand), the held and the pushed faces. */
export function stressBody(material: StressMaterial, edits: StressOverrides, picks: readonly StressPick[]): StressBody {
  const ov = materialOverrides(material, edits);
  return {
    material: material.key,
    ...(ov ? { overrides: ov } : {}),
    holds: picks.filter((p) => p.role === "hold").map(pickBody),
    loads: picks.filter((p) => p.role === "load").map(loadBody),
  };
}

/** The same request as text, to tell whether the faces or the material changed since a check ran. */
export function bodyKey(body: StressBody): string {
  return JSON.stringify(body);
}

/**
 * The material and the faces of a check the engine kept (`request` of `GET .../stress`), for the panel after the viewer
 * is opened again. The material's values that differ from the table's are its edits. A direction that is not along one
 * of the scan's axes (asked from outside the app) becomes "into the face": `exact` is false then.
 */
export function restoreRequest(req: StressRequestEcho, materials: readonly StressMaterial[]): { material: string; edits: StressOverrides; picks: StressPick[]; exact: boolean } {
  const table = materials.find((m) => m.key === req.material.key) ?? null;
  const edits: StressOverrides = {};
  if (table) for (const { key } of MATERIAL_FIELDS) if (req.material[key] !== table[key]) edits[key] = req.material[key];
  const picks: StressPick[] = [];
  let exact = !!table;
  const add = (b: StressPickBody & { force_n?: number; direction?: ArrayLike<number> | null }, role: PickRole) => {
    const p = newPick(picks, role, [b.point[0], b.point[1], b.point[2]]);
    p.kind = b.kind === "smooth" ? "smooth" : "flat";
    p.radius_mm = typeof b.radius_mm === "number" && b.radius_mm > 0 ? b.radius_mm : null;
    if (role === "load") {
      p.force_n = typeof b.force_n === "number" ? b.force_n : DEFAULT_FORCE_N;
      const d = directionOf(b.direction ?? null);
      if (d === null) exact = false;
      p.direction = d ?? "into";
    }
    picks.push(p);
  };
  for (const h of req.holds ?? []) add(h, "hold");
  for (const l of req.loads ?? []) add(l, "load");
  return { material: req.material.key, edits, picks, exact };
}

// ---------------------------------------------------------------- Make it lighter
export type LightenForm = Required<LightenBody>;
export const LIGHTEN_DEFAULTS: LightenForm = { skin_mm: 2, cell_mm: 8, wall_mm: 1, target_safety: 2 };
/** The engine's ceilings on each choice. */
export const LIGHTEN_MAX: LightenForm = { skin_mm: 50, cell_mm: 100, wall_mm: 20, target_safety: 100 };
/** A sheet gyroid's surface area in one cubic cell of side 1 (the engine's `GYROID_AREA`). */
export const GYROID_AREA = 3.0919;

export function lightenBody(f: LightenForm): LightenBody {
  return { skin_mm: f.skin_mm, cell_mm: f.cell_mm, wall_mm: f.wall_mm, target_safety: f.target_safety };
}

/** The lattice's share of solid for a wall in a cell (the engine's rule: wall × 3.0919 / cell). */
export function latticeShare(f: Pick<LightenForm, "wall_mm" | "cell_mm">): number {
  return (f.wall_mm * GYROID_AREA) / f.cell_mm;
}

/** The engine's refusal when the walls leave no room in the cells (its words), else null. */
export function latticeProblem(f: LightenForm): string | null {
  const rho = latticeShare(f);
  if (!(rho > 0 && rho < 0.9)) return `A wall of ${f.wall_mm} mm in cells of ${f.cell_mm} mm leaves no room for a lattice. Make the cells larger, or the walls thinner.`;
  return null;
}

// ---------------------------------------------------------------- the colour maps
/** Low to high (sRGB hex): a neutral grey for none, then lighter to darker as the value grows. */
export const STRESS_RAMPS: Record<"von_mises" | "displacement", Record<StressTheme, string[]>> = {
  von_mises: {
    light: ["#d6d9de", "#f1d08a", "#ef9a52", "#d8532a", "#9b1c1c"],
    dark: ["#c3c7cd", "#f2cd7c", "#f3984c", "#e4542b", "#c0282b"],
  },
  displacement: {
    light: ["#d6d9de", "#b4cbe8", "#7aa6de", "#3c76c9", "#1b4592"],
    dark: ["#c3c7cd", "#a9c5ea", "#7fabe8", "#4a86de", "#2a5fc0"],
  },
};
/** The safety factor's three bands. */
export const SAFETY_COLORS: Record<StressTheme, { low: string; mid: string; ok: string }> = {
  light: { low: "#c62828", mid: "#e8892b", ok: "#3a9a5b" },
  dark: { low: "#e5484d", mid: "#f0a03c", ok: "#46b86a" },
};

export type SafetyBand = "low" | "mid" | "ok";
/** Red under 1 (it yields), orange from 1 to under the target, green at the target and above. */
export function safetyBand(v: number, target: number): SafetyBand {
  if (!(v >= 1)) return "low";
  return v >= target ? "ok" : "mid";
}

const rgb = (h: string): [number, number, number] => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];

/** A sequential scale's colour at `t` (0 = none, 1 = the largest value), sRGB bytes. */
export function rampRgb(q: "von_mises" | "displacement", theme: StressTheme, t: number): [number, number, number] {
  const stops = STRESS_RAMPS[q][theme].map(rgb);
  const x = Math.min(Math.max(Number.isFinite(t) ? t : 0, 0), 1) * (stops.length - 1);
  const i = Math.min(Math.floor(x), stops.length - 2);
  const f = x - i;
  return [0, 1, 2].map((c) => Math.round(stops[i][c] + (stops[i + 1][c] - stops[i][c]) * f)) as [number, number, number];
}

/** A CSS gradient of a sequential scale (left: none, right: the largest value). */
export function rampCss(q: "von_mises" | "displacement", theme: StressTheme): string {
  return `linear-gradient(90deg, ${STRESS_RAMPS[q][theme].join(", ")})`;
}

/** The largest finite value of a map (the end of its scale), at least a tiny number so the scale never divides by 0. */
export function scaleMax(values: ArrayLike<number>): number {
  let m = 0;
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (Number.isFinite(v) && v > m) m = v;
  }
  return m > 0 ? m : 1e-9;
}

/** Where the map's scale ends: the largest value for the stress and the displacement (the safety factor has bands). */
export type StressPaint = { quantity: StressQuantity; values: Float32Array; max: number; target: number };

const LUT = 256;

/**
 * RGBA vertex colours of a map, written into `out` (4 bytes per vertex; made when not given). `toLinear` turns an sRGB
 * byte into the byte the geometry stores (the renderer reads vertex colours as linear); a vertex with no value (NaN) gets
 * `none` with alpha 0 (the surface material draws those striped, as the other maps' "not measured").
 */
export function stressColors(
  paint: StressPaint,
  theme: StressTheme,
  toLinear: ArrayLike<number>,
  none: string,
  out: Uint8Array = new Uint8Array(paint.values.length * 4),
): Uint8Array {
  const { quantity, values } = paint;
  const nc = rgb(none).map((v) => toLinear[v]);
  const lin = (c: [number, number, number]) => c.map((v) => toLinear[v]) as [number, number, number];
  if (quantity === "safety") {
    const s = SAFETY_COLORS[theme];
    const band = { low: lin(rgb(s.low)), mid: lin(rgb(s.mid)), ok: lin(rgb(s.ok)) };
    for (let i = 0, o = 0; i < values.length; i++, o += 4) {
      const v = values[i];
      const c = Number.isNaN(v) ? nc : band[safetyBand(v, paint.target)];
      out[o] = c[0];
      out[o + 1] = c[1];
      out[o + 2] = c[2];
      out[o + 3] = Number.isNaN(v) ? 0 : 255;
    }
    return out;
  }
  const table: [number, number, number][] = [];
  for (let k = 0; k < LUT; k++) table.push(lin(rampRgb(quantity, theme, k / (LUT - 1))));
  const scale = (LUT - 1) / paint.max;
  for (let i = 0, o = 0; i < values.length; i++, o += 4) {
    const v = values[i];
    const c = Number.isNaN(v) ? nc : table[Math.min(LUT - 1, Math.max(0, Math.round(v * scale)))];
    out[o] = c[0];
    out[o + 1] = c[1];
    out[o + 2] = c[2];
    out[o + 3] = Number.isNaN(v) ? 0 : 255;
  }
  return out;
}

// ---------------------------------------------------------------- the numbers in words
const NNBSP = " ";
/** The value of a vertex that nothing stresses (the engine sends its ceiling). */
export const SAFETY_CAP = 1000;

export const QUANTITY_LABEL: Record<StressQuantity, string> = { von_mises: "Stress", safety: "Safety factor", displacement: "Movement" };
export const QUANTITY_TITLE: Record<StressQuantity, string> = {
  von_mises: "How hard the material is loaded (von Mises stress, MPa)",
  safety: "How many times the load it takes before it starts to bend for good (yield strength over stress)",
  displacement: "How far the surface moves under the load (mm)",
};

/** "12.3 MPa" (two decimals under 10, one under 100). */
export function fmtMpa(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  const a = Math.abs(v);
  return `${a < 10 ? v.toFixed(2) : a < 100 ? v.toFixed(1) : v.toFixed(0)}${NNBSP}MPa`;
}

/** "2.40", "15.2", "over 1000" (nothing stresses it there); "–" for none. */
export function fmtSafety(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  if (v >= SAFETY_CAP) return `over ${SAFETY_CAP}`;
  return v < 10 ? v.toFixed(2) : v.toFixed(1);
}

/** "0.034 mm" (more digits for the small ones). */
export function fmtMoveMm(mm: number | null | undefined): string {
  if (mm === null || mm === undefined || !Number.isFinite(mm)) return "–";
  const a = Math.abs(mm);
  return `${a < 0.1 ? mm.toFixed(3) : a < 10 ? mm.toFixed(2) : mm.toFixed(1)}${NNBSP}mm`;
}

/** "12.3 g", "1.24 kg". */
export function fmtMass(g: number | null | undefined): string {
  if (g === null || g === undefined || !Number.isFinite(g)) return "–";
  if (g >= 1000) return `${(g / 1000).toFixed(2)}${NNBSP}kg`;
  return `${g < 10 ? g.toFixed(2) : g.toFixed(1)}${NNBSP}g`;
}

/** A value of a map in words, for the readout under the cursor. */
export function stressReadout(q: StressQuantity, v: number | null | undefined): string | null {
  if (v === null || v === undefined || Number.isNaN(v)) return null;
  if (q === "von_mises") return fmtMpa(v);
  if (q === "displacement") return `moves ${fmtMoveMm(v)}`;
  return v >= SAFETY_CAP ? "not loaded" : `safety ${fmtSafety(v)}`;
}

export type SummaryRow = { label: string; value: string; note?: string; band?: SafetyBand };

/**
 * The check's numbers as the panel lists them: the largest stress away from the held faces first (the edge of a hold
 * reads high in any such model), the lowest safety factor there (its band at `target`), the largest movement, the mass,
 * and the resolution.
 */
export function summaryRows(s: StressSummary, target: number): SummaryRow[] {
  const rows: SummaryRow[] = [];
  const away = s.max_von_mises_away_mpa;
  rows.push(
    away !== null
      ? { label: "Largest stress", value: fmtMpa(away), note: `away from the held faces; ${fmtMpa(s.max_von_mises_mpa)} at their edge` }
      : { label: "Largest stress", value: fmtMpa(s.max_von_mises_mpa), note: "the whole part is near a held face" },
  );
  const sf = away !== null ? s.min_safety_away : s.min_safety;
  rows.push({ label: "Lowest safety factor", value: fmtSafety(sf), ...(sf !== null ? { band: safetyBand(sf, target) } : { note: "nothing is loaded" }) });
  rows.push({ label: "Largest movement", value: fmtMoveMm(s.max_displacement_mm) });
  rows.push({ label: "Mass", value: fmtMass(s.mass_g), note: s.material.name });
  rows.push({ label: "Resolution", value: `${s.pitch_mm.toFixed(2)}${NNBSP}mm cubes`, note: `${Math.round(s.cubes).toLocaleString("en-US")} of them` });
  return rows;
}

/** The lighter part's numbers: the mass before and after, what is saved, the lowest safety factor in the lattice and in the solid, cavities. */
export function lightRows(s: LightSummary): SummaryRow[] {
  const band = (v: number | null) => (v === null ? {} : { band: safetyBand(v, s.target_safety) });
  return [
    { label: "Mass", value: `${fmtMass(s.mass_before_g)} → ${fmtMass(s.mass_after_g)}` },
    { label: "Saved", value: `${s.saved_pct.toFixed(1)}${NNBSP}%`, note: `lattice in ${s.lattice_cubes_pct.toFixed(0)}${NNBSP}% of the inside` },
    { label: "Lowest safety, lattice", value: fmtSafety(s.min_safety_lattice), ...band(s.min_safety_lattice) },
    { label: "Lowest safety, solid", value: fmtSafety(s.min_safety_solid), ...band(s.min_safety_solid) },
    { label: "Closed cavities", value: String(s.cavities) },
  ];
}
