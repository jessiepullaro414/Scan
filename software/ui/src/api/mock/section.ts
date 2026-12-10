/**
 * The demo engine's sections (APP_API.md "Sections"), like the engine's `ohs/server/sections.py`: the current mesh cut
 * by a plane named one of four ways, the cut's DXF and SVG, and the sections kept per scan (in memory here), listed,
 * renamed, deleted and cut again when opened.
 *
 * **The cut is a simple one** (`cutMesh`), not the engine's: each vertex is on the + side of the plane when its signed
 * distance is 0 or more, so every triangle with corners on both sides gives one segment, from the point where its
 * "+ to −" edge crosses the plane to where its "− to +" edge does (the engine's direction rule, so an outline runs
 * counter-clockwise seen from the normal's side), the crossing on an edge computed from that edge's two ends. The
 * segments are joined where they share an edge (by the edge's two vertex numbers), so a mesh whose vertices are welded
 * gives whole lines, closed where they come back round; lines are listed longest first. It does not handle the
 * engine's special cases (a plane through vertices or along edges, unwelded meshes, more than two segments at a point)
 * and the demo has no filled faces, so every stretch is measured. The plane and its drawing axes are the engine's rule
 * (lib/section.ts), so the drawing reads the same way as with the engine.
 *
 * The answers have the engine's shape (compact or full, `max_points`, `truncated`, the totals of the whole cut); the
 * files are a real DXF R12 (one POLYLINE per line) and SVG at 1:1, each saying it comes from the demo.
 */
import type { FitCounts, FitLine, FitPiece, KeptSection, PartFrameRecord, SectionAnswer, SectionDefinition, SectionFit, SectionLineCompact, SectionLineFull, SectionPlane, SectionPlaneDef, SectionRowAnswer } from "../types";
import { readFrame } from "../../lib/partFrame.ts";
import { planeFromDef, type PlaneFit } from "../../lib/section.ts";
import { HttpError, json } from "./host.ts";

type Vec3 = [number, number, number];
export type SectionMesh = { positions: ArrayLike<number>; indices: ArrayLike<number>; sigma?: ArrayLike<number> | null };
/** One line of the demo's cut: 2D points in the plane's axes, the same in 3D, closed or open, each point's sigma. */
export type MockLine = { points: [number, number][]; points3d: Vec3[]; closed: boolean; sigma: number[] | null; faces: number[] };

/** What the sections need of the demo engine. */
export type SectionEngine = {
  /** The current mesh's version, null before there is a mesh. */
  version: () => number | null;
  mesh: () => SectionMesh | null;
  /** The part's (project's) and the scan's names, for the download names. */
  names?: () => { part: string; scan: string };
  /** The scan's kept fits (with the mesh version each was fitted on) and its part's frame. */
  kept: () => { features: (PlaneFit & { mesh_version: number })[]; frame: PartFrameRecord | null };
};

const MAX_POINTS = 20_000;
const KINDS = ["fit", "frame", "point_normal", "points"];
const NAME_MAX = 80;
const dot = (a: ArrayLike<number>, b: ArrayLike<number>) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const bad = (detail: string, hint = "Name the plane as APP_API.md “Sections” says."): never => {
  throw new HttpError(422, detail, hint);
};
const nowIso = () => new Date().toISOString().slice(0, 19);
const newId = () => `s-${Math.random().toString(16).slice(2, 12).padEnd(10, "0")}`;
const stem = (s: string) => s.replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[._-]+|[._-]+$/g, "").slice(0, 80) || "scan";
const r3 = (x: number) => Math.round(x * 1000) / 1000;

// ---------------------------------------------------------------- the cut
export function cutMesh(m: SectionMesh, plane: SectionPlane): MockLine[] {
  const P = m.positions,
    I = m.indices,
    S = m.sigma ?? null;
  const nV = Math.floor(P.length / 3);
  const n = plane.normal,
    c = dot(plane.point, n);
  const d = new Float64Array(nV);
  for (let i = 0; i < nV; i++) d[i] = P[3 * i] * n[0] + P[3 * i + 1] * n[1] + P[3 * i + 2] * n[2] - c;
  const key = (a: number, b: number) => (a < b ? a * nV + b : b * nV + a);
  const starts: number[] = [],
    ends: number[] = [],
    faces: number[] = [];
  for (let t = 0, f = 0; t + 2 < I.length; t += 3, f++) {
    const v = [I[t], I[t + 1], I[t + 2]];
    const s = v.map((x) => d[x] >= 0);
    if (s[0] === s[1] && s[1] === s[2]) continue;
    let st = -1,
      en = -1;
    for (let j = 0; j < 3; j++) {
      const a = v[j],
        b = v[(j + 1) % 3];
      if (s[j] && !s[(j + 1) % 3]) st = key(a, b);
      else if (!s[j] && s[(j + 1) % 3]) en = key(a, b);
    }
    starts.push(st);
    ends.push(en);
    faces.push(f);
  }
  // join: the segment that starts where this one ends
  const byStart = new Map<number, number>();
  starts.forEach((k, i) => byStart.set(k, i));
  const hasPrev = new Set<number>();
  ends.forEach((k) => {
    const nx = byStart.get(k);
    if (nx !== undefined) hasPrev.add(nx);
  });
  const seen = new Uint8Array(starts.length);
  const chains: { keys: number[]; segs: number[]; closed: boolean }[] = [];
  const walk = (i0: number) => {
    const keys = [starts[i0]],
      segs: number[] = [];
    let i = i0;
    let closed = false;
    for (;;) {
      seen[i] = 1;
      segs.push(i);
      const nx = byStart.get(ends[i]);
      if (nx === i0) {
        closed = true;
        break;
      }
      keys.push(ends[i]);
      if (nx === undefined || seen[nx]) break;
      i = nx;
    }
    chains.push({ keys, segs, closed });
  };
  for (let i = 0; i < starts.length; i++) if (!seen[i] && !hasPrev.has(i)) walk(i); // open lines from their first end
  for (let i = 0; i < starts.length; i++) if (!seen[i]) walk(i); // the rest are loops
  const point = (k: number): { p: Vec3; s: number | null } => {
    const lo = Math.floor(k / nV),
      hi = k - lo * nV;
    const t = d[lo] / (d[lo] - d[hi]);
    const p = [0, 1, 2].map((j) => P[3 * lo + j] + t * (P[3 * hi + j] - P[3 * lo + j])) as Vec3;
    return { p, s: S ? S[lo] + t * (S[hi] - S[lo]) : null };
  };
  const lines = chains.map(({ keys, segs, closed }) => {
    const pts = keys.map(point);
    const points3d = pts.map((x) => x.p);
    const points = points3d.map((p) => {
      const q = [p[0] - plane.point[0], p[1] - plane.point[1], p[2] - plane.point[2]];
      return [dot(q, plane.u), dot(q, plane.v)] as [number, number];
    });
    return { points, points3d, closed, sigma: S ? pts.map((x) => x.s as number) : null, faces: segs.map((i) => faces[i]) };
  });
  return lines.sort((a, b) => lengthOf(b) - lengthOf(a));
}

function lengthOf(l: Pick<MockLine, "points" | "closed">): number {
  const P = l.points;
  let s = 0;
  for (let i = 1; i < P.length; i++) s += Math.hypot(P[i][0] - P[i - 1][0], P[i][1] - P[i - 1][1]);
  if (l.closed && P.length > 1) s += Math.hypot(P[0][0] - P[P.length - 1][0], P[0][1] - P[P.length - 1][1]);
  return s;
}

function areaOf(l: MockLine): number | null {
  if (!l.closed) return null;
  const P = l.points;
  const mx = P.reduce((s, p) => s + p[0], 0) / P.length,
    my = P.reduce((s, p) => s + p[1], 0) / P.length;
  let a = 0;
  for (let i = 0; i < P.length; i++) {
    const [x0, y0] = P[i],
      [x1, y1] = P[(i + 1) % P.length];
    a += (x0 - mx) * (y1 - my) - (x1 - mx) * (y0 - my);
  }
  return a / 2;
}

function bboxOf(P: [number, number][]): number[] {
  const xs = P.map((p) => p[0]),
    ys = P.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/** The answer as the engine gives it (compact or full; the lines longest first, at most `maxPoints` when asked). */
export function sectionAnswer(
  lines: MockLine[],
  plane: SectionPlane,
  o: { version: number; definition: SectionDefinition; stale: boolean; warnings: string[]; compact: boolean; maxPoints: number | null; filenames: { dxf: string; svg: string }; kept: KeptSection | null; fit?: { tol: number | null } | null },
): SectionAnswer<SectionLineCompact | SectionLineFull> {
  const max = o.maxPoints ?? (o.compact ? MAX_POINTS : null);
  const shown: MockLine[] = [];
  let total = 0;
  for (const l of lines) {
    if (max !== null && shown.length && total + l.points.length > max) break;
    shown.push(l);
    total += l.points.length;
  }
  const nPoints = lines.reduce((s, l) => s + l.points.length, 0);
  const all = lines.flatMap((l) => l.points);
  const out = shown.map((l) => {
    const nseg = l.closed ? l.points.length : l.points.length - 1;
    const base = { closed: l.closed, length_mm: lengthOf(l), area_mm2: areaOf(l), bbox: bboxOf(l.points), stretches: [[0, nseg, false]] as [number, number, boolean][] };
    if (!o.compact)
      return { ...base, points: l.points, points3d: l.points3d, sigma: l.sigma, filled: new Array<boolean>(nseg).fill(false), faces: l.faces.slice(0, nseg) } as SectionLineFull;
    const sg = l.sigma;
    return {
      ...base,
      n_points: l.points.length,
      points: l.points.flatMap((p) => [r3(p[0]), r3(p[1])]),
      sigma_mm: sg ? { mean: sg.reduce((s, x) => s + x, 0) / sg.length, max: Math.max(...sg) } : null,
    } as SectionLineCompact;
  });
  return {
    format_version: 1,
    units: "mm",
    plane,
    lines: out,
    length_mm: lines.reduce((s, l) => s + lengthOf(l), 0),
    n_points: nPoints,
    bbox: all.length ? bboxOf(all) : null,
    n_lines: lines.length,
    n_closed: lines.filter((l) => l.closed).length,
    mesh_version: o.version,
    definition: o.definition,
    stale_fit: o.stale,
    warnings: o.warnings,
    compact: o.compact,
    truncated: shown.length === lines.length ? null : { lines_shown: shown.length, points_shown: total, lines: lines.length, points: nPoints },
    filenames: o.filenames,
    kept: o.kept,
    // lines and arcs only when asked: without them the answer is as it always was
    ...(o.fit ? { fitted: (checkCutFit(lines), sectionFit(lines, shown, o.fit.tol, o.compact, o.filenames)) } : {}),
  };
}

// ---------------------------------------------------------------- the files (from the demo, at 1:1 in mm)
function dxfText(lines: MockLine[]): string {
  const out = ["999", "OpenHandScan demo engine: a section at 1:1 in mm", "0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", "4", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"];
  for (const l of lines) {
    out.push("0", "POLYLINE", "8", "MEASURED", "66", "1", "70", l.closed ? "1" : "0");
    for (const [x, y] of l.points) out.push("0", "VERTEX", "8", "MEASURED", "10", x.toFixed(6), "20", y.toFixed(6), "30", "0.0");
    out.push("0", "SEQEND");
  }
  out.push("0", "ENDSEC", "0", "EOF");
  return out.join("\n") + "\n";
}

function svgText(lines: MockLine[], title: string): string {
  const all = lines.flatMap((l) => l.points);
  const [x0, y0, x1, y1] = all.length ? bboxOf(all) : [0, 0, 0, 0];
  const M = 10;
  const W = Math.max(x1 - x0 + 2 * M, 80),
    H = y1 - y0 + 2 * M;
  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const paths = lines.map((l) => `<path d="M ${l.points.map(([x, y]) => `${(x - x0 + M).toFixed(4)} ${(y1 + M - y).toFixed(4)}`).join(" L ")}${l.closed ? " Z" : ""}" stroke="#000000" stroke-width="0.25" fill="none"/>`);
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    `<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="${W.toFixed(4)}mm" height="${H.toFixed(4)}mm" viewBox="0 0 ${W.toFixed(4)} ${H.toFixed(4)}">`,
    `<title>${esc(title)}</title>`,
    "<desc>From the OpenHandScan demo engine: a section at 1:1, in millimetres.</desc>",
    ...paths,
    "</svg>",
  ].join("\n");
}

// ---------------------------------------------------------------- lines, arcs and circles (FEATURE_PLAN X2), the demo's own
/*
 * Not the engine's fitter (ohs/mesh/section_fit.py), a simple one of the demo's own, so that the app has believable
 * pieces to draw: a closed line whose points all lie within the tolerance of one circle is a circle; else, from the
 * first point on, the longest run of points within the tolerance of a straight chord (a line) or of a circle (an arc,
 * of 6 points or more, taken when it holds 3 more points than the line) is a piece, joined to the next piece at that
 * one's first point; a run of fewer than 3 points that neither holds is kept as measured. Every point belongs to
 * exactly one piece. An arc spanning less than 50 degrees has an uncertain radius, said in a note. The tolerance is
 * the one given, else 5 x the median sigma of the line (at least 0.05 mm), else 0.05 mm.
 */
const TOL_MIN = 0.001,
  TOL_MAX = 10,
  TOL_FLOOR = 0.05,
  SIGMA_FACTOR = 5,
  MIN_ARC = 6,
  SHORT_ARC_DEG = 50,
  ROW_MAX_CUTS = 500;
/** The engine's ceilings on the work (ohs/server/sections.py), in points; tests may lower them to see the refusals. */
export const MOCK_FIT_LIMITS = { cut: 50_000, rowFitted: 100_000, row: 500_000 };
const n0 = (x: number) => x.toLocaleString("en-GB");
const ROW_HINT = "Choose a larger spacing or a shorter range, or a plane that does not lie in a flat face (its noise cuts into many small loops)";
/** A fitted cut over the ceiling: refused in the engine's words. */
function checkCutFit(lines: MockLine[]): void {
  const n = lines.reduce((s, l) => s + l.points.length, 0);
  if (n > MOCK_FIT_LIMITS.cut)
    bad(
      `This cut has too many points (${n0(n)}) to fit as lines and arcs: at most ${n0(MOCK_FIT_LIMITS.cut)}. A cut this big usually means the plane lies in a rough flat face and cuts its noise into many small loops.`,
      "Move the plane a little off that face, or take the cut and its files without lines and arcs.",
    );
}
const p2 = (x: number) => String(Number(x.toPrecision(2)));
const p3 = (x: number) => String(Number(x.toPrecision(3)));
const deg = (a: number) => (a * 180) / Math.PI;
type Pt = [number, number];

export type MockPiece = FitPiece & { own: number[] };
export type MockFitLine = Omit<FitLine, "pieces"> & { pieces: MockPiece[] };

/** The circle through points (least squares, Kasa): centre and radius, or null for points on a line. */
function circleOf(P: Pt[]): { c: Pt; r: number } | null {
  const n = P.length;
  if (n < 3) return null;
  const mx = P.reduce((s, p) => s + p[0], 0) / n,
    my = P.reduce((s, p) => s + p[1], 0) / n;
  let suu = 0,
    svv = 0,
    suv = 0,
    suuu = 0,
    svvv = 0,
    suvv = 0,
    svuu = 0;
  for (const [x, y] of P) {
    const u = x - mx,
      v = y - my;
    suu += u * u;
    svv += v * v;
    suv += u * v;
    suuu += u * u * u;
    svvv += v * v * v;
    suvv += u * v * v;
    svuu += v * u * u;
  }
  const det = suu * svv - suv * suv;
  if (Math.abs(det) < 1e-12 * Math.max(1, suu * svv)) return null;
  const b1 = 0.5 * (suuu + suvv),
    b2 = 0.5 * (svvv + svuu);
  const uc = (b1 * svv - b2 * suv) / det,
    vc = (suu * b2 - suv * b1) / det;
  const r = Math.sqrt(uc * uc + vc * vc + (suu + svv) / n);
  return Number.isFinite(r) ? { c: [uc + mx, vc + my], r } : null;
}

const devCircle = (P: Pt[], c: Pt, r: number) => P.reduce((m, p) => Math.max(m, Math.abs(Math.hypot(p[0] - c[0], p[1] - c[1]) - r)), 0);
const rmsCircle = (P: Pt[], c: Pt, r: number) => Math.sqrt(P.reduce((s, p) => s + (Math.hypot(p[0] - c[0], p[1] - c[1]) - r) ** 2, 0) / Math.max(1, P.length));
function devChord(P: Pt[], a: Pt, b: Pt): { max: number; rms: number } {
  const dx = b[0] - a[0],
    dy = b[1] - a[1];
  const L = Math.hypot(dx, dy);
  let max = 0,
    ss = 0;
  for (const p of P) {
    const d = L > 0 ? Math.abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / L : Math.hypot(p[0] - a[0], p[1] - a[1]);
    max = Math.max(max, d);
    ss += d * d;
  }
  return { max, rms: Math.sqrt(ss / Math.max(1, P.length)) };
}

/** The angle swept going through the points about c (signed: + counter-clockwise), radians. */
function sweep(P: Pt[], c: Pt): number {
  let s = 0;
  for (let i = 1; i < P.length; i++) {
    let d = Math.atan2(P[i][1] - c[1], P[i][0] - c[0]) - Math.atan2(P[i - 1][1] - c[1], P[i - 1][0] - c[0]);
    if (d > Math.PI) d -= 2 * Math.PI;
    if (d < -Math.PI) d += 2 * Math.PI;
    s += d;
  }
  return s;
}

/** The tolerance of a line: given, else from its sigma, else the default; with the engine's kind of sentence. */
function toleranceOf(l: MockLine, given: number | null): { tol: number; source: FitLine["tolerance_source"]; text: string } {
  if (given !== null) return { tol: given, source: "given", text: `${g(given)} mm, as given` };
  const s = (l.sigma ?? []).filter((x) => Number.isFinite(x) && x > 0).sort((a, b) => a - b);
  if (!s.length) return { tol: TOL_FLOOR, source: "default", text: `${TOL_FLOOR} mm: the scan gives no sigma for this line, so the default` };
  const med = s[Math.floor(s.length / 2)];
  const raw = SIGMA_FACTOR * med;
  const tol = Math.max(raw, TOL_FLOOR);
  return { tol, source: "sigma", text: `${p3(tol)} mm: ${SIGMA_FACTOR} x the median sigma (${p3(med)} mm) of this line's measured points${raw < TOL_FLOOR ? `, raised to the floor of ${TOL_FLOOR} mm` : ""}` };
}

/** The index of the point where a closed line turns the most. */
function sharpest(P: Pt[]): number {
  const n = P.length;
  let best = 0,
    bt = -1;
  for (let i = 0; i < n; i++) {
    const a = P[(i + n - 1) % n],
      b = P[i],
      c = P[(i + 1) % n];
    const t = Math.abs(Math.atan2((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]), (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])));
    if (t > bt) {
      bt = t;
      best = i;
    }
  }
  return best;
}

/** One line of the cut as lines, arcs and circles (the demo's rule above). */
export function fitMockLine(l: MockLine, given: number | null): MockFitLine {
  const P = l.points;
  const n = P.length;
  const closed = l.closed;
  const { tol, source, text } = toleranceOf(l, given);
  const sp = n > 1 ? lengthOf(l) / (closed ? n : n - 1) : 0;
  const detail = (16 * tol) / SIGMA_FACTOR; // the engine's promise is about 16 noise sigmas high, 1 mm wide
  const width = 1;
  const fullText =
    n >= 3 && sp > 0
      ? `${text}. Steps, ribs and grooves at least ${p2(detail)} mm high and ${p2(width)} mm wide (here ${Math.max(Math.ceil(width / sp - 1e-9), 1)} points at ${p2(sp)} mm spacing) are never smoothed into a fitted line or arc; smaller detail may be`
      : text;
  const base = { closed, n_points: n, tolerance_mm: tol, tolerance_source: source, tolerance_text: fullText, detail_mm: n >= 3 ? detail : 0, detail_width_mm: n >= 3 ? width : 0, spacing_mm: sp };
  if (n < 3) {
    const own = Array.from({ length: n }, (_, k) => k);
    return { ...base, pieces: n ? [{ kind: "measured", first: 0, last: n - 1, n_points: n, closed: false, start: [...P[0]], end: [...P[n - 1]], max_mm: null, rms_mm: null, own }] : [] };
  }
  // a whole circle
  if (closed && n >= MIN_ARC) {
    const c = circleOf(P);
    if (c && c.r < 1e4 && devCircle(P, c.c, c.r) <= tol && Math.abs(deg(sweep([...P, P[0]], c.c))) > 350) {
      const a0 = Math.atan2(P[0][1] - c.c[1], P[0][0] - c.c[0]);
      const start: Pt = [c.c[0] + c.r * Math.cos(a0), c.c[1] + c.r * Math.sin(a0)];
      const own = Array.from({ length: n }, (_, k) => k);
      return {
        ...base,
        pieces: [
          { kind: "circle", first: 0, last: n - 1, n_points: n, closed: true, start, end: start, max_mm: devCircle(P, c.c, c.r), rms_mm: rmsCircle(P, c.c, c.r), center: c.c, radius_mm: c.r, start_deg: deg(a0), end_deg: deg(a0) + 360, span_deg: 360, ccw: true, radius_gain: 1, radius_change_mm: 0, radius_uncertain: false, own },
        ],
      };
    }
  }
  // the runs, in local indices from a start `rot` (a closed line comes back to its first point, local index n): a line
  // or arc covers points a..b (b is where the next run starts), a run kept as measured its own points a..b
  type Seg = { kind: "line" | "arc" | "measured"; a: number; b: number };
  const last = closed ? n : n - 1;
  const pts = (rot: number, a: number, b: number): Pt[] => Array.from({ length: b - a + 1 }, (_, k) => P[(a + k + rot) % n]);
  const lineFits = (rot: number, a: number, b: number) => devChord(pts(rot, a, b), P[(a + rot) % n], P[(b + rot) % n]).max <= tol;
  // the last point a run holds as its own: the point before the next run's start (an open line's last point is its own)
  const ownEnd = (b: number) => (!closed && b === last ? b : b - 1);
  // the circle through a run's own points, when they and the next run's start lie within the tolerance of it
  const arcOf = (rot: number, a: number, b: number) => {
    if (ownEnd(b) - a + 1 < MIN_ARC) return null;
    const own = pts(rot, a, ownEnd(b));
    const c = circleOf(own);
    return c && c.r <= 1e4 && devCircle(pts(rot, a, b), c.c, c.r) <= tol && rmsCircle(own, c.c, c.r) <= tol / 4 ? c : null;
  };
  const walk = (rot: number): Seg[] => {
    const segs: Seg[] = [];
    let i = 0;
    let pend = -1; // the first point of a run kept as measured, not yet closed
    const flush = (upto: number) => {
      if (pend >= 0 && upto > pend) segs.push({ kind: "measured", a: pend, b: upto - 1 });
      pend = -1;
    };
    while (i < last) {
      let jl = i + 1; // the longest line from i
      while (jl + 1 <= last && lineFits(rot, i, jl + 1)) jl++;
      let ja = -1; // the longest arc from i
      for (let j = i + MIN_ARC; j <= last; j++) {
        if (arcOf(rot, i, j)) ja = j;
        else if (ja >= 0 || j - i >= MIN_ARC + 4) break;
      }
      if (ja >= 0 && ja - i >= jl - i + 3) {
        flush(i);
        segs.push({ kind: "arc", a: i, b: ja });
        i = ja;
      } else if (jl - i >= 2) {
        flush(i);
        segs.push({ kind: "line", a: i, b: jl });
        i = jl;
      } else {
        if (pend < 0) pend = i;
        i++;
      }
    }
    if (!closed) {
      const end = segs[segs.length - 1];
      if (!(end && end.kind !== "measured" && end.b === n - 1) && pend < 0) pend = n - 1;
    }
    flush(closed ? n : n);
    // where a line and an arc meet on their tangent, each point near the join goes to the one it lies closer to
    const at = (i: number) => P[(i + rot) % n];
    const toLine = (q: Pt, a: Pt, b: Pt) => {
      const dx = b[0] - a[0],
        dy = b[1] - a[1];
      const L = Math.hypot(dx, dy) || 1;
      return Math.abs((q[0] - a[0]) * dy - (q[1] - a[1]) * dx) / L;
    };
    const toArc = (q: Pt, c: { c: Pt; r: number }) => Math.abs(Math.hypot(q[0] - c.c[0], q[1] - c.c[1]) - c.r);
    for (let k = 0; k + 1 < segs.length; k++) {
      const s = segs[k],
        t = segs[k + 1];
      if (s.kind === "line" && t.kind === "arc")
        while (s.b - s.a > 3) {
          const c = circleOf(pts(rot, t.a, ownEnd(t.b)));
          const q = at(s.b - 1);
          if (!c || toArc(q, c) >= toLine(q, at(s.a), at(s.b - 2)) || !arcOf(rot, s.b - 1, t.b)) break;
          s.b--;
          t.a--;
        }
      if (s.kind === "arc" && t.kind === "line")
        while (s.b - s.a >= MIN_ARC) {
          const c = circleOf(pts(rot, s.a, s.b - 2));
          const q = at(s.b - 1);
          if (!c || toLine(q, at(t.a), at(t.b)) >= toArc(q, c) || !lineFits(rot, s.b - 1, t.b)) break;
          s.b--;
          t.a--;
        }
    }
    return segs;
  };
  const score = (segs: Seg[]) => segs.length + 3 * segs.filter((s) => s.kind === "measured").length;
  // a closed line: from its sharpest corner, then from each run's start of that walk; the fewest runs win
  let rot = closed ? sharpest(P) : 0;
  let segs = walk(rot);
  if (closed)
    for (const s of segs.slice()) {
      const r2 = (s.a + rot) % n;
      const other = walk(r2);
      if (score(other) < score(segs)) {
        segs = other;
        rot = r2;
      }
    }
  const idx = (i: number) => (i + rot) % n;
  const range = (a: number, b: number) => Array.from({ length: b - a + 1 }, (_, k) => idx(a + k));
  const one = tol / SIGMA_FACTOR;
  const pieces: MockPiece[] = segs.map((s) => {
    if (s.kind === "measured") {
      const own = range(s.a, s.b);
      return { kind: "measured", first: own[0], last: own[own.length - 1], n_points: own.length, closed: false, start: [...P[own[0]]], end: [...P[own[own.length - 1]]], max_mm: null, rms_mm: null, own };
    }
    const own = range(s.a, s.b === last && !closed ? s.b : s.b - 1);
    const q = pts(rot, s.a, s.b);
    if (s.kind === "line") {
      const a = q[0],
        b = q[q.length - 1];
      const dv = devChord(q, a, b);
      return { kind: "line", first: own[0], last: own[own.length - 1], n_points: own.length, closed: false, start: [...a], end: [...b], max_mm: dv.max, rms_mm: dv.rms, length_mm: Math.hypot(b[0] - a[0], b[1] - a[1]), own };
    }
    const arc = arcOf(rot, s.a, s.b) ?? circleOf(pts(rot, s.a, ownEnd(s.b)))!;
    const sw = sweep(q, arc.c);
    const a0 = Math.atan2(q[0][1] - arc.c[1], q[0][0] - arc.c[0]);
    const a1 = a0 + sw;
    const span = Math.abs(deg(sw));
    const uncertain = span < SHORT_ARC_DEG;
    const gain = 8 / (sw * sw);
    return {
      kind: "arc",
      first: own[0],
      last: own[own.length - 1],
      n_points: own.length,
      closed: false,
      start: [arc.c[0] + arc.r * Math.cos(a0), arc.c[1] + arc.r * Math.sin(a0)],
      end: [arc.c[0] + arc.r * Math.cos(a1), arc.c[1] + arc.r * Math.sin(a1)],
      max_mm: devCircle(q, arc.c, arc.r),
      rms_mm: rmsCircle(q, arc.c, arc.r),
      center: arc.c,
      radius_mm: arc.r,
      start_deg: deg(a0),
      end_deg: deg(a1),
      span_deg: span,
      ccw: sw > 0,
      radius_gain: gain,
      radius_change_mm: gain * one,
      radius_uncertain: uncertain,
      ...(uncertain
        ? { note: `This arc spans only ${span.toFixed(0)} degrees: an error in its middle is magnified ${gain.toFixed(0)} times in its radius (${p2(gain * one)} mm for ${p2(one)} mm), so its radius (${Number(arc.r.toPrecision(4))} mm) is uncertain.` }
        : {}),
      own,
    };
  });
  // a run kept as measured joins the piece after it: that one's start is drawn as its end
  pieces.forEach((p, k) => {
    if (p.kind !== "measured") return;
    const next = pieces[k + 1] ?? (closed ? pieces[0] : null);
    if (next && next !== p) {
      p.end = [...next.start];
      p.added_end = true;
    } else p.added_end = false;
    p.added_start = false;
  });
  return { ...base, pieces };
}

function countsOf(lines: MockFitLine[]): FitCounts {
  const c: FitCounts = { line: 0, arc: 0, circle: 0, measured: 0, not_measured: 0, uncertain_arcs: 0 };
  for (const l of lines)
    for (const p of l.pieces) {
      c[p.kind]++;
      if (p.radius_uncertain) c.uncertain_arcs++;
    }
  return c;
}

/** A fitted line as the answer gives it: compact (a measured piece names its points by index) or in full (its points). */
function pieceOut(p: MockPiece, l: MockLine, compact: boolean): FitPiece {
  const { own, ...rest } = p;
  const r = (q: number[]) => q.map(r3);
  const out: FitPiece = { ...rest, start: r(rest.start), end: r(rest.end), ...(rest.center ? { center: r(rest.center) } : {}) };
  if (p.kind !== "measured" && p.kind !== "not_measured") return out;
  if (compact) return { ...out, added_start: !!p.added_start, added_end: !!p.added_end };
  delete out.added_start;
  delete out.added_end;
  const pts = own.map((i) => [l.points[i][0], l.points[i][1]]);
  if (p.added_end) pts.push([...p.end]);
  return { ...out, points: pts };
}

/** The answer's `fitted` for the lines sent (`shown`), with the counts of the whole cut. */
export function sectionFit(all: MockLine[], shown: MockLine[], tol: number | null, compact: boolean, filenames: { dxf: string; svg: string }): SectionFit {
  const fits = all.map((l) => fitMockLine(l, tol));
  return {
    format_version: 1,
    tolerance_asked_mm: tol,
    counts: countsOf(fits),
    n_lines: all.length,
    lines: shown.map((l, k) => ({ ...fits[k], pieces: fits[k].pieces.map((p) => pieceOut(p, l, compact)) })),
    filenames: fittedNames(filenames),
  };
}

export const fittedNames = <T extends Record<string, string>>(f: T): T => Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v.replace(/(\.[a-z]+)$/, "-fitted$1")])) as T;

/** Lines and arcs as asked (a body's or a query's `fitted`, `tolerance_mm`), refused in the engine's words. */
export function fitAsked(b: Record<string, unknown>): { fitted: boolean; tol: number | null } {
  const f = b.fitted;
  const fitted = f === true || f === "true" || f === "1" || f === 1;
  if (f !== undefined && f !== null && !fitted && !(f === false || f === "false" || f === "0" || f === 0 || f === ""))
    bad("The page asked for lines and arcs in a way the app does not know.", "Reload the page and download the file again.");
  const t = b.tolerance_mm;
  if (t === undefined || t === null || (typeof t === "string" && !t.trim())) return { fitted, tol: null };
  if (!fitted) bad("A tolerance for lines and arcs was given, but lines and arcs were not asked for.", "Ask for lines and arcs with it, or leave the tolerance out.");
  const v = typeof t === "string" ? Number(t) : t;
  if (typeof v !== "number" || !Number.isFinite(v) || v < TOL_MIN || v > TOL_MAX)
    bad(`The tolerance for lines and arcs must be a number from ${TOL_MIN} to ${TOL_MAX} mm.`, "Leave it empty for the automatic one, from the scan's sigma.");
  return { fitted, tol: v as number };
}

const f9 = (x: number) => String(Number(x.toFixed(9)));

/** The DXF of fitted lines at height z: LINE, ARC and CIRCLE on FITTED, measured runs as polylines on MEASURED. */
function dxfFitted(fits: MockFitLine[], lines: MockLine[], z: number, out: string[]): void {
  fits.forEach((fl, k) => {
    for (const p of fl.pieces) {
      if (p.kind === "line") out.push("0", "LINE", "8", "FITTED", "10", f9(p.start[0]), "20", f9(p.start[1]), "30", f9(z), "11", f9(p.end[0]), "21", f9(p.end[1]), "31", f9(z));
      else if (p.kind === "circle") out.push("0", "CIRCLE", "8", "FITTED", "10", f9(p.center![0]), "20", f9(p.center![1]), "30", f9(z), "40", f9(p.radius_mm!));
      else if (p.kind === "arc") {
        const [a0, a1] = p.ccw ? [p.start_deg!, p.end_deg!] : [p.end_deg!, p.start_deg!];
        out.push("0", "ARC", "8", "FITTED", "10", f9(p.center![0]), "20", f9(p.center![1]), "30", f9(z), "40", f9(p.radius_mm!), "50", f9(((a0 % 360) + 360) % 360), "51", f9(((a1 % 360) + 360) % 360));
      } else {
        const pts = p.own.map((i) => lines[k].points[i]);
        if (p.added_end) pts.push([p.end[0], p.end[1]]);
        polyline(out, "MEASURED", pts, p.closed, z);
      }
    }
  });
}

function polyline(out: string[], layer: string, pts: [number, number][], closed: boolean, z: number): void {
  out.push("0", "POLYLINE", "8", layer, "66", "1", "10", "0", "20", "0", "30", f9(z), "70", closed ? "1" : "0");
  for (const [x, y] of pts) out.push("0", "VERTEX", "8", layer, "10", f9(x), "20", f9(y), "30", f9(z));
  out.push("0", "SEQEND");
}

const DXF_HEAD = (what: string) => ["999", `OpenHandScan demo engine: ${what} at 1:1 in mm`, "0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", "4", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"];

/** A section's fitted DXF: the fit on FITTED (and the runs kept as measured), the whole cut as measured on CUT. */
function dxfFittedText(lines: MockLine[], tol: number | null): string {
  const fits = lines.map((l) => fitMockLine(l, tol));
  const out = ["999", fits[0]?.tolerance_text ?? "no line", ...DXF_HEAD("a section as lines, arcs and circles")];
  dxfFitted(fits, lines, 0, out);
  for (const l of lines) polyline(out, "CUT", l.points, l.closed, 0);
  out.push("0", "ENDSEC", "0", "EOF");
  return out.join("\n") + "\n";
}

/** A section's fitted SVG: the measured cut in grey, the lines, arcs and circles over it. */
function svgFittedText(lines: MockLine[], tol: number | null, title: string): string {
  const all = lines.flatMap((l) => l.points);
  const [x0, y0, x1, y1] = all.length ? bboxOf(all) : [0, 0, 0, 0];
  const M = 10;
  const W = Math.max(x1 - x0 + 2 * M, 80),
    H = y1 - y0 + 2 * M;
  const X = (x: number) => (x - x0 + M).toFixed(4),
    Y = (y: number) => (y1 + M - y).toFixed(4);
  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const out = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    `<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="${W.toFixed(4)}mm" height="${H.toFixed(4)}mm" viewBox="0 0 ${W.toFixed(4)} ${H.toFixed(4)}">`,
    `<title>${esc(title)}</title>`,
    "<desc>From the OpenHandScan demo engine: a section as lines, arcs and circles at 1:1, in millimetres, over the measured cut.</desc>",
  ];
  for (const l of lines) out.push(`<path d="M ${l.points.map(([x, y]) => `${X(x)} ${Y(y)}`).join(" L ")}${l.closed ? " Z" : ""}" stroke="#999999" stroke-width="0.15" fill="none"/>`);
  for (const fl of lines.map((l) => fitMockLine(l, tol)))
    for (const p of fl.pieces) {
      if (p.kind === "line") out.push(`<line x1="${X(p.start[0])}" y1="${Y(p.start[1])}" x2="${X(p.end[0])}" y2="${Y(p.end[1])}" stroke="#0000ff" stroke-width="0.25"/>`);
      else if (p.kind === "circle") out.push(`<circle cx="${X(p.center![0])}" cy="${Y(p.center![1])}" r="${p.radius_mm!.toFixed(4)}" stroke="#0000ff" stroke-width="0.25" fill="none"/>`);
      else if (p.kind === "arc") {
        // y is turned over in the SVG: counter-clockwise in the drawing is sweep 0 here
        out.push(`<path d="M ${X(p.start[0])} ${Y(p.start[1])} A ${p.radius_mm!.toFixed(4)} ${p.radius_mm!.toFixed(4)} 0 ${p.span_deg! > 180 ? 1 : 0} ${p.ccw ? 0 : 1} ${X(p.end[0])} ${Y(p.end[1])}" stroke="#0000ff" stroke-width="0.25" fill="none"${p.radius_uncertain ? ' stroke-dasharray="1 0.6"' : ""}/>`);
      }
    }
  out.push("</svg>");
  return out.join("\n");
}

// ---------------------------------------------------------------- a row of sections (FEATURE_PLAN X2)
/** The row's offsets by the engine's rule (section_fit.py section_row); 422 in its words. */
function rowOffsets(mesh: SectionMesh, plane: SectionPlane, spacing: number, first: number | null, last: number | null): { offsets: number[]; lastAsked: number } {
  let lo = Infinity,
    hi = -Infinity;
  if (first === null || last === null) {
    const P = mesh.positions,
      I = mesh.indices;
    const c = dot(plane.point, plane.normal);
    for (let t = 0; t < I.length; t++) {
      const v = I[t];
      const d = P[3 * v] * plane.normal[0] + P[3 * v + 1] * plane.normal[1] + P[3 * v + 2] * plane.normal[2] - c;
      lo = Math.min(lo, d);
      hi = Math.max(hi, d);
    }
    if (!Number.isFinite(lo)) bad("The mesh has no faces, so there is nothing to cut.", "Change the spacing, or the first and last distance.");
  }
  const f = first ?? Math.ceil(lo / spacing - 1e-9) * spacing;
  const l = last ?? Math.floor(hi / spacing + 1e-9) * spacing;
  if (l < f) bad(`No plane ${g(spacing)} mm apart from the given one crosses the part between ${g(f)} and ${g(l)} mm: give a smaller spacing, or the first and last distance.`, "Change the spacing, or the first and last distance.");
  const count = Math.floor((l - f) / spacing + 1e-9) + 1;
  if (count > ROW_MAX_CUTS) bad(`${count} sections ${g(spacing)} mm apart from ${g(f)} to ${g(l)} mm are too many: at most ${ROW_MAX_CUTS} in one row. Choose a larger spacing or a shorter range.`, "Change the spacing, or the first and last distance.");
  return { offsets: Array.from({ length: count }, (_, k) => Number((f + k * spacing).toFixed(9)) + 0), lastAsked: last ?? hi };
}

function rowNumber(x: unknown, what: "spacing_mm" | "first_mm" | "last_mm"): number | null {
  const words = { spacing_mm: "spacing between the sections", first_mm: "first distance", last_mm: "last distance" }[what];
  const hint = what === "spacing_mm" ? "Give it in mm, for example 5." : "Give it in mm, or leave it empty for the whole part.";
  if (x === undefined || x === null || (typeof x === "string" && !x.trim())) {
    if (what === "spacing_mm") bad("A row of sections needs the spacing between them.", "Give the spacing in mm, for example 5.");
    return null;
  }
  const v = typeof x === "string" ? Number(x) : x;
  if (typeof v !== "number" || !Number.isFinite(v)) return bad(`The ${words} of the row is not a number.`, hint);
  return v;
}

const g = (x: number) => String(Number(x.toPrecision(6)) + 0);
const mmName = (x: number) => `${x < 0 ? "minus" : ""}${g(Math.abs(x))}`;

// ---------------------------------------------------------------- the definition, as the engine checks it
function num(x: unknown, what: string): number {
  const v = typeof x === "string" && x.trim() !== "" ? Number(x) : x;
  if (typeof v !== "number" || !Number.isFinite(v)) return bad(`${what} must be a finite number, got ${String(x)}`);
  return v;
}
function vec(x: unknown, what: string, n = 3): number[] {
  const a = typeof x === "string" ? x.split(",").filter((s) => s.trim()) : x;
  if (!Array.isArray(a) || a.length !== n) return bad(`${what} must be ${n} numbers, got ${JSON.stringify(x)}`);
  return a.map((v) => num(v, what));
}

/** The plane's definition from a body or a query (strings), checked as the engine checks it. */
export function definitionOf(b: Record<string, unknown>): SectionPlaneDef {
  const kind = b.kind;
  if (typeof kind !== "string" || !KINDS.includes(kind)) return bad(`kind must be one of ${KINDS.join(", ")}, got ${String(kind)}`);
  if (kind === "fit") {
    if (typeof b.fit !== "string" || !b.fit) return bad("A section on a saved plane needs that fitted shape.");
    return { kind, fit: b.fit, offset_mm: b.offset_mm === undefined || b.offset_mm === null ? 0 : num(b.offset_mm, "offset_mm") };
  }
  if (kind === "frame") {
    const a = typeof b.axis === "string" ? b.axis.trim().toUpperCase().replace(/^\+/, "") : "";
    if (!/^-?[XYZ]$/.test(a)) return bad(`axis must be X, Y or Z (with an optional '-'), got ${String(b.axis)}`);
    if (b.value_mm === undefined || b.value_mm === null) return bad("A section along the part's axes needs its value in mm.");
    return { kind, axis: a, value_mm: num(b.value_mm, "value_mm") };
  }
  if (kind === "point_normal") {
    if (b.point === undefined || b.normal === undefined) return bad("a section through a point needs a point and a normal");
    return { kind, point: vec(b.point, "point"), normal: vec(b.normal, "normal") };
  }
  let pts = b.points;
  if (typeof pts === "string") {
    const f = vec(pts, "points", 9);
    pts = [f.slice(0, 3), f.slice(3, 6), f.slice(6, 9)];
  }
  if (!Array.isArray(pts) || pts.length !== 3) return bad("a section through three points needs three points of three numbers");
  return { kind: "points", points: pts.map((p, i) => vec(p, `point ${i + 1}`)) };
}

type KeptRecord = Omit<KeptSection, "mesh_changed">;

export class MockSections {
  private sets = new Map<string, KeptRecord[]>();

  private list(key: string): KeptRecord[] {
    let s = this.sets.get(key);
    if (!s) this.sets.set(key, (s = []));
    return s;
  }

  /** A scan's kept sections (for the report, report.ts). */
  kept(key: string): KeptRecord[] {
    return this.list(key);
  }

  private mesh(engine: SectionEngine): { version: number; mesh: SectionMesh } {
    const version = engine.version();
    const mesh = engine.mesh();
    if (version === null || !mesh) throw new HttpError(409, "This scan has no mesh yet", "Make the mesh first.");
    return { version, mesh };
  }

  /** The plane a definition names, with the definition as kept, whether its fit is stale, and the warnings. */
  private plane(def: SectionPlaneDef, engine: SectionEngine, version: number) {
    const { features, frame } = engine.kept();
    const pf = frame ? readFrame(frame) : null;
    const full: SectionDefinition = { ...def };
    const warnings: string[] = [];
    let stale = false;
    if (def.kind === "fit") {
      const f = features.find((x) => x.id === def.fit);
      if (!f) throw new HttpError(404, `No fitted shape “${def.fit}”`, "Read the list again.");
      full.fit_name = f.name;
      full.fit_mesh_version = f.mesh_version;
      stale = f.mesh_version !== version;
      if (stale) warnings.push(`"${f.name}" was fitted on an earlier mesh (version ${f.mesh_version}, the mesh is now version ${version}): its plane is used as it was kept; fit it again for this mesh's plane`);
    }
    try {
      return { plane: planeFromDef(def, features, pf), full, stale, warnings };
    } catch (e) {
      return bad((e as Error).message, "Name another plane.");
    }
  }

  private filenames(engine: SectionEngine, label: string) {
    const base = `${stem(engine.names?.().scan ?? "scan")}-${stem(label)}`;
    return { dxf: `${base}.dxf`, svg: `${base}.svg` };
  }

  private label(d: SectionDefinition): string {
    if (d.kind === "fit") return `section-${d.fit_name ?? d.fit}${d.offset_mm ? `-offset-${d.offset_mm < 0 ? "minus" : ""}${Math.abs(d.offset_mm)}mm` : ""}`;
    if (d.kind === "frame") return `section-${d.axis.replace("-", "")}${d.value_mm}mm${d.axis.startsWith("-") ? "-from-minus" : ""}`;
    return "section";
  }

  private view(r: KeptRecord, version: number | null): KeptSection {
    return { ...r, mesh_changed: version === null || r.mesh_version !== version };
  }

  private find(key: string, id: string): number {
    const i = this.list(key).findIndex((x) => x.id === id);
    if (i < 0) throw new HttpError(404, `No kept section “${id}”`, "Read the list again.");
    return i;
  }

  private file(name: string, lines: MockLine[], title: string, filenames: { dxf: string; svg: string }, version: number, fa: { fitted: boolean; tol: number | null } = { fitted: false, tol: null }): Response {
    if (name !== "section.dxf" && name !== "section.svg") throw new HttpError(404, `No section file “${name}”`, "Available: section.dxf, section.svg.");
    const dxf = name === "section.dxf";
    // with lines and arcs: the fitted file, under its own name (the measured cut in it too)
    const names = fa.fitted ? fittedNames(filenames) : filenames;
    if (fa.fitted) checkCutFit(lines);
    const text = fa.fitted ? (dxf ? dxfFittedText(lines, fa.tol) : svgFittedText(lines, fa.tol, title)) : dxf ? dxfText(lines) : svgText(lines, title);
    return new Response(text, {
      status: 200,
      headers: { "content-type": dxf ? "application/dxf" : "image/svg+xml", "content-disposition": `attachment; filename="${dxf ? names.dxf : names.svg}"`, "X-OHS-Mesh-Version": String(version) },
    });
  }

  /** `POST .../section-row` (the numbers per cut) or `GET .../section-row.dxf` (the row as one DXF, each cut at its
   * offset as Z): the plane moved along its normal at the spacing, by the engine's rule. */
  private row(file: boolean, body: Record<string, unknown>, engine: SectionEngine): Response {
    const def = definitionOf(body);
    const spacing = rowNumber(body.spacing_mm, "spacing_mm") as number;
    if (spacing <= 0) bad("The spacing between the sections must be more than 0 mm.", "Give the spacing in mm, for example 5.");
    const first = rowNumber(body.first_mm, "first_mm"),
      last = rowNumber(body.last_mm, "last_mm");
    if (first !== null && last !== null && last < first) bad(`The last distance (${g(last)} mm) comes before the first (${g(first)} mm), so there is no section between them.`, "Give a last distance at or past the first.");
    const fa = fitAsked(body);
    const { version, mesh } = this.mesh(engine);
    const p = this.plane(def, engine, version);
    const { offsets, lastAsked } = rowOffsets(mesh, p.plane, spacing, first, last);
    const n = p.plane.normal;
    // cut by cut, stopped as soon as the points pass the ceiling (the engine's rule and words)
    const ceiling = fa.fitted ? MOCK_FIT_LIMITS.rowFitted : MOCK_FIT_LIMITS.row;
    const cuts: { off: number; lines: MockLine[] }[] = [];
    let total = 0;
    for (const off of offsets) {
      const lines = cutMesh(mesh, { ...p.plane, point: p.plane.point.map((x, k) => x + off * n[k]) });
      cuts.push({ off, lines });
      total += lines.reduce((t, l) => t + l.points.length, 0);
      if (total > ceiling) {
        if (fa.fitted) bad(`This row has too many points to fit as lines and arcs in one go: more than ${n0(ceiling)} after ${cuts.length} of its ${offsets.length} sections.`, `${ROW_HINT}, or take the row without lines and arcs.`);
        bad(`This row has too many points: more than ${n0(ceiling)} after ${cuts.length} of its ${offsets.length} sections.`, `${ROW_HINT}.`);
      }
    }
    const fits = fa.fitted ? cuts.map((c) => c.lines.map((l) => fitMockLine(l, fa.tol))) : null;
    const names = { dxf: `${stem(engine.names?.().scan ?? "scan")}-${stem(this.label(p.full))}-row-${g(spacing)}mm-from-${mmName(offsets[0])}-to-${mmName(offsets[offsets.length - 1])}mm.dxf` };
    if (file) {
      const out = DXF_HEAD("a row of sections, each at its distance as Z,");
      cuts.forEach((c, k) => {
        if (fits) dxfFitted(fits[k], c.lines, c.off, out);
        for (const l of c.lines) polyline(out, fits ? "CUT" : "MEASURED", l.points, l.closed, c.off);
      });
      out.push("0", "ENDSEC", "0", "EOF");
      const name = fits ? fittedNames(names).dxf : names.dxf;
      return new Response(out.join("\n") + "\n", { status: 200, headers: { "content-type": "application/dxf", "content-disposition": `attachment; filename="${name}"`, "X-OHS-Mesh-Version": String(version) } });
    }
    const answer: SectionRowAnswer = {
      format_version: 1,
      units: "mm",
      plane: p.plane,
      definition: p.full,
      mesh_version: version,
      stale_fit: p.stale,
      warnings: p.warnings,
      spacing_mm: spacing,
      first_mm: offsets[0],
      last_mm: offsets[offsets.length - 1],
      last_mm_asked: Number(lastAsked.toFixed(9)) + 0,
      n_cuts: offsets.length,
      offsets_mm: offsets,
      missing_mm: cuts.filter((c) => !c.lines.length).map((c) => c.off),
      n_points: total,
      cuts: cuts.map((c, k) => ({
        offset_mm: c.off,
        missing: !c.lines.length,
        n_lines: c.lines.length,
        n_closed: c.lines.filter((l) => l.closed).length,
        n_points: c.lines.reduce((t, l) => t + l.points.length, 0),
        length_mm: c.lines.reduce((t, l) => t + lengthOf(l), 0),
        ...(fits ? { counts: countsOf(fits[k]) } : {}),
      })),
      filenames: names,
      ...(fits ? { fitted: { format_version: 1 as const, tolerance_asked_mm: fa.tol, counts: countsOf(fits.flat()), filenames: fittedNames(names) } } : {}),
    };
    return json(200, answer);
  }

  /** `/api/projects/{pid}/scans/{sid}/section[/...]` and `.../sections[/...]`; `rest` is what follows the word. */
  route(method: string, key: string, word: "section" | "sections" | "section-row" | "section-row.dxf", rest: string[], body: Record<string, unknown>, engine: SectionEngine): Response | undefined {
    const is = (m: string, n: number) => method === m && rest.length === n;
    const compact = body.compact === true || body.compact === "true";
    const maxPoints = body.max_points === undefined || body.max_points === null ? null : num(body.max_points, "max_points");
    if (maxPoints !== null && maxPoints < 1) bad("max_points must be at least 1");
    if (word === "section") {
      if (is("POST", 0) || is("GET", 1)) {
        const def = definitionOf(body);
        const { version, mesh } = this.mesh(engine);
        const p = this.plane(def, engine, version);
        const lines = cutMesh(mesh, p.plane);
        const filenames = this.filenames(engine, this.label(p.full));
        const fa = fitAsked(body);
        if (method === "GET") return this.file(rest[0], lines, p.plane.description, filenames, version, fa);
        return json(200, sectionAnswer(lines, p.plane, { version, definition: p.full, stale: p.stale, warnings: p.warnings, compact, maxPoints, filenames, kept: null, fit: fa.fitted ? { tol: fa.tol } : null }));
      }
      return undefined;
    }
    if (word === "section-row" || word === "section-row.dxf") {
      if (word === "section-row" ? !is("POST", 0) : !is("GET", 0)) return undefined;
      return this.row(word === "section-row.dxf", body, engine);
    }
    const list = this.list(key);
    if (is("GET", 0)) {
      const v = engine.version();
      return json(200, { mesh_version: v, sections: list.map((r) => this.view(r, v)) });
    }
    if (is("POST", 0)) {
      const def = definitionOf(body);
      let name: string | null = null;
      if (body.name !== undefined && body.name !== null) {
        name = typeof body.name === "string" ? body.name.trim() : "";
        if (!name || name.length > NAME_MAX) bad(`name must be 1 to ${NAME_MAX} characters`, `Give a name of 1 to ${NAME_MAX} characters.`);
      }
      const { version } = this.mesh(engine);
      const p = this.plane(def, engine, version);
      let top = list.length;
      for (const r of list) {
        const m = /^Section (\d+)$/.exec(r.name);
        if (m) top = Math.max(top, Number(m[1]));
      }
      const rec: KeptRecord = { id: newId(), name: name ?? `Section ${top + 1}`, plane: p.plane, definition: p.full, mesh_version: version, created: nowIso() };
      list.push(rec);
      return json(200, this.view(rec, version));
    }
    const id = rest[0];
    if (id && (is("GET", 1) || is("GET", 2))) {
      const rec = list[this.find(key, id)];
      const { version, mesh } = this.mesh(engine);
      const lines = cutMesh(mesh, rec.plane);
      const view = this.view(rec, version);
      const filenames = this.filenames(engine, `section-${rec.name}`);
      if (rest.length === 2) return this.file(rest[1], lines, rec.plane.description, filenames, version, fitAsked(body));
      const fa = fitAsked(body);
      const warnings = view.mesh_changed ? [`the mesh has changed since this section was kept (it was cut on version ${rec.mesh_version}, the mesh is now version ${version}): this is the cut of the current mesh`] : [];
      return json(200, sectionAnswer(lines, rec.plane, { version, definition: rec.definition, stale: false, warnings, compact, maxPoints, filenames, kept: view, fit: fa.fitted ? { tol: fa.tol } : null }));
    }
    if (id && is("PATCH", 1)) {
      const i = this.find(key, id);
      if (body.name === undefined && !body.recut) bad("give a new name, or recut: true");
      if (body.name !== undefined) {
        const name = typeof body.name === "string" ? body.name.trim() : "";
        if (!name || name.length > NAME_MAX) bad(`name must be 1 to ${NAME_MAX} characters`, `Give a name of 1 to ${NAME_MAX} characters.`);
        list[i] = { ...list[i], name };
      }
      if (body.recut) list[i] = { ...list[i], mesh_version: this.mesh(engine).version };
      return json(200, this.view(list[i], engine.version()));
    }
    if (id && is("DELETE", 1)) {
      list.splice(this.find(key, id), 1);
      return json(204, null);
    }
    return undefined;
  }
}
