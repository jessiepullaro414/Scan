/**
 * Checks the automatic Make mesh after Stop (review 1, F3, `npm test`): it sends no quality, so the engine uses the
 * scan's preset's (APP_API.md, POST .../process), and its "Mesh ready" notice names the quality the engine used.
 */
import { autoMeshRequest, processBody } from "./autoMesh.ts";
import { jobQuality } from "./quality.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`autoMesh.test: ${what}`);
}

const scan = { id: "s1", name: "Bracket", n_frames: 120 };
const req = autoMeshRequest(scan, true);
check(req !== null && req.sid === "s1" && req.name === "Bracket", "a stopped scan with frames is meshed");
check(req !== null && req.quality === undefined, `no quality is sent, so the preset's is used: ${JSON.stringify(req)}`);
check(JSON.stringify(processBody(req!.quality)) === "{}", "the request's body has no quality");
check(autoMeshRequest(scan, false) === null, "Settings turned it off");
check(autoMeshRequest({ ...scan, n_frames: 0 }, true) === null, "nothing recorded: nothing to mesh");
check(autoMeshRequest({ ...scan, continues: "s0" }, true) === null, "a second pass is made by the engine");

// the buttons that name a quality still send it
check(JSON.stringify(processBody("best")) === '{"quality":"best"}', "Make mesh at Best sends best");
check(JSON.stringify(processBody("standard", true)) === '{"quality":"standard","fine_walls":true}', "with the thin-walls choice");

// the notice's quality: the engine's
check(jobQuality({ quality: "best", result: null }, undefined) === "best", "a running job: the engine's quality (the job's extra)");
check(jobQuality({ result: { project_id: "p", scan_id: "s1", scan: { quality: "preview" } } }, undefined) === "preview", "a done job: its scan's quality");
check(jobQuality({ result: { quality: "full" } }, undefined) === "standard", "the old name reads as Standard");
check(jobQuality({ result: null }, "best") === "best", "an engine that does not say: the quality asked for");
check(jobQuality({ result: null }, undefined) === null, "nobody says: none");
check(jobQuality({ quality: "best", result: null }, "standard") === "best", "the engine's wins over the link's");

console.log(`autoMesh.test: ${checks} checks passed`);
