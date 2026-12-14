/**
 * Checks for the stress check as the viewer shows it (`stress.ts`, `npm test`): the setting read from the settings, the
 * picked faces (numbers, names, the ceiling of 16), the request built from them (the direction left out for "into the
 * face", the radius only when given, the material's values only when changed), what stops a run in the engine's words,
 * a kept request read back, the lattice's room, the colours of the maps (the stress scale from grey to the largest
 * value, the safety factor's three bands at the target) and the numbers in words. Plain TypeScript that Node runs as it
 * is (type stripping), no test framework: a failed check throws.
 */
import type { StressMaterial, StressSummary } from "../api/types.ts";
import {
  bodyKey,
  canAdd,
  directionOf,
  directionVector,
  fmtMass,
  fmtMpa,
  fmtSafety,
  LIGHTEN_DEFAULTS,
  latticeProblem,
  lightenBody,
  loadBody,
  MAX_PICKS,
  materialOverrides,
  newPick,
  pickBody,
  pickName,
  picksProblem,
  rampRgb,
  restoreRequest,
  safetyBand,
  SAFETY_COLORS,
  scaleMax,
  stressBody,
  stressCheckOn,
  stressColors,
  stressReadout,
  summaryRows,
  type StressPick,
} from "./stress.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`stress.test: ${what}`);
}
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

// ---------------------------------------------------------------- the setting
check(stressCheckOn({ process: { stress_check: true } }), "on when process.stress_check is true");
check(!stressCheckOn({ process: { stress_check: false } }) && !stressCheckOn({ process: {} }) && !stressCheckOn(null) && !stressCheckOn({}), "off otherwise (an older engine has no such setting)");
check(!stressCheckOn({ process: { stress_check: "true" } }), "only a true boolean turns it on");

// ---------------------------------------------------------------- picks
let picks: StressPick[] = [];
const h1 = newPick(picks, "hold", [0, 0, 0]);
picks = [h1];
const l1 = newPick(picks, "load", [10, 0, 0]);
picks = [...picks, l1];
const h2 = newPick(picks, "hold", [0, 5, 0]);
picks = [...picks, h2];
check(h1.id === 1 && l1.id === 2 && h2.id === 3, "numbered after the others");
check(l1.force_n === 100 && l1.direction === "into" && l1.kind === "flat" && l1.radius_mm === null, "a pushed face starts at 100 N into a flat face");
check(pickName(picks, h2) === "Held 2" && pickName(picks, l1) === "Pushed 1", "named by kind, in the order picked");
check(canAdd(picks, "hold"), "room for more");
const many = Array.from({ length: MAX_PICKS }, (_, i) => ({ ...h1, id: i + 1 }));
check(!canAdd(many, "hold") && canAdd(many, "load"), "16 held faces: no more held, pushed still");

// ---------------------------------------------------------------- directions
check(directionVector("into") === null, "into the face: no direction sent");
check(same(directionVector("-y"), [0, -1, 0]) && same(directionVector("+z"), [0, 0, 1]), "an axis as a unit vector");
check(directionOf(null) === "into" && directionOf([0, 0, -2]) === "-z" && directionOf([1, 1, 0]) === null, "a kept direction read back");

// ---------------------------------------------------------------- the request
check(same(pickBody(h1), { point: [0, 0, 0], kind: "flat" }), "no radius: the whole face");
check(same(pickBody({ ...h1, kind: "smooth", radius_mm: 12 }), { point: [0, 0, 0], kind: "smooth", radius_mm: 12 }), "a radius when given");
check(same(loadBody(l1), { point: [10, 0, 0], kind: "flat", force_n: 100 }), "into the face: no direction key");
check(same(loadBody({ ...l1, direction: "+x", force_n: 250 }), { point: [10, 0, 0], kind: "flat", force_n: 250, direction: [1, 0, 0] }), "an axis: its vector");
const pla: StressMaterial = { key: "pla", name: "PLA (printed)", process: "plastic", E_mpa: 3500, poisson: 0.36, yield_mpa: 50, density_g_cm3: 1.24, note: "" };
check(materialOverrides(pla, {}) === null && materialOverrides(pla, { yield_mpa: 50 }) === null, "unchanged values: no overrides");
check(same(materialOverrides(pla, { yield_mpa: 40, E_mpa: NaN }), { yield_mpa: 40 }), "only finite values that differ");
const body = stressBody(pla, { density_g_cm3: 1.1 }, picks);
check(body.material === "pla" && same(body.overrides, { density_g_cm3: 1.1 }), "the material and its change");
check(body.holds.length === 2 && body.loads.length === 1 && same(body.loads[0], { point: [10, 0, 0], kind: "flat", force_n: 100 }), "held and pushed faces in order");
check(!("overrides" in stressBody(pla, {}, picks)), "no overrides key when nothing changed");
check(bodyKey(body) !== bodyKey(stressBody(pla, {}, picks)), "a changed material changes the key");

// ---------------------------------------------------------------- what stops a run (the engine's words)
check(picksProblem([]) === "The part is not held anywhere. Pick at least one face where it is held.", "no hold");
check(picksProblem([h1]) === "Nothing pushes on the part. Pick at least one face where it is pushed, with a force.", "no load");
check(picksProblem([h1, { ...l1, force_n: 0 }])!.startsWith("A force is zero"), "a zero force");
check(picksProblem(picks) === null, "held and pushed: it can run");

// ---------------------------------------------------------------- a kept request read back
{
  const r = restoreRequest(
    {
      material: { ...pla, yield_mpa: 42 },
      holds: [{ point: [1, 2, 3], kind: "smooth", radius_mm: 5 }],
      loads: [
        { point: [4, 5, 6], kind: "flat", force_n: 30, direction: [0, 1, 0] },
        { point: [7, 8, 9], force_n: 10, direction: [0.6, 0.8, 0] },
      ],
      max_cubes: null,
    },
    [pla],
  );
  check(r.material === "pla" && same(r.edits, { yield_mpa: 42 }), "the material and the value changed by hand");
  check(r.picks.length === 3 && r.picks[0].kind === "smooth" && r.picks[0].radius_mm === 5, "the held face as it was");
  check(r.picks[1].direction === "+y" && r.picks[1].force_n === 30, "a pushed face along an axis");
  check(r.picks[2].direction === "into" && !r.exact, "a direction along no axis: into the face, and said not exact");
}

// ---------------------------------------------------------------- Make it lighter
check(same(lightenBody(LIGHTEN_DEFAULTS), { skin_mm: 2, cell_mm: 8, wall_mm: 1, target_safety: 2 }), "the defaults 2, 8, 1, 2");
check(latticeProblem(LIGHTEN_DEFAULTS) === null, "1 mm walls in 8 mm cells leave room");
check(latticeProblem({ ...LIGHTEN_DEFAULTS, wall_mm: 3, cell_mm: 8 }) === "A wall of 3 mm in cells of 8 mm leaves no room for a lattice. Make the cells larger, or the walls thinner.", "the engine's refusal");

// ---------------------------------------------------------------- the colours
const id = Array.from({ length: 256 }, (_, i) => i); // sRGB stored as it is
check(same(rampRgb("von_mises", "light", 0), [0xd6, 0xd9, 0xde]) && same(rampRgb("von_mises", "light", 1), [0x9b, 0x1c, 0x1c]), "the stress scale: grey to deep red");
check(scaleMax(new Float32Array([1, 5, NaN, 3])) === 5 && scaleMax(new Float32Array([0, 0])) > 0, "the scale's end: the largest value, never 0");
{
  const values = new Float32Array([0, 10, NaN]);
  const c = stressColors({ quantity: "von_mises", values, max: 10, target: 2 }, "light", id, "#808080");
  check(same([...c.slice(0, 4)], [0xd6, 0xd9, 0xde, 255]) && same([...c.slice(4, 8)], [0x9b, 0x1c, 0x1c, 255]), "0 is grey, the largest deep red");
  check(c[11] === 0 && c[8] === 0x80, "no value: the grey with alpha 0 (drawn striped)");
}
check(safetyBand(0.8, 2) === "low" && safetyBand(1, 2) === "mid" && safetyBand(1.99, 2) === "mid" && safetyBand(2, 2) === "ok" && safetyBand(2.5, 3) === "mid", "the safety bands at the target");
{
  const c = stressColors({ quantity: "safety", values: new Float32Array([0.5, 1.5, 1000]), max: 1000, target: 2 }, "dark", id, "#808080");
  const hex = (o: number) => `#${[...c.slice(o, o + 3)].map((v) => v.toString(16).padStart(2, "0")).join("")}`;
  check(hex(0) === SAFETY_COLORS.dark.low && hex(4) === SAFETY_COLORS.dark.mid && hex(8) === SAFETY_COLORS.dark.ok, "red, orange, green");
}

// ---------------------------------------------------------------- words
check(fmtMpa(3.456) === "3.46 MPa" && fmtMpa(45.67) === "45.7 MPa" && fmtMpa(456.7) === "457 MPa", "MPa digits");
check(fmtSafety(2.345) === "2.35" && fmtSafety(1000) === "over 1000" && fmtSafety(null) === "–", "safety in words");
check(fmtMass(12.34) === "12.3 g" && fmtMass(1240) === "1.24 kg", "mass");
check(stressReadout("safety", 1000) === "not loaded" && stressReadout("safety", 1.5) === "safety 1.50" && stressReadout("displacement", 0.0123) === "moves 0.012 mm", "the readout");
{
  const s = {
    material: pla,
    pitch_mm: 1.234,
    cubes: 61234,
    nodes_held: 120,
    held_area_mm2: 100,
    pushed_area_mm2: 50,
    total_force_n: [0, 0, -100],
    max_von_mises_mpa: 40,
    max_at: [0, 0, 0],
    max_von_mises_away_mpa: 20,
    max_away_at: [1, 0, 0],
    min_safety: 1.25,
    min_safety_away: 2.5,
    max_displacement_mm: 0.5,
    max_displacement_at: [9, 0, 0],
    volume_mm3: 10000,
    mass_g: 12.4,
    solver: { iterations: 100, relative_residual: 1e-7, converged: true },
    estimate: "",
    warnings: [],
  } as StressSummary;
  const rows = summaryRows(s, 2);
  check(rows[0].value === "20.0 MPa" && /40\.0/.test(rows[0].note!), "the largest stress away from the holds first, the edge's beside it");
  check(rows[1].value === "2.50" && rows[1].band === "ok", "the lowest safety factor away from the holds, with its band");
  const near = summaryRows({ ...s, max_von_mises_away_mpa: null, max_away_at: null, min_safety_away: null }, 2);
  check(near[0].value === "40.0 MPa" && near[1].value === "1.25" && near[1].band === "mid", "nothing away from the holds: the overall values");
}

console.log(`stress.test: ${checks} checks passed`);
