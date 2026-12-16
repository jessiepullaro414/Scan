/**
 * Importing a scan made by another scanner (`POST /api/projects/{pid}/scans/import`, `ohs/server/importing.py`): which
 * files the picker takes, the unit choice, the check before sending, and the words a scan row says about where an
 * imported scan came from.
 *
 * Pure (no React, no store), so `npm test` runs it with Node.
 */
import type { ImportUnit, ImportedFrom, Scan } from "../api/types";

/** The file picker's filter: the formats the engine reads. */
export const IMPORT_ACCEPT = ".ply,.obj,.stl";
/** The most a file may be (the engine's `MAX_BYTES`, the same as a CAD model's). */
export const IMPORT_MAX_BYTES = 100 * 2 ** 20;

/** The unit choice, in the order the dialog shows it. */
export const IMPORT_UNITS: { value: ImportUnit; label: string; title: string }[] = [
  { value: "auto", label: "Auto", title: "Millimetres, when that gives the part a likely size (10 mm to 2 m); else the app asks" },
  { value: "mm", label: "mm", title: "Millimetres" },
  { value: "cm", label: "cm", title: "Centimetres" },
  { value: "m", label: "m", title: "Metres" },
  { value: "in", label: "inch", title: "Inches" },
];

const UNIT_WORDS: Record<ImportedFrom["unit"], string> = { mm: "millimetres", cm: "centimetres", m: "metres", in: "inches" };

/** Why this file cannot be imported, before it is sent (`{detail, hint}`), or null: the engine says the rest. */
export function importFileProblem(file: { name: string; size: number }): { detail: string; hint: string } | null {
  const dot = file.name.lastIndexOf(".");
  const ext = dot > 0 ? file.name.slice(dot).toLowerCase() : "";
  if (![".ply", ".obj", ".stl"].includes(ext))
    return { detail: `“${file.name}” is not a PLY, OBJ or STL file.`, hint: "Export the scan from the other scanner's software as PLY, OBJ or STL, and import that file." };
  if (file.size === 0) return { detail: "The file is empty.", hint: "Export the scan again from the other scanner's software." };
  if (file.size > IMPORT_MAX_BYTES)
    return {
      detail: `The file is larger than ${IMPORT_MAX_BYTES / 2 ** 20} MB, the most a scan to import may be.`,
      hint: "Export it from the other scanner's software with fewer triangles, or as binary PLY or STL rather than text.",
    };
  return null;
}

/** Said in the dialog before importing: what a file without faces loses. */
export const POINTS_NOTE =
  "A file with only points (no faces) is made into a surface, and walls thinner than about two of its detail steps can come out closed. " +
  "The scan says the exact size afterwards. To keep thin walls, export a mesh from the other scanner's software.";

/** What the app says when the import is done: the size in mm and the unit, always; for a point cloud also its thin-wall limit. */
export function importedDone(i: ImportedFrom): { kind: "success" | "warn"; detail: string } {
  if (!i.points_only || !i.cell_mm) return { kind: "success", detail: i.size_text };
  const mm = (x: number) => String(Number(x.toPrecision(2)));
  return {
    kind: "warn",
    detail: `${i.size_text} The file held only points: the surface was made at a detail of about ${mm(i.cell_mm)} mm, so walls thinner than about ${mm(2 * i.cell_mm)} mm may be closed.`,
  };
}

/** The short mark in a scan row's details ("Imported"), or null for a scan made here. */
export function importedMark(s: Pick<Scan, "imported">): string | null {
  return s.imported ? "Imported" : null;
}

/** What the row says on hover: the file, the unit it was read in, and that a point cloud was made into a surface. */
export function importedTitle(s: Pick<Scan, "imported">): string | null {
  const i = s.imported;
  if (!i) return null;
  const unit = `${i.unit_assumed ? "Read as" : "In"} ${UNIT_WORDS[i.unit] ?? i.unit}${i.unit_assumed ? " (the file did not say its unit)" : ""}.`;
  const points = i.points_only ? " The file held only points: the surface was made from them." : "";
  return `Imported from ${i.file}: it has no recording, so its mesh cannot be made again here. ${unit}${points}`;
}
