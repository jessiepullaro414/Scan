/**
 * Checks for lines, arcs and circles and the row of sections as the viewer shows them (`sectionFit.ts`, `npm test`):
 * a piece's points (a line's ends, an arc both ways round, a circle, a stretch kept as measured in the compact answer,
 * wrapping on a closed line), the paths by kind, the piece under the mouse, the words (the counts, the detail sentence
 * chosen when the lines differ, the tolerance used, a piece's numbers) and the row's count by the engine's rule.
 * Plain TypeScript that Node runs as it is (type stripping), no test framework: a failed check throws.
 */
import type { FitLine, FitPiece, SectionFit } from "../api/types.ts";
import type { ProfileLine } from "./section.ts";
import { countsText, detailText, fitDrawing, fitPaths, fitState, forCurrent, missingText, pieceAt, pieceIndices, pieceInfo, piecePoints, rowFields, rowPlan, rowPlanText, usedTolerance, withStop } from "./sectionFit.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`sectionFit.test: ${what}`);
}
const near = (a: ArrayLike<number>, b: ArrayLike<number>, tol = 1e-9) => a.length === b.length && Array.from(a).every((x, i) => Math.abs(x - b[i]) <= tol);
const NB = " ";

const base = { n_points: 2, closed: false, max_mm: 0.01, rms_mm: 0.005 };
const piece = (p: Partial<FitPiece> & Pick<FitPiece, "kind">): FitPiece => ({ first: 0, last: 1, start: [0, 0], end: [1, 0], ...base, ...p });
/** A profile line from points. */
function pline(pts: number[][], closed: boolean): ProfileLine {
  return { closed, pts: Float64Array.from(pts.flat()), n: pts.length, stretches: [[0, closed ? pts.length : pts.length - 1, false]], area: null, length: 0 };
}

// ---------------------------------------------------------------- indices and points
{
  check(near(pieceIndices({ first: 2, last: 5, closed: false }, 10), [2, 3, 4, 5]), "an open run: first..last");
  check(near(pieceIndices({ first: 8, last: 1, closed: false }, 10), [8, 9, 0, 1]), "a run past the end of a closed line wraps");
  check(near(pieceIndices({ first: 3, last: 2, closed: true }, 5), [3, 4, 0, 1, 2]), "a closed piece: every point, from first");

  check(near(piecePoints(piece({ kind: "line", start: [1, 2], end: [4, 6] }), null), [1, 2, 4, 6]), "a line: its two ends");
  // an arc of radius 2 about (1, 1), a quarter, counter-clockwise from 0 to 90 degrees
  const ccw = piecePoints(piece({ kind: "arc", center: [1, 1], radius_mm: 2, start_deg: 0, end_deg: 90, span_deg: 90, ccw: true }), null);
  check(near(ccw.slice(0, 2), [3, 1], 1e-9) && near(ccw.slice(-2), [1, 3], 1e-9), "an arc counter-clockwise: from 0 to 90 degrees");
  check(near([ccw[Math.floor(ccw.length / 4) * 2], ccw[Math.floor(ccw.length / 4) * 2 + 1]].map((x) => Math.sign(x - 1)), [1, 1]), "it runs through the first quadrant");
  const cw = piecePoints(piece({ kind: "arc", center: [0, 0], radius_mm: 1, start_deg: 90, end_deg: 0, span_deg: 90, ccw: false }), null);
  check(near(cw.slice(0, 2), [0, 1], 1e-9) && near(cw.slice(-2), [1, 0], 1e-9), "an arc clockwise: from 90 down to 0 degrees");
  check(cw.every((x) => x >= -1e-9), "the short way round, not the long one");
  const circ = piecePoints(piece({ kind: "circle", center: [0, 0], radius_mm: 5, start_deg: 30, span_deg: 360, ccw: true, closed: true }), null);
  check(near(circ.slice(0, 2), circ.slice(-2), 1e-9) && circ.length >= 2 * 100, "a circle comes back round");
  for (let i = 0; i < circ.length; i += 2) if (Math.abs(Math.hypot(circ[i], circ[i + 1]) - 5) > 1e-9) check(false, "a circle's points on its radius");

  // a stretch kept as measured, in the compact answer: start if added, the line's points, end if added
  const L = pline([[0, 0], [1, 0], [2, 1], [3, 1], [4, 0]], false);
  const m = piece({ kind: "measured", first: 1, last: 3, n_points: 3, start: [0.5, 0], end: [3.5, 0.5], added_start: true, added_end: true });
  check(near(piecePoints(m, L), [0.5, 0, 1, 0, 2, 1, 3, 1, 3.5, 0.5]), "kept as measured: start, points 1..3, end");
  check(near(piecePoints({ ...m, added_start: false, added_end: false }, L), [1, 0, 2, 1, 3, 1]), "without the added ends: only its own points");
  const sq = pline([[0, 0], [1, 0], [1, 1], [0, 1]], true);
  check(near(piecePoints(piece({ kind: "measured", first: 3, last: 0, n_points: 2, start: [0, 1], end: [0, 0] }), sq), [0, 1, 0, 0]), "wrapping on a closed line");
  check(near(piecePoints(piece({ kind: "measured", first: 0, last: 3, n_points: 4, closed: true }), sq), [0, 0, 1, 0, 1, 1, 0, 1, 0, 0]), "a whole closed line kept as measured closes");
  check(near(piecePoints(piece({ kind: "measured", points: [[5, 5], [6, 6]] }), null), [5, 5, 6, 6]), "the full answer: its own points");
}

// ---------------------------------------------------------------- drawing and the piece under the mouse
const fl = (pieces: FitPiece[], o: Partial<FitLine> = {}): FitLine => ({ closed: false, n_points: 5, tolerance_mm: 0.15, tolerance_source: "sigma", tolerance_text: "0.15 mm: 5 x the median sigma", detail_mm: 0.48, detail_width_mm: 1, spacing_mm: 0.5, pieces, ...o });
{
  const L = pline([[0, 0], [10, 0], [10, 10], [12, 12], [13, 12]], false);
  const fit = {
    lines: [
      fl([
        piece({ kind: "line", start: [0, 0], end: [10, 0], length_mm: 10 }),
        piece({ kind: "arc", first: 1, last: 2, center: [10, 5], radius_mm: 5, start_deg: -90, end_deg: 90, span_deg: 180, ccw: true, radius_uncertain: true, note: "This arc spans only 30 degrees." }),
        piece({ kind: "measured", first: 3, last: 4, start: [12, 12], end: [13, 12] }),
      ]),
    ],
  };
  const drawn = fitDrawing(fit, [L]);
  check(drawn.length === 3 && drawn[1].uncertain && !drawn[0].uncertain, "drawn: three pieces, the arc's radius uncertain");
  const paths = fitPaths(drawn);
  check(paths.shapes.startsWith("M0 0L10 0") && !!paths.uncertain && paths.measured === "M12 12L13 12" && paths.notMeasured === "", "the paths by kind");
  const view = { cx: 5, cy: 5, scale: 10 }; // 10 px per mm, (5, 5) at the panel's centre (200, 100)
  const hit = pieceAt(drawn, view, 400, 200, 200 - 0 * 10, 100 + 5 * 10 - 1, 6); // just above (5, 0)
  check(hit?.kind === "line", "the line under the mouse");
  check(pieceAt(drawn, view, 400, 200, 200, 100, 6) === null, "nothing far from every piece");
  check(pieceAt(drawn, view, 400, 200, 275, 30, 6)?.kind === "measured", "a stretch kept as measured can be named too");
}

// ---------------------------------------------------------------- the words
{
  check(countsText({ line: 12, arc: 4, circle: 1, measured: 3, not_measured: 0, uncertain_arcs: 0 }) === "12 straight lines, 4 arcs, 1 circle. 3 stretches kept as measured.", "the counts: straight lines, not the profile's lines");
  check(countsText({ line: 1, arc: 0, circle: 0, measured: 1, not_measured: 2, uncertain_arcs: 0 }) === "1 straight line. 1 stretch kept as measured. 2 stretches over filled surface, not fitted.", "singulars, and the filled stretches");
  check(countsText({ line: 0, arc: 2, circle: 0, measured: 0, not_measured: 0, uncertain_arcs: 1 }) === "2 arcs. Radius uncertain on 1 arc (dashed).", "an uncertain radius is said");
  check(countsText({ line: 0, arc: 0, circle: 0, measured: 2, not_measured: 0, uncertain_arcs: 0 }) === "No straight lines, arcs or circles. 2 stretches kept as measured.", "nothing fitted");
  check(countsText({ line: 15539, arc: 1414, circle: 644, measured: 4504, not_measured: 0, uncertain_arcs: 1136 }) === "15,539 straight lines, 1,414 arcs, 644 circles. 4,504 stretches kept as measured. Radius uncertain on 1,136 arcs (dashed).", "big counts with thousands separators, like the points");

  const a = fl([piece({ kind: "line" })], { tolerance_text: "A", detail_mm: 0.48 });
  const b = fl([piece({ kind: "line" })], { tolerance_text: "B", detail_mm: 1.6, tolerance_mm: 0.5 });
  check(detailText({ lines: [a, a] })?.text === "A" && detailText({ lines: [a, a] })?.differ === false, "one sentence for every line");
  check(detailText({ lines: [a, b] })?.text === "B" && detailText({ lines: [a, b] })?.differ === true, "they differ: the largest detail");
  const none = fl([piece({ kind: "arc", center: [0, 0], radius_mm: 1 })], { tolerance_text: "C nothing is promised", detail_mm: 0 });
  check(detailText({ lines: [a, b, none] })?.text === "C nothing is promised", "a line with nothing promised is the most cautious");
  const unfit = fl([piece({ kind: "measured" })], { tolerance_text: "D", detail_mm: 0 });
  check(detailText({ lines: [a, unfit] })?.text === "A", "a line with nothing fitted does not count as one that smooths");
  check(detailText({ lines: [] }) === null, "no line: no sentence");
  check(usedTolerance({ lines: [a, a] }) === "0.15" && usedTolerance({ lines: [a, b] }) === "0.15 to 0.5", "the tolerance used");

  const li = pieceInfo(piece({ kind: "line", length_mm: 23.4123, max_mm: 0.031, rms_mm: 0.012, n_points: 40 }));
  check(li.title === `Line 23.412${NB}mm long` && li.fit === `Its points lie within 0.031${NB}mm (RMS 0.012${NB}mm), 40 points.` && li.note === null, "a line's numbers");
  const ar = pieceInfo(piece({ kind: "arc", radius_mm: 5, span_deg: 31.6, radius_uncertain: true, note: "This arc spans only 32 degrees." }));
  check(ar.title === `Arc R 5.000${NB}mm, Ø 10.000${NB}mm, 32°, radius uncertain` && ar.note === "This arc spans only 32 degrees.", "an arc's numbers, radius uncertain, the note");
  const ci = pieceInfo(piece({ kind: "circle", radius_mm: 2.5, note: "x" }));
  check(ci.title === `Circle R 2.500${NB}mm, Ø 5.000${NB}mm` && ci.note === null, "a circle's numbers (a note only when flagged)");
  check(pieceInfo(piece({ kind: "measured", n_points: 7 })).title === "Kept as measured, 7 points", "a stretch kept as measured");
}

// ---------------------------------------------------------------- a row of sections
{
  // the engine's rule: without first/last, the multiples of the spacing within the part
  check(JSON.stringify(rowPlan(5, null, null, [-12, 48])) === JSON.stringify({ count: 12, about: true, first: -10, last: 45 }), "the whole part: -10 to 45, 12 cuts");
  check(JSON.stringify(rowPlan(5, 0, 50, null)) === JSON.stringify({ count: 11, about: false, first: 0, last: 50 }), "0 to 50 every 5: 11 cuts");
  check(rowPlan(5, 0, 48, null)?.count === 10, "the last cut is rounded down to a multiple");
  check(rowPlan(0.1, 0, 0.3, null)?.count === 4, "no lost cut to rounding (0.1 x 3)");
  check(rowPlan(5, 10, 0, null)?.count === 0, "backwards: none");
  check(rowPlan(0, 0, 10, null) === null && rowPlan(-1, 0, 10, null) === null && rowPlan(5, null, 10, null) === null, "no spacing, or no extent to work from");
  check(rowPlanText({ count: 11, about: false, first: 0, last: 50 }, 5, false) === `11 cuts, 5${NB}mm apart, from 0 to 50${NB}mm.`, "the line before it is sent");
  check(rowPlanText({ count: 24, about: true, first: -60, last: 55 }, 5, true) === `About 24 cuts, 5${NB}mm apart, over the whole part.`, "the whole part: about");
  check(rowPlanText({ count: 1, about: false, first: 3, last: 3 }, 5, false) === `1 cut, at 3${NB}mm.`, "one cut");
  check(missingText([45, 50]) === `No cut at 45 and 50${NB}mm: the plane misses the part.`, "the planes that missed");
  check(missingText([0.5]) === `No cut at 0.5${NB}mm: the plane misses the part.`, "one");
  check(missingText([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) === `No cut at 1, 2, 3, 4, 5, 6, 7, 8${NB}mm and 2 more: the plane misses the part.`, "many: the first ones, then how many more");
  check(missingText([]) === "", "none missed: nothing to say");
}

// ---------------------------------------------------------------- what the tool shows (round 2: refusals, late rows, fields)
{
  const fit: SectionFit = { format_version: 1, tolerance_asked_mm: null, counts: { line: 1, arc: 0, circle: 0, measured: 0, not_measured: 0, uncertain_arcs: 0 }, n_lines: 1, lines: [], filenames: { dxf: "a-fitted.dxf", svg: "a-fitted.svg" } };
  type Ans = { id: number; fitted?: SectionFit };
  const plain: Ans = { id: 1 };
  const withFit: Ans = { id: 1, fitted: fit };
  const refusal = "This cut has too many points (60,000) to fit as lines and arcs: at most 50,000.";
  let s = fitState<Ans, string>({ lines: true, tolerance: null, answer: withFit, error: null, errorFromFit: false });
  check(s.fit === fit && !s.fitting && s.answer === withFit, "on, fitted: the fit shown");
  s = fitState({ lines: true, tolerance: 0.2, answer: withFit, error: null, errorFromFit: false });
  check(s.fit === null && s.fitting && s.answer !== null && !("fitted" in s.answer), "another tolerance asked: the old fit hidden, fitting");
  s = fitState({ lines: true, tolerance: null, answer: plain, error: refusal, errorFromFit: true });
  check(s.error === refusal && !s.fitting && s.fit === null && s.answer === plain, "a fit refused, on: the refusal only, no endless Fitting, the plain cut drawn");
  s = fitState({ lines: false, tolerance: null, answer: plain, error: refusal, errorFromFit: true });
  check(s.error === null && !s.fitting && s.answer === plain, "switched off after a refusal: the refusal goes, the plain cut stands");
  s = fitState({ lines: false, tolerance: null, answer: plain, error: "the plane misses", errorFromFit: false });
  check(s.error === "the plane misses", "switched off: a refusal of the plain cut stays");
  s = fitState({ lines: false, tolerance: null, answer: withFit, error: null, errorFromFit: false });
  check(s.fit === null && s.answer !== null && !("fitted" in s.answer), "off: no fit shown");

  // the row's fields: each says its own problem
  const ok = rowFields("5", "", "");
  check(ok.ok && ok.spacing === 5 && ok.first === null && ok.last === null, "spacing alone: fine, the whole part");
  const badFrom = rowFields("5", "abc", "");
  check(!badFrom.ok && badFrom.problems.spacing === null && badFrom.problems.from === "From is not a number: give it in mm, or leave it empty for the whole part." && badFrom.problems.to === null, "a bad From is From's problem, not the spacing's");
  check(rowFields("5", "", "x").problems.to === "To is not a number: give it in mm, or leave it empty for the whole part.", "a bad To");
  check(rowFields("", "", "").problems.spacing === "Give the spacing in mm, for example 5." && rowFields("0", "", "").problems.spacing === "The spacing must be more than 0 mm." && rowFields("q", "", "").problems.spacing === "The spacing is not a number: give it in mm, for example 5.", "the spacing's own problems");
  check(rowFields("2,5", "-10", "40").ok && rowFields("2,5", "-10", "40").spacing === 2.5, "a comma for the decimal point");
}

async function late(): Promise<void> {
  // a row asked for, then the fields change while it runs: its answer (or its refusal) is dropped
  let now = "a";
  let release: (v: string) => void = () => {};
  const running = forCurrent("a", () => now, () => new Promise<string>((r) => (release = r)));
  now = "b";
  release("row for a");
  check((await running) === null, "a late row answer is dropped");
  const failing = forCurrent("b", () => now, () => Promise.reject(new Error("refused")));
  now = "c";
  check((await failing) === null, "a late refusal is dropped too");
  const fine = await forCurrent("c", () => now, () => Promise.resolve(42));
  check(!!fine && "value" in fine && fine.value === 42, "the row the fields still describe is shown");
  const err = await forCurrent("c", () => now, () => Promise.reject(new Error("refused")));
  check(!!err && "error" in err && (err.error as Error).message === "refused", "and its refusal");
}
await late();

{
  // an engine sentence ends with its own full stop; the app's sentences without one get it, never twice
  check(withStop("too many small loops.") === "Too many small loops.", "a full stop is not doubled");
  check(withStop("move the plane") === "Move the plane.", "a missing full stop is added");
  check(withStop("Really?") === "Really?" && withStop("") === "", "a question mark stays, an empty text stays empty");
}

console.log(`sectionFit.test: ${checks} checks passed`);
