/**
 * The demo engine's stress check and lighter parts (APP_API.md "Stress check and lighter parts", FEATURE_PLAN X5b), like
 * the engine's `ohs/server/stress.py`: the table of materials (always answered), and, only with the setting
 * `process.stress_check` on (else 409 in the engine's words), the face a picked point grows to, the check as a job
 * ("stress_check") with its progress and Cancel, its answer and its per-vertex maps (float32, with the mesh version in
 * `X-OHS-Mesh-Version`, 409 once the mesh changed), the faces held and pushed (a byte per face), and "Make it lighter"
 * as a second job ("stress_lighten") with its answer and an STL file. The refusals and sentences are the engine's.
 *
 * **The stress is made up**, not solved: a smooth field that is largest at the held faces and fades away from them
 * (its size from the force, the held area and the lever arm to the pushed faces), a little bearing stress under the
 * pushed faces, and a movement that grows with the distance from the holds. The face a point grows to is the engine's
 * rule (connected faces whose normals stay within 15° of the clicked one's for a flat face, within 8° of their
 * neighbour's for a curved one, within a radius when given). The demo also checks a mesh that is not closed (the
 * engine refuses it) and says so in a warning; its lighter part's numbers come from the same made-up field, and its
 * STL is the outside alone, without the lattice. Each answer says it comes from the demo.
 */
import type { Job, LightAnswer, LightSummary, StressMaterial, StressSummary } from "../types";
import { HttpError, json, type WorkJobSpec, type WorkStep } from "./host.ts";

type Vec3 = [number, number, number];
export type StressMesh = { positions: ArrayLike<number>; indices: ArrayLike<number> };

/** What the stress check needs of the demo engine. */
export type StressEngine = {
  /** The setting "Stress check and lighter parts" is on. */
  on: () => boolean;
  /** The current mesh's version, null before there is a mesh. */
  version: () => number | null;
  mesh: () => StressMesh | null;
  /** The scan's name, for the STL's file name. */
  names?: () => { part: string; scan: string };
  startWorkJob: (kind: string, spec: WorkJobSpec) => Job;
  pid: string;
  sid: string;
};

/** The engine's table (`ohs/fea/materials.py`). */
export const MOCK_MATERIALS: StressMaterial[] = [
  { key: "pla", name: "PLA (printed)", process: "plastic", E_mpa: 3500, poisson: 0.36, yield_mpa: 50, density_g_cm3: 1.24, note: "Along the layers. Across them often half as strong." },
  { key: "petg", name: "PETG (printed)", process: "plastic", E_mpa: 2100, poisson: 0.38, yield_mpa: 45, density_g_cm3: 1.27, note: "Along the layers. Across them often half as strong." },
  { key: "abs", name: "ABS (printed)", process: "plastic", E_mpa: 2200, poisson: 0.35, yield_mpa: 38, density_g_cm3: 1.04, note: "Along the layers. Across them often half as strong." },
  { key: "pa12", name: "Nylon 12 (SLS or MJF)", process: "plastic", E_mpa: 1700, poisson: 0.39, yield_mpa: 48, density_g_cm3: 1.01, note: "Powder-bed nylon is nearly as strong in every direction." },
  { key: "alsi10mg", name: "AlSi10Mg (laser powder bed)", process: "metal", E_mpa: 70000, poisson: 0.33, yield_mpa: 230, density_g_cm3: 2.67, note: "As built, before heat treatment." },
  { key: "316l", name: "Stainless steel 316L (laser powder bed)", process: "metal", E_mpa: 193000, poisson: 0.3, yield_mpa: 470, density_g_cm3: 7.99, note: "As built, before heat treatment." },
  { key: "ti64", name: "Ti-6Al-4V (laser powder bed)", process: "metal", E_mpa: 114000, poisson: 0.34, yield_mpa: 950, density_g_cm3: 4.43, note: "As built, before heat treatment." },
];

export const SAFETY_CAP = 1000;
const MAX_PICKS = 16;
const MAX_FORCE_N = 1e7;
const MAX_CUBES_ASKED = 400_000;
const DEFAULT_CUBES = 60_000;
const GYROID_AREA = 3.0919;
const MIN_WALL_MM = { plastic: 0.8, metal: 0.3 } as const;
const OFF: [string, string] = ["The stress check is off in the settings.", 'Turn on "Stress check and lighter parts" in Settings to use it.'];
export const ESTIMATE =
  "An estimate: linear elastic, small deflections, resolved to the cube pitch. The stress right at the edge of a held face reads high in any such model; look a little away from it.";
const LIGHT_ESTIMATE = "The lattice's stiffness and strength are estimates (Gibson-Ashby scaling, on the stress check's cubes). Test a printed part before trusting it with a load that matters.";
const PLASTIC = "Printed plastic is weaker across its layers: where the load pulls the layers apart, count on about half the strength.";
const DEMO_FIELD = "The demo engine draws a made-up stress field, not a calculation: the engine solves the part itself.";
const DEMO_STL = "The demo engine writes the outside alone, without the lattice: the engine writes the cavities too.";

// ---------------------------------------------------------------- the engine's checks of a body
/** Python's `{:g}`: "0", "50", "0.4999", "1e+07". */
export function pyG(x: number): string {
  if (x === 0) return "0";
  const e = Math.floor(Math.log10(Math.abs(x)));
  if (e < -4 || e >= 6) {
    const [m, ex] = x.toExponential(5).split("e");
    const mm = m.replace(/\.?0+$/, "");
    const n = Number(ex);
    return `${mm}e${n < 0 ? "-" : "+"}${String(Math.abs(n)).padStart(2, "0")}`;
  }
  return String(Number(x.toPrecision(6)));
}
const bad = (detail: string, hint: string): never => {
  throw new HttpError(422, detail, hint);
};
function vec(x: unknown, what: string): Vec3 {
  if (!Array.isArray(x) || x.length !== 3 || !x.every((v) => typeof v === "number" && Number.isFinite(v))) bad(`The ${what} must be three numbers.`, "Pick it on the part again.");
  return [Number((x as number[])[0]), Number((x as number[])[1]), Number((x as number[])[2])];
}
function num(x: unknown, what: string, lo = 0, hi = Infinity, required = true): number | null {
  if ((x === null || x === undefined) && !required) return null;
  if (typeof x !== "number" || !Number.isFinite(x)) return bad(`The ${what} must be a number.`, `Give the ${what} as a number.`);
  if (!(lo < x && x <= hi)) bad(`The ${what} must be above ${pyG(lo)}` + (Number.isFinite(hi) ? ` and at most ${pyG(hi)}.` : "."), `Change the ${what}.`);
  return x;
}
type Pick = { point: Vec3; kind: "flat" | "smooth"; radius_mm: number | null };
function pick(d: unknown, what: string): Pick {
  if (!d || typeof d !== "object" || Array.isArray(d)) bad(`A ${what} must name a point on the part.`, "Pick the face again.");
  const o = d as Record<string, unknown>;
  const kind = o.kind ?? "flat";
  if (kind !== "flat" && kind !== "smooth") bad(`A ${what}'s face is 'flat' or 'smooth'.`, "Choose one of the two.");
  return { point: vec(o.point, "point"), kind: kind as "flat" | "smooth", radius_mm: num(o.radius_mm, "radius", 0, Infinity, false) };
}

// ---------------------------------------------------------------- the mesh: faces, normals, neighbours
type Topo = { nV: number; nF: number; N: Float32Array; A: Float32Array; C: Float32Array; start: Int32Array; nb: Int32Array; open: number; nonManifold: number; volume: number; area: number };

export function topology(m: StressMesh): Topo {
  const P = m.positions,
    I = m.indices;
  const nV = Math.floor(P.length / 3),
    nF = Math.floor(I.length / 3);
  const N = new Float32Array(nF * 3),
    A = new Float32Array(nF),
    C = new Float32Array(nF * 3);
  let volume = 0,
    area = 0;
  for (let f = 0; f < nF; f++) {
    const a = I[3 * f] * 3,
      b = I[3 * f + 1] * 3,
      c = I[3 * f + 2] * 3;
    const ux = P[b] - P[a],
      uy = P[b + 1] - P[a + 1],
      uz = P[b + 2] - P[a + 2];
    const vx = P[c] - P[a],
      vy = P[c + 1] - P[a + 1],
      vz = P[c + 2] - P[a + 2];
    const cx = uy * vz - uz * vy,
      cy = uz * vx - ux * vz,
      cz = ux * vy - uy * vx;
    const l = Math.hypot(cx, cy, cz);
    A[f] = l / 2;
    area += l / 2;
    if (l > 0) N.set([cx / l, cy / l, cz / l], 3 * f);
    for (let k = 0; k < 3; k++) C[3 * f + k] = (P[a + k] + P[b + k] + P[c + k]) / 3;
    volume += (P[a] * (P[b + 1] * P[c + 2] - P[b + 2] * P[c + 1]) - P[a + 1] * (P[b] * P[c + 2] - P[b + 2] * P[c]) + P[a + 2] * (P[b] * P[c + 1] - P[b + 1] * P[c])) / 6;
  }
  // faces sharing an edge
  const first = new Map<number, number>();
  const count = new Map<number, number>();
  const pa: number[] = [],
    pb: number[] = [];
  for (let f = 0; f < nF; f++)
    for (let k = 0; k < 3; k++) {
      const u = I[3 * f + k],
        v = I[3 * f + ((k + 1) % 3)];
      const key = u < v ? u * nV + v : v * nV + u;
      const g = first.get(key);
      count.set(key, (count.get(key) ?? 0) + 1);
      if (g === undefined) first.set(key, f);
      else {
        pa.push(f, g);
        pb.push(g, f);
      }
    }
  let open = 0,
    nonManifold = 0;
  for (const n of count.values()) {
    if (n === 1) open++;
    else if (n > 2) nonManifold++;
  }
  const start = new Int32Array(nF + 1);
  for (const f of pa) start[f + 1]++;
  for (let f = 0; f < nF; f++) start[f + 1] += start[f];
  const fill = start.slice(0, nF);
  const nb = new Int32Array(pa.length);
  for (let i = 0; i < pa.length; i++) nb[fill[pa[i]]++] = pb[i];
  return { nV, nF, N, A, C, start, nb, open, nonManifold, volume: Math.abs(volume), area };
}

/** The engine's `grow_face`: the face of the part the point lies on (module docstring), as a byte per face. */
export function growFace(t: Topo, point: Vec3, kind: "flat" | "smooth", radius: number | null): Uint8Array {
  let seed = 0,
    best = Infinity;
  for (let f = 0; f < t.nF; f++) {
    const d = (t.C[3 * f] - point[0]) ** 2 + (t.C[3 * f + 1] - point[1]) ** 2 + (t.C[3 * f + 2] - point[2]) ** 2;
    if (d < best) {
      best = d;
      seed = f;
    }
  }
  const cosLim = Math.cos(((kind === "flat" ? 15 : 8) * Math.PI) / 180);
  const out = new Uint8Array(t.nF);
  const inside = (f: number) => radius === null || Math.hypot(t.C[3 * f] - point[0], t.C[3 * f + 1] - point[1], t.C[3 * f + 2] - point[2]) <= radius;
  out[seed] = 1;
  const queue = [seed];
  const n0 = [t.N[3 * seed], t.N[3 * seed + 1], t.N[3 * seed + 2]];
  for (let qi = 0; qi < queue.length; qi++) {
    const f = queue[qi];
    const ref = kind === "flat" ? n0 : [t.N[3 * f], t.N[3 * f + 1], t.N[3 * f + 2]];
    for (let j = t.start[f]; j < t.start[f + 1]; j++) {
      const g = t.nb[j];
      if (out[g] || !inside(g)) continue;
      if (t.N[3 * g] * ref[0] + t.N[3 * g + 1] * ref[1] + t.N[3 * g + 2] * ref[2] >= cosLim) {
        out[g] = 1;
        queue.push(g);
      }
    }
  }
  return out;
}

function faceList(mask: Uint8Array): number[] {
  const out: number[] = [];
  for (let f = 0; f < mask.length; f++) if (mask[f]) out.push(f);
  return out;
}

/** A binary STL of the mesh (mm), its header saying it comes from the demo. */
function stl(m: StressMesh): ArrayBuffer {
  const P = m.positions,
    I = m.indices;
  const F = Math.floor(I.length / 3);
  const buf = new ArrayBuffer(84 + F * 50);
  const dv = new DataView(buf);
  new Uint8Array(buf, 0, 80).set(new TextEncoder().encode("OpenHandScan demo: lighter part, the outside alone, mm").slice(0, 80));
  dv.setUint32(80, F, true);
  let o = 84;
  for (let f = 0; f < F; f++) {
    const a = I[3 * f] * 3,
      b = I[3 * f + 1] * 3,
      c = I[3 * f + 2] * 3;
    const ux = P[b] - P[a],
      uy = P[b + 1] - P[a + 1],
      uz = P[b + 2] - P[a + 2];
    const vx = P[c] - P[a],
      vy = P[c + 1] - P[a + 1],
      vz = P[c + 2] - P[a + 2];
    const n = [uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx];
    const l = Math.hypot(n[0], n[1], n[2]) || 1;
    for (const v of [n[0] / l, n[1] / l, n[2] / l, P[a], P[a + 1], P[a + 2], P[b], P[b + 1], P[b + 2], P[c], P[c + 1], P[c + 2]]) {
      dv.setFloat32(o, v, true);
      o += 4;
    }
    o += 2;
  }
  return buf;
}

const r4 = (x: number) => Math.round(x * 1e4) / 1e4;
const stem = (s: string) => s.replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[._-]+|[._-]+$/g, "").slice(0, 80) || "scan";

type Check = {
  version: number;
  material: StressMaterial;
  vm: Float32Array;
  sf: Float32Array;
  disp: Float32Array;
  /** Distance of each vertex from the held faces (mm). */
  dHeld: Float32Array;
  faces: Uint8Array;
  summary: StressSummary;
  request: { material: StressMaterial; holds: unknown[]; loads: unknown[]; max_cubes: number | null };
};
type Light = LightAnswer & { stl: ArrayBuffer };

export class MockStress {
  private checks = new Map<string, Check>();
  private light = new Map<string, Light>();
  private topos = new WeakMap<object, Topo>();

  materials() {
    return { materials: MOCK_MATERIALS.map((m) => ({ ...m })) };
  }

  /** Forget everything (a scan moved to the trash, a test). */
  clear(key: string): void {
    this.checks.delete(key);
    this.light.delete(key);
  }

  private topo(m: StressMesh): Topo {
    const k = m.indices as unknown as object;
    let t = this.topos.get(k);
    if (!t) {
      t = topology(m);
      this.topos.set(k, t);
    }
    return t;
  }

  private mesh(e: StressEngine): { v: number; m: StressMesh } {
    const v = e.version(),
      m = e.mesh();
    if (v === null || !m) throw new HttpError(409, "This scan has no mesh yet.", "Press Make mesh first (or run “Follow the camera”).");
    return { v, m };
  }

  private check(key: string, e: StressEngine, fresh = true): Check {
    const c = this.checks.get(key);
    if (!c) throw new HttpError(404, "This scan has no stress check yet.", "Run the stress check first.");
    if (fresh && e.version() !== c.version) throw new HttpError(409, "The mesh has changed since the stress check.", "Run the stress check again.");
    return c;
  }

  /** `seg`: the path after `.../stress` (empty, "face", "von_mises.bin", "lighten", …). */
  route(method: string, key: string, seg: string[], body: Record<string, unknown>, e: StressEngine): Response | undefined {
    const [a] = seg;
    const is = (m: string, n: number) => method === m && seg.length === n;
    if (!(is("GET", 0) || is("POST", 0) || (a && seg.length === 1))) return undefined;
    if (!e.on()) throw new HttpError(409, ...OFF);
    if (is("POST", 0)) return json(200, this.start(key, body, e));
    if (is("GET", 0)) {
      const c = this.check(key, e, false);
      return json(200, { version: c.version, stale: e.version() !== c.version, summary: c.summary, request: c.request });
    }
    if (a === "face" && is("POST", 1)) return json(200, this.face(body, e));
    if (a === "lighten" && is("POST", 1)) return json(200, this.lighten(key, body, e));
    if (a === "lighter" && is("GET", 1)) {
      const l = this.light.get(key);
      if (!l) throw new HttpError(404, "This scan has no lighter part yet.", 'Run "Make it lighter" first.');
      const { stl: _s, ...ans } = l;
      return json(200, ans);
    }
    if (a === "lighter.stl" && is("GET", 1)) {
      const l = this.light.get(key);
      if (!l) throw new HttpError(404, "This scan has no lighter part yet.", 'Run "Make it lighter" first.');
      const name = `${stem(e.names?.().scan ?? e.sid)}-lighter.stl`;
      return new Response(l.stl, { status: 200, headers: { "content-type": "model/stl", "Cache-Control": "no-cache", "content-disposition": `attachment; filename="${name}"` } });
    }
    if (a === "faces.bin" && is("GET", 1)) {
      const c = this.check(key, e);
      return new Response(c.faces.slice().buffer, { status: 200, headers: { "content-type": "application/octet-stream", "Cache-Control": "no-cache", "X-OHS-Mesh-Version": String(c.version) } });
    }
    if (a.endsWith(".bin") && is("GET", 1)) {
      const which = a.slice(0, -4);
      const c = this.check(key, e);
      const arr = which === "von_mises" ? c.vm : which === "safety" ? c.sf : which === "displacement" ? c.disp : null;
      if (!arr) throw new HttpError(404, `There is no stress map called "${which}".`, "Ask for von_mises, safety or displacement.");
      return new Response(arr.slice().buffer, { status: 200, headers: { "content-type": "application/octet-stream", "Cache-Control": "no-cache", "X-OHS-Mesh-Version": String(c.version) } });
    }
    return undefined;
  }

  face(body: Record<string, unknown>, e: StressEngine): { version: number; faces: number[]; area_mm2: number } {
    const p = pick(body, "face");
    const { v, m } = this.mesh(e);
    const t = this.topo(m);
    const mask = growFace(t, p.point, p.kind, p.radius_mm);
    let area = 0;
    for (let f = 0; f < t.nF; f++) if (mask[f]) area += t.A[f];
    return { version: v, faces: faceList(mask), area_mm2: Math.round(area * 100) / 100 };
  }

  start(key: string, body: Record<string, unknown>, e: StressEngine): Job {
    const ov = body.overrides ?? {};
    if (!ov || typeof ov !== "object" || Array.isArray(ov)) bad("The material's values must be named numbers.", "Change them and try again.");
    const o = ov as Record<string, unknown>;
    const changed: Partial<StressMaterial> = {};
    const words = { E_mpa: "stiffness", yield_mpa: "yield strength", density_g_cm3: "density" } as const;
    for (const [k, w] of Object.entries(words)) {
      const x = num(o[k], w, 0, Infinity, false);
      if (x !== null) (changed as Record<string, number>)[k] = x;
    }
    if (o.poisson !== null && o.poisson !== undefined) changed.poisson = num(o.poisson, "Poisson's ratio", -1e-12, 0.4999)!;
    const base = MOCK_MATERIALS.find((x) => x.key === body.material);
    if (!base) bad("No material by that name.", `Choose one from the list: ${MOCK_MATERIALS.map((x) => x.key).join(", ")}.`);
    const mat: StressMaterial = { ...base!, ...changed };
    const holdsIn = body.holds ?? [],
      loadsIn = body.loads ?? [];
    if (!Array.isArray(holdsIn) || !Array.isArray(loadsIn)) bad("Held and pushed faces must be lists.", "Pick the faces again.");
    const hl = holdsIn as unknown[],
      ll = loadsIn as unknown[];
    if (hl.length > MAX_PICKS || ll.length > MAX_PICKS) bad(`At most ${MAX_PICKS} held and ${MAX_PICKS} pushed faces.`, "Pick fewer, larger faces.");
    const holds = hl.map((h) => pick(h, "held face"));
    const loads = ll.map((ld) => {
      const p = pick(ld, "pushed face");
      const r = ld as Record<string, unknown>;
      const force = num(r.force_n, "force", 0, MAX_FORCE_N)!;
      const d = r.direction;
      return { ...p, force_n: force, direction: d === null || d === undefined ? null : vec(d, "direction") };
    });
    const cubes = body.max_cubes === null || body.max_cubes === undefined ? null : Math.trunc(num(body.max_cubes, "number of cubes", 500, MAX_CUBES_ASKED)!);
    const { v, m } = this.mesh(e);
    if (!holds.length) bad("The part is not held anywhere.", "Pick at least one face where it is held.");
    if (!loads.length) bad("Nothing pushes on the part.", "Pick at least one face where it is pushed, with a force.");
    const request = { material: { ...mat }, holds: hl, loads: ll, max_cubes: cubes };
    const self = this;

    function* work(): Generator<WorkStep, () => Record<string, unknown>, void> {
      yield { p: 0.02, message: "cutting the part into cubes" };
      const t = self.topo(m);
      const P = m.positions;
      const nV = t.nV;
      const held = new Uint8Array(t.nF),
        pushed = new Uint8Array(t.nF);
      for (const h of holds) {
        const g = growFace(t, h.point, h.kind, h.radius_mm);
        for (let f = 0; f < t.nF; f++) if (g[f]) held[f] = 1;
      }
      // each load's face, its direction (into the face: against its area-weighted normal), the total force
      const total: Vec3 = [0, 0, 0];
      for (const ld of loads) {
        const g = growFace(t, ld.point, ld.kind, ld.radius_mm);
        let d: Vec3 = [0, 0, 0];
        for (let f = 0; f < t.nF; f++)
          if (g[f]) {
            pushed[f] = 1;
            if (!ld.direction) for (let k = 0; k < 3; k++) d[k] -= t.N[3 * f + k] * t.A[f];
          }
        if (ld.direction) d = [...ld.direction];
        const l = Math.hypot(d[0], d[1], d[2]);
        if (!(l > 0)) throw new Error("A force has no direction. Give it a direction, or let it press into its face.");
        for (let k = 0; k < 3; k++) total[k] += (ld.force_n * d[k]) / l;
      }
      const warnings: string[] = [];
      if (held.some((x, f) => x && pushed[f])) warnings.push("A pushed face is also held: the force there goes straight into the hold.");
      const closed = t.open === 0 && t.nonManifold === 0;
      // bounding box and the size of the cubes the engine would use
      const lo: Vec3 = [Infinity, Infinity, Infinity],
        hi: Vec3 = [-Infinity, -Infinity, -Infinity];
      for (let i = 0; i < nV; i++)
        for (let k = 0; k < 3; k++) {
          lo[k] = Math.min(lo[k], P[3 * i + k]);
          hi[k] = Math.max(hi[k], P[3 * i + k]);
        }
      const ext: Vec3 = [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]];
      const size = Math.hypot(...ext) || 1;
      const vol = closed && t.volume > 0 ? t.volume : 0.3 * ext[0] * ext[1] * ext[2];
      const target = cubes ?? DEFAULT_CUBES;
      const pitch = Math.cbrt(vol / target);
      const nCubes = Math.round((vol / pitch ** 3) * 0.92);
      yield { p: 0.1, message: `solving on ${nCubes.toLocaleString("en-US")} cubes` };
      // where the holds and the pushes are: a few of their vertices, and their area-weighted centres
      const sample = (mask: Uint8Array, most: number) => {
        const idx = new Set<number>();
        const I = m.indices;
        for (let f = 0; f < t.nF; f++) if (mask[f]) for (let k = 0; k < 3; k++) idx.add(I[3 * f + k]);
        const all = [...idx];
        const step = Math.max(1, Math.ceil(all.length / most));
        const out: number[] = [];
        for (let i = 0; i < all.length; i += step) out.push(P[3 * all[i]], P[3 * all[i] + 1], P[3 * all[i] + 2]);
        return out;
      };
      const centre = (mask: Uint8Array) => {
        const c: Vec3 = [0, 0, 0];
        let w = 0;
        for (let f = 0; f < t.nF; f++)
          if (mask[f]) {
            for (let k = 0; k < 3; k++) c[k] += t.C[3 * f + k] * t.A[f];
            w += t.A[f];
          }
        return { c: w > 0 ? (c.map((x) => x / w) as Vec3) : c, area: w };
      };
      const most = Math.max(40, Math.floor(1.5e7 / Math.max(nV, 1)));
      const sh = sample(held, most),
        sp = sample(pushed, most);
      const ch = centre(held),
        cp = centre(pushed);
      const Ft = Math.hypot(...total);
      const lever = Math.max(Math.hypot(ch.c[0] - cp.c[0], ch.c[1] - cp.c[1], ch.c[2] - cp.c[2]), 0.1 * size);
      const h = Math.max(Math.sqrt(ch.area), 1);
      const sHold = (Ft / Math.max(ch.area, 1e-6)) * (1 + (6 * lever) / h);
      const sPush = Ft / Math.max(cp.area, 1e-6);
      const fade = Math.max(lever, 0.2 * size);
      const uMax = Math.min((4 * Ft * lever ** 3) / (mat.E_mpa * h ** 4), 0.5 * size);
      const vm = new Float32Array(nV),
        sf = new Float32Array(nV),
        disp = new Float32Array(nV),
        dHeld = new Float32Array(nV);
      const nearest = (s: number[], i: number) => {
        let b = Infinity;
        const x = P[3 * i],
          y = P[3 * i + 1],
          z = P[3 * i + 2];
        for (let j = 0; j < s.length; j += 3) {
          const d = (s[j] - x) ** 2 + (s[j + 1] - y) ** 2 + (s[j + 2] - z) ** 2;
          if (d < b) b = d;
        }
        return Math.sqrt(b);
      };
      const dPush = new Float32Array(nV);
      const chunk = 4000;
      for (let i0 = 0, step = 1; i0 < nV; i0 += chunk, step++) {
        for (let i = i0; i < Math.min(nV, i0 + chunk); i++) {
          const dh = nearest(sh, i),
            dp = nearest(sp, i);
          dHeld[i] = dh;
          dPush[i] = dp;
          const s = sHold * Math.exp((-3 * dh) / fade) + 0.5 * sPush * Math.exp((-6 * dp) / fade);
          vm[i] = s;
          sf[i] = s > 0 ? Math.min(mat.yield_mpa / s, SAFETY_CAP) : SAFETY_CAP;
          disp[i] = uMax * Math.min(1, dh / lever) ** 2;
        }
        yield { p: 0.1 + 0.8 * Math.min(1, (i0 + chunk) / nV), message: `solving: ${step * 7} steps` };
      }
      yield { p: 0.92, message: "reading the stress at the surface" };
      let iMax = 0,
        iAway = -1,
        iU = 0;
      for (let i = 0; i < nV; i++) {
        if (vm[i] > vm[iMax]) iMax = i;
        if (dHeld[i] > 2 * pitch && dPush[i] > pitch && (iAway < 0 || vm[i] > vm[iAway])) iAway = i;
        if (disp[i] > disp[iU]) iU = i;
      }
      const at = (i: number) => [r4(P[3 * i]), r4(P[3 * i + 1]), r4(P[3 * i + 2])];
      const safety = (i: number) => (vm[i] > 0 ? r4(mat.yield_mpa / vm[i]) : null);
      if (!closed)
        warnings.push(
          `The demo engine checks a mesh that is not closed (it has ${t.open} open edges): the engine refuses it until it is closed (Fill holes, with the outer borders too).`,
        );
      if (mat.process === "plastic") warnings.push(PLASTIC);
      warnings.push(DEMO_FIELD);
      let ha = 0,
        pa = 0;
      for (let f = 0; f < t.nF; f++) {
        if (held[f]) ha += t.A[f];
        if (pushed[f]) pa += t.A[f];
      }
      const summary: StressSummary = {
        material: { ...mat },
        pitch_mm: r4(pitch),
        cubes: nCubes,
        nodes_held: Math.max(1, Math.round(ha / pitch ** 2)),
        held_area_mm2: r4(ha),
        pushed_area_mm2: r4(pa),
        total_force_n: total.map(r4) as [number, number, number],
        max_von_mises_mpa: r4(vm[iMax]),
        max_at: at(iMax),
        max_von_mises_away_mpa: iAway < 0 ? null : r4(vm[iAway]),
        max_away_at: iAway < 0 ? null : at(iAway),
        min_safety: safety(iMax),
        min_safety_away: iAway < 0 ? null : safety(iAway),
        max_displacement_mm: r4(disp[iU]),
        max_displacement_at: at(iU),
        volume_mm3: r4(vol),
        mass_g: r4((vol / 1000) * mat.density_g_cm3),
        solver: { iterations: 140 + Math.round(nCubes / 1000), relative_residual: 9.6e-7, converged: true },
        estimate: ESTIMATE,
        warnings,
      };
      yield { p: 1, message: "done" };
      const faces = new Uint8Array(t.nF);
      for (let f = 0; f < t.nF; f++) faces[f] = pushed[f] ? 2 : held[f] ? 1 : 0;
      return () => {
        self.checks.set(key, { version: v, material: mat, vm, sf, disp, dHeld, faces, summary, request });
        self.light.delete(key);
        return { project_id: e.pid, scan_id: e.sid, version: v, summary };
      };
    }
    return e.startWorkJob("stress_check", { minSeconds: 2.5, work: work(), extra: { project_id: e.pid, scan_id: e.sid } });
  }

  lighten(key: string, body: Record<string, unknown>, e: StressEngine): Job {
    const c = this.check(key, e);
    const opts = {
      skin_mm: num(body.skin_mm ?? 2, "skin", 0, 50)!,
      cell_mm: num(body.cell_mm ?? 8, "cell size", 0, 100)!,
      wall_mm: num(body.wall_mm ?? 1, "wall", 0, 20)!,
      target_safety: num(body.target_safety ?? 2, "target safety factor", 0, 100)!,
    };
    const { m } = this.mesh(e);
    const self = this;
    function* work(): Generator<WorkStep, () => Record<string, unknown>, void> {
      const mat = c.material;
      const rho = (opts.wall_mm * GYROID_AREA) / opts.cell_mm;
      if (!(rho > 0 && rho < 0.9))
        throw new Error(`A wall of ${pyG(opts.wall_mm)} mm in cells of ${pyG(opts.cell_mm)} mm leaves no room for a lattice. Make the cells larger, or the walls thinner.`);
      const warnings: string[] = [];
      const wall = (rho * opts.cell_mm) / GYROID_AREA;
      if (wall < MIN_WALL_MM[mat.process]) warnings.push(`Walls of ${wall.toFixed(2)} mm are thinner than ${mat.process} prints reliably (about ${pyG(MIN_WALL_MM[mat.process])} mm).`);
      yield { p: 0.05, message: "finding the inside" };
      const t = self.topo(m);
      const vol = c.summary.volume_mm3;
      const inner = Math.max(0, vol - t.area * opts.skin_mm);
      yield { p: 0.3, message: "drawing the lattice" };
      const lim = (0.3 * rho ** 1.5 * mat.yield_mpa) / opts.target_safety;
      const allowLattice = 0.3 * rho ** 1.5 * mat.yield_mpa;
      let solid = 0,
        minLat = Infinity,
        minSol = Infinity;
      const pitch = c.summary.pitch_mm;
      for (let i = 0; i < c.vm.length; i++) {
        const s = c.vm[i];
        const away = c.dHeld[i] > 2 * pitch;
        if (s > lim) {
          solid++;
          if (away && s > 0) minSol = Math.min(minSol, mat.yield_mpa / s);
        } else if (away && s > 0) minLat = Math.min(minLat, (0.9 * allowLattice) / s);
      }
      const solidShare = c.vm.length ? solid / c.vm.length : 0;
      yield { p: 0.55, message: "meshing the cavities" };
      const latticeVol = inner * (1 - solidShare);
      const voidVol = latticeVol * (1 - rho);
      const after = vol - voidVol;
      const cavities = voidVol > 0 ? 2 : 0;
      yield { p: 0.65, message: "checking the lighter part" };
      for (let k = 1; k <= 4; k++) yield { p: 0.65 + 0.075 * k, message: `solving: ${k * 30} steps` };
      const round3 = (x: number) => Math.round(x * 1000) / 1000;
      const minL = Number.isFinite(minLat) ? round3(minLat) : null;
      const minS = Number.isFinite(minSol) ? round3(minSol) : null;
      const worst = [minL, minS].filter((x): x is number => x !== null);
      if (worst.length && Math.min(...worst) < opts.target_safety)
        warnings.push(`The lowest safety factor is ${Math.min(...worst).toFixed(2)}, under the target ${pyG(opts.target_safety)}: make the walls thicker, the skin thicker, or the cells smaller, and check again.`);
      if (cavities && mat.process === "metal") warnings.push(`${cavities} closed cavities: a powder-bed print keeps unmelted powder in them. Add drain holes before printing.`);
      else if (cavities) warnings.push(`${cavities} closed cavities: an SLS, MJF or resin print keeps powder or resin in them (add drain holes); a filament print leaves them hollow.`);
      warnings.push(DEMO_STL);
      yield { p: 0.96, message: "writing the STL file" };
      const file = stl(m);
      const summary: LightSummary = {
        skin_mm: opts.skin_mm,
        cell_mm: opts.cell_mm,
        wall_mm: round3(wall),
        lattice_share_of_solid: Math.round(rho * 1e4) / 1e4,
        target_safety: opts.target_safety,
        sample_mm: Math.round((opts.wall_mm / 2.5) * 1e4) / 1e4,
        volume_before_mm3: Math.round(vol * 10) / 10,
        volume_after_mm3: Math.round(after * 10) / 10,
        mass_before_g: Math.round((vol / 1000) * mat.density_g_cm3 * 100) / 100,
        mass_after_g: Math.round((after / 1000) * mat.density_g_cm3 * 100) / 100,
        saved_pct: vol > 0 ? Math.round((1000 * voidVol) / vol) / 10 : 0,
        cavities,
        min_safety_lattice: minL,
        min_safety_solid: minS,
        lattice_cubes_pct: Math.round(1000 * (1 - solidShare) * (vol > 0 ? inner / vol : 0)) / 10,
        triangles: Math.floor(m.indices.length / 3),
        estimate: LIGHT_ESTIMATE,
        warnings,
      };
      return () => {
        const ans: Light = { version: c.version, summary, options: opts, file: "lighter.stl", bytes: file.byteLength, stl: file };
        self.light.set(key, ans);
        const { stl: _s, ...plain } = ans;
        return { project_id: e.pid, scan_id: e.sid, ...plain };
      };
    }
    return e.startWorkJob("stress_lighten", { minSeconds: 2.5, work: work(), extra: { project_id: e.pid, scan_id: e.sid } });
  }
}
