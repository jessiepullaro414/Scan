/**
 * Checks for importing a scan from another scanner (`npm test`): the check before sending, the unit choice, the words
 * a row says, and that an imported scan reads as one without a recording everywhere. Plain TypeScript that Node runs as
 * it is (type stripping), no test framework: a failed check throws.
 */
import type { ImportedFrom } from "../api/types.ts";
import { cannotMerge, hasRecording, importedText, recordingMark } from "./align.ts";
import { IMPORT_MAX_BYTES, IMPORT_UNITS, importFileProblem, importedDone, importedMark, importedTitle } from "./importScan.ts";
import { BLOCK, canRemake, keepChoice, keepChoices, keepTitle, remakeBlock, stageBlock } from "./keepMode.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`importScan.test: ${what}`);
}

check(importFileProblem({ name: "part.STL", size: 10 }) === null, "an STL (any case) goes");
check(importFileProblem({ name: "scan.ply", size: 10 }) === null && importFileProblem({ name: "a.obj", size: 1 }) === null, "PLY and OBJ go");
check(importFileProblem({ name: "part.step", size: 10 })!.detail === "“part.step” is not a PLY, OBJ or STL file.", "another format: said before sending");
check(importFileProblem({ name: "noext", size: 10 }) !== null, "no extension");
check(importFileProblem({ name: "a.stl", size: 0 })!.detail === "The file is empty.", "empty");
check(importFileProblem({ name: "a.stl", size: IMPORT_MAX_BYTES + 1 })!.detail.includes("larger than 100 MB"), "too large");
check(importFileProblem({ name: "a.stl", size: IMPORT_MAX_BYTES }) === null, "at the limit: goes");
check(IMPORT_UNITS.map((u) => u.label).join(",") === "Auto,mm,cm,m,inch" && IMPORT_UNITS[4].value === "in", "the unit choice");

const imp: ImportedFrom = { file: "bracket.stl", format: "stl", unit: "mm", unit_assumed: true, points_only: false, size_mm: [40, 30, 20], size_text: "The part is 40 × 30 × 20 mm, with the file's numbers read as millimetres.", n_vertices: 8, n_faces: 12 };
const s = { name: "bracket", imported: imp };
check(importedMark(s) === "Imported" && importedMark({}) === null, "the row's mark");
check(importedText(s) === "Imported from bracket.stl" && importedText({}) === null, "where it came from");
check(importedTitle(s)!.includes("Read as millimetres (the file did not say its unit)."), "an assumed unit is said");
check(importedTitle({ imported: { ...imp, unit: "in", unit_assumed: false } })!.includes("In inches."), "a chosen unit");
check(importedTitle({ imported: { ...imp, points_only: true } })!.includes("only points"), "a point cloud");

// after the import: the size in mm always, and a point cloud's thin-wall limit from its real detail
check(importedDone(imp).kind === "success" && importedDone(imp).detail === imp.size_text, "the size and unit are said");
const pts = importedDone({ ...imp, points_only: true, n_points: 4000, cell_mm: 0.171875 });
check(pts.kind === "warn" && pts.detail.startsWith(imp.size_text) && pts.detail.includes("about 0.17 mm") && pts.detail.includes("thinner than about 0.34 mm"), `a point cloud: ${pts.detail}`);

// freeing space: no word of a recording it never had
check(keepChoices(s).join() === "standard" && keepChoices(null).length === 3 && keepChoices({}).length === 3, "only the choice that applies");
check(!/recording|camera/i.test(keepChoice("standard", s).text) && /recording/.test(keepChoice("standard", null).text), "the choice's words");
check(!/recording/.test(keepTitle({ ...s, keep: "standard" })), "the row's words after");

// no recording: nothing that makes the mesh again, no merge, in the engine's words
check(!hasRecording(s) && !canRemake(s), "no recording, no remake");
check(recordingMark(s) === " (imported)", "the Align page's mark");
const why = cannotMerge(s, false)!;
check(why.title === "“bracket” cannot be merged" && why.text.startsWith("This scan was imported from a file, it has no recording."), "cannot be merged, and why");
check(remakeBlock(s) === BLOCK.imported, "Make mesh is blocked");
for (const a of ["track", "straighten", "fuse", "spacetime", "refine", "recipe_all"] as const) check(stageBlock(s, null, a) === BLOCK.imported, `${a} is blocked`);

console.log(`importScan.test: ${checks} checks passed`);
