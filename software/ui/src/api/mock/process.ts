/**
 * The demo engine's processing studio (APP_API.md "M3 phase 2"). Per scan: the three stages
 * (track, straighten, fuse), the base mesh they end in, the edit list with its cursor (undo /
 * redo: the last steps are kept in memory, older ones are replayed), the current mesh served
 * as the scan's mesh.ply / .stl / .obj, its stats and hole outlines, and the camera trajectory
 * with its loops. Plus the recipes (built-ins and saved ones), and "Make mesh", which now runs
 * the Default recipe. And the M5 fitted shapes (fit.ts) and Check (check.ts) on the current mesh, its
 * deviation from the base mesh, and its comparison with the laser points (lasers.ts). "Remove the table"
 * and its preview follow a simpler rule of the demo's own (table.ts: the demo knows where its table is).
 *
 * The demo engine measures nothing, so each mesh gets a made-up sigma per vertex (scanmesh.ts
 * `mockSigma`), written into mesh.ply as the engine does and used by Check. Meshes of preview quality
 * get none: they stand for a mesh made without a graphics card, so the demo also shows that case.
 * The same meshes have no laser comparison either (`available` false), to show a scan without lasers.
 *
 * Jobs do the real (mock) work in small steps (WorkJobSpec), so progress is honest and the page
 * stays responsive even at a million triangles.
 */
import type {
  CheckResult,
  CheckWhy,
  DeviationInfo,
  EditEntry,
  FitResult,
  FuseStage,
  Job,
  LaserInfo,
  MadeInfo,
  MakingPart,
  MeshOp,
  ProcessQuality,
  ProcessState,
  Project,
  Recipe,
  RecipeOp,
  RecipeScope,
  RecipeSettings,
  RefineStage,
  SpacetimeStage,
  Scan,
  StageId,
  StageState,
  StraightenStage,
  TablePreview,
  TrackStage,
} from "../types";
import { encodeFaces } from "../../lib/fits";
import { normalizeQuality } from "../../lib/quality";
import { demoThinPartsHint } from "../../lib/thinParts";
import { madeUpWhy, weakAreas } from "./check";
import { mockExtent, mockForm } from "./extent";
import type { FeatureEngine } from "./features";
import { mockFit } from "./fit";
import { apply, stlMesh } from "./geom";
import { MOCK_SCAN_VALID, mockPathCheck } from "./health";
import { BUILTINS } from "./recipes";
import { HttpError, json, nowIso, uid, type MockHost, type WorkStep } from "./host";
import { mockLasers, type LaserPatch } from "./lasers";
import {
  analyse,
  decimate,
  decodeFaces,
  deleteFaces,
  encodeObj,
  encodePly,
  fillHoles,
  meshBytes,
  removeFloaters,
  floatersRemoved,
  runSync,
  smooth,
  type TriMesh,
  type Work,
} from "./meshops";
import { mockSigma, mockTrajectory, scanMesh, T_WS } from "./scanmesh";
import { FAILURE_TEXT, editLabel, floatersRule, floatersSummary, trackProgress } from "./engineWords";
import { MOCK_MARGIN_MM, mockTable, tablePlane } from "./table";

type Stages = { track: TrackStage; straighten: StraightenStage; fuse: FuseStage; spacetime: SpacetimeStage; refine: RefineStage };

type Studio = {
  pid: string;
  sid: string;
  stages: Stages;
  base: { mesh: TriMesh; stage: StageId } | null;
  /** How the base was fused: voxel, quality, and whether the poses are straightened. */
  voxel: number;
  quality: ProcessQuality;
  straightened: boolean;
  edits: EditEntry[];
  cursor: number;
  /** Meshes after n edits (LRU); n = 0 is the base. */
  snaps: Map<number, TriMesh>;
  /** The faces of delete / keep edits, for replays. */
  faces: Map<string, Uint32Array>;
  current: TriMesh | null;
  version: number;
  busy: string | null;
  jobId: string | null;
  files: { version: number; ply?: ArrayBuffer; stl?: ArrayBuffer; obj?: ArrayBuffer };
  /** The run Make mesh (or a recipe on everything) is building, as the engine since UX_PLAN R2: the scan's own stages
   * stay as they are until the run takes their place. `t0`: when it started (performance.now(), ms). */
  making?: { stages: Partial<Record<StageId, MakingStage>>; plan: MakingPart[]; t0: number } | null;
  /** The Make mesh that made the current base (R17), or null (a scan made before, or a single stage since). */
  made?: MadeInfo | null;
};

type MakingStage = { state: StageState; summary: string | null; started: string | null; seconds: number | null; t: number };

type Op = { op: MeshOp; params: Record<string, unknown> };
type Commit = () => Record<string, unknown> | null;
type JobWork = Generator<WorkStep, Commit, void>;

const SNAP_BUDGET = 200 * 1024 * 1024; // bytes of meshes kept for instant undo / redo



/** U14, R23: `removed` and the summary of a Remove loose bits result, naming the rule that took its largest piece. */
function removedFields(m: TriMesh, params: Record<string, unknown>): Pick<EditEntry, "removed" | "summary"> {
  const r = floatersRemoved.get(m);
  if (!r) return {};
  const removed = { pieces: r.pieces, triangles: r.triangles, largest_mm: r.largest_mm, largest_rule: floatersRule(params, r.largest_diag, r.largest_triangles, r.faces), largest_triangles: r.largest_triangles };
  return { removed, summary: floatersSummary(removed, params) };
}

const OPS: MeshOp[] = ["remove_floaters", "fill_holes", "smooth", "decimate", "delete_faces", "keep_faces", "remove_table"];
const BUSY: Record<MeshOp, string> = {
  remove_floaters: "Removing loose bits…",
  fill_holes: "Filling holes…",
  smooth: "Smoothing…",
  decimate: "Simplifying…",
  delete_faces: "Deleting the selection…",
  keep_faces: "Cropping to the selection…",
  remove_table: "Removing the table…",
};
/** The demo's table in the scan's world (table.ts). */
const TABLE_PLANE = tablePlane(T_WS);
const doing = (op: MeshOp) => BUSY[op].replace("…", "");

const int = (n: number) => Math.round(n).toLocaleString("en-US");
const num = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
const mm = (v: number) => (v < 10 ? String(Math.round(v * 10) / 10) : String(Math.round(v)));

function seedOf(sid: string): number {
  let h = 2166136261;
  for (let i = 0; i < sid.length; i++) h = Math.imul(h ^ sid.charCodeAt(i), 16777619);
  return (h >>> 0) % 997;
}

const noiseFor = (q: ProcessQuality, straightened: boolean) => (q === "preview" ? (straightened ? 0.14 : 0.2) : straightened ? 0.09 : 0.14);
const voxelFor = (q: ProcessQuality) => (q === "preview" ? 2 : 1);
/** Mock job length (s): Best processes every frame, about twice the wait of Standard. */
const secondsFor = (q: ProcessQuality) => (q === "preview" ? 4.5 : q === "best" ? 18 : 9);

/** A Make mesh's parts and their measured shares of its time (the engine's `processing.MAKE_MESH_SHARES`). */
const MAKE_MESH_SHARES = { track: 0.47, straighten: 0.37, refine: 0.03, edits: 0.13 } as const;

/** The plan of a Make mesh (APP_API.md `making.plan`): the parts that run, their shares scaled to the whole job. */
export function mockPlan(straighten: boolean, refine: boolean, edits: boolean): MakingPart[] {
  const on = (["track", "straighten", "refine", "edits"] as const).filter((k) => k === "track" || (k === "straighten" ? straighten : k === "refine" ? refine : edits));
  const total = on.reduce((a, k) => a + MAKE_MESH_SHARES[k], 0);
  let at = 0;
  return on.map((k, i) => {
    const from = at;
    at = i === on.length - 1 ? 1 : at + MAKE_MESH_SHARES[k] / total;
    return { stage: k, from: Math.round(from * 1e4) / 1e4, to: Math.round(at * 1e4) / 1e4 };
  });
}

/** The step the engine would use: Standard processes 30 frames a second of scanning, the others every frame. */
export function mockStep(s: Pick<Scan, "n_frames" | "duration_s">, q: ProcessQuality): number {
  const fps = s.duration_s > 0 ? s.n_frames / s.duration_s : 30;
  return q === "standard" ? Math.max(1, Math.round(fps / 30)) : 1;
}

/** An edit's label: the engine's words (engineWords.ts; R12: no method names), the table's with its faces. */
function label(op: MeshOp, p: Record<string, unknown>, faces?: number): string {
  switch (op) {
    case "remove_floaters":
    case "fill_holes":
    case "smooth":
    case "decimate":
    case "delete_faces":
    case "keep_faces":
      return editLabel(op, p, faces);
    case "remove_table":
      if (faces === undefined) return "Remove the table";
      {
        const k = Array.isArray(p.keep) ? p.keep.length : 0; // the demo takes one area per point
        return `Remove the table (${int(faces)} faces${k ? `, ${k} area${k === 1 ? "" : "s"} kept` : ""})`;
      }
  }
}

/** A "Remove the table" margin: the engine's default, or a number from 0 to 20 mm. */
/** "Keep this" points of a "Remove the table" body: a list of [x, y, z] (mm), or null when malformed. */
function tableKeep(p: Record<string, unknown>): number[][] | null {
  const k = p.keep;
  if (k === undefined || k === null) return [];
  if (!Array.isArray(k) || k.length > 50) return null;
  for (const q of k) if (!Array.isArray(q) || q.length !== 3 || !q.every((x) => typeof x === "number" && Number.isFinite(x))) return null;
  return k as number[][];
}

function tableMargin(p: Record<string, unknown>): number | null {
  const v = p.margin_mm;
  if (v === undefined || v === null) return MOCK_MARGIN_MM;
  return typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 20 ? v : null;
}

/** Steps that only take time (paced by the job's clock). */
function* tick(a: number, b: number, n: number, message: (k: number) => string): Generator<WorkStep, void, void> {
  for (let k = 0; k <= n; k++) yield { p: a + ((b - a) * k) / n, message: message(k) };
}

/** Real work, its progress mapped into [a, b]. */
function* run<T>(g: Work<T>, a: number, b: number, message: string): Generator<WorkStep, T, void> {
  for (;;) {
    const r = g.next();
    if (r.done) return r.value;
    yield { p: a + (b - a) * r.value, message };
  }
}

const freshStages = (): Stages => ({
  track: { state: "none", summary: null, when: null, job_id: null, quality: null, tracked_pct: null },
  straighten: { state: "none", summary: null, when: null, job_id: null, loops: null, correction_mm: null, correction_deg: null, crossings: null, tags: null },
  fuse: { state: "none", summary: null, when: null, job_id: null, voxel_mm: null },
  spacetime: { state: "none", summary: null, when: null, job_id: null, source: null, frames: null, patches: null, kept: null, covered_pct: null, moved_mm: null, device: null },
  refine: {
    state: "none", summary: null, when: null, job_id: null, source: null, points: null, outliers: null,
    moved_pct: null, moved_mm: null, residual_before_mm: null, residual_after_mm: null,
  },
});

function patchStage(st: Studio, id: StageId, p: { state?: TrackStage["state"]; summary?: string | null; when?: string | null; job_id?: string | null }) {
  if (id === "track") st.stages.track = { ...st.stages.track, ...p };
  else if (id === "straighten") st.stages.straighten = { ...st.stages.straighten, ...p };
  else if (id === "refine") st.stages.refine = { ...st.stages.refine, ...p };
  else if (id === "spacetime") st.stages.spacetime = { ...st.stages.spacetime, ...p };
  else st.stages.fuse = { ...st.stages.fuse, ...p };
}

/**
 * Where the demo's lasers and mesh differ (scene frame, mm): the lasers read about 0.4 mm further out on
 * the gauge block's top, and about 0.2 mm further in on a stretch of the table in front of the sphere.
 */
const LASER_PATCHES: LaserPatch[] = [
  { c: [48, -25, 8], r: 14, mm: 0.4 },
  { c: [-70, 0, 78], r: 30, mm: -0.2 },
];

export type ScanLookup = (pid: string, sid: string) => { project: Project; scan: Scan } | null;

export class MockProcess {
  private host: MockHost;
  private find: ScanLookup;
  private studios = new Map<string, Studio>();
  /** The meshes of scans imported from a file (importing.ts), by "pid/sid": their base, as the engine adopts them. */
  private imported = new Map<string, TriMesh>();
  private recipes: Recipe[] = BUILTINS.map((r) => ({ ...r }));
  /** The made-up deviation of each scan's current mesh version. */
  private devs = new Map<string, { info: DeviationInfo; bin: ArrayBuffer }>();
  /** The made-up laser comparison of each scan's current mesh version. */
  private laserMaps = new Map<string, { info: LaserInfo; bin: ArrayBuffer }>();
  /** The made-up sigma of each mesh that has one (made on first use). */
  private sigmas = new WeakMap<TriMesh, Float32Array>();

  /** Scans whose thin-parts hint was put away (ENGINE_PLAN X5). */
  private thinDismissed = new Set<string>();
  /** Each scan's choice of "Make only the thin walls finer" (ENGINE_PLAN X5 step 2; absent: off, as the engine's
   * `[process] fine_walls` default). */
  private fineWalls = new Map<string, boolean>();

  /** `POST .../process {fine_walls}`: the scan's choice, kept for every later Make mesh. */
  setFineWalls(s: Scan, on: boolean): void {
    this.fineWalls.set(s.id, on);
  }

  constructor(host: MockHost, find: ScanLookup) {
    this.host = host;
    this.find = find;
  }

  // ---------------------------------------------------------------- routes
  /** `/api/projects/{pid}/scans/{sid}/process[/...]`; `rest` is what follows "process". */
  route(method: string, p: Project, s: Scan, rest: string[], body: Record<string, unknown>): Response | undefined {
    const [a] = rest;
    const is = (m: string, n: number) => method === m && rest.length === n;
    if (is("GET", 0)) return json(200, this.state(this.ensure(p, s)));
    if (a === "track" && is("POST", 1)) {
      const q = normalizeQuality(body.quality ?? "standard");
      if (!q) this.bad(`Unknown quality “${String(body.quality)}”`, "Use standard, best or preview.");
      return json(200, this.startTrack(p, s, q));
    }
    if (a === "straighten" && is("POST", 1)) return json(200, this.startStraighten(p, s));
    if (a === "refine" && is("POST", 1)) return json(200, this.startRefine(p, s));
    if (a === "spacetime" && is("POST", 1)) return json(200, this.startSpacetime(p, s));
    if (a === "fuse" && is("POST", 1)) return json(200, this.startFuse(p, s, body.voxel_mm));
    if (a === "edits" && is("POST", 1)) return json(200, this.startEdit(p, s, body));
    if (a === "edits" && is("GET", 3) && (rest[2] === "before.ply" || rest[2] === "after.ply")) return this.editStep(p, s, rest[1], rest[2] === "after.ply");
    if (a === "undo" && is("POST", 1)) return json(200, this.step(p, s, -1));
    if (a === "redo" && is("POST", 1)) return json(200, this.step(p, s, 1));
    if (a === "hints" && rest[1] === "thin-parts" && rest[2] === "dismiss" && is("POST", 3)) {
      // ENGINE_PLAN X5: put away for this scan, also after Make mesh again
      const st = this.ensure(p, s);
      this.thinDismissed.add(s.id);
      if (st.made?.thin_parts) st.made.thin_parts.dismissed = true;
      return json(200, this.state(st));
    }
    if (a === "recipe" && is("POST", 1)) return json(200, this.startRecipe(p, s, body));
    if (a === "remove-table" && rest[1] === "preview" && is("POST", 2)) return json(200, this.tablePreview(p, s, body));
    if ((a === "deviation.json" || a === "deviation.bin") && is("GET", 1)) {
      const d = this.deviation(p, s);
      if (a === "deviation.json") return json(200, d.info);
      return new Response(d.bin, { status: 200, headers: { "content-type": "application/octet-stream", "X-OHS-Mesh-Version": String(d.info.version) } });
    }
    if ((a === "lasers.json" || a === "lasers.bin") && is("GET", 1)) {
      const d = this.lasers(p, s);
      if (a === "lasers.json") return json(200, d.info);
      return new Response(d.bin, { status: 200, headers: { "content-type": "application/octet-stream", "X-OHS-Mesh-Version": String(d.info.version) } });
    }
    if (a === "holes.json" && is("GET", 1)) {
      const st = this.ensure(p, s);
      if (!st.current) throw new HttpError(404, "No mesh yet, so no holes", "Press Make mesh first (or run “Follow the camera”).");
      return json(200, analyse(st.current).holes);
    }
    if (a === "trajectory.json" && is("GET", 1)) {
      const st = this.ensure(p, s);
      if (st.stages.track.state !== "done") throw new HttpError(404, "This scan has no camera path yet.", "Press Make mesh first (or run “Follow the camera”).");
      const t = mockTrajectory(s.duration_s, seedOf(s.id));
      return json(200, { raw: t.raw, straightened: st.straightened ? t.straightened : null, loops: st.stages.straighten.state === "done" ? t.loops : [] });
    }
    return undefined;
  }

  /** `/api/recipes[/{id}]`. */
  routeRecipes(method: string, seg: string[], body: Record<string, unknown>): Response | undefined {
    const [a, b] = seg;
    if (a !== "recipes") return undefined;
    if (method === "GET" && seg.length === 1) return json(200, this.recipes);
    if (method === "POST" && seg.length === 1) return json(200, this.createRecipe(body));
    if (method === "DELETE" && seg.length === 2) {
      const r = this.recipes.find((x) => x.id === b);
      if (!r) throw new HttpError(404, "Recipe not found", "It may have been deleted already.");
      if (r.builtin) throw new HttpError(409, `“${r.name}” is built in and can't be deleted`, "Save a copy under another name to change it.");
      this.recipes = this.recipes.filter((x) => x.id !== b);
      return json(204, null);
    }
    return undefined;
  }

  /** M1 "Make mesh": the Default recipe at the requested quality (job kind "process_scan", as the engine). */
  makeMesh(p: Project, s: Scan, quality: ProcessQuality, voxel: number | null = null): Job {
    const st = this.ensure(p, s);
    this.guard(st, s, "This scan is already being processed");
    this.needRecording(s);
    const recipe = this.recipes.find((r) => r.id === "default") ?? BUILTINS[0];
    const prev = s.status;
    s.status = "processing";
    p.modified = nowIso();
    // P2: the scan's preset's mesh detail (presets.ts), when it names one
    const settings = { ...recipe.settings, quality, ...(voxel !== null ? { voxel_mm: voxel } : {}) };
    return this.allJob(st, p, s, "process_scan", settings, recipe.ops, "Making the mesh…", prev, secondsFor(quality), () => ({
      project_id: p.id,
      scan_id: s.id,
      quality,
      mesh: this.meshUrl(st),
    }));
  }

  /** M5 `POST .../fit`: a plane, cylinder or hole at the clicked face of the current mesh (read-only, it
   * does not wait for a running edit: it uses the current version and says which; 409 when the click's
   * `version` is no longer current). */
  fit(p: Project, s: Scan, body: Record<string, unknown>): FitResult {
    const st = this.ensure(p, s);
    const m = st.current;
    if (!m) throw new HttpError(409, "This scan has no mesh yet, so nothing to fit", "Make the mesh first.");
    const v = body.version;
    if (v !== undefined && v !== null && !(typeof v === "number" && Number.isInteger(v))) this.bad("version: must be a whole number", "Send the current.version the click was made on, or leave it out.");
    if (typeof v === "number" && v !== st.version) throw new HttpError(409, "The mesh changed since this click", "Reload the mesh and click again.");
    const r = mockFit(m, body, () => {
      const a = analyse(m);
      return a.loops.filter((l, i) => i !== a.border && l.closed).map((l) => l.verts);
    });
    if (!r.ok) throw new HttpError(422, r.detail, r.hint);
    return {
      kind: r.kind,
      shape: r.shape,
      faces: encodeFaces(r.faces),
      n_faces: r.faces.length,
      tolerance_mm: r.tolerance,
      mean_sigma_mm: null, // the demo engine's fits leave it out (its sigma is made up, see `sigma`)
      correlated_points: null, // nor does it measure how its points err together
      warnings: r.warnings,
      version: st.version,
    };
  }

  /** What the kept features (features.ts) need of this scan: its fits, its mesh version, the face nearest a
   * saved click on the current mesh (by the faces' centres), the current mesh in the part's frame, and where a fit
   * just made lies on its shape and whether a cylinder is a boss or a bore (extent.ts). */
  featureEngine(p: Project, s: Scan): FeatureEngine {
    return {
      fit: (body) => this.fit(p, s, body),
      names: () => ({ part: p.name, scan: s.name }),
      extent: (r) => {
        const m = this.ensure(p, s).current;
        return m ? mockExtent(m.positions, m.indices, decodeFaces(r.faces) ?? new Uint32Array(0), r.shape) : null;
      },
      form: (r) => {
        const m = this.ensure(p, s).current;
        return m ? mockForm(m.positions, m.indices, decodeFaces(r.faces) ?? new Uint32Array(0), r.shape) : null;
      },
      version: () => {
        const st = this.ensure(p, s);
        return st.current ? st.version : null;
      },
      mesh: () => {
        const st = this.ensure(p, s);
        return st.current ? { positions: st.current.positions, indices: st.current.indices, sigma: this.sigma(st) } : null;
      },
      nearestFace: (q) => {
        const m = this.ensure(p, s).current;
        if (!m) return 0;
        const P = m.positions,
          I = m.indices;
        let best = 0,
          bd = Infinity;
        for (let f = 0, t = 0; t < I.length; f++, t += 3) {
          let d = 0;
          for (let k = 0; k < 3; k++) {
            const c = (P[I[t] * 3 + k] + P[I[t + 1] * 3 + k] + P[I[t + 2] * 3 + k]) / 3 - q[k];
            d += c * c;
          }
          if (d < bd) {
            bd = d;
            best = f;
          }
        }
        return best;
      },
      partMesh: (M, name) => {
        const st = this.ensure(p, s);
        const m = st.current;
        if (!m) return null;
        // vertices moved and normals turned into the part's frame; the faces and each vertex's sigma as they are
        const P = m.positions,
          N = m.normals;
        const positions = new Float32Array(P.length),
          normals = new Float32Array(N.length);
        for (let i = 0; i < P.length; i += 3)
          for (let r = 0; r < 3; r++) {
            positions[i + r] = M[r][0] * P[i] + M[r][1] * P[i + 1] + M[r][2] * P[i + 2] + M[r][3];
            normals[i + r] = M[r][0] * N[i] + M[r][1] * N[i + 1] + M[r][2] * N[i + 2];
          }
        const turned = { positions, normals, indices: m.indices };
        return name === "mesh.ply" ? encodePly(turned, this.sigma(st)) : stlMesh(turned);
      },
    };
  }

  /**
   * Each vertex's made-up sigma (mm) of the scan's current mesh, or null: a mesh of preview quality has
   * none, as one the engine made without a graphics card.
   */
  private sigma(st: Studio): Float32Array | null {
    const m = st.current;
    if (!m || st.quality === "preview") return null;
    let sg = this.sigmas.get(m);
    if (!sg) this.sigmas.set(m, (sg = mockSigma(m)));
    return sg;
  }

  /** M5 `POST .../check`: the areas of the current mesh that miss a tolerance (check.ts, the engine's rule),
   * largest first, with the share of the surface that meets it. Read-only; 409 before there is a mesh,
   * 422 for a tolerance that is not above 0 and at most 100 mm. */
  check(p: Project, s: Scan, body: Record<string, unknown>): CheckResult {
    const st = this.ensure(p, s);
    const m = st.current;
    if (!m) throw new HttpError(409, "This scan has no mesh yet.", "Press Make mesh first (or run “Follow the camera”).");
    const tol = body.tolerance_mm;
    if (typeof tol !== "number" || !Number.isFinite(tol) || tol <= 0 || tol > 100)
      this.bad("tolerance_mm: must be above 0 and at most 100", "Give the tolerance in mm, for example 0.1.");
    const r = weakAreas(m.positions, m.indices, this.sigma(st), null, tol);
    return { ...r, areas: r.areas.map((a) => ({ ...a, faces: encodeFaces(a.faces) })), version: st.version };
  }

  /** FEATURE_PLAN N1 `POST .../check/why`: why each area of that answer is weak and where to scan it from,
   * made up from where it lies (check.ts `madeUpWhy`); 409 for another mesh version, as the engine. */
  checkWhy(p: Project, s: Scan, body: Record<string, unknown>): CheckWhy {
    const st = this.ensure(p, s);
    const m = st.current;
    if (!m) throw new HttpError(409, "This scan has no mesh yet.", "Press Make mesh first (or run “Follow the camera”).");
    const tol = body.tolerance_mm;
    if (typeof tol !== "number" || !Number.isFinite(tol) || tol <= 0 || tol > 100)
      this.bad("tolerance_mm: must be above 0 and at most 100", "Give the tolerance in mm, for example 0.1.");
    if (typeof body.version === "number" && body.version !== st.version)
      throw new HttpError(409, "The mesh changed since the page checked it", "Reload the mesh and check again.");
    const r = weakAreas(m.positions, m.indices, this.sigma(st), null, tol);
    return madeUpWhy(m.positions, m.normals ?? null, m.indices, r, st.version);
  }

  /**
   * M5 `deviation.json` / `deviation.bin`, made up: zeros while the scan has no edits; after edits a smooth
   * field of a few hundredths of a mm (a little more for each edit) and no value (NaN) for the vertices
   * past the base mesh's, which is where hole filling puts its new ones. Kept per mesh version; 409
   * before there is a mesh.
   */
  private deviation(p: Project, s: Scan): { info: DeviationInfo; bin: ArrayBuffer } {
    const st = this.ensure(p, s);
    const m = st.current;
    if (!m || !st.base) throw new HttpError(409, "This scan has no mesh yet, so no deviation", "Make the mesh first.");
    const kept = this.devs.get(st.pid + "/" + st.sid);
    if (kept && kept.info.version === st.version) return kept;
    const V = m.positions.length / 3;
    const baseV = st.base.mesh.positions.length / 3;
    const out = new Float32Array(V);
    if (st.cursor > 0) {
      const amp = Math.min(0.06, 0.02 + 0.01 * st.cursor);
      const P = m.positions;
      for (let i = 0; i < V; i++) {
        const x = P[i * 3],
          y = P[i * 3 + 1],
          z = P[i * 3 + 2];
        out[i] = i >= baseV ? NaN : amp * (Math.sin(x * 0.09 + 0.5) * Math.cos(y * 0.07) + 0.4 * Math.sin(z * 0.11 + x * 0.03));
      }
    }
    const abs: number[] = [];
    let sum = 0;
    let sq = 0;
    let moved = 0;
    for (let i = 0; i < V; i++) {
      const x = out[i];
      if (Number.isNaN(x)) continue;
      abs.push(Math.abs(x));
      sum += x;
      sq += x * x;
      if (Math.abs(x) > 0.01) moved++;
    }
    abs.sort((a, b) => a - b);
    const n = abs.length;
    const q = (f: number) => (n ? abs[Math.min(n - 1, Math.floor(f * n))] : null);
    const info: DeviationInfo = {
      version: st.version,
      vertices: V,
      edits: st.cursor,
      reference: { stage: st.base.stage, triangles: st.base.mesh.indices.length / 3, vertices: baseV },
      stats: {
        n,
        new: V - n,
        rms_mm: n ? Math.sqrt(sq / n) : null,
        mean_mm: n ? sum / n : null,
        p50_mm: q(0.5),
        p95_mm: q(0.95),
        p99_mm: q(0.99),
        max_mm: n ? abs[n - 1] : null,
        moved: n ? moved / n : null,
      },
    };
    const d = { info, bin: out.buffer as ArrayBuffer };
    this.devs.set(st.pid + "/" + st.sid, d);
    return d;
  }

  /**
   * `lasers.json` / `lasers.bin`, made up (lasers.ts): laser lines across the current mesh with small
   * differences, and two patches where the lasers and the mesh differ more (`LASER_PATCHES`).
   * A mesh of preview quality stands for a scan without laser points (`available` false, no value
   * anywhere). Kept per mesh version; 409 before there is a mesh.
   */
  private lasers(p: Project, s: Scan): { info: LaserInfo; bin: ArrayBuffer } {
    const st = this.ensure(p, s);
    const m = st.current;
    if (!m) throw new HttpError(409, "This scan has no mesh yet, so nothing to compare with the lasers", "Make the mesh first.");
    const key = st.pid + "/" + st.sid;
    const kept = this.laserMaps.get(key);
    if (kept && kept.info.version === st.version) return kept;
    const patches = LASER_PATCHES.map((q) => ({ ...q, c: apply(T_WS, q.c) }));
    const r = mockLasers(st.version, m.positions, m.indices, st.quality !== "preview", patches);
    const d = { info: r.info, bin: r.values.buffer as ArrayBuffer };
    this.laserMaps.set(key, d);
    return d;
  }

  /** A scan imported from a file: its mesh becomes the base (the engine's track stage, "Imported from a file"). */
  adoptImported(p: Project, s: Scan, mesh: TriMesh) {
    this.imported.set(`${p.id}/${s.id}`, mesh);
    this.studios.delete(`${p.id}/${s.id}`);
  }

  /** The current mesh as a file (mesh.ply / mesh.stl / mesh.obj), or null when there is none. */
  meshFile(p: Project, s: Scan, name: string): ArrayBuffer | null {
    const st = this.ensure(p, s);
    const m = st.current;
    if (!m) return null;
    if (st.files.version !== st.version) st.files = { version: st.version };
    if (name === "mesh.ply") return (st.files.ply ??= encodePly(m, this.sigma(st)));
    if (name === "mesh.stl") return (st.files.stl ??= stlMesh(m));
    if (name === "mesh.obj") return (st.files.obj ??= encodeObj(m));
    return null;
  }

  // ---------------------------------------------------------------- state
  private meshUrl(st: Studio) {
    return `/api/projects/${encodeURIComponent(st.pid)}/scans/${encodeURIComponent(st.sid)}/files/mesh.ply`;
  }

  private ensure(p: Project, s: Scan): Studio {
    const k = `${p.id}/${s.id}`;
    let st = this.studios.get(k);
    if (st) return st;
    st = {
      pid: p.id,
      sid: s.id,
      stages: freshStages(),
      base: null,
      voxel: 1,
      quality: "standard",
      straightened: false,
      edits: [],
      cursor: 0,
      snaps: new Map(),
      faces: new Map(),
      current: null,
      version: 0,
      busy: null,
      jobId: null,
      files: { version: -1 },
    };
    this.studios.set(k, st);
    const imported = this.imported.get(k);
    if (imported) {
      patchStage(st, "track", { state: "done", summary: "Imported from a file", when: s.created });
      st.base = { mesh: imported, stage: "track" };
      this.setCurrent(st, imported);
    } else if (s.status === "processed") this.seedProcessed(st, s);
    else if (s.status === "failed")
      patchStage(st, "track", { state: "failed", summary: FAILURE_TEXT.process_track, when: s.created });
    return st;
  }

  /** A scan meshed before this session: as if "Make mesh" (the Default recipe) had run then. */
  private seedProcessed(st: Studio, s: Scan) {
    const q: ProcessQuality = normalizeQuality((s as Scan & { quality?: ProcessQuality }).quality) ?? "standard";
    const commit = runSync(this.pipeline(st, s, { ...BUILTINS[0].settings, quality: q }, BUILTINS[0].ops, null));
    commit();
    for (const id of ["track", "straighten", "fuse", "spacetime", "refine"] as const) if (st.stages[id].when) patchStage(st, id, { when: s.created });
    for (const e of st.edits) e.created = s.created;
  }

  private state(st: Studio): ProcessState {
    const job = st.jobId ? (this.host.job(st.jobId) ?? null) : null;
    return {
      project_id: st.pid,
      scan_id: st.sid,
      stages: { track: { ...st.stages.track }, straighten: { ...st.stages.straighten }, fuse: { ...st.stages.fuse }, spacetime: { ...st.stages.spacetime }, refine: { ...st.stages.refine } },
      base: st.base ? { triangles: st.base.mesh.indices.length / 3, vertices: st.base.mesh.positions.length / 3, stage: st.base.stage } : null,
      edits: st.edits.map((e) => ({ ...e })),
      cursor: st.cursor,
      can_undo: st.cursor > 0,
      can_redo: st.cursor < st.edits.length,
      current: st.current ? { version: st.version, mesh_url: this.meshUrl(st), stats: analyse(st.current).stats } : null,
      busy: st.busy,
      job: job ? { ...job } : null,
      making: st.making ? this.makingView(st.making, job) : null,
      made: st.made ?? null,
    };
  }

  /** The run being built, as the engine sends it (APP_API.md `ProcessState.making`): its stages, the plan, how long
   * it has run and the time left for the whole job at this pace (null under 3 %). */
  private makingView(mk: NonNullable<Studio["making"]>, job: Job | null): NonNullable<ProcessState["making"]> {
    const stages: NonNullable<ProcessState["making"]>["stages"] = {};
    for (const [k, v] of Object.entries(mk.stages)) if (v) stages[k as StageId] = { state: v.state, summary: v.summary, started: v.started, seconds: v.seconds };
    const el = (performance.now() - mk.t0) / 1000;
    const p = job ? job.progress : 0;
    return { stages, plan: mk.plan.map((x) => ({ ...x })), elapsed_s: Math.round(el * 10) / 10, left_s: p >= 0.03 ? Math.round((el * (1 - p)) / p) : null };
  }

  private broadcast(st: Studio) {
    this.host.send({ type: "process", ...this.state(st) });
  }

  private bad(detail: string, hint: string | null = null): never {
    throw new HttpError(422, detail, hint);
  }

  /** 409 while the scan records or another job of it runs. */
  private guard(st: Studio, s: Scan, running = "Another job of this scan is running") {
    if (s.status === "recording") throw new HttpError(409, "This scan is still recording", "Stop the scan first.");
    if (st.jobId) {
      const j = this.host.job(st.jobId);
      if (j && (j.state === "running" || j.state === "queued")) throw new HttpError(409, running, "Wait for it to finish, or cancel it.");
      st.jobId = null;
      st.busy = null;
    }
  }

  /** 409 for a merged scan (M4): it has no recording, so nothing that goes through the frames again. */
  private needRecording(s: Scan) {
    if (s.imported) throw new HttpError(409, "This scan was imported from a file, it has no recording, so its mesh cannot be made again here.", "It can still be aligned, edited, measured, compared and exported.");
    if (s.merged_from?.length) throw new HttpError(409, "this scan has no recording", "it was merged from other scans: change those and merge them again");
  }

  private setCurrent(st: Studio, m: TriMesh | null) {
    st.current = m;
    st.version += 1;
  }

  private remember(st: Studio, n: number, m: TriMesh) {
    st.snaps.delete(n);
    st.snaps.set(n, m);
    let total = 0;
    for (const x of st.snaps.values()) total += meshBytes(x);
    for (const [k, x] of st.snaps) {
      if (total <= SNAP_BUDGET || st.snaps.size <= 2) break;
      if (k === st.cursor || k === n) continue;
      st.snaps.delete(k);
      total -= meshBytes(x);
    }
  }

  /** The mesh after n edits: kept, or replayed from the nearest kept step. */
  private meshAt(st: Studio, n: number): TriMesh {
    if (!st.base) throw new HttpError(409, "This scan has no mesh yet.", "Press Make mesh first (or run “Follow the camera”).");
    if (n === 0) return st.base.mesh;
    const hit = st.snaps.get(n);
    if (hit) return hit;
    let k = n - 1;
    while (k > 0 && !st.snaps.has(k)) k--;
    let m = k === 0 ? st.base.mesh : st.snaps.get(k)!;
    for (let i = k; i < n; i++) {
      const e = st.edits[i];
      m = runSync(this.applyOp(m, e, st.faces.get(e.id)));
      this.remember(st, i + 1, m);
    }
    return m;
  }

  // ---------------------------------------------------------------- edits
  private applyOp(m: TriMesh, e: Op, faces?: Uint32Array): Work<TriMesh> {
    const p = e.params;
    switch (e.op) {
      case "remove_floaters":
      {
        // `{}` means the engine's defaults (5 mm or under 1 % of the mesh), as the label says
        const own = num(p.min_size_mm) !== undefined || num(p.min_triangles) !== undefined || num(p.min_fraction) !== undefined;
        return removeFloaters(m, own
          ? { min_size_mm: num(p.min_size_mm), min_triangles: num(p.min_triangles), min_fraction: num(p.min_fraction), keep_largest_only: p.keep_largest_only === true }
          : { min_size_mm: 5, min_fraction: 0.01, keep_largest_only: p.keep_largest_only === true });
      }
      case "fill_holes":
        return fillHoles(m, num(p.max_hole_mm) ?? 10);
      case "smooth":
        return smooth(m, p.method === "bilateral" ? "bilateral" : "taubin", Math.max(0, Math.min(1, num(p.strength) ?? 0.5)), p.keep_edges !== false);
      case "decimate": {
        const F = m.indices.length / 3;
        // the mock has no tolerance: a looser one keeps fewer triangles (0.02 mm about half)
        const e = num(p.max_error_mm);
        const byTol = e !== undefined ? Math.round(F * Math.max(0.1, Math.min(0.9, 0.6 - 3 * e))) : F;
        const target = num(p.ratio) !== undefined ? Math.round(F * num(p.ratio)!) : (num(p.target_triangles) ?? byTol);
        return decimate(m, Math.max(4, Math.min(target, byTol)));
      }
      case "delete_faces":
      case "keep_faces": {
        const list = faces ?? decodeFaces(String(p.faces ?? "")) ?? new Uint32Array();
        const keep = e.op === "keep_faces";
        return (function* () {
          yield 0.5;
          return deleteFaces(m, list, keep);
        })();
      }
      case "remove_table": {
        // replayed from the faces it removed; else found now (a refusal leaves the mesh as it is)
        const r = faces ? null : mockTable(m.positions, m.indices, TABLE_PLANE, tableMargin(p) ?? MOCK_MARGIN_MM, tableKeep(p) ?? []);
        const list = faces ?? (r && r.ok ? r.faces : new Uint32Array());
        return (function* () {
          yield 0.5;
          return list.length ? deleteFaces(m, list, false) : m;
        })();
      }
    }
  }

  /** Check an edit's params; 422 with the plain reason when they can't work. Returns the decoded faces. */
  private validate(st: Studio, op: MeshOp, p: Record<string, unknown>): Uint32Array | undefined {
    const F = st.current ? st.current.indices.length / 3 : 0;
    switch (op) {
      case "remove_floaters": {
        const a = num(p.min_size_mm),
          b = num(p.min_triangles),
          f = num(p.min_fraction);
        if ((a !== undefined && a <= 0) || (b !== undefined && b < 1) || (f !== undefined && (f <= 0 || f > 1))) this.bad("Remove loose bits: the limit must be above 0.", "Reload the page and try again.");
        return undefined;
      }
      case "fill_holes": {
        const v = num(p.max_hole_mm);
        if (v === undefined || v <= 0) this.bad("Give the largest hole to fill, in mm around (max_hole_mm above 0)");
        return undefined;
      }
      case "smooth": {
        if (p.method !== "taubin" && p.method !== "bilateral") this.bad(`Unknown smoothing method “${String(p.method)}”`, "Use taubin or bilateral.");
        const v = num(p.strength);
        if (v === undefined || v < 0 || v > 1) this.bad("The strength must be between 0 and 1");
        return undefined;
      }
      case "decimate": {
        const r = num(p.ratio),
          t = num(p.target_triangles),
          e = num(p.max_error_mm);
        if (r === undefined && t === undefined && e === undefined) this.bad("Give a target (ratio or target_triangles) or a tolerance (max_error_mm)");
        if (e !== undefined && !(e > 0)) this.bad("The tolerance must be above 0 mm");
        if (r !== undefined && (r <= 0 || r >= 1)) this.bad("The ratio must be between 0 and 1", "0.5 keeps half the triangles.");
        if (t !== undefined && (t < 4 || t >= F)) this.bad(t >= F ? `The mesh already has ${int(F)} triangles` : "Keep at least a few triangles", "Choose a smaller target.");
        return undefined;
      }
      case "delete_faces":
      case "keep_faces": {
        const faces = decodeFaces(String(p.faces ?? ""));
        if (!faces) return this.bad("The face list isn't valid base64 of 32-bit integers");
        if (!faces.length) this.bad("Select some faces first");
        for (let i = 0; i < faces.length; i++)
          if (faces[i] >= F) this.bad(`Face ${faces[i]} is out of range: the mesh has ${int(F)} triangles`, "The mesh changed since the selection was made: select again.");
        return faces;
      }
      case "remove_table":
        for (const k of Object.keys(p)) if (k !== "margin_mm" && k !== "keep") this.bad(`remove_table: unknown parameter '${k}'`, "remove_table takes keep, margin_mm");
        if (tableKeep(p) === null) this.bad("remove_table: keep must be a list of at most 50 points [x, y, z] in mm", "send keep: [[x, y, z], ...], a point on each raised area to keep");
        if (tableMargin(p) === null) this.bad("remove_table: margin_mm must be at least 0 and at most 20", "choose a margin_mm at least 0 and at most 20");
        return undefined;
    }
  }

  /**
   * `POST .../process/remove-table/preview`: the faces "Remove the table" would remove from the current
   * mesh (table.ts, the demo's own rule), read-only; 409 when `version` is no longer current, 422 with the
   * engine's words when there is no table.
   */
  tablePreview(p: Project, s: Scan, body: Record<string, unknown>): TablePreview {
    const st = this.ensure(p, s);
    const m = st.current;
    if (!m) throw new HttpError(409, "This scan has no mesh yet.", "Press Make mesh first (or run “Follow the camera”).");
    const v = body.version;
    if (typeof v === "number" && v !== st.version) throw new HttpError(409, "the mesh changed since the page loaded it", "reload the mesh and try again");
    const margin = tableMargin(body);
    if (margin === null) this.bad("remove_table: margin_mm must be at least 0 and at most 20", "choose a margin_mm at least 0 and at most 20");
    const keep = tableKeep(body);
    if (keep === null) this.bad("remove_table: keep must be a list of at most 50 points [x, y, z] in mm", "send keep: [[x, y, z], ...], a point on each raised area to keep");
    const r = mockTable(m.positions, m.indices, TABLE_PLANE, margin, keep);
    if (!r.ok) throw new HttpError(422, r.detail, r.hint);
    // the drawn areas (kept, warned) come with their faces, in the order of the list
    const raised = r.info.raised.map((x, i) => ({ ...x, faces: encodeFaces(r.areas[i].faces) }));
    return { ...r.info, raised, version: st.version, triangles: m.indices.length / 3, faces: encodeFaces(r.faces) };
  }

  private startEdit(p: Project, s: Scan, body: Record<string, unknown>): Job {
    const st = this.ensure(p, s);
    this.guard(st, s);
    const op = body.op as MeshOp;
    if (!OPS.includes(op)) this.bad(`Unknown edit “${String(body.op)}”`, `Edits: ${OPS.join(", ")}.`);
    const params = body.params && typeof body.params === "object" ? (body.params as Record<string, unknown>) : {};
    const start = st.current;
    if (!start || !st.base) throw new HttpError(409, "This scan has no mesh yet.", "Press Make mesh first (or run “Follow the camera”).");
    const faces = this.validate(st, op, params);
    // "Remove the table": the faces are found now, as the engine finds them in the job; a refusal fails the job
    const table = op === "remove_table" ? mockTable(start.positions, start.indices, TABLE_PLANE, tableMargin(params) ?? MOCK_MARGIN_MM, tableKeep(params) ?? []) : null;
    const sel = faces ?? (table?.ok ? table.faces : undefined);
    const id = uid("e-");
    const entryLabel = label(op, params, sel?.length);
    const t0 = performance.now();
    const self = this;
    const work = (function* (): JobWork {
      yield { p: 0.02, message: doing(op) };
      if (table && !table.ok) throw new Error(table.detail);
      const out = yield* run(self.applyOp(start, { op, params }, sel), 0.05, 0.9, doing(op));
      if (out.indices.length === 0) throw new Error("That would leave no triangles, so nothing was changed. Select less, or use Keep instead of Delete.");
      yield* tick(0.9, 1, 3, () => "Writing PLY and STL");
      return () => {
        for (let i = st.cursor; i < st.edits.length; i++) st.faces.delete(st.edits[i].id);
        st.edits = st.edits.slice(0, st.cursor);
        for (const k of [...st.snaps.keys()]) if (k > st.cursor) st.snaps.delete(k);
        if (sel) st.faces.set(id, sel);
        st.edits.push({
          id,
          op,
          // the face list itself stays on the engine (it can be megabytes); the table's margin is written down
          params:
            op === "remove_table"
              ? { margin_mm: tableMargin(params) ?? MOCK_MARGIN_MM, ...(tableKeep(params)?.length ? { keep: tableKeep(params) } : {}) }
              : faces
                ? { faces: `${faces.length} faces` }
                : { ...params },
          label: entryLabel,
          created: nowIso(),
          triangles_after: out.indices.length / 3,
          ms: Math.round(performance.now() - t0),
          ...(op === "remove_floaters" ? removedFields(out, params) : {}), // U14, R23
        });
        st.cursor = st.edits.length;
        self.remember(st, st.cursor, out);
        self.setCurrent(st, out);
        return { project_id: p.id, scan_id: s.id, version: st.version, triangles: out.indices.length / 3 };
      };
    })();
    const minSeconds = op === "smooth" ? 2 : op === "fill_holes" ? 1.6 : op === "decimate" ? 1.8 : op === "remove_floaters" ? 1.2 : 0.9;
    return this.start(st, s, "mesh_edit", BUSY[op], minSeconds, work, null);
  }

  /**
   * UX_PLAN R23 `GET .../process/edits/{id}/before.ply` (and `after.ply`): the mesh that edit was applied to (or made),
   * vertices and triangles only, at any later time, also for an undone edit; it never moves the cursor. 404 for an id
   * the history does not have (a new Make mesh, a stage or a recipe cleared it).
   */
  private editStep(p: Project, s: Scan, id: string, after: boolean): Response {
    const st = this.ensure(p, s);
    const k = st.edits.findIndex((e) => e.id === id);
    if (k < 0 || !st.base) throw new HttpError(404, "This edit is no longer in the scan's history.", "Reload the page to see the history as it is now.");
    const step = after ? k + 1 : k;
    const m = this.meshAt(st, step);
    const buf = encodePly(m, null); // no sigmas (the engine's has no normals either; the page makes its own)
    return new Response(buf, {
      status: 200,
      headers: { "content-type": "application/octet-stream", "X-OHS-Step": String(step), "X-OHS-Mesh-Version": String(st.version), "Cache-Control": "no-cache" },
    });
  }

  /** Undo (-1) or redo (+1): instant for the steps kept in memory. */
  private step(p: Project, s: Scan, dir: -1 | 1): ProcessState {
    const st = this.ensure(p, s);
    this.guard(st, s, "A job of this scan is running");
    const to = st.cursor + dir;
    if (to < 0) throw new HttpError(409, "Nothing to undo", "You're at the starting mesh.");
    if (to > st.edits.length) throw new HttpError(409, "Nothing to redo", "You're at the latest step.");
    const m = this.meshAt(st, to);
    st.cursor = to;
    if (to > 0) this.remember(st, to, m);
    this.setCurrent(st, m);
    this.broadcast(st);
    return this.state(st);
  }

  // ---------------------------------------------------------------- stages
  /** Tracking (fake frames), then a fused mesh unless a later stage replaces it. */
  private *trackWork(s: Scan, quality: ProcessQuality, withMesh: boolean, a: number, b: number): Generator<WorkStep, { mesh: TriMesh | null; tracked: number }, void> {
    // the frames the engine would process (Standard: 30 a second of scanning), with the job's frame counter
    const n = Math.max(1, Math.ceil(s.n_frames / mockStep(s, quality)));
    const span = b - a;
    const end = withMesh ? 0.55 : 1;
    yield* tick(a, a + span * 0.05, 3, () => "Loading the recording");
    const fail = /fail/i.test(s.name) || s.n_frames < 5;
    for (let k = 0; k <= 40; k++) {
      if (fail && k > 15) throw new Error(FAILURE_TEXT.process_track); // a program error of the stage: the engine's fixed words
      const done = Math.max(1, Math.round((n * k) / 40));
      yield {
        p: a + span * (0.05 + ((end - 0.05) * k) / 40),
        message: trackProgress(done, n), // R12, R19: thousands grouped, no device
        frames: { stage: "track", done, total: n },
      };
    }
    const tracked = quality !== "preview" ? (s.mode === "markers" ? 95 : 93) : 91;
    if (!withMesh) return { mesh: null, tracked };
    const mesh = yield* run(scanMesh({ voxel: voxelFor(quality), noise: noiseFor(quality, false), seed: seedOf(s.id) }), a + span * 0.55, b, "Building the surface and making the mesh");
    return { mesh, tracked };
  }

  /** Keyframes, revisits, the pose graph; then a fuse at the corrected poses (unless no loops, or a later fuse replaces it). */
  private *straightenWork(
    s: Scan,
    voxel: number,
    quality: ProcessQuality,
    withMesh: boolean,
    a: number,
    b: number,
  ): Generator<WorkStep, { loops: number; mm: number; deg: number; mesh: TriMesh | null }, void> {
    const span = b - a;
    yield* tick(a, a + span * 0.15, 4, () => "Looking for loops in the camera path");
    const t = mockTrajectory(s.duration_s, seedOf(s.id));
    yield* tick(a + span * 0.15, a + span * 0.4, 8, (k) => `Checking the places the scan came back to (${Math.min(k, 8)} of 8)`);
    yield* tick(a + span * 0.4, a + span * 0.5, 3, () => "Straightening the camera path");
    const r = { loops: t.loops.length, mm: t.correction_mm, deg: t.correction_deg };
    if (!t.loops.length || !withMesh) {
      yield* tick(a + span * 0.5, b, 2, () => (t.loops.length ? "Camera path straightened" : "The scan never came back to a place: nothing to straighten"));
      return { ...r, mesh: null };
    }
    const mesh = yield* run(scanMesh({ voxel, noise: noiseFor(quality, true), seed: seedOf(s.id) }), a + span * 0.5, b, "Building the surface again along the straightened path");
    return { ...r, mesh };
  }

  private trackSummary(s: Scan, pct: number): string {
    const n = Math.max(1, s.n_frames);
    const ok = Math.round((n * pct) / 100);
    return `Tracked ${int(ok)} of ${int(n)} frames; ${int(n - ok)} were skipped (fast motion or too little shape to follow).`;
  }

  private straightenSummary(r: { loops: number }): string {
    return r.loops
      ? `Found ${r.loops + 3} places the scan came back to and used ${r.loops} to straighten it.`
      : "No loops found: the scan never came back to a place it had already seen, so there was nothing to correct and the mesh is unchanged.";
  }

  /** "Refine with lasers" in the demo: its meshes have no laser cloud of their own, so they already agree. */
  private refineSkipped(st: Studio, s: Scan, source: StageId): RefineStage {
    const points = 18_000 + (seedOf(s.id) % 9000);
    return {
      ...st.stages.refine, state: "skipped", when: nowIso(), job_id: null, source,
      summary: `The mesh already agrees with the laser lines (0.06 mm median difference over ${int(points)} points), so nothing was changed`,
      points, outliers: 41, moved_pct: 0, moved_mm: null, residual_before_mm: 0.06, residual_after_mm: 0.06,
    };
  }

  private trackDone(st: Studio, s: Scan, quality: ProcessQuality, pct: number, when: string) {
    const n = Math.max(1, s.n_frames);
    st.stages.track = {
      state: "done",
      summary: this.trackSummary(s, pct),
      when,
      job_id: null,
      quality,
      tracked_pct: pct,
      // the camera path's warning (ENGINE_PLAN X0a), in the app's words as the server gives it
      warnings: mockPathCheck(s.name, n).warnings.map((w) => w.replace(/without a GPU/g, "without a graphics card")),
    };
  }

  private straightenDone(st: Studio, r: { loops: number; mm: number; deg: number }, when: string) {
    st.stages.straighten = {
      state: r.loops ? "done" : "skipped", // as the engine: no loop accepted, nothing straightened
      summary: this.straightenSummary(r),
      when,
      job_id: null,
      loops: r.loops,
      correction_mm: r.loops ? r.mm : 0,
      correction_deg: r.loops ? r.deg : 0,
      tags: null, // the demo has no AprilTags holding the scan (ENGINE_PLAN X8 step 2)
    };
  }

  private fuseDone(st: Studio, voxel: number, mesh: TriMesh, when: string) {
    st.stages.fuse = { state: "done", summary: `Mesh detail ${mm(voxel)} mm: ${int(mesh.indices.length / 3)} triangles.`, when, job_id: null, voxel_mm: voxel };
  }

  /** A new base mesh: the edits start over. */
  private newBase(st: Studio, mesh: TriMesh, stageId: StageId) {
    st.base = { mesh, stage: stageId };
    st.made = null; // R17: a single stage replaced the base the Make mesh made
    st.edits = [];
    st.cursor = 0;
    st.snaps.clear();
    st.faces.clear();
    this.setCurrent(st, mesh);
  }

  private startTrack(p: Project, s: Scan, quality: ProcessQuality): Job {
    const st = this.ensure(p, s);
    this.guard(st, s);
    this.needRecording(s);
    const self = this;
    const work = (function* (): JobWork {
      const r = yield* self.trackWork(s, quality, true, 0, 0.97);
      yield* tick(0.97, 1, 2, () => "Writing PLY and STL");
      return () => {
        st.quality = quality;
        st.voxel = voxelFor(quality);
        st.straightened = false;
        const fresh = freshStages();
        st.stages.straighten = fresh.straighten;
        st.stages.fuse = fresh.fuse;
        st.stages.spacetime = fresh.spacetime;
        st.stages.refine = fresh.refine;
        self.trackDone(st, s, quality, r.tracked, nowIso());
        self.newBase(st, r.mesh!, "track");
        self.markProcessed(p, s, quality);
        return { project_id: p.id, scan_id: s.id, version: st.version };
      };
    })();
    return this.start(st, s, "process_track", "Tracking…", secondsFor(quality), work, "track");
  }

  private startStraighten(p: Project, s: Scan): Job {
    const st = this.ensure(p, s);
    this.guard(st, s);
    this.needRecording(s);
    if (st.stages.track.state !== "done") throw new HttpError(409, "This step needs “Follow the camera” to have finished.", "Run “Follow the camera” first, or press Make mesh.");
    const self = this;
    const work = (function* (): JobWork {
      const r = yield* self.straightenWork(s, st.voxel, st.quality, true, 0, 0.97);
      yield* tick(0.97, 1, 2, () => (r.mesh ? "Writing PLY and STL" : "Done"));
      return () => {
        self.straightenDone(st, r, nowIso());
        if (r.mesh) {
          st.straightened = true;
          self.newBase(st, r.mesh, "straighten");
        }
        return { project_id: p.id, scan_id: s.id, version: st.version, loops: r.loops };
      };
    })();
    return this.start(st, s, "process_straighten", "Straightening…", 4, work, "straighten");
  }

  /** The mock's meshes have no laser cloud of their own: refining finds they already agree. */
  private startRefine(p: Project, s: Scan): Job {
    const st = this.ensure(p, s);
    this.guard(st, s);
    this.needRecording(s);
    if (st.stages.track.state !== "done" || !st.base) throw new HttpError(409, "This step needs “Follow the camera” to have finished.", "Run “Follow the camera” first, or press Make mesh.");
    const self = this;
    const work = (function* (): JobWork {
      yield* tick(0, 0.3, 2, () => "Reading the laser points");
      yield* tick(0.3, 0.6, 2, () => "Refining: working out where the surface must move");
      yield* tick(0.6, 1, 2, () => "Refining: fitting the surface to the laser lines");
      return () => {
        st.stages.refine = self.refineSkipped(st, s, st.base!.stage);
        return { project_id: p.id, scan_id: s.id, version: st.version };
      };
    })();
    return this.start(st, s, "process_refine", "Refining with the laser lines…", 2.5, work, "refine");
  }

  /** The mock has no frames to measure against: the stage reports plausible numbers and keeps the mesh. */
  private startSpacetime(p: Project, s: Scan): Job {
    const st = this.ensure(p, s);
    this.guard(st, s);
    this.needRecording(s);
    if (st.stages.track.state !== "done" || !st.base) throw new HttpError(409, "This step needs “Follow the camera” to have finished.", "Run “Follow the camera” first, or press Make mesh.");
    const self = this;
    const work = (function* (): JobWork {
      yield* tick(0, 0.15, 2, () => "Reading the frames");
      yield* tick(0.15, 0.95, 5, (f) => `Refining: searching along the normals (${Math.min(3, 1 + Math.floor(f * 3))} of 3)`);
      yield* tick(0.95, 1, 1, () => "Saving the mesh");
      return () => {
        const source = st.base!.stage === "spacetime" ? (st.stages.spacetime.source ?? "track") : st.base!.stage === "refine" ? (st.stages.refine.source ?? "track") : st.base!.stage;
        const frames = 120;
        const covered = 38 + (seedOf(s.id) % 20);
        st.stages.spacetime = {
          ...st.stages.spacetime, state: "done", when: nowIso(), job_id: null, source, frames, patches: 41_000, kept: 16_500,
          covered_pct: covered, moved_mm: 0.11, device: "gpu",
          summary: `Measured ${covered} % of the surface against ${frames} frames (16,500 patches, on the graphics card); it moved by up to 0.11 mm (95 %)`,
        };
        st.stages.refine = freshStages().refine;
        self.newBase(st, st.base!.mesh, "spacetime");
        return { project_id: p.id, scan_id: s.id, version: st.version };
      };
    })();
    return this.start(st, s, "process_spacetime", "Refining from the images…", 3, work, "spacetime");
  }

  private startFuse(p: Project, s: Scan, voxelIn: unknown): Job {
    const st = this.ensure(p, s);
    const voxel = num(voxelIn);
    if (voxel === undefined || voxel < 0.25 || voxel > 10) return this.bad("The mesh detail must be between 0.25 and 10 mm.", "0.5, 1 or 2 mm are the usual sizes.");
    this.guard(st, s);
    this.needRecording(s);
    if (st.stages.track.state !== "done") throw new HttpError(409, "This step needs “Follow the camera” to have finished.", "Run “Follow the camera” first, or press Make mesh.");
    const self = this;
    const work = (function* (): JobWork {
      yield* tick(0, 0.05, 2, () => "Loading the poses");
      const mesh = yield* run(scanMesh({ voxel, noise: noiseFor(st.quality, st.straightened), seed: seedOf(s.id) }), 0.05, 0.96, `Building the surface at ${mm(voxel)} mm and making the mesh`);
      yield* tick(0.96, 1, 2, () => "Writing PLY and STL");
      return () => {
        st.voxel = voxel;
        self.fuseDone(st, voxel, mesh, nowIso());
        self.newBase(st, mesh, "fuse");
        return { project_id: p.id, scan_id: s.id, version: st.version };
      };
    })();
    return this.start(st, s, "process_fuse", "Building the surface…", voxel <= 0.5 ? 5 : 3, work, "fuse");
  }

  // ---------------------------------------------------------------- recipes
  private startRecipe(p: Project, s: Scan, body: Record<string, unknown>): Job {
    const st = this.ensure(p, s);
    const recipe = this.recipes.find((x) => x.id === body.recipe_id);
    if (!recipe) throw new HttpError(404, `No recipe “${String(body.recipe_id)}”`, "It may have been deleted: reload the list.");
    const scope = body.scope as RecipeScope;
    if (scope !== "edits" && scope !== "all") this.bad(`Unknown scope “${String(body.scope)}”`, "Use edits or all.");
    this.guard(st, s);
    const busy = `Applying “${recipe.name}”…`;
    if (scope === "all") this.needRecording(s);
    if (scope === "all") {
      // as the engine: the scan is "processing" until the run is done, then as it was after a cancel or failure
      const prev = s.status;
      s.status = "processing";
      return this.allJob(st, p, s, "process_recipe", recipe.settings, recipe.ops, busy, prev, secondsFor(normalizeQuality(recipe.settings.quality) ?? "standard") + 1, null);
    }
    if (!st.base) throw new HttpError(409, "There's no mesh to edit yet", "Apply “Everything”, or run “Follow the camera” first.");
    const base = st.base.mesh;
    const self = this;
    const work = (function* (): JobWork {
      const r = yield* self.opsWork(base, recipe.ops, 0.02, 0.96);
      yield* tick(0.96, 1, 2, () => "Writing PLY and STL");
      return () => {
        self.commitOps(st, r);
        return { project_id: p.id, scan_id: s.id, version: st.version };
      };
    })();
    return this.start(st, s, "process_recipe", busy, 1 + 0.8 * recipe.ops.length, work, null, null, { scope: "edits", recipe_id: recipe.id, recipe_name: recipe.name });
  }

  private *opsWork(start: TriMesh, ops: RecipeOp[], a: number, b: number): Generator<WorkStep, { entries: EditEntry[]; meshes: TriMesh[] }, void> {
    let m = start;
    const entries: EditEntry[] = [];
    const meshes: TriMesh[] = [];
    for (let i = 0; i < ops.length; i++) {
      const o = ops[i];
      const t0 = performance.now();
      let removed: number | undefined;
      let params = { ...o.params };
      if (o.op === "remove_table") {
        // as the engine: a scan without a table skips the step, and the rest runs
        const margin = tableMargin(o.params) ?? MOCK_MARGIN_MM;
        const r = mockTable(m.positions, m.indices, TABLE_PLANE, margin, tableKeep(o.params) ?? []);
        if (!r.ok) continue;
        removed = r.faces.length;
        params = { margin_mm: margin };
      }
      const next = yield* run(this.applyOp(m, o), a + ((b - a) * i) / ops.length, a + ((b - a) * (i + 1)) / ops.length, doing(o.op));
      if (!next.indices.length) throw new Error(`“${label(o.op, o.params)}” would leave no triangles, so nothing was changed.`);
      entries.push({
        id: uid("e-"),
        op: o.op,
        params,
        label: label(o.op, o.params, removed),
        created: nowIso(),
        triangles_after: next.indices.length / 3,
        ms: Math.round(performance.now() - t0),
        ...(o.op === "remove_floaters" ? removedFields(next, o.params) : {}), // U14, R23
      });
      meshes.push(next);
      m = next;
    }
    return { entries, meshes };
  }

  private commitOps(st: Studio, r: { entries: EditEntry[]; meshes: TriMesh[] }) {
    st.edits = r.entries;
    st.faces.clear();
    st.snaps.clear();
    st.cursor = r.entries.length;
    r.meshes.forEach((m, i) => this.remember(st, i + 1, m));
    this.setCurrent(st, r.meshes.length ? r.meshes[r.meshes.length - 1] : st.base!.mesh);
  }

  /**
   * Track → straighten → fuse with a recipe's settings, then its edits. A stage's mesh is only
   * made when no later stage replaces it. `jobId` marks each stage running as it starts.
   */
  private *pipeline(st: Studio, s: Scan, settings: RecipeSettings, ops: RecipeOp[], jobId: string | null): Generator<WorkStep, () => void, void> {
    const q = settings.quality;
    const doStraighten = settings.straighten === "auto";
    const doRefine = settings.refine !== "off";
    // the parts' spans of the progress, as the engine's plan (UX_PLAN R18: their measured shares of a Make mesh's time,
    // the parts that do not run left out and the rest scaled)
    const plan = mockPlan(doStraighten, doRefine, ops.length > 0);
    const part = (k: MakingPart["stage"]) => plan.find((x) => x.stage === k);
    // as the engine since UX_PLAN R2: the run is built beside the scan's stages (`making`), one stage running at a time;
    // the stages themselves change only when the run takes their place
    if (jobId) st.making = { stages: {}, plan, t0: performance.now() };
    let last: StageId | null = null;
    const finish = (state: StageState = "done", summary: string | null = null) => {
      const mk = st.making;
      if (!jobId || !mk || !last) return;
      const cur = mk.stages[last];
      mk.stages[last] = { state, summary, started: cur?.started ?? null, seconds: cur ? Math.round((performance.now() - cur.t) / 100) / 10 : null, t: cur?.t ?? 0 };
      last = null;
    };
    const mark = (id: StageId) => {
      const mk = st.making;
      if (!jobId || !mk) return;
      finish();
      mk.stages[id] = { state: "running", summary: null, started: nowIso(), seconds: null, t: performance.now() };
      last = id;
      this.broadcast(st);
    };
    const willStraighten = doStraighten && mockTrajectory(s.duration_s, seedOf(s.id)).loops.length > 0;
    let voxel = voxelFor(q);
    const willFuse = settings.voxel_mm !== null && settings.voxel_mm !== voxel;
    const T = part("track")!;
    const S = part("straighten");
    const trackEnd = willFuse && !S ? T.from + 0.7 * (T.to - T.from) : T.to;
    mark("track");
    const tr = yield* this.trackWork(s, q, !willStraighten && !willFuse, T.from, trackEnd);
    const trackWhen = nowIso();
    finish("done", this.trackSummary(s, tr.tracked));
    let mesh = tr.mesh;
    let baseStage: StageId = "track";
    let str: { loops: number; mm: number; deg: number } | null = null;
    // Straighten fuses again inside its own share (a fuse at another mesh detail too)
    const fuseFrom = S ? (willFuse ? S.from + 0.5 * (S.to - S.from) : S.to) : trackEnd;
    const fuseTo = S ? S.to : T.to;
    if (S) {
      mark("straighten");
      const r = yield* this.straightenWork(s, voxel, q, !willFuse, S.from, fuseFrom);
      str = r;
      finish(r.loops ? "done" : "skipped", this.straightenSummary(r));
      if (r.mesh) {
        mesh = r.mesh;
        baseStage = "straighten";
      }
    }
    const straightened = !!str && str.loops > 0;
    if (willFuse) {
      mark("fuse");
      voxel = settings.voxel_mm!;
      mesh = yield* run(scanMesh({ voxel, noise: noiseFor(q, straightened), seed: seedOf(s.id) }), fuseFrom, fuseTo, `Building the surface at ${mm(voxel)} mm`);
      finish("done", `Mesh detail ${mm(voxel)} mm: ${int(mesh.indices.length / 3)} triangles.`);
      baseStage = "fuse";
    }
    const R = part("refine");
    let refined: RefineStage | null = null;
    if (R) {
      // the demo's meshes have no laser cloud of their own: refining finds they already agree (as startRefine)
      mark("refine");
      yield* tick(R.from, R.from + 0.5 * (R.to - R.from), 2, () => "Refining: working out where the surface must move");
      yield* tick(R.from + 0.5 * (R.to - R.from), R.to, 2, () => "Refining: fitting the surface to the laser lines");
      refined = this.refineSkipped(st, s, baseStage);
      finish("skipped", refined.summary);
    }
    const base = mesh!;
    const E = part("edits");
    const r = yield* this.opsWork(base, ops, E ? E.from : 0.97, 0.97);
    yield* tick(0.97, 1, 2, () => "Writing PLY and STL");
    return () => {
      if (refined) st.stages.refine = { ...refined, when: nowIso() };
      const when = nowIso();
      st.quality = q;
      st.voxel = voxel;
      st.straightened = straightened;
      this.trackDone(st, s, q, tr.tracked, trackWhen);
      if (str) this.straightenDone(st, str, when);
      else st.stages.straighten = { state: "skipped", summary: "Skipped by the recipe: the camera path from “Follow the camera” is used as it is.", when, job_id: null, loops: null, correction_mm: null, correction_deg: null, tags: null };
      if (willFuse) this.fuseDone(st, voxel, base, when);
      else st.stages.fuse = freshStages().fuse;
      st.stages.spacetime = freshStages().spacetime;
      st.base = { mesh: base, stage: baseStage };
      this.commitOps(st, r);
    };
  }

  private allJob(
    st: Studio,
    p: Project,
    s: Scan,
    kind: string,
    settings: RecipeSettings,
    ops: RecipeOp[],
    busy: string,
    prevStatus: Scan["status"] | null,
    minSeconds: number,
    result: (() => Record<string, unknown>) | null,
  ): Job {
    const holder: { id: string | null } = { id: null };
    const self = this;
    // R2: built beside the scan's mesh, which stays its mesh until the new one is done (and after a cancel or failure)
    const hadMesh = !!st.current;
    const work = (function* (): JobWork {
      const commit = yield* self.pipeline(st, s, settings, ops, holder.id);
      return () => {
        const mk = st.making;
        commit();
        // R17: how long the whole run took, every stage and edit
        st.made = {
          job_id: holder.id ?? "",
          kind,
          when: nowIso(),
          seconds: mk ? Math.round((performance.now() - mk.t0) / 100) / 10 : 0,
          stages: Object.fromEntries(Object.entries(mk?.stages ?? {}).flatMap(([k, v]) => (v && v.seconds !== null ? [[k, v.seconds]] : []))),
        };
        // ENGINE_PLAN X5: the hint is for thin walls only; the demo's scans that would have them get it at 1 mm
        const voxel = settings.voxel_mm ?? 1;
        const walls = /sheet|thin|wall/i.test(s.name);
        // X5 step 2: with the scan's choice on, at 1 mm and not at Preview, the demo's thin walls are made finer
        const fine = self.fineWalls.get(s.id) === true;
        const acted = fine && walls && voxel === 1 && settings.quality !== "preview";
        if (fine) {
          const secs = Math.max(1, Math.round(0.12 * st.made.seconds * 10) / 10);
          st.made.fine_walls = acted
            ? { chosen: true, acted: true, why: null, share: 0.028, regions: 3, seconds: secs, kept_mb: 914.1,
                line: `The thin walls were made finer: 2.8 % of the surface on 3 walls, at mesh detail 0.5 mm, in ${secs.toFixed(0)} s. The rest of the mesh is as Make mesh made it.`,
                action: "Make the mesh again without this" }
            : { chosen: true, acted: false, why: settings.quality === "preview" ? "preview" : voxel !== 1 ? "mesh_detail" : "no_thin_walls", share: null, regions: null, seconds: null, kept_mb: null,
                line: settings.quality === "preview"
                  ? "Make only the thin walls finer was on for this scan. It does not run at Preview quality, so the mesh was made without it."
                  : voxel !== 1
                    ? `Make only the thin walls finer was on for this scan. It was measured at mesh detail 1 mm only and this mesh is made at ${voxel} mm, so the mesh was made without it.`
                    : "Make only the thin walls finer was on for this scan. No thin walls were found in the mesh, so it was left as it is." };
        }
        if (walls && voxel > 0.5)
          st.made.thin_parts = acted
            ? { ...demoThinPartsHint(st.made.seconds, 250_000, voxel, self.thinDismissed.has(s.id)), suggest: false, why_not: "walls_made_finer", words: null }
            : demoThinPartsHint(st.made.seconds, st.current ? st.current.indices.length / 3 : 250_000, voxel, self.thinDismissed.has(s.id), settings.quality === "preview" ? undefined : 117);
        self.markProcessed(p, s, settings.quality);
        const j = holder.id ? self.host.job(holder.id) : undefined;
        if (j) j.mesh_kept = false; // the new mesh took the earlier one's place
        if (kind === "process_scan") self.host.log("info", `Mesh ready: “${s.name}”.`);
        return result ? result() : { project_id: p.id, scan_id: s.id, version: st.version };
      };
    })();
    // the engine's notices when the run ends otherwise (ohs/server/processing.py, make_mesh and _stage_job)
    const recipeName = kind === "process_recipe" ? busy.replace(/^Applying “|”…$/g, "") : "";
    const ends = {
      fail: (error: string) => {
        const kept = hadMesh;
        // the engine's fixed words say what failed and that the recording is safe: they stand alone (failure_notice)
        const fixed = (Object.values(FAILURE_TEXT) as string[]).includes(error);
        if (kind === "process_scan")
          self.host.log("error", kept ? `Making the mesh again failed. ${fixed ? "" : `${error} `}The earlier mesh is kept as it was, with its edits; your recording is safe.` : fixed ? error : `Making the mesh failed. ${error} Your recording is safe: try Make mesh again, or at Preview quality.`);
        else self.host.log("error", `The recipe ${recipeName} failed. ${error}${kept ? " The earlier mesh is kept as it was." : ""}`);
      },
      cancel: () => {
        if (kind === "process_scan") self.host.log("info", hadMesh ? "Making the mesh again was cancelled. The earlier mesh is kept as it was, with its edits." : "Making the mesh was cancelled. Your recording is safe.");
      },
    };
    const extra = { mesh_kept: hadMesh, ...(kind === "process_recipe" ? { scope: "all", recipe_name: recipeName } : { quality: settings.quality }) };
    const job = this.start(st, s, kind, busy, minSeconds, work, null, prevStatus, extra, ends);
    holder.id = job.id; // before the first tick runs the work
    return job;
  }

  /** The scan has a mesh: its M1 result points at the current files. */
  private markProcessed(p: Project, s: Scan, quality: ProcessQuality) {
    const base = `/api/projects/${encodeURIComponent(p.id)}/scans/${encodeURIComponent(s.id)}/files`;
    s.status = "processed";
    s.result = {
      mesh_url: `${base}/mesh.ply`,
      stl_url: `${base}/mesh.stl`,
      laser_points_url: `${base}/laser_points.ply`,
      // its own calibration status in short (H4): the mock's processing finds nothing off
      report: {
        mode: s.mode,
        quality,
        frames: { processed: s.n_frames, tracked: Math.round(s.n_frames * 0.93) },
        health_status: MOCK_SCAN_VALID,
        warnings: mockPathCheck(s.name, s.n_frames).warnings.map((w) => w.replace(/without a GPU/g, "without a graphics card")),
        path_check: { state: mockPathCheck(s.name, s.n_frames).path_check.state },
      },
    };
    (s as Scan & { quality?: ProcessQuality }).quality = quality;
    p.modified = nowIso();
  }

  // ---------------------------------------------------------------- jobs
  /** Start a job of this scan: busy, the stage running, and on failure / cancel everything as it was. */
  private start(
    st: Studio,
    s: Scan,
    kind: string,
    busy: string,
    minSeconds: number,
    work: JobWork,
    stageId: StageId | null,
    prevStatus: Scan["status"] | null = null,
    extra: Record<string, unknown> = {},
    ends: { fail?: (error: string) => void; cancel?: () => void } = {},
  ): Job {
    const before: Stages = { track: { ...st.stages.track }, straighten: { ...st.stages.straighten }, fuse: { ...st.stages.fuse }, spacetime: { ...st.stages.spacetime }, refine: { ...st.stages.refine } };
    let restore = prevStatus;
    if (!st.current && s.status !== "processing") {
      restore = s.status;
      s.status = "processing";
    }
    const self = this;
    const end = () => {
      st.busy = null;
      st.jobId = null;
      st.making = null;
    };
    const job = this.host.startWorkJob(kind, {
      minSeconds,
      work: (function* (): JobWork {
        // while a run is built beside the mesh, its state goes out now and then (as the engine's `process` message
        // with every job update), so the time left for the whole job (`making.left_s`) stays current
        let sent = 0;
        for (;;) {
          const r = work.next();
          if (r.done) {
            const commit = r.value;
            return () => {
              const out = commit();
              end();
              self.broadcast(st);
              return out;
            };
          }
          if (st.making && performance.now() - sent > 400) {
            sent = performance.now();
            self.broadcast(st);
          }
          yield r.value;
        }
      })(),
      onFail: (error) => {
        end();
        st.stages = before;
        const when = nowIso();
        if (stageId) patchStage(st, stageId, { state: "failed", summary: error, when, job_id: null });
        if (!st.current && (kind === "process_scan" || kind === "process_recipe" || stageId === "track")) {
          patchStage(st, "track", { state: "failed", summary: error, when, job_id: null });
          s.status = "failed";
        } else if (restore) s.status = restore;
        ends.fail?.(error);
        this.broadcast(st);
      },
      onCancel: () => {
        end();
        st.stages = before;
        if (restore) s.status = restore;
        ends.cancel?.();
        this.broadcast(st);
      },
      extra: { project_id: st.pid, scan_id: st.sid, ...extra },
    });
    st.busy = busy;
    st.jobId = job.id;
    if (stageId) patchStage(st, stageId, { state: "running", job_id: job.id });
    this.broadcast(st);
    return job;
  }

  private createRecipe(body: Record<string, unknown>): Recipe {
    const name = typeof body.name === "string" ? body.name.trim() : "";
    if (!name) this.bad("The recipe needs a name", "e.g. “Shiny brackets”.");
    if (this.recipes.some((r) => r.name.toLowerCase() === name.toLowerCase()))
      throw new HttpError(409, `A recipe called “${name}” already exists`, "Pick another name, or delete the old one first.");
    const description = typeof body.description === "string" ? body.description.trim() : "";
    let settings: RecipeSettings;
    let ops: RecipeOp[];
    const from = body.from_scan as { project_id?: unknown; scan_id?: unknown } | undefined;
    if (from && typeof from === "object") {
      const hit = this.find(String(from.project_id ?? ""), String(from.scan_id ?? ""));
      if (!hit) throw new HttpError(404, "That scan doesn't exist", "Save the recipe from a scan in a project.");
      const st = this.ensure(hit.project, hit.scan);
      settings = {
        quality: normalizeQuality(st.stages.track.quality) ?? "standard",
        straighten: st.stages.straighten.state === "skipped" ? "off" : "auto",
        voxel_mm: st.stages.fuse.state === "done" ? st.stages.fuse.voxel_mm : null,
      };
      ops = st.edits
        .slice(0, st.cursor)
        .filter((e) => e.op !== "delete_faces" && e.op !== "keep_faces")
        .map((e) => ({ op: e.op as RecipeOp["op"], params: { ...e.params } }));
    } else {
      const set = body.settings as Partial<RecipeSettings> | undefined;
      const quality = normalizeQuality(set?.quality);
      if (!quality) return this.bad("Give the recipe's settings (quality standard, best or preview)");
      settings = { quality, straighten: set?.straighten === "off" ? "off" : "auto", voxel_mm: typeof set?.voxel_mm === "number" ? set.voxel_mm : null };
      if (!Array.isArray(body.ops)) return this.bad("Give the recipe's ops (a list)");
      ops = (body.ops as RecipeOp[]).map((o) => {
        if (!OPS.includes(o.op) || (o.op as MeshOp) === "delete_faces" || (o.op as MeshOp) === "keep_faces")
          this.bad(`A recipe can't hold “${String(o.op)}”`, "Selections only fit one scan.");
        return { op: o.op, params: { ...(o.params ?? {}) } };
      });
    }
    const r: Recipe = { id: uid("r-"), name, description, builtin: false, settings, ops };
    this.recipes.push(r);
    return r;
  }
}
