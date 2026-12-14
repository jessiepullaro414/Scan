/**
 * Checks for the demo engine's stress check and lighter parts (`npm test`; `stress.ts`): the table of materials, the
 * 409 with the setting off, a face grown from a click on a closed box (the flat end only, or within a radius), the
 * engine's refusals in its words, the check as a job with the engine's progress messages, its answer (the estimate,
 * the plastic warning, no demo warning about open edges on a closed part), the maps as float32 per vertex with the
 * mesh version (safety capped at 1000, largest at the holds), the faces byte per face, "the mesh has changed",
 * "Make it lighter" with its answer and STL file, and its lattice refusal.
 * Plain TypeScript that Node runs as it is (type stripping), no test framework: a failed check throws.
 */
import type { Job, LightAnswer, StressCheckView, StressSummary } from "../types";
import { HttpError, type WorkJobSpec } from "./host.ts";
import { MOCK_MATERIALS, MockStress, pyG, topology, growFace, type StressEngine } from "./stress.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`stress.test (mock): ${what}`);
}

/** A closed box 100 x 20 x 10 mm from x = 0, split in squares of `step` mm, its vertices shared (no open edges). */
function box(step = 2.5) {
  const size = [100, 20, 10];
  const P: number[] = [];
  const I: number[] = [];
  const idx = new Map<string, number>();
  const vert = (p: number[]) => {
    const k = p.map((x) => x.toFixed(4)).join(",");
    let i = idx.get(k);
    if (i === undefined) {
      i = P.length / 3;
      idx.set(k, i);
      P.push(p[0], p[1] - 10, p[2]);
    }
    return i;
  };
  // each face: the axis it is normal to, which side, the two axes across it (ordered so the normal points out)
  for (const [ax, side] of [[0, 0], [0, 1], [1, 0], [1, 1], [2, 0], [2, 1]] as const) {
    let u = (ax + 1) % 3,
      v = (ax + 2) % 3;
    if (side === 0) [u, v] = [v, u];
    const nu = Math.round(size[u] / step),
      nv = Math.round(size[v] / step);
    const at = (i: number, j: number) => {
      const p = [0, 0, 0];
      p[ax] = side * size[ax];
      p[u] = (i * size[u]) / nu;
      p[v] = (j * size[v]) / nv;
      return vert(p);
    };
    for (let i = 0; i < nu; i++)
      for (let j = 0; j < nv; j++) {
        const a = at(i, j),
          b = at(i + 1, j),
          c = at(i + 1, j + 1),
          d = at(i, j + 1);
        I.push(a, b, c, a, c, d);
      }
  }
  return { positions: new Float32Array(P), indices: new Uint32Array(I) };
}

const said = (f: () => unknown): HttpError | null => {
  try {
    f();
  } catch (e) {
    if (e instanceof HttpError) return e;
    throw e;
  }
  return null;
};

// ---------------------------------------------------------------- Python's {:g}, the box, growing a face
{
  check(pyG(50) === "50" && pyG(0.4999) === "0.4999" && pyG(1e7) === "1e+07" && pyG(-1e-12) === "-1e-12" && pyG(0) === "0", "Python's {:g}");
  const m = box();
  const t = topology(m);
  check(t.open === 0 && t.nonManifold === 0, `the box is closed: ${t.open} open, ${t.nonManifold} shared by more`);
  check(Math.abs(t.volume - 20000) < 1e-3, `its volume: ${t.volume}`);
  const end = growFace(t, [0, 0, 5], "flat", null);
  let area = 0,
    n = 0;
  for (let f = 0; f < t.nF; f++)
    if (end[f]) {
      area += t.A[f];
      n++;
    }
  check(Math.abs(area - 200) < 1e-6, `the end at x = 0 alone: ${area} mm² in ${n} triangles`);
  const near = growFace(t, [0, 0, 5], "flat", 4);
  let a2 = 0;
  for (let f = 0; f < t.nF; f++) if (near[f]) a2 += t.A[f];
  check(a2 > 0 && a2 < 80, `within 4 mm: ${a2} mm²`);
  const curved = growFace(t, [50, 0, 10], "smooth", null);
  let a3 = 0;
  for (let f = 0; f < t.nF; f++) if (curved[f]) a3 += t.A[f];
  check(Math.abs(a3 - 2000) < 1e-6, `a box's top grown as a curved face stops at its edges: ${a3}`);
}

// ---------------------------------------------------------------- the routes
{
  const S = new MockStress();
  let on = false;
  let version: number | null = 3;
  const jobs: { kind: string; spec: WorkJobSpec; messages: string[] }[] = [];
  const engine: StressEngine = {
    on: () => on,
    version: () => version,
    mesh: () => (version === null ? null : MESH),
    names: () => ({ part: "Bracket", scan: "Scan 1" }),
    startWorkJob: (kind, spec) => {
      jobs.push({ kind, spec, messages: [] });
      return { id: `j${jobs.length}`, kind, state: "queued", progress: 0, message: "", result: null, error: null, created: "" } as Job;
    },
    pid: "p1",
    sid: "s1",
  };
  const MESH = box();
  const key = "p1/s1";
  /** Runs the last job to its end: its result, or its error ("detail hint", as the engine's). */
  const finish = (): { result: Record<string, unknown> | null; error: string | null; messages: string[] } => {
    const j = jobs[jobs.length - 1];
    try {
      for (;;) {
        const s = j.spec.work.next();
        if (s.done) return { result: s.value(), error: null, messages: j.messages };
        j.messages.push(s.value.message);
      }
    } catch (e) {
      return { result: null, error: (e as Error).message, messages: j.messages };
    }
  };
  const call = async (method: string, seg: string[], body: Record<string, unknown> = {}) => {
    const r = S.route(method, key, seg, body, engine);
    if (!r) throw new Error(`no route for ${method} ${seg.join("/")}`);
    return r;
  };

  // the table: always
  const mats = S.materials().materials;
  check(mats.length === 7 && mats.map((x) => x.key).join(",") === "pla,petg,abs,pa12,alsi10mg,316l,ti64", "the seven materials");
  check(mats.find((x) => x.key === "ti64")!.yield_mpa === 950 && mats.every((x) => x.note.length > 10), "their values and notes");
  check(MOCK_MATERIALS[0].process === "plastic" && MOCK_MATERIALS[6].process === "metal", "plastic and metal");

  // off
  const off = said(() => S.route("POST", key, ["face"], { point: [0, 0, 5] }, engine));
  check(off?.status === 409 && off.detail === "The stress check is off in the settings." && off.hint === 'Turn on "Stress check and lighter parts" in Settings to use it.', `off: ${off?.detail}`);
  check(said(() => S.route("GET", key, [], {}, engine))?.status === 409, "GET with the setting off: 409");
  on = true;

  // a face
  const face = (await (await call("POST", ["face"], { point: [0, 0, 5], kind: "flat" })).json()) as { version: number; faces: number[]; area_mm2: number };
  check(face.version === 3 && face.faces.length === 64 && face.area_mm2 === 200, `the end face: ${face.faces.length} faces, ${face.area_mm2} mm²`);
  check(said(() => S.route("POST", key, ["face"], { point: [0, 0], kind: "flat" }, engine))?.detail === "The point must be three numbers.", "a point of two numbers");
  check(said(() => S.route("POST", key, ["face"], { point: [0, 0, 5], kind: "round" }, engine))?.detail === "A face's face is 'flat' or 'smooth'.", "a kind of face not known");

  // nothing yet
  const none = said(() => S.route("GET", key, [], {}, engine));
  check(none?.status === 404 && none.detail === "This scan has no stress check yet." && none.hint === "Run the stress check first.", "no check yet: 404");
  check(said(() => S.route("GET", key, ["lighter"], {}, engine))?.detail === "This scan has no lighter part yet.", "no lighter part yet: 404");

  // the refusals
  const hold = { point: [0, 0, 5], kind: "flat" };
  const push = { point: [100, 0, 5], kind: "flat", force_n: 20 };
  const r1 = said(() => S.start(key, { material: "pla", holds: [], loads: [push] }, engine));
  check(r1?.status === 422 && r1.detail === "The part is not held anywhere." && r1.hint === "Pick at least one face where it is held.", "not held");
  check(said(() => S.start(key, { material: "pla", holds: [hold], loads: [] }, engine))?.detail === "Nothing pushes on the part.", "nothing pushes");
  const r3 = said(() => S.start(key, { material: "steel", holds: [hold], loads: [push] }, engine));
  check(r3?.detail === "No material by that name." && r3.hint === "Choose one from the list: pla, petg, abs, pa12, alsi10mg, 316l, ti64.", `no such material: ${r3?.hint}`);
  const r4 = said(() => S.start(key, { material: "pla", holds: [hold], loads: [{ ...push, force_n: 2e7 }] }, engine));
  check(r4?.detail === "The force must be above 0 and at most 1e+07." && r4.hint === "Change the force.", `too much force: ${r4?.detail}`);
  const r5 = said(() => S.start(key, { material: "pla", overrides: { poisson: 0.5 }, holds: [hold], loads: [push] }, engine));
  check(r5?.detail === "The Poisson's ratio must be above -1e-12 and at most 0.4999.", `Poisson's ratio: ${r5?.detail}`);
  const many = Array.from({ length: 17 }, () => hold);
  check(said(() => S.start(key, { material: "pla", holds: many, loads: [push] }, engine))?.detail === "At most 16 held and 16 pushed faces.", "too many faces");
  check(jobs.length === 0, "no job for a refusal");

  // the check
  const req = { material: "pla", overrides: { yield_mpa: 40 }, holds: [hold], loads: [push] };
  const job = S.start(key, req, engine);
  check(job.kind === "stress_check" && jobs[0].spec.extra?.project_id === "p1" && jobs[0].spec.extra?.scan_id === "s1", "a stress_check job, its scan named");
  const done = finish();
  check(done.error === null, `the check ran: ${done.error}`);
  check(done.messages[0] === "cutting the part into cubes" && /^solving on [\d,]+ cubes$/.test(done.messages[1]) && done.messages.includes("reading the stress at the surface") && done.messages[done.messages.length - 1] === "done", `the engine's progress messages: ${done.messages.slice(0, 3).join(" | ")}`);
  const res = done.result as { project_id: string; scan_id: string; version: number; summary: StressSummary };
  check(res.project_id === "p1" && res.scan_id === "s1" && res.version === 3, "its result names the scan and the version");
  const s = res.summary;
  check(s.material.key === "pla" && s.material.yield_mpa === 40, "the material as changed");
  check(s.estimate.startsWith("An estimate: linear elastic") && s.warnings.some((w) => w.startsWith("Printed plastic is weaker across its layers")), "the estimate and the plastic warning");
  check(!s.warnings.some((w) => w.includes("not closed")), "a closed box: no word on open edges");
  check(s.max_von_mises_mpa > 0 && s.max_von_mises_away_mpa !== null && s.max_von_mises_away_mpa < s.max_von_mises_mpa, `stress away from the holds below the largest: ${s.max_von_mises_away_mpa} < ${s.max_von_mises_mpa}`);
  check(s.min_safety !== null && Math.abs(s.min_safety - 40 / s.max_von_mises_mpa) < 1e-3, "lowest safety = yield / largest stress");
  check(Math.abs(s.held_area_mm2 - 200) < 1e-6 && Math.abs(s.pushed_area_mm2 - 200) < 1e-6, "the held and pushed areas");
  check(Math.abs(s.total_force_n[0] + 20) < 1e-6 && Math.abs(s.total_force_n[1]) < 1e-6, `into the face at x = 100: ${s.total_force_n}`);
  check(Math.abs(s.mass_g - 20 * 1.24) < 1e-6 && Math.abs(s.volume_mm3 - 20000) < 1e-3, `mass ${s.mass_g} g`);

  const view = (await (await call("GET", [])).json()) as StressCheckView;
  check(view.version === 3 && view.stale === false && view.request.material.yield_mpa === 40 && view.request.holds.length === 1, "GET: the answer and the request");

  const bin = async (name: string) => {
    const r = await call("GET", [`${name}.bin`]);
    return { version: r.headers.get("X-OHS-Mesh-Version"), values: new Float32Array(await r.arrayBuffer()) };
  };
  const nV = MESH.positions.length / 3;
  const vm = await bin("von_mises"),
    sf = await bin("safety"),
    disp = await bin("displacement");
  check(vm.version === "3" && vm.values.length === nV && sf.values.length === nV && disp.values.length === nV, `the maps: a float32 per vertex, version 3 (${vm.values.length}/${nV})`);
  check(sf.values.every((x) => x > 0 && x <= 1000), "safety capped at 1000");
  let iMax = 0;
  for (let i = 0; i < nV; i++) if (vm.values[i] > vm.values[iMax]) iMax = i;
  check(MESH.positions[3 * iMax] < 5, `the largest stress at the held end: x = ${MESH.positions[3 * iMax]}`);
  let farMove = 0,
    nearMove = Infinity;
  for (let i = 0; i < nV; i++) {
    if (MESH.positions[3 * i] > 95) farMove = Math.max(farMove, disp.values[i]);
    if (MESH.positions[3 * i] < 1e-6) nearMove = Math.min(nearMove, disp.values[i]);
  }
  check(nearMove === 0 && farMove > 0, `it moves away from the hold: ${nearMove} at it, ${farMove} at the far end`);
  const fb = await call("GET", ["faces.bin"]);
  const fbytes = new Uint8Array(await fb.arrayBuffer());
  check(fb.headers.get("X-OHS-Mesh-Version") === "3" && fbytes.length === MESH.indices.length / 3, "faces.bin: a byte per face");
  check(fbytes.filter((x) => x === 1).length === 64 && fbytes.filter((x) => x === 2).length === 64, "64 held, 64 pushed");
  check(said(() => S.route("GET", key, ["strain.bin"], {}, engine))?.status === 404, "a map not known: 404");

  // make it lighter
  const bad = said(() => S.lighten(key, { skin_mm: 60 }, engine));
  check(bad?.detail === "The skin must be above 0 and at most 50." && bad.hint === "Change the skin.", `skin too thick: ${bad?.detail}`);
  S.lighten(key, { wall_mm: 3, cell_mm: 8 }, engine);
  const noRoom = finish();
  check(noRoom.error === "A wall of 3 mm in cells of 8 mm leaves no room for a lattice. Make the cells larger, or the walls thinner.", `no room: ${noRoom.error}`);
  const lj = S.lighten(key, {}, engine);
  check(lj.kind === "stress_lighten", "a stress_lighten job");
  const ld = finish();
  check(ld.error === null && ld.messages[0] === "finding the inside" && ld.messages.includes("drawing the lattice") && ld.messages[ld.messages.length - 1] === "writing the STL file", `its progress: ${ld.messages.join(" | ")}`);
  const la = ld.result as LightAnswer & { project_id: string };
  check(la.project_id === "p1" && la.version === 3 && la.file === "lighter.stl" && la.bytes === 84 + 50 * (MESH.indices.length / 3), "its result: the file and its size");
  check(la.options.skin_mm === 2 && la.options.cell_mm === 8 && la.options.wall_mm === 1 && la.options.target_safety === 2, "the defaults 2, 8, 1, 2");
  const ls = la.summary;
  check(ls.mass_after_g < ls.mass_before_g && ls.saved_pct > 0 && ls.saved_pct < 100, `lighter: ${ls.mass_before_g} → ${ls.mass_after_g} g, ${ls.saved_pct} % saved`);
  check(ls.estimate.startsWith("The lattice's stiffness and strength are estimates"), "the lighter part's estimate");
  check(ls.warnings.some((w) => w.includes("closed cavities: an SLS, MJF or resin print")), "plastic: the cavities warning");
  const got = (await (await call("GET", ["lighter"])).json()) as LightAnswer;
  check(got.bytes === la.bytes && !("stl" in got), "GET lighter: the answer, not the file");
  const stl = await call("GET", ["lighter.stl"]);
  check((await stl.arrayBuffer()).byteLength === la.bytes && (stl.headers.get("content-disposition") ?? "").includes("Scan_1-lighter.stl"), "the STL file");

  // the mesh changes
  version = 4;
  const changed = said(() => S.route("GET", key, ["von_mises.bin"], {}, engine));
  check(changed?.status === 409 && changed.detail === "The mesh has changed since the stress check." && changed.hint === "Run the stress check again.", "the mesh changed: 409");
  const stale = (await (await call("GET", [])).json()) as StressCheckView;
  check(stale.stale === true && stale.version === 3, "GET: stale");
  check(said(() => S.lighten(key, {}, engine))?.status === 409, "lighten on a changed mesh: 409");

  // a metal check, a new check drops the lighter part
  version = 4;
  S.start(key, { material: "ti64", holds: [hold], loads: [{ ...push, direction: [0, 0, -1] }] }, engine);
  const metal = finish().result as { summary: StressSummary };
  check(!metal.summary.warnings.some((w) => w.startsWith("Printed plastic")), "metal: no plastic warning");
  check(Math.abs(metal.summary.total_force_n[2] + 20) < 1e-6, "a direction given: −Z");
  check(said(() => S.route("GET", key, ["lighter"], {}, engine))?.status === 404, "a new check drops the lighter part");

  // no mesh
  version = null;
  check(said(() => S.route("POST", key, ["face"], { point: [0, 0, 5] }, engine))?.detail === "This scan has no mesh yet.", "no mesh: 409");
}

console.log(`stress.test (mock): ${checks} checks passed`);
