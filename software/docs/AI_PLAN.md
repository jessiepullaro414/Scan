# OpenHandScan: AI plan

Written 2026-12-15, at the owner's request. It covers two kinds of AI:

**Status (2026-12-15).** Steps 1 and 2 of section 5 are built: the client and its settings (`ohs/assist/`), the scan doctor (`ohs/assist/doctor.py`), the routes (`ohs/server/assisting.py`), Settings → Assistant and the Process page's "What happened in this scan?" panel, with tests (`tests/test_assist.py`, `ui/src/lib/doctor.test.ts`). Measured with a real local model (Qwen 4 35B, 2-bit, llama.cpp on another PC of the network, 48 to 106 s an answer): four reports with one planted fault each had that fault named first, a healthy one was called healthy, and two real scans were explained correctly. Claude and ChatGPT have been tried with stand-ins only. Claude needs the `anthropic` package: `pip install "anthropic>=0.120.0"` in Studio's Python, or the `assist` extra; the packaged program offers Claude only when it was built with it. Claude's and OpenAI's addresses are fixed and no redirect is followed, so a key goes nowhere else. The rest of this plan is still a proposal.


- **An assistant**: a language model (Claude, ChatGPT, or a local model) that explains, guides and suggests, in words.
- **Learned vision**: image models that run on the scanner's computer, offline, inside the processing.

Read it with [RESEARCH_PLAN.md](RESEARCH_PLAN.md), which already judges the learned geometry methods (section 4.1.4 learned stereo, 4.3 learned odometry, 4.5.4 neural fields, 4.6 shape completion). Its labels are used here too: priority **P1** / **P2** / **P3** / **✗**, effort **S** / **M** / **L**.

## 1. The rule

**AI explains, guides and suggests. It never changes a measurement and never makes up a surface.**

- Every number the assistant says comes from the app (the scan's `report.json`, a fitted feature, a measurement). The model rewords and arranges; it does not compute, guess or round.
- Every statement it makes about a scan points to the fact it came from, and Studio shows that fact beside the text.
- Nothing the assistant does edits a scan, a mesh or a calibration by itself. It can propose an action; the user clicks the button that does it, the same button they'd click without AI.
- Learned vision that changes geometry (section 4) is an offline option, marked in the scan's report, and measured against the classical path on the same recordings before it is ever on by default.
- Studio works exactly as today with AI off. AI is off until the user turns it on.

This is the project's existing rule (no accuracy claim until it's measured) applied to AI.

## 2. Which model

One setting, three kinds of provider, one interface in the code:

| Provider | What the user sets | Good for | Cost and privacy |
|---|---|---|---|
| **Local** (Ollama, LM Studio, llama.cpp server) | The local address and a model name | Scan doctor, setup coach, asking for measurements | Free, offline; nothing leaves the PC, or the local network when the model runs on another machine |
| **Claude** (Anthropic API) | Their own API key | All of it; best at scan-to-CAD and reading images | Paid per use; the text sent leaves the PC |
| **ChatGPT** (OpenAI API) | Their own API key | All of it | Paid per use; the text sent leaves the PC |

- **One client.** Local runners and OpenAI speak the OpenAI-style chat interface; Claude has its own. A small `ohs/assist/` package gets one `chat(messages, tools)` call with two backends (OpenAI-style and Anthropic). Use plain HTTPS requests, so no provider SDK becomes a dependency; if an SDK is wanted later it stays optional, like every new dependency (RESEARCH_PLAN, "Compute rules").
- **Keys.** The API key is stored with Windows' credential store (DPAPI), never in a project, a report, a log or a recording. Studio never shows it again after it's entered.
- **What is sent.** Only text: the report's measurements, findings and warnings (a warning can hold a scan's name), and later the user's question. The app names who receives it, beside the button. Never a recording, a mesh or a camera picture, except in section 3.5, which asks each time.
- **Model names** are a setting, with a default per provider that the docs keep current.
- **Offline is normal.** No network, no key, or a provider error: the assistant panel says so in one line and the rest of Studio carries on.

## 3. The assistant

### 3.1 Scan doctor: P1, M

**What.** After Make mesh, a "What happened in this scan?" panel explains the scan in plain words and says what to do next time.

**Why first.** The facts already exist. `report.json` holds the `health` block (`ohs/calib/scan_health.py`: calibration used, temperature change, row error, laser-to-stereo depth gap, laser-to-mesh agreement, tracking residual and gyro jumps, Straighten's correction), and `ohs/calib/health.py` already turns it into findings with levels and actions. The doctor only has to connect them, rank them and say them for this scan. That works even with a small local model.

**How.**
- Build a compact, numbers-only summary from `report.json` plus the findings (a few kilobytes), with each fact given a short id.
- Ask for at most five points, most important first, each naming the ids it uses, and one "next time" line.
- Check the answer before showing it: every number in the text must match a number in the summary (after the same rounding). A point that fails is dropped. If all fail, show the findings as they are today.
- Show each point beside the numbers it came from, with the existing action button where a finding has one (recalibrate, refocus a laser).

**Done when.** On the recorded real scans (the manifold, the front cover) and a set of simulated scans with known faults (a turned laser, a knocked calibration, a fast sweep, no dots), the doctor names the planted fault first in each, with a local model and with Claude, and the number check never lets a wrong number through.

### 3.2 Setup coach: P2, S

**What.** A question box in the calibration and laser-focus steps: "Why won't laser 3 calibrate?"

**How.** The same client, given the step's current state (what the step's screen already shows: board seen or not, lines found, line width, the step's last error) and the guide's text for that step. It answers from those, and says "I can't tell from here" when the state doesn't hold the answer. The guide stays the main session's; the coach reads it, never edits it.

### 3.3 Scan to CAD: P2, L

**What.** From the fitted shapes Studio already makes (planes, cylinders, holes, each with a ±; FEATURE_PLAN's fitting and the STEP / FreeCAD export), the assistant writes a FreeCAD or CadQuery script that redraws the part: a plate with its bolt pattern, a flange with its bore.

**How.**
- The model gets the fitted shapes with their ids and numbers, and the user's description ("a flat bracket, these four holes go through").
- It writes a script that may only use the given numbers, by id. A number typed into the script that isn't one of them is refused.
- Studio runs the script in a separate, limited process (no network, no file access outside a temporary folder, a time limit) and compares the solid with the mesh, the same way "compare against a reference model" does. The deviation map is shown before the user saves anything.
- Every dimension in the result keeps the ± of the feature it came from.

**Why P2.** It's the most useful and the most work, and it needs a stronger model (Claude or ChatGPT) to be dependable. It also needs real accuracy numbers on the reference parts first, or the ± it carries means little.

### 3.4 Measuring by asking: P3, M

**What.** "Distance between the two bolt holes", "Is this face flat?", "Diameter of the big bore."

**How.** The model gets Studio's measuring tools as tools it can call (select feature, fit, measure distance, fit plane), and the result appears exactly as if the user had clicked through it. The number is the tool's, never the model's.

### 3.5 A look at the picture: P3, S

**What.** "This part is chrome; it will scan badly. Dull it with spray." "The table is in the way." "The lasers are washed out by sunlight."

**How.** Only on the user's click, each time: one camera frame (one side, scaled down) goes to a vision model (Claude, ChatGPT, or a local vision model such as Qwen-VL). The panel says the picture is being sent before it is. The answer is advice only.

## 4. Learned vision (offline, local)

These run on the scanner's computer and need no account. They need a second GPU stack beside OpenCL (ONNX Runtime with DirectML on Windows), optional like every new dependency, and a CPU fallback or a clear "not available on this PC".

### 4.1 Learned stereo after the scan: P3, L

Already planned as RESEARCH_PLAN 4.1.4: RAFT-Stereo, IGEV and IGEV++ (MIT), CREStereo (Apache-2.0), offline on keyframes, never live. What this plan adds:

- **Train on our own pictures.** None of these was trained on a projected dot pattern seen by a monochrome sensor. The simulator already renders that, with the true depth, so it can make fine-tuning data. The training stays off the user's PC; the result ships as an ONNX file with its licence.
- **Measure before using.** On the simulator's parts and the real reference parts, compare against the classical matcher, by surface type (smooth casting, paint, holes, thin walls). Use it only where it measures better, and mark in the report which frames used it.

### 4.2 Cutting away the background: P2, M

**What.** Find the part in the camera pictures and drop the table, the board and the hand, so "Keep only these" needs no clicks.

**How.** SAM 2 (Apache-2.0), run offline on a few keyframes, prompted by the point the scan spent most time on. Its masks become a suggested selection on the mesh, shown in the same blue as a click selection, which the user accepts or corrects. It removes, never adds.

### 4.3 What not to do: ✗

From RESEARCH_PLAN, still true:

- **Learned tracking or odometry** (DROID-SLAM, DPVO): the dot pattern moves with the camera and dominates the picture, so they lock onto it (4.3).
- **Neural fields and Gaussian splatting for geometry**: their best accuracy is worse than what the scanner measures directly (4.5.4).
- **Learned hole filling or shape completion**: it invents geometry. At most a flagged cosmetic option, never in a measurement (4.6).
- **Weights under non-commercial licences** (FoundationStereo, DUSt3R, Depth Anything V2's large model and others): not usable, not even the weights (section 3 there).

## 5. Order of work

1. **`ohs/assist/` client** with the local and Claude backends, the setting, the key store, and the "AI off" path. **S.**
2. **Scan doctor** (3.1), with its number check and the planted-fault tests. **M.**
3. **Background cut** (4.2). **M.**
4. **Setup coach** (3.2). **S.**
5. **Scan to CAD** (3.3), once the reference parts are measured. **L.**
6. **Measuring by asking** (3.4) and **a look at the picture** (3.5). **M, S.**
7. **Learned stereo** (4.1), only if the dot projector and classical matching still leave the smooth-surface gap. **L.**

## 6. Open questions for the owner

- Should the default local model be named in the setup guide (and its download size and the PC it needs)?
- For Claude and ChatGPT: the user brings their own key. Is any other way wanted (for example, none at all in the first release, local only)?
- Should the doctor's text go into the printed report, or stay on screen only?
