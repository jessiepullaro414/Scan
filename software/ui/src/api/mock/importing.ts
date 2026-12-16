/**
 * The demo engine's "Import a scan" (`POST /api/projects/{pid}/scans/import?name=&unit=`, `ohs/server/importing.py`):
 * a PLY, OBJ or STL sent as the raw body becomes a processed scan with `imported`, in mm. As the engine: the file's
 * name gives the format, the unit is the one asked, or ("auto") mm when the part's longest side is then 10 to 2000,
 * else a 422 with `choose_unit` that asks for it; the same limit and refusals in its words, only faces of exactly no
 * area are left out, and nothing is welded by a distance. What the demo cannot: read an ASCII PLY, or make a surface
 * from points only (the engine does, with a surface solver the browser has not); it says so.
 */
import type { ImportUnit, ImportedFrom, Project, Scan } from "../types.ts";
import { freeName } from "../../lib/names.ts";
import { HttpError } from "./host.ts";
import { withNormals, type TriMesh } from "./meshops.ts";
import { readMeshFile } from "./reference.ts";

export const IMPORT_MAX_BYTES = 100 * 2 ** 20;
const UNITS: Record<Exclude<ImportUnit, "auto">, number> = { mm: 1, cm: 10, m: 1000, in: 25.4 };
const UNIT_WORDS: Record<Exclude<ImportUnit, "auto">, string> = { mm: "millimetres", cm: "centimetres", m: "metres", in: "inches" };
const HINT = "Export the scan from the other scanner's software as PLY, OBJ or STL, and import that file.";

const bad = (detail: string, hint = HINT): never => {
  throw new HttpError(422, detail, hint);
};

/** The unit asked for ("auto" when none), or a 422 for one the engine does not know. */
export function importUnit(v: unknown): ImportUnit {
  const u = String(v ?? "auto").trim().toLowerCase();
  const w = u === "inch" || u === "inches" ? "in" : u;
  if (w === "auto" || w in UNITS) return w as ImportUnit;
  return bad("The unit the page sent is not one the app knows, so nothing was imported.", "Choose Auto, mm, cm, m or inch, then import the file again.");
}

/** Read the file and make the scan's entry and mesh (mm); the caller adds both to the project. */
export function importScanFile(
  p: Project,
  raw: ArrayBuffer | null,
  nameIn: unknown,
  unitIn: unknown,
  ids: { uid: (prefix: string) => string; now: () => string },
): { scan: Scan; mesh: TriMesh } {
  const name = String(nameIn ?? "").split(/[\\/:]/).pop()!.replace(/\s+/g, " ").trim();
  if (!name.replace(/\./g, "")) bad("The file has no name, so its format is not known.");
  const dot = name.lastIndexOf(".");
  const ext = dot > 0 ? name.slice(dot).toLowerCase() : "";
  if (![".ply", ".obj", ".stl"].includes(ext))
    bad(`The file “${name}” is ${ext ? `a ${ext.slice(1).toUpperCase()} file` : "a file without an extension"}: a scan can be imported from a PLY, OBJ or STL file only.`);
  const unit = importUnit(unitIn);
  if (!raw || !raw.byteLength) bad("The file is empty.");
  if (raw!.byteLength > IMPORT_MAX_BYTES)
    throw new HttpError(413, "The file is larger than 100 MB, the most a scan to import may be.", "Export it from the other scanner's software with fewer triangles, or as binary PLY or STL rather than text.");
  let m: { positions: Float32Array; indices: Uint32Array };
  try {
    m = readMeshFile(raw!, name);
  } catch (e) {
    return bad(`The file “${name}” could not be imported in the demo: ${(e as Error).message}.`, "The demo runs in the browser, which cannot make a surface from points or read a text PLY; the app itself does both. Here, use a binary PLY, an OBJ or an STL with faces.");
  }
  // only faces of exactly no area (a line or a point) are left out, as in the engine: no limit that grows with the part
  const P = m.positions;
  const keep: number[] = [];
  let outside = 0;
  let flat = 0;
  const used = new Set<number>();
  for (let t = 0; t < m.indices.length; t += 3) {
    const tri = [m.indices[t], m.indices[t + 1], m.indices[t + 2]];
    if (tri.some((i) => i * 3 + 2 >= P.length)) {
      outside++;
      continue;
    }
    for (const i of tri) used.add(i);
    const [a, b, c] = tri.map((i) => i * 3);
    const u = [P[b] - P[a], P[b + 1] - P[a + 1], P[b + 2] - P[a + 2]];
    const v = [P[c] - P[a], P[c + 1] - P[a + 1], P[c + 2] - P[a + 2]];
    if (Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]) > 0) keep.push(...tri);
    else flat++;
  }
  if (!keep.length) bad(`The file “${name}” holds no usable faces: every triangle is a line or a point, or has a corner that is not in the file.`, "Check that this is the right file, then import it again.");
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  for (const i of keep) for (let k = 0; k < 3; k++) (lo[k] = Math.min(lo[k], P[3 * i + k])), (hi[k] = Math.max(hi[k], P[3 * i + k]));
  const sides = [0, 1, 2].map((k) => hi[k] - lo[k]) as [number, number, number];
  const mmText = (x: number) => (x >= 100 ? Math.round(x).toLocaleString("en-US") : String(Number(x.toPrecision(3))));
  const size = Math.max(...sides);
  if (unit === "auto" && !(size >= 10 && size <= 2000)) {
    const each = (Object.keys(UNITS) as Exclude<ImportUnit, "auto">[]).map((u) => `${mmText(size * UNITS[u])} mm if they are ${UNIT_WORDS[u]}`).join(", ");
    throw new HttpError(422, `The file “${name}” does not say its unit, and its size does not tell. The part's longest side is ${each}.`, "Choose the unit it was saved in, then press Import again.", { choose_unit: true });
  }
  const unitUsed: Exclude<ImportUnit, "auto"> = unit === "auto" ? "mm" : unit;
  const f = UNITS[unitUsed];
  const sizeMm = sides.map((x) => Math.round(x * f * 1e4) / 1e4) as [number, number, number];
  const sizeText =
    `The part is ${sizeMm.map(mmText).join(" × ")} mm, ` +
    (unit === "auto"
      ? `with the file's numbers read as ${UNIT_WORDS[unitUsed]} (it does not say its unit). If that size is wrong, import the file again and choose its unit.`
      : `with the file's numbers read in ${UNIT_WORDS[unitUsed]}, as chosen.`);
  const warnings: string[] = [sizeText];
  const why = [flat && `${flat} had no area (a line or a point)`, outside && `${outside} pointed to points not in the file`].filter(Boolean);
  if (why.length) warnings.push(`${flat + outside} of the file's ${m.indices.length / 3} faces were left out: ${why.join(", ")}.`);
  const unused = P.length / 3 - used.size;
  if (unused) warnings.push(`${unused} points that belong to no face were left out.`);
  // compact to the points the kept faces use
  const at = new Map<number, number>();
  const pos: number[] = [];
  const indices = keep.map((i) => {
    let n = at.get(i);
    if (n === undefined) {
      at.set(i, (n = at.size));
      pos.push(P[3 * i] * f, P[3 * i + 1] * f, P[3 * i + 2] * f);
    }
    return n;
  });
  const positions = new Float32Array(pos);
  const mesh = withNormals(positions, new Uint32Array(indices));
  const imported: ImportedFrom = {
    file: name,
    format: ext.slice(1) as ImportedFrom["format"],
    unit: unitUsed,
    unit_assumed: unit === "auto",
    points_only: false,
    size_mm: sizeMm,
    size_text: sizeText,
    n_vertices: positions.length / 3,
    n_faces: keep.length / 3,
  };
  const id = ids.uid("s-");
  const base = `/api/projects/${encodeURIComponent(p.id)}/scans/${encodeURIComponent(id)}/files`;
  const stem = dot > 0 ? name.slice(0, dot).trim() || name : name;
  const scan: Scan = {
    id,
    name: freeName(stem, p.scans.map((s) => s.name)),
    created: ids.now(),
    mode: "markerless",
    n_frames: 0,
    duration_s: 0,
    status: "processed",
    result: {
      mesh_url: `${base}/mesh.ply`,
      stl_url: `${base}/mesh.stl`,
      laser_points_url: null,
      report: { source: `Imported from ${name}`, imported, mesh: { vertices: imported.n_vertices, triangles: imported.n_faces, empty: false }, warnings },
    },
    imported,
    keep: "full",
    has_recording: false,
  };
  return { scan, mesh };
}
