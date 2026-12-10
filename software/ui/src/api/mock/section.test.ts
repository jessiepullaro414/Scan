/**
 * Checks for the demo engine's sections (`npm test`; `section.ts`): the simple triangle-plane cut on a known shape
 * (a 10 mm cube cut level and upright: a closed square of the true size and area, counter-clockwise seen from the
 * normal's side; a plane that misses it: nothing), and the routes as the engine answers them: a cut named each way,
 * the compact answer, keep, list, rename, delete, a kept section cut again with "the mesh has changed", the refusals.
 * Plain TypeScript that Node runs as it is (type stripping), no test framework: a failed check throws.
 */
import type { KeptSection, KeptSections, SectionAnswer, SectionLineCompact, SectionRowAnswer } from "../types";
import { planeFromPointNormal, profileOf } from "../../lib/section.ts";
import { fitDrawing } from "../../lib/sectionFit.ts";
import { HttpError } from "./host.ts";
import { cutMesh, fitMockLine, MOCK_FIT_LIMITS, MockSections, type MockLine, type SectionEngine } from "./section.ts";
import { fitState } from "../../lib/sectionFit.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`section.test (mock): ${what}`);
}
const near = (a: ArrayLike<number>, b: ArrayLike<number>, tol = 1e-9) => a.length === b.length && Array.from(a).every((x, i) => Math.abs(x - b[i]) <= tol);

/** A 10 mm cube from (0, 0, 0) to (10, 10, 10), its triangles facing out. */
function cube() {
  const positions = new Float32Array([0, 0, 0, 10, 0, 0, 10, 10, 0, 0, 10, 0, 0, 0, 10, 10, 0, 10, 10, 10, 10, 0, 10, 10]);
  // prettier-ignore
  const indices = new Uint32Array([
    0, 2, 1, 0, 3, 2, // bottom (z = 0, facing -z)
    4, 5, 6, 4, 6, 7, // top
    0, 1, 5, 0, 5, 4, // y = 0
    1, 2, 6, 1, 6, 5, // x = 10
    2, 3, 7, 2, 7, 6, // y = 10
    3, 0, 4, 3, 4, 7, // x = 0
  ]);
  return { positions, indices, sigma: new Float32Array(8).fill(0.05) };
}

// ---------------------------------------------------------------- the cut on a known shape
{
  const m = cube();
  const level = planeFromPointNormal([3, 3, 5], [0, 0, 1], null);
  const lines = cutMesh(m, level);
  check(lines.length === 1 && lines[0].closed, "a level cut through the cube: one closed line");
  const L = lines[0];
  let len = 0,
    area = 0;
  for (let i = 0; i < L.points.length; i++) {
    const [x0, y0] = L.points[i],
      [x1, y1] = L.points[(i + 1) % L.points.length];
    len += Math.hypot(x1 - x0, y1 - y0);
    area += 0.5 * (x0 * y1 - x1 * y0);
  }
  check(Math.abs(len - 40) < 1e-6, "its length is the square's: 40\u202fmm");
  check(Math.abs(area - 100) < 1e-6, "its area 100\u202fmm², positive: counter-clockwise seen from the normal's side");
  const xs = L.points.map((p) => p[0]),
    ys = L.points.map((p) => p[1]);
  check(near([Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], [0, 0, 10, 10], 1e-6), "the square's place in the drawing (x, y)");
  check(L.points3d.every((p) => Math.abs(p[2] - 5) < 1e-6), "the 3D points lie on the plane");
  check(!!L.sigma && L.sigma.every((s) => Math.abs(s - 0.05) < 1e-7), "each point carries the sigma");
  // seen from below: the same square, still counter-clockwise (the drawing is never mirrored)
  const below = cutMesh(m, planeFromPointNormal([3, 3, 5], [0, 0, -1], null))[0];
  let a2 = 0;
  for (let i = 0; i < below.points.length; i++) {
    const [x0, y0] = below.points[i],
      [x1, y1] = below.points[(i + 1) % below.points.length];
    a2 += 0.5 * (x0 * y1 - x1 * y0);
  }
  check(Math.abs(a2 - 100) < 1e-6, "seen from the other side: still +100\u202fmm²");
  // upright, tilted: a closed loop whose length is the cube's outline in that plane
  const up = cutMesh(m, planeFromPointNormal([5, 5, 5], [1, 0, 0], null));
  check(up.length === 1 && up[0].closed && Math.abs(up[0].points.length - 8) <= 4, "an upright cut: one closed loop");
  check(cutMesh(m, planeFromPointNormal([5, 5, 50], [0, 0, 1], null)).length === 0, "a plane that misses the cube: nothing");
}

// ---------------------------------------------------------------- the routes
let version: number | null = null;
const kept = {
  features: [
    {
      id: "f-top",
      name: "Top",
      kind: "plane" as const,
      shape: { kind: "plane" as const, point: [0, 0, 10], normal: [0, 0, 1], rms_mm: 0.01, flatness_mm: 0.02, n: 100, normal_sigma_deg: 0.1, offset_sigma_mm: 0.01 },
      mesh_version: 1,
    },
    { id: "f-pin", name: "Pin", kind: "cylinder" as const, shape: { kind: "cylinder" as const, point: [5, 5, 0], axis: [0, 0, 1], radius_mm: 1, diameter_mm: 2, rms_mm: 0.01, n: 10 }, mesh_version: 1 },
  ],
  frame: null as null | Record<string, unknown>,
};
const engine: SectionEngine = {
  version: () => version,
  mesh: () => (version === null ? null : cube()),
  names: () => ({ part: "Bracket", scan: "Scan 1" }),
  kept: () => kept as unknown as ReturnType<SectionEngine["kept"]>,
};
const sections = new MockSections();
async function call<T>(method: string, word: "section" | "sections" | "section-row" | "section-row.dxf", rest: string[], body: Record<string, unknown> = {}): Promise<{ status: number; data: T }> {
  try {
    const r = sections.route(method, "p/s", word, rest, body, engine);
    if (!r) return { status: 404, data: null as T };
    return { status: r.status, data: r.status === 204 ? (null as T) : r.headers.get("content-type")?.includes("json") ? ((await r.json()) as T) : ((await r.text()) as T) };
  } catch (e) {
    if (e instanceof HttpError) return { status: e.status, data: { detail: e.detail } as T };
    throw e;
  }
}

async function routes(): Promise<void> {
  const body = { kind: "fit", fit: "f-top", offset_mm: -5, compact: true };
  check((await call("POST", "section", [], body)).status === 409, "409 before there is a mesh");
  version = 1;
  const r = await call<SectionAnswer>("POST", "section", [], body);
  check(r.status === 200 && r.data.lines.length === 1, "a kept plane moved 5\u202fmm down cuts the cube");
  const a = r.data;
  const ln = a.lines[0] as SectionLineCompact;
  check(a.compact && ln.points.length === 2 * ln.n_points && ln.closed && Math.abs(a.length_mm - 40) < 1e-6, "the compact answer: flat 2D points, the length");
  check(Math.abs((ln.area_mm2 ?? 0) - 100) < 1e-3 && a.n_closed === 1 && a.n_lines === 1, "the area and the counts");
  check(a.definition.kind === "fit" && a.definition.fit_name === "Top" && a.plane.description === "Section on Top, moved -5\u202fmm along its normal", "the definition and the engine's description");
  check(ln.stretches.length === 1 && ln.stretches[0][2] === false, "all measured (the demo has no filled faces)");
  check(a.filenames.dxf.endsWith(".dxf") && a.filenames.dxf.includes("Scan_1"), "the download names from the scan");
  check(!a.stale_fit && a.warnings.length === 0 && a.kept === null, "nothing to warn about");
  const pts = await call<SectionAnswer>("POST", "section", [], { kind: "points", points: [[0, 0, 5], [1, 0, 5], [0, 1, 5]] });
  check(pts.status === 200 && Math.abs(pts.data.length_mm - 40) < 1e-6, "three points");
  check((await call("POST", "section", [], { kind: "points", points: [[0, 0, 5], [1, 0, 5], [2, 0, 5]] })).status === 422, "three points on a line: 422");
  check((await call("POST", "section", [], { kind: "point_normal", point: [0, 0, 5], normal: [0, 0, 0] })).status === 422, "a zero normal: 422");
  check((await call("POST", "section", [], { kind: "frame", axis: "Z", value_mm: 1 })).status === 422, "no frame: 422");
  check((await call("POST", "section", [], { kind: "fit", fit: "f-pin" })).status === 422, "a cylinder is no plane: 422");
  check((await call("POST", "section", [], { kind: "fit", fit: "f-nope" })).status === 404, "an unknown fit: 404");
  // a fit made on an earlier mesh: its plane is used, and said so
  version = 2;
  const stale = await call<SectionAnswer>("POST", "section", [], body);
  check(stale.status === 200 && stale.data.stale_fit && stale.data.warnings.length === 1, "a stale fit's plane is used and flagged");
  // the files (a query's strings, as the mock server hands them over)
  const dxf = await call<string>("GET", "section", ["section.dxf"], { kind: "point_normal", point: "0,0,5", normal: "0,0,1" });
  check(dxf.status === 200 && dxf.data.includes("demo"), "a DXF from the demo");

  // kept sections
  const k = await call<KeptSection>("POST", "sections", [], { kind: "fit", fit: "f-top", offset_mm: -5, name: "Middle" });
  check(k.status === 200 && k.data.id.startsWith("s-") && k.data.name === "Middle" && k.data.mesh_version === 2 && !k.data.mesh_changed, "kept");
  const k2 = await call<KeptSection>("POST", "sections", [], { kind: "point_normal", point: [5, 5, 5], normal: [1, 0, 0] });
  check(k2.data.name === "Section 2", "a default name");
  const list = await call<KeptSections>("GET", "sections", []);
  check(list.data.sections.length === 2 && list.data.mesh_version === 2, "listed");
  const open = await call<SectionAnswer>("GET", "sections", [k.data.id], { compact: "true" });
  check(open.status === 200 && open.data.kept?.id === k.data.id && Math.abs(open.data.length_mm - 40) < 1e-6 && open.data.warnings.length === 0, "opened: cut again");
  version = 3;
  const changed = await call<SectionAnswer>("GET", "sections", [k.data.id]);
  check(changed.data.kept?.mesh_changed === true && changed.data.warnings.length === 1, "after an edit: the mesh has changed, said so");
  const marked = await call<KeptSection>("PATCH", "sections", [k.data.id], { recut: true });
  check(marked.data.mesh_version === 3 && !marked.data.mesh_changed, "marked as cut on the current mesh");
  const renamed = await call<KeptSection>("PATCH", "sections", [k.data.id], { name: "Waist" });
  check(renamed.data.name === "Waist", "renamed");
  check((await call("PATCH", "sections", [k.data.id], { name: " " })).status === 422, "an empty name: 422");
  check((await call("DELETE", "sections", [k.data.id])).status === 204, "deleted");
  check((await call("DELETE", "sections", [k.data.id])).status === 404, "twice: 404");
  check((await call("GET", "sections", ["s-nope"])).status === 404, "an unknown section: 404");
  check((await call<KeptSections>("GET", "sections", [])).data.sections.length === 1, "one left");
}

// ---------------------------------------------------------------- lines, arcs and circles (FEATURE_PLAN X2), the demo's own
/** A MockLine from 2D points. */
const ml = (points: [number, number][], closed: boolean, sigma: number | null = 0.03): MockLine => ({ points, points3d: points.map(([x, y]) => [x, y, 0]), closed, sigma: sigma === null ? null : points.map(() => sigma), faces: [] });
/** Every point of the line belongs to exactly one piece. */
function partition(f: ReturnType<typeof fitMockLine>, n: number): boolean {
  const own = f.pieces.flatMap((p) => p.own);
  return own.length === n && new Set(own).size === n;
}
const arcPts = (c: [number, number], r: number, a0: number, a1: number, k: number): [number, number][] =>
  Array.from({ length: k }, (_, i) => {
    const a = ((a0 + ((a1 - a0) * i) / (k - 1)) * Math.PI) / 180;
    return [c[0] + r * Math.cos(a), c[1] + r * Math.sin(a)] as [number, number];
  });
{
  // the cube cut level: a 10 mm square, 4 points: four lines of 10 mm that meet at the corners
  const sq = cutMesh(cube(), planeFromPointNormal([3, 3, 5], [0, 0, 1], null))[0];
  const f = fitMockLine(sq, null);
  check(f.pieces.length === 4 && f.pieces.every((p) => p.kind === "line" && Math.abs((p.length_mm ?? 0) - 10) < 1e-6), "a square: four lines of 10 mm");
  check(f.pieces.every((p, k) => near(p.end, f.pieces[(k + 1) % 4].start, 1e-9)), "they meet end to end");
  check(partition(f, sq.points.length), "every point in exactly one piece");
  check(f.tolerance_source === "sigma" && Math.abs(f.tolerance_mm - 0.25) < 1e-6 && f.tolerance_text.startsWith("0.25 mm: 5 x the median sigma (0.05 mm)"), "the tolerance from the scan's sigma, said in words");
  // a finely divided square (sides of 40 points): still four lines, a corner never split
  const fine: [number, number][] = [];
  for (const [a, b] of [[[0, 0], [20, 0]], [[20, 0], [20, 20]], [[20, 20], [0, 20]], [[0, 20], [0, 0]]] as [number, number][][])
    for (let i = 0; i < 40; i++) fine.push([a[0] + ((b[0] - a[0]) * i) / 40, a[1] + ((b[1] - a[1]) * i) / 40]);
  const ff = fitMockLine(ml(fine.slice(17).concat(fine.slice(0, 17)), true), null);
  check(ff.pieces.length === 4 && ff.pieces.every((p) => p.kind === "line" && Math.abs((p.length_mm ?? 0) - 20) < 1e-9) && partition(ff, 160), "a fine square from mid-side: four lines of 20 mm");
  // a circle
  const circ = ml(arcPts([3, -2], 7.5, 0, 355, 72), true);
  const fc = fitMockLine(circ, null);
  check(fc.pieces.length === 1 && fc.pieces[0].kind === "circle" && Math.abs((fc.pieces[0].radius_mm ?? 0) - 7.5) < 1e-6 && near(fc.pieces[0].center ?? [], [3, -2], 1e-6), "a circle: one circle of the true radius");
  // a slot: two lines and two half circles
  const slot: [number, number][] = [
    ...Array.from({ length: 20 }, (_, i) => [i, -3] as [number, number]),
    ...arcPts([20, 0], 3, -90, 90, 30).slice(0, -1),
    ...Array.from({ length: 20 }, (_, i) => [20 - i, 3] as [number, number]),
    ...arcPts([0, 0], 3, 90, 270, 30).slice(0, -1),
  ];
  const fs = fitMockLine(ml(slot, true), null);
  const kinds = fs.pieces.map((p) => p.kind).sort();
  check(JSON.stringify(kinds) === JSON.stringify(["arc", "arc", "line", "line"]), `a slot: two lines and two arcs (got ${kinds.join(", ")})`);
  check(fs.pieces.filter((p) => p.kind === "arc").every((p) => Math.abs((p.radius_mm ?? 0) - 3) < 1e-6 && Math.abs((p.span_deg ?? 0) - 180) < 8 && p.ccw === true && !p.radius_uncertain), "each arc: R 3, about half a circle, counter-clockwise, radius trusted");
  check(partition(fs, slot.length), "the slot's points each in one piece");
  // a short arc: its radius is uncertain, with a note
  const short = fitMockLine(ml(arcPts([0, 0], 20, 60, 90, 12), false), null);
  const sa = short.pieces.find((p) => p.kind === "arc");
  check(!!sa && sa.radius_uncertain === true && /spans only 30 degrees/.test(sa.note ?? "") && sa.ccw === true, "a 30 degree arc: radius uncertain, said");
  const cwArc = fitMockLine(ml(arcPts([0, 0], 20, 90, 0, 40), false), null).pieces[0];
  check(cwArc.kind === "arc" && cwArc.ccw === false && !cwArc.radius_uncertain, "an arc run clockwise");
  // a free-form wiggle at a fine tolerance: kept as measured, nothing removed
  const wig: [number, number][] = Array.from({ length: 9 }, (_, i) => [i * 0.5, i % 2 ? 0.4 : 0]);
  const fw = fitMockLine(ml(wig, false), 0.01);
  check(fw.pieces.every((p) => p.kind === "measured") && partition(fw, 9) && fw.tolerance_source === "given", "a zigzag finer than the tolerance: kept as measured, every point");
  // a thin wall: two faces 0.5 mm apart stay two lines 0.5 mm apart
  const wall = fitMockLine(ml([[0, 0], [5, 0], [10, 0], [10, 0.5], [5, 0.5], [0, 0.5]], true, 0.01), null);
  const flat = wall.pieces.filter((p) => p.kind === "line" && Math.abs(p.start[1] - p.end[1]) < 1e-9).map((p) => p.start[1]).sort();
  check(flat.length === 2 && Math.abs(flat[1] - flat[0] - 0.5) < 1e-9, "a 0.5 mm wall: two lines 0.5 mm apart");
  check(fitMockLine(ml([[0, 0], [1, 1]], false), null).pieces[0].kind === "measured", "a line of two points: kept as measured");
  check(fitMockLine(ml(slot, true, null), null).tolerance_source === "default", "no sigma: the default tolerance");
}

async function fitted(): Promise<void> {
  version = 5;
  const body = { kind: "fit", fit: "f-top", offset_mm: -5, compact: true };
  const plain = await call<SectionAnswer>("POST", "section", [], body);
  check(!("fitted" in plain.data), "without lines and arcs the answer has no fit (today's answer)");
  const r = await call<SectionAnswer>("POST", "section", [], { ...body, fitted: true });
  const fit = r.data.fitted;
  check(r.status === 200 && !!fit && fit.tolerance_asked_mm === null && fit.lines.length === r.data.lines.length && fit.n_lines === r.data.n_lines, "fitted: one fitted line per line sent");
  check(!!fit && fit.counts.line === 4 && fit.counts.arc === 0 && fit.counts.measured === 0, "the cube's square: 4 lines");
  check(!!fit && fit.filenames.dxf.endsWith("-fitted.dxf") && fit.filenames.svg.endsWith("-fitted.svg"), "the fitted files' own names");
  check(!!fit && fit.lines[0].pieces.every((p) => !("own" in p) && !("points" in p)), "the compact answer sends no points for the pieces");
  // the pieces, drawn as the viewer draws them from the compact answer, meet end to end
  if (fit) {
    const drawn = fitDrawing(fit, profileOf(r.data));
    check(drawn.every((d, k) => near(d.pts.slice(-2), drawn[(k + 1) % drawn.length].pts.slice(0, 2), 1e-3)), "drawn from the compact answer, the pieces meet");
  }
  const given = await call<SectionAnswer>("POST", "section", [], { ...body, fitted: true, tolerance_mm: 0.2 });
  check(given.data.fitted?.tolerance_asked_mm === 0.2 && given.data.fitted.lines[0].tolerance_source === "given", "a tolerance given is used and named");
  const full = await call<SectionAnswer>("POST", "section", [], { kind: "fit", fit: "f-top", offset_mm: -5, fitted: true });
  check(full.data.fitted?.lines[0].pieces.length === 4, "the full answer has the fit too");
  check((await call("POST", "section", [], { ...body, fitted: true, tolerance_mm: 0 })).status === 422, "a tolerance of 0: 422");
  const lone = await call<{ detail: string }>("POST", "section", [], { ...body, tolerance_mm: 0.2 });
  check(lone.status === 422 && lone.data.detail === "A tolerance for lines and arcs was given, but lines and arcs were not asked for.", "a tolerance without lines and arcs: 422, in words");
  // the files
  const q = { kind: "fit", fit: "f-top", offset_mm: "-5" };
  const dxfPlain = await call<string>("GET", "section", ["section.dxf"], q);
  check(!dxfPlain.data.includes("FITTED") && !dxfPlain.data.includes("CUT"), "the plain DXF: no fit");
  const dxf = await call<string>("GET", "section", ["section.dxf"], { ...q, fitted: "true" });
  check(dxf.status === 200 && (dxf.data.match(/\nLINE\n8\nFITTED/g) ?? []).length === 4 && dxf.data.includes("\nCUT\n"), "the fitted DXF: four LINEs on FITTED, the cut on CUT");
  const svg = sections.route("GET", "p/s", "section", ["section.svg"], { ...q, fitted: "1", tolerance_mm: "0.2" }, engine)!;
  check(/-fitted\.svg"$/.test(svg.headers.get("content-disposition") ?? "") && (await svg.text()).includes("<line"), "the fitted SVG, under its own name");
  // a kept section, opened with lines and arcs
  const k = await call<KeptSection>("POST", "sections", [], { kind: "fit", fit: "f-top", offset_mm: -5 });
  const open = await call<SectionAnswer>("GET", "sections", [k.data.id], { compact: "true", fitted: "true" });
  check(open.data.fitted?.counts.line === 4 && open.data.kept?.id === k.data.id, "a kept section opened with lines and arcs");
  const kdxf = await call<string>("GET", "sections", [k.data.id, "section.dxf"], { fitted: "true" });
  check(kdxf.data.includes("FITTED"), "a kept section's fitted DXF");
}

async function row(): Promise<void> {
  version = 6;
  // the kept plane "Top" is z = 10 with its normal up: the cube lies from -10 to 0 along it
  const r = await call<SectionRowAnswer>("POST", "section-row", [], { kind: "fit", fit: "f-top", spacing_mm: 5, first_mm: -15, last_mm: 5 });
  check(r.status === 200 && r.data.n_cuts === 5 && JSON.stringify(r.data.offsets_mm) === JSON.stringify([-15, -10, -5, 0, 5]), "a row from -15 to 5 every 5 mm: 5 cuts");
  check(r.data.missing_mm.includes(-15) && r.data.missing_mm.includes(5) && !r.data.missing_mm.includes(-5), "the planes off the part are listed as missing");
  const mid = r.data.cuts.find((c) => c.offset_mm === -5);
  check(!!mid && !mid.missing && mid.n_lines === 1 && Math.abs(mid.length_mm - 40) < 1e-6 && mid.counts === undefined && !r.data.fitted, "the middle cut: the square, no fit unless asked");
  check(r.data.n_points === r.data.cuts.reduce((s, c) => s + c.n_points, 0) && r.data.filenames.dxf.endsWith("-row-5mm-from-minus15-to-5mm.dxf"), "the points in all, the file's name");
  const whole = await call<SectionRowAnswer>("POST", "section-row", [], { kind: "fit", fit: "f-top", spacing_mm: 2 });
  check(whole.status === 200 && whole.data.first_mm === -10 && whole.data.last_mm === 0 && whole.data.n_cuts === 6, "the whole part: -10 to 0 every 2 mm");
  const fr = await call<SectionRowAnswer>("POST", "section-row", [], { kind: "fit", fit: "f-top", spacing_mm: 5, first_mm: -15, last_mm: 5, fitted: true });
  check(fr.data.fitted?.counts.line === 4 && fr.data.cuts.find((c) => c.offset_mm === -5)?.counts?.line === 4 && fr.data.fitted.filenames.dxf.endsWith("-fitted.dxf"), "fitted: the counts, per cut and in all");
  check((await call("POST", "section-row", [], { kind: "fit", fit: "f-top", spacing_mm: 0 })).status === 422, "a spacing of 0: 422");
  const back = await call<{ detail: string }>("POST", "section-row", [], { kind: "fit", fit: "f-top", spacing_mm: 1, first_mm: 5, last_mm: -5 });
  check(back.status === 422 && back.data.detail.startsWith("The last distance (-5 mm) comes before the first (5 mm)"), "backwards: 422, in words");
  check((await call("POST", "section-row", [], { kind: "fit", fit: "f-top", spacing_mm: 0.001 })).status === 422, "too many cuts: 422");
  check((await call("POST", "section-row", [], { kind: "fit", fit: "f-top" })).status === 422, "no spacing: 422");
  // the DXF: each cut at its distance as Z
  const dxf = await call<string>("GET", "section-row.dxf", [], { kind: "fit", fit: "f-top", spacing_mm: "5", first_mm: "-15", last_mm: "5" });
  check(dxf.status === 200 && dxf.data.includes("\n30\n-5\n") && dxf.data.includes("MEASURED"), "the row's DXF: the cut at Z = -5");
  const fdxf = sections.route("GET", "p/s", "section-row.dxf", [], { kind: "fit", fit: "f-top", spacing_mm: "5", first_mm: "-15", last_mm: "5", fitted: "true" }, engine)!;
  const ft = await fdxf.text();
  check(/-fitted\.dxf"$/.test(fdxf.headers.get("content-disposition") ?? "") && ft.includes("FITTED") && ft.includes("\nCUT\n"), "the fitted row's DXF");
  check((await call("GET", "section-row", [], {})).status === 404 && (await call("POST", "section-row.dxf", [], {})).status === 404, "only POST for the row, GET for its file");
}

async function ceilings(): Promise<void> {
  // the engine's ceilings, lowered here so the cube's small cuts pass them: the engine's sentences, word for word
  const saved = { ...MOCK_FIT_LIMITS };
  try {
    MOCK_FIT_LIMITS.cut = 3;
    const body = { kind: "fit", fit: "f-top", offset_mm: -5, compact: true };
    const r = await call<{ detail: string }>("POST", "section", [], { ...body, fitted: true });
    check(r.status === 422 && r.data.detail === "This cut has too many points (8) to fit as lines and arcs: at most 3. A cut this big usually means the plane lies in a rough flat face and cuts its noise into many small loops.", "a fitted cut over the ceiling: 422, the engine's words");
    check((await call("POST", "section", [], body)).status === 200, "the plain cut is not limited");
    check((await call("GET", "section", ["section.dxf"], { kind: "fit", fit: "f-top", offset_mm: "-5", fitted: "true" })).status === 422, "nor are its fitted files given");
    // what the tool shows of it: on, the refusal only (no endless "Fitting"); switched off, the plain cut alone
    const plainCut = (await call<SectionAnswer>("POST", "section", [], body)).data;
    const on = fitState({ lines: true, tolerance: null, answer: plainCut, error: r.data.detail, errorFromFit: true });
    check(on.error === r.data.detail && !on.fitting && on.answer === plainCut, "on: the refusal, the plain cut drawn, not fitting");
    const off = fitState({ lines: false, tolerance: null, answer: plainCut, error: r.data.detail, errorFromFit: true });
    check(off.error === null && off.answer === plainCut, "off: the refusal cleared");
    MOCK_FIT_LIMITS.rowFitted = 5;
    const row = { kind: "fit", fit: "f-top", spacing_mm: 5, first_mm: -15, last_mm: 5 };
    const fr = await call<{ detail: string; hint: string }>("POST", "section-row", [], { ...row, fitted: true });
    check(fr.status === 422 && fr.data.detail === "This row has too many points to fit as lines and arcs in one go: more than 5 after 3 of its 5 sections.", `a fitted row over its ceiling (${fr.data.detail})`);
    check((await call("POST", "section-row", [], row)).status === 200, "the plain row has its own, higher ceiling");
    MOCK_FIT_LIMITS.row = 5;
    const pr = await call<{ detail: string }>("POST", "section-row", [], row);
    check(pr.status === 422 && pr.data.detail === "This row has too many points: more than 5 after 3 of its 5 sections.", "a plain row over its ceiling");
  } finally {
    Object.assign(MOCK_FIT_LIMITS, saved);
  }
  const hint = sections.route("POST", "p/s", "section", [], { kind: "fit", fit: "f-top", offset_mm: -5, fitted: true }, engine);
  check(hint?.status === 200, "the ceilings back as they were");
}

await routes();
await fitted();
await row();
await ceilings();
console.log(`section.test (mock): ${checks} checks passed`);
