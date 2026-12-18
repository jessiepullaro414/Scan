/**
 * The calibration check's third outcome (`npm test`): the cameras passed and no laser point was measured, so the
 * check's ok is null: neither a pass nor a failure. Every reader says so on purpose.
 */
import {
  adviceButton,
  CHECK_ADVICE_LASERS_NOT_CHECKED,
  CHECK_AGAIN_LABEL,
  CHECK_HEADLINE_LASERS_NOT_CHECKED,
  CHECK_STATE,
  checkOutcome,
  checkStepLasersNotChecked,
  resultBadge,
} from "./calibWords.ts";
import { mockSetupHealth } from "../api/mock/health.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`calibCheckOutcome.test: ${what}`);
}

// the badge: its own words for null; true and false as before
check(resultBadge("usable", "check", null, "Something else") === "Lasers not checked", "null: its own badge");
check(resultBadge("usable", "check", null, CHECK_HEADLINE_LASERS_NOT_CHECKED) === null, "null: the headline says it already");
check(resultBadge("excellent", "check", true, "Your calibration has been checked") === "Calibration valid", "true as before");
check(resultBadge("poor", "check", false, "Something moved") === "Drifted", "false as before");
// calwords: a height mismatch Make mesh corrects passes the check as "usable" (the server's rows_mended_px)
check(resultBadge("usable", "check", true, "Something else") === "Usable", "usable check: its grade, not Calibration valid");
check(resultBadge("usable", "check", true, "Usable: Make mesh can correct the height between the cameras") === null, "usable: said by the headline");
check(resultBadge("usable", "check", null, "Height mismatch, lasers not checked") === null, "usable, lasers not checked: said by the headline");
check(resultBadge("usable", "lasers", null, "Lasers calibrated") === "Usable", "other kinds keep the grade's badge");
check(CHECK_STATE.lasersNotChecked === "Lasers not checked", "the badge words");

// the outcome of an ok
check(checkOutcome(true) === "passed" && checkOutcome(false) === "failed" && checkOutcome(null) === "lasers_not_checked", "outcomes");

// the result card: a check offers "run the check again", not "Add more views"
const b = adviceButton("check", "add_views", "result");
check(b.action === "start_over" && b.label === CHECK_AGAIN_LABEL, "check result: add_views runs the check again");
check(adviceButton("check", "add_views", "capturing").action === "add_views", "while capturing it is left as it was");
check(adviceButton("stereo", "add_views", "result").action === "add_views" && adviceButton("stereo", "add_views", "result").label === null, "other kinds unchanged");
check(adviceButton("check", "recalibrate_stereo", "result").action === "recalibrate_stereo", "other advice unchanged");

// the status: a null check is no failure and no pass
const when = new Date(Date.now() - 3_600_000).toISOString();
const launch = null;
const nul = mockSetupHealth({ stereo: true, option: null, launch, lastCheck: { when, ok: null, verdict: "x" } });
const bad = mockSetupHealth({ stereo: true, option: null, launch, lastCheck: { when, ok: false, verdict: "The cameras moved." } });
const good = mockSetupHealth({ stereo: true, option: null, launch, lastCheck: { when, ok: true, verdict: "x" } });
check(nul !== null && nul.state !== "recalibrate" && nul.reasons.length === 0, "null: no recalibrate finding");
check(bad !== null && bad.state === "recalibrate", "false: recalibrate as before");
check(good !== null && !JSON.stringify(good).includes("\"recalibrate\""), "true: no finding");
check(!JSON.stringify(nul).includes("calibration check (today)"), "null: not counted as a pass");

// the words
check(!/planes/i.test(CHECK_ADVICE_LASERS_NOT_CHECKED + checkStepLasersNotChecked("today")), "laser lines, not planes");
const fs = (await import(["node", "fs"].join(":"))) as { readFileSync: (u: URL, enc: "utf8") => string };
const py = fs.readFileSync(new URL("../../../ohs/server/calib_results.py", import.meta.url), "utf8").replace(/"\s*\r?\n\s*f?"/g, "");
check(py.includes(CHECK_ADVICE_LASERS_NOT_CHECKED), "the server's advice");
check(py.includes(`"${CHECK_HEADLINE_LASERS_NOT_CHECKED}"`), "the server's headline");
const st = fs.readFileSync(new URL("../../../ohs/server/setup.py", import.meta.url), "utf8").replace(/"\s*\r?\n\s*f?"/g, "");
check(st.includes(checkStepLasersNotChecked("{ago(last['when'])}")), "the server's step words");

console.log(`calibCheckOutcome.test: ${checks} checks passed`);
