/**
 * Sections as lines, arcs and circles, and a row of sections, as the viewer shows them (FEATURE_PLAN.md X2; the engine is
 * ohs/mesh/section_fit.py): the fitted pieces as drawing points (lines and arcs from their own numbers, the stretches
 * kept as measured from the line's own points, as the compact answer names them), finding the piece under the mouse,
 * the words under the profile (the counts, the detail the fit may smooth over, a piece's numbers), and a row's count
 * before it is asked for (by the engine's rule) and its words after. Pure functions (sectionFit.test.ts).
 */
import type { FitCounts, FitLine, FitPiece, SectionFit } from "../api/types.ts";
import type { ProfileLine, View } from "./section.ts";
import { fmtInt } from "./format.ts";
import { toDrawing } from "./section.ts";

/** Python's `{x:g}` (six significant digits), for mm in sentences. */
export const g = (x: number) => String(Number(x.toPrecision(6)) + 0);

/** "a", "a and b", "a, b and c". */
export function listAnd(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** A message as a sentence: a capital first, a full stop last unless it already ends in one (engine sentences do). */
export function withStop(s: string): string {
  if (!s) return s;
  const t = s.charAt(0).toUpperCase() + s.slice(1);
  return /[.!?]$/.test(t) ? t : `${t}.`;
}

const plural = (n: number, one: string, many: string) => `${fmtInt(n)} ${n === 1 ? one : many}`;

// ---------------------------------------------------------------- the pieces as drawing points
/** The line's point indices a piece stands for, as the engine counts them: a closed piece (a whole closed line) all
 * `n` from `first`; else first..last, wrapping past the end of a closed line. */
export function pieceIndices(p: Pick<FitPiece, "first" | "last" | "closed">, n: number): number[] {
  if (n <= 0) return [];
  if (p.closed) return Array.from({ length: n }, (_, k) => (p.first + k) % n);
  if (p.first <= p.last) return Array.from({ length: p.last - p.first + 1 }, (_, k) => p.first + k);
  const m = (((p.last - p.first) % n) + n) % n;
  return Array.from({ length: m + 1 }, (_, k) => (p.first + k) % n);
}

const ARC_STEP_DEG = 3; // an arc or circle drawn as a polyline of steps of at most this many degrees

/** An arc's or circle's points: from `start_deg`, `span_deg` round (counter-clockwise when `ccw`), about `center`. */
function arcPoints(p: FitPiece): number[] {
  const c = p.center ?? [0, 0];
  const r = p.radius_mm ?? 0;
  const span = p.kind === "circle" ? 360 : Math.abs(p.span_deg ?? 0);
  const dir = p.kind === "circle" || p.ccw !== false ? 1 : -1;
  const a0 = p.start_deg ?? 0;
  const steps = Math.max(2, Math.ceil(span / ARC_STEP_DEG));
  const out: number[] = [];
  for (let k = 0; k <= steps; k++) {
    const a = ((a0 + (dir * span * k) / steps) * Math.PI) / 180;
    out.push(c[0] + r * Math.cos(a), c[1] + r * Math.sin(a));
  }
  return out;
}

/** A piece as drawn: its kind, whether its radius is uncertain, and its points ([x0, y0, x1, y1, ...], mm). */
export type DrawnPiece = { kind: FitPiece["kind"]; uncertain: boolean; pts: number[]; piece: FitPiece; line: number };

/** A piece's drawing points. A line: its two ends. An arc or circle: from its own numbers. A measured or not-measured
 * piece: its own points (full answer), else `start` if added, the line's points first..last, `end` if added; a closed
 * one comes back to its first point. */
export function piecePoints(p: FitPiece, line: ProfileLine | null): number[] {
  if (p.kind === "line") return [p.start[0], p.start[1], p.end[0], p.end[1]];
  if (p.kind === "arc" || p.kind === "circle") return arcPoints(p);
  const out: number[] = [];
  if (p.points) for (const q of p.points) out.push(q[0], q[1]);
  else if (line) {
    if (p.added_start) out.push(p.start[0], p.start[1]);
    for (const i of pieceIndices(p, line.n)) out.push(line.pts[2 * i], line.pts[2 * i + 1]);
    if (p.added_end) out.push(p.end[0], p.end[1]);
  }
  if (p.closed && out.length >= 4) out.push(out[0], out[1]);
  return out;
}

/** Every piece of the fit as drawn (the fit's lines are the answer's lines, in the same order). */
export function fitDrawing(fit: Pick<SectionFit, "lines">, lines: ProfileLine[]): DrawnPiece[] {
  const out: DrawnPiece[] = [];
  fit.lines.forEach((fl: FitLine, li) => {
    for (const p of fl.pieces) out.push({ kind: p.kind, uncertain: !!p.radius_uncertain, pts: piecePoints(p, lines[li] ?? null), piece: p, line: li });
  });
  return out;
}

/** The SVG paths (drawing mm) of the drawn pieces: lines, arcs and circles (radius trusted), arcs and circles with an
 * uncertain radius, the stretches kept as measured, the not-measured ones. */
export function fitPaths(drawn: DrawnPiece[]): { shapes: string; uncertain: string; measured: string; notMeasured: string } {
  const d = (pts: number[]) => {
    const parts: string[] = [];
    for (let i = 0; i + 1 < pts.length; i += 2) parts.push(`${pts[i]} ${pts[i + 1]}`);
    return parts.length >= 2 ? `M${parts.join("L")}` : "";
  };
  const out = { shapes: [] as string[], uncertain: [] as string[], measured: [] as string[], notMeasured: [] as string[] };
  for (const p of drawn) {
    const s = d(p.pts);
    if (!s) continue;
    if (p.kind === "measured") out.measured.push(s);
    else if (p.kind === "not_measured") out.notMeasured.push(s);
    else (p.uncertain ? out.uncertain : out.shapes).push(s);
  }
  return { shapes: out.shapes.join(""), uncertain: out.uncertain.join(""), measured: out.measured.join(""), notMeasured: out.notMeasured.join("") };
}

/** The drawn piece nearest the screen point (sx, sy), when it is within `radius` px; else null. Lines, arcs and circles
 * come before the stretches kept as measured (they are drawn on top). */
export function pieceAt(drawn: DrawnPiece[], v: View, w: number, h: number, sx: number, sy: number, radius: number): DrawnPiece | null {
  const [x, y] = toDrawing(v, w, h, sx, sy);
  const r = radius / v.scale;
  let best: DrawnPiece | null = null;
  let bd = r * r;
  let bestFitted = false;
  for (const p of drawn) {
    const fitted = p.kind === "line" || p.kind === "arc" || p.kind === "circle";
    if (bestFitted && !fitted) continue;
    const P = p.pts;
    for (let i = 0; i + 3 < P.length; i += 2) {
      const ax = P[i],
        ay = P[i + 1],
        bx = P[i + 2],
        by = P[i + 3];
      const dx = bx - ax,
        dy = by - ay;
      const L = dx * dx + dy * dy;
      const t = L > 0 ? Math.min(1, Math.max(0, ((x - ax) * dx + (y - ay) * dy) / L)) : 0;
      const ex = ax + t * dx - x,
        ey = ay + t * dy - y;
      const dd = ex * ex + ey * ey;
      if (dd <= bd || (fitted && !bestFitted && dd <= r * r)) {
        bd = dd;
        best = p;
        bestFitted = fitted;
      }
    }
  }
  return best;
}

// ---------------------------------------------------------------- the words
/** The counts in words ("straight lines": the profile's own "lines" are its connected runs): "12 straight lines, 4 arcs, 1 circle. 3 stretches kept as measured." (and the not-measured stretches,
 * and the arcs whose radius is uncertain). */
export function countsText(c: FitCounts): string {
  const shapes = [c.line ? plural(c.line, "straight line", "straight lines") : "", c.arc ? plural(c.arc, "arc", "arcs") : "", c.circle ? plural(c.circle, "circle", "circles") : ""].filter(Boolean);
  const out = [shapes.length ? `${shapes.join(", ")}.` : "No straight lines, arcs or circles."];
  if (c.measured) out.push(`${plural(c.measured, "stretch", "stretches")} kept as measured.`);
  if (c.not_measured) out.push(`${plural(c.not_measured, "stretch", "stretches")} over filled surface, not fitted.`);
  if (c.uncertain_arcs) out.push(`Radius uncertain on ${plural(c.uncertain_arcs, "arc", "arcs")} (dashed).`);
  return out.join(" ");
}

/** The fit's sentence about the tolerance and the detail it may smooth over: the line's own when there is one sentence;
 * when the lines' sentences differ, the most cautious one: a line that has fitted pieces with nothing promised
 * (`detail_mm` 0), else the largest `detail_mm`. `differ` says the lines' sentences are not all the same. */
export function detailText(fit: Pick<SectionFit, "lines">): { text: string; differ: boolean } | null {
  const L = fit.lines.filter((l) => l.tolerance_text);
  if (!L.length) return null;
  const differ = L.some((l) => l.tolerance_text !== L[0].tolerance_text);
  const fittedAny = (l: FitLine) => l.pieces.some((p) => p.kind === "line" || p.kind === "arc" || p.kind === "circle");
  const nothing = L.find((l) => l.detail_mm === 0 && fittedAny(l));
  const pick = nothing ?? L.reduce((a, b) => (b.detail_mm > a.detail_mm ? b : a));
  return { text: pick.tolerance_text, differ };
}

/** The tolerance the fit used: one value ("0.15"), or the lowest and highest ("0.05 to 0.15"), mm; null for no line. */
export function usedTolerance(fit: Pick<SectionFit, "lines">): string | null {
  const t = fit.lines.map((l) => l.tolerance_mm).filter((x) => Number.isFinite(x));
  if (!t.length) return null;
  const lo = Math.min(...t),
    hi = Math.max(...t);
  return lo === hi ? g(Number(lo.toPrecision(3))) : `${g(Number(lo.toPrecision(3)))} to ${g(Number(hi.toPrecision(3)))}`;
}

const mm3 = (x: number) => `${x.toFixed(3)} mm`;

/** A piece's numbers in words: a line's length; an arc's or circle's radius and diameter (an arc's span), "radius
 * uncertain" with the engine's note when flagged; how far its points lie from it. */
export function pieceInfo(p: FitPiece): { title: string; fit: string | null; note: string | null } {
  const within = p.max_mm !== null && p.max_mm !== undefined ? `Its points lie within ${mm3(p.max_mm)}${p.rms_mm !== null && p.rms_mm !== undefined ? ` (RMS ${mm3(p.rms_mm)})` : ""}, ${plural(p.n_points, "point", "points")}.` : null;
  if (p.kind === "line") {
    const len = p.length_mm ?? Math.hypot(p.end[0] - p.start[0], p.end[1] - p.start[1]);
    return { title: `Line ${mm3(len)} long`, fit: within, note: null };
  }
  if (p.kind === "arc" || p.kind === "circle") {
    const r = p.radius_mm ?? 0;
    const head = `${p.kind === "arc" ? "Arc" : "Circle"} R ${mm3(r)}, Ø ${mm3(2 * r)}${p.kind === "arc" && p.span_deg !== undefined ? `, ${Math.round(Math.abs(p.span_deg))}°` : ""}`;
    return { title: p.radius_uncertain ? `${head}, radius uncertain` : head, fit: within, note: p.radius_uncertain ? (p.note ?? null) : null };
  }
  return { title: `${p.kind === "measured" ? "Kept as measured" : "Not measured (filled surface)"}, ${plural(p.n_points, "point", "points")}`, fit: null, note: p.note ?? null };
}

// ---------------------------------------------------------------- a row of sections
export const ROW_MAX_CUTS = 500; // the engine's most cuts in one row
export const ROW_MANY_CUTS = 100; // more than this: a warning that it takes a while

/** The cuts a row makes, by the engine's rule (ohs/mesh/section_fit.py section_row): from `first` (else the first
 * multiple of the spacing within the part) to `last` (else the last such multiple), `spacing` apart. `extent` is the
 * part's lowest and highest distance from the plane along its normal (here from the mesh's box, so `about`). Null
 * for a spacing that is not more than 0. */
export function rowPlan(spacing: number, first: number | null, last: number | null, extent: [number, number] | null): { count: number; about: boolean; first: number; last: number } | null {
  if (!Number.isFinite(spacing) || spacing <= 0) return null;
  if ((first === null || last === null) && !extent) return null;
  const f = first ?? Math.ceil(extent![0] / spacing - 1e-9) * spacing;
  const l = last ?? Math.floor(extent![1] / spacing + 1e-9) * spacing;
  const about = first === null || last === null;
  if (l < f) return { count: 0, about, first: f, last: l };
  return { count: Math.floor((l - f) / spacing + 1e-9) + 1, about, first: f, last: l };
}

/** The line under the row's fields: "11 cuts, 5 mm apart, from 0 to 50 mm." or "About 24 cuts, 5 mm apart, over the
 * whole part." */
export function rowPlanText(plan: { count: number; about: boolean; first: number; last: number }, spacing: number, whole: boolean): string {
  if (plan.count === 0) return "No cut: the last distance comes before the first.";
  const n = `${plan.about ? "About " : ""}${plan.count} ${plan.count === 1 ? "cut" : "cuts"}`;
  const where = whole ? ", over the whole part" : plan.about ? "" : `, from ${g(plan.first)} to ${g(plan.last)} mm`;
  return plan.count === 1 && !plan.about ? `1 cut, at ${g(plan.first)} mm.` : `${n}, ${g(spacing)} mm apart${where}.`;
}

/** The planes of a row that missed the part: "No cut at 45 and 50 mm: the plane misses the part." (at most `max`
 * listed, then how many more). Empty for none. */
export function missingText(missing: number[], max = 8): string {
  if (!missing.length) return "";
  const shown = missing.slice(0, max).map(g);
  const more = missing.length - shown.length;
  const list = more > 0 ? `${shown.join(", ")} mm and ${more} more` : `${listAnd(shown)} mm`;
  return `No cut at ${list}: the plane misses the part.`;
}

// ---------------------------------------------------------------- what the tool shows of a fit
/** What the Section tool shows of the newest answer and error (FEATURE_PLAN X2): the fit only while "Lines and arcs" is
 * on and it is the one at the tolerance asked (else the answer without it: the plain cut); a fit's refusal only while
 * "Lines and arcs" is on (switched off, the plain cut stands alone); "fitting" while a fit is awaited: on, a cut shown,
 * no fit yet and no refusal. */
export function fitState<A extends { fitted?: SectionFit }, E>(s: { lines: boolean; tolerance: number | null; answer: A | null; error: E | null; errorFromFit: boolean }): {
  answer: A | null;
  fit: SectionFit | null;
  error: E | null;
  fitting: boolean;
} {
  const fit = s.lines && s.answer?.fitted && s.answer.fitted.tolerance_asked_mm === s.tolerance ? s.answer.fitted : null;
  let answer = s.answer;
  if (answer && answer.fitted && answer.fitted !== fit) {
    answer = { ...answer };
    delete answer.fitted;
  }
  const error = s.error && s.errorFromFit && !s.lines ? null : s.error;
  return { answer, fit, error, fitting: s.lines && !!answer && !fit && !(s.error && s.errorFromFit) };
}

// ---------------------------------------------------------------- the row's fields
/** "" -> null, a number, or NaN for anything else (a comma taken as the decimal point). */
export const readMm = (s: string): number | null => (s.trim() === "" ? null : Number(s.trim().replace(",", ".")));

/** The row's three fields read, each with its own problem in words (null: fine). */
export function rowFields(spacing: string, from: string, to: string): {
  spacing: number | null;
  first: number | null;
  last: number | null;
  problems: { spacing: string | null; from: string | null; to: string | null };
  ok: boolean;
} {
  const sp = readMm(spacing),
    first = readMm(from),
    last = readMm(to);
  const problems = {
    spacing: sp === null ? "Give the spacing in mm, for example 5." : !Number.isFinite(sp) ? "The spacing is not a number: give it in mm, for example 5." : sp <= 0 ? "The spacing must be more than 0 mm." : null,
    from: first !== null && !Number.isFinite(first) ? "From is not a number: give it in mm, or leave it empty for the whole part." : null,
    to: last !== null && !Number.isFinite(last) ? "To is not a number: give it in mm, or leave it empty for the whole part." : null,
  };
  return { spacing: sp, first, last, problems, ok: !problems.spacing && !problems.from && !problems.to };
}

/** Run `work` for the request `key`; its outcome comes back only if `nowKey()` is still that key when it ends (a late
 * answer, for fields, a plane or a switch changed meanwhile, is dropped: null). */
export async function forCurrent<T>(key: string, nowKey: () => string, work: () => Promise<T>): Promise<{ value: T } | { error: unknown } | null> {
  let out: { value: T } | { error: unknown };
  try {
    out = { value: await work() };
  } catch (error) {
    out = { error };
  }
  return nowKey() === key ? out : null;
}