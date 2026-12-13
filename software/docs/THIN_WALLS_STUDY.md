# Thin walls: where the error is left, and what to try next (study, 2026-12-12)

A reading and research pass only. Nothing in this note was built or run. Sources are
`VALIDATION.md`, `ENGINE_PLAN.md` (X5, X16, X17, X23), the code, and published work.

## Where things stand

A thin standing wall reads too thick for two separate reasons.

| share | size | status |
|---|---|---|
| **Tracking:** frame-to-model tracking places the two sides of the wall apart | +0.3 to +1.0 mm | **Solved by dots in the simulator** (X23 task 4a): the raw reading is within 0.03 mm, the same as at true poses. Markerless is still unsolved (X17: six remedies and Markers mode failed) |
| **Mesh model:** the TSDF loses what the depth holds | +0.2 to +0.8 mm at true poses, worst on the 0.5 mm wall | **Open.** The raw-frame reading (X16) is within 0.07 mm at true poses, so the data hold the answer |

With dots, everything that is left is the mesh's share. That makes it the next target for the accurate rev2 mode.

What is already known about the mesh's share:
- **The opposite-sides rule at 1 mm already reaches its ceiling.** At true poses it matches "each face fused from its own side's views alone" (`VALIDATION.md` ~2095). So a directional TSDF at 1 mm cannot do better, and is not worth building.
- **`fine_walls` (0.5 mm in the thin-wall bricks) halves the error.** What it misses is each wall's less-seen side: there the vertices find no crossing and keep their 1 mm place.
- **A probable cause, not checked:** the share rule switches only when opposite pairs make up at least 5 % of a voxel's observations, with `OPPOSITE_PRIOR = 16` (`ohs/track/recon_tsdf.py:245`). A side seen 1 to 3 times never gets there. The other possibility is that those voxels are simply not seen.
- **`fine_walls` grows the region by whole 8 mm bricks,** so the 3 mm rib ends up inside it and reads too thin. Any new step should grow the region by mesh rings instead.

## Published work (summary of a literature search)

**Mesh share**
1. **Move each vertex onto the raw depth points, gated by normal** (an MLS/RIMLS-style projection: Öztireli, Guennebaud & Gross, EG 2009). The less-seen side then pools hundreds of samples from all its frames, instead of 1 to 3 per fine voxel. It uses the same estimator as X16. Aroudj et al., TOG 2017, use the same rule for thin surfaces: a sample affects only nearby surface of similar orientation.
2. **Two-sided voxels with a hard side split** (He, Zheng, Zhu & Huang, "Real-Time 3D Reconstruction of Thin Surface Based on Laser Line Scanner", Sensors 2020). This is a handheld laser scanner posed by targets, on a hashed GPU TSDF. Each observation is assigned to one side of the voxel by its normal. Results: a 0.8 mm sheet within 0.2 mm of CAD, comparable to the HandySCAN 700, at 0.5 mm voxels and 0.9 mm truncation. No code was found.
3. **Directional TSDF** (Splietker & Behnke 2019, 2021, 2023). The code is under a non-commercial licence, so it would have to be reimplemented. It does not add samples to the less-seen side. The authors themselves report that a finer resolution barely helps.
- **Not for this problem:** screened Poisson, FSSR and multiscale signed-distance methods. Their kernels are wider than the wall, so the two sides cancel. VDBFusion is a plain TSDF. A full switch to surfels was already rejected.
- **Commercial scanners:** Creaform's volumetric method (Tubić, Hébert & Laurendeau 2004) is what He et al. extend for thin sheets. ZEISS INSPECT reads material thickness by pairing opposite points under an opening-angle limit, like X16. Positioning on targets clamped near a thin part's edge is the industry's answer for the tracking share.

**Tracking share (markerless)**
- **Targets** are the answer (rev2 dots). Dots on a fixture or clamp that straddles the edge are seen from both sides.
- **Rim and occluding-edge correspondences** (Choi, Trevor & Christensen, IROS 2013; PCL `OrganizedEdgeDetection`, BSD). Seen from above, both top corners of the wall are visible from either side, so a feature is shared across the turn. The width of the top strip is also a thickness reading that does not depend on tracking. The 0.5 mm wall's top strip may be too narrow.
- **A fixed-lag smoother with a motion prior** (CT-ICP, MIT licence) would revise the weakly held frames over the wall's ends before they are fused. It adds no information, so expect a modest gain.
- **A cheap check first:** the raw-frame profile in X17 found a flat cost across the separation. If its point pairs were not gated by normal, pairs across the wall pull the two faces together, which could flatten the cost. Re-run it with normal-gated pairs (cos > 0.7). The script is on the work drive, not on this laptop.
- **Not indicated:** an IMU (it drifts about 0.4 mm over a 1 s turn); a table-plane prior (the table's normal is at right angles to the separation); BundleFusion or submaps (their dense terms have the same flat cost).

## Recommended order (mesh share)

1. **Diagnostic (S, about half a day).** Run `make_fine_walls` on fins-s0 at true poses. For each vertex that kept its 1 mm place, sample along its normal and sort it into one of three classes: (i) no data, (ii) the second mean has a crossing but the rule never fired, (iii) neither mean has a crossing. This decides whether a cheap fix (step 4) is enough.
2. **Prototype "wall snap" as a study tool (M).**
   - For each flagged vertex (plus 2 rings, tapering to 0 by ring 4), gather the kept depth from the frames on its side: camera on the normal side, depth within 1.5 mm.
   - Use a 2.5 mm disc. Drop pixels near holes and depth steps, keep normals with cos > 0.7, and keep points within ±1.5 mm across.
   - Fit a robust quadric, or a plane where the disc is lopsided, and move the vertex along its normal (at most 1 mm).
   - Guards:
     - fewer than 3 frames or 60 points, or a face scatter over 0.7 mm: the vertex is not moved;
     - re-cast the pairing ray after the moves; any wall thinner than its two face fits allow goes back;
     - any triangle turned over is undone;
     - a mesh without flagged walls stays the same bit for bit.
   - Score the saved stage meshes with the scorecard's own fits, which takes seconds a try. Any edit under `ohs/` makes the scorecard re-run every cached arm, so keep the prototype outside `ohs/` until the final run.
   - **Kill early:** on fins-s0 at true poses, if the 0.5 mm wall is not at least 0.2 mm nearer the truth than fine_walls' +0.53, or any wall reads more than 0.1 mm thin, stop and write it up.
3. **Into `ohs` as `fine_walls_mode = "snap"` and `"both"`,** reusing the spool, the disk check, the app's choice and the scorecard hook. Graphics card's path only, as for X16. Off in Markers mode and for merged scans.
4. **Lower the fine model's `opposite_prior` and share start,** only if the diagnostic finds mostly class (ii). Re-run the noisy-table guard at 0.5 mm.
5. **Two-sided or directional voxels in the fine bricks only,** if wall ends or curved walls fail with the snap and class (iii) dominates.

**Stop rule for adoption**, fixed beforehand. Measured on the scorecard's app chain, standing walls and sheet, 3 seeds, true poses and tracked (12 runs, 60 wall readings):
- every wall of 2 mm or less is nearer the truth than the 1 mm mesh on every run;
- it is nearer than fine_walls on at least 50 of 60 readings, and on every 0.5 and 1 mm wall at true poses;
- at true poses every wall is within 0.15 mm of the truth;
- no wall reads more than 0.1 mm thinner than the truth;
- the 3 mm rib stays within ±0.05 mm of its 1 mm reading;
- the part's median and p95 error are no worse beyond the scene's spread;
- open loops ×1.00, and other recordings identical;
- time at most 1.25×, memory at most 1.3×.

Also check it on the dots-mode walls (`tests/test_app_process_dots.py`), where the mesh should approach the raw −0.03 to +0.02 mm.

## Results on the laptop (2026-12-12): the kill-early rule is missed, for a reason found

Harness: `C:\Users\root\ohs-thin\study.py`, outside the repository, so the engine's code and the scorecard's run identities are unchanged.
- It runs Follow the camera with the depth kept (plus Straighten when tracked), then three versions of the mesh step: the 1 mm mesh, `make_fine_walls`, and the wall snap.
- Each mesh then goes through Refine with lasers and the scorecard's own `judge`.
- It reproduces the published numbers exactly:
  - fins-s0 at true poses, 1 mm: 0.786 / 0.534 / 0.354; fine_walls: 0.530 / 0.248 / 0.010;
  - sheet-s0 at true poses, fine_walls: 0.005 / 0.047 / −0.089 (published 0.006 / 0.047 / −0.089).
- On this laptop's RTX 3070 Ti: Follow the camera 15 to 22 s a recording at true poses; the snap 20 to 60 s (most of it reading the kept depth in Python).

**The diagnostic (fins-s0, true poses).** Of 2,795 wall vertices, 2,624 (94 %) find a crossing in fine_walls' 0.5 mm model. The rest:
- 15 have no data (class i);
- 4 have a crossing in the second mean that the share rule did not use (class ii);
- 152 have a crossing in neither mean (class iii).

So the less-seen side is not missing from the 0.5 mm model: its surface is in the wrong place. Lowering `opposite_prior` (step 4) cannot help, and is dropped.

**The raw depth is unbiased.** Raw points on each face against the truth, at true poses: medians from −0.01 to +0.03 mm on every face of the 1 and 2 mm walls and of the sheet. The one exception is the 0.5 mm wall (+0.06 and +0.13).

The first snap version masked 6 px round holes and 3 px round depth steps. That threw away most of the points on small faces (the sheet's 1 mm rib kept 1,090 points from 16 frames, against 8,629 points from 45 frames unmasked). With 2 px and 1 px masks the snap reaches the data.

**Thickness error, true poses, seed 0** (mm; the scorecard's plane-gap reading). The snap rows use the 2 px / 1 px masks; r4 is a 4 mm gathering disc with at least 30 points:

| version | wall 0.5 | wall 1 | wall 2 | walls: part median | sheet flange 2 | rib 1 | rib 3 | sheet: part median |
|---|---|---|---|---|---|---|---|---|
| 1 mm mesh | +0.786 | +0.534 | +0.354 | 0.065 | +0.180 | +0.270 | +0.030 | 0.058 |
| fine_walls | +0.530 | +0.248 | +0.010 | 0.066 | +0.005 | +0.047 | −0.089 | 0.059 |
| snap alone, 2.5 mm disc | +0.780 | +0.372 | +0.097 | 0.059 | +0.093 | +0.027 | +0.057 | 0.046 |
| fine_walls, then snap | +0.559 | +0.152 | +0.002 | 0.061 | +0.087 | −0.019 | −0.055 | 0.046 |
| fine_walls, then snap, r4 | +0.518 | **+0.092** | −0.007 | 0.058 | +0.088 | −0.019 | −0.054 | **0.042** |

**Against the kill-early rule** (the 0.5 mm wall at least 0.2 mm nearer than fine_walls' +0.530): **missed**, +0.518. The work stops here as the rule says, with the cause found.
- One face of the 0.5 mm wall is barely seen in this recording: 312 raw points over 120 frames, against 1,937 on the other face. The walls stand close together in a box. Every version leaves that face 0.36 to 0.62 mm out in the median, with p90 of 1.4 to 1.6 mm.
- No mesh method can place a face the frames do not see. The X16 reading reaches it only because it pools a 10 mm patch.

**Where the frames do see a face, the snap puts it where the raw data say.**
- fins-s0's 1 mm wall: +0.248 to +0.092. Its 2 mm wall: −0.007.
- The sheet's 1 mm rib: −0.019. Its 3 mm rib: −0.054, better than fine_walls' −0.089, but 0.08 mm from the 1 mm mesh's +0.030. That misses the planned "±0.05 mm of the 1 mm reading" part of the rule.
- The part's median error is the best of every version: 0.042 against 0.058 and 0.059.
- **The flange's +0.088 against fine_walls' +0.005 is not a loss.**
  - Per face, the snap leaves the flange at +0.013 and +0.017 in the median, matching the raw depth's +0.014 and +0.020.
  - fine_walls pulls both faces inward (−0.041 and −0.022), and the plane fit's outward tail cancels that.
  - What is left after the snap is the raw depth's own outward offset (about +0.02 a face), plus a tail of vertices it could not move.

Not run: the other seeds, tracked poses, and dots mode. Recordings and kept depth for all 12 runs (3 seeds × 2 scenes × true and tracked) are in `C:\Users\root\ohs-thin\work` (about 19 GB).

### The full comparison: the revised rule, fixed before the runs (2026-12-12)

The owner asked for the full comparison under a rule that judges only the faces the frames saw.
- **Version judged:** "fine_walls, then snap, r4": 2 px / 1 px masks, a 4 mm disc, at least 30 points.
- **Runs:** 12, that is fins and sheet × seeds 0 to 2 × true poses and tracked. Each one: the 1 mm mesh, fine_walls, and the snap.
- **A wall counts** when each of its two faces has at least 1,000 raw depth points in the scorecard's core region, counted on the true-pose run of the same recording (the frames and their depth are the same tracked or not). Uncounted walls are reported separately, never dropped.

Adopted for the next step (into `ohs` as a mode beside fine_walls) only if all of these hold:
1. on every counted wall of every run, nearer the truth than the 1 mm mesh;
2. nearer than fine_walls on at least 80 % of the counted wall readings, with a median gain above 0;
3. no counted wall reads more than 0.1 mm thinner than the truth;
4. the part's median error, on every run, no worse than the 1 mm mesh's by more than 0.005 mm;
5. open loops ×1.00.

The original rule's parts are reported beside it but do not decide:
- the 3 mm rib within ±0.05 mm of its 1 mm reading;
- every wall within 0.15 mm of the truth at true poses.

### The full comparison: result (2026-12-12): not adopted

All 36 runs completed (12 recordings × the 1 mm mesh, fine_walls and the snap).
- Tables: `C:\Users\root\ohs-thin\verdict.txt` (made by `verdict.py`).
- Point counts per face: `counts.json`.
- The 0.5 mm wall is uncounted on all three seeds: its less-seen face has 312 to 603 raw points. Every other wall counts, 30 readings in all.

| the rule | result |
|---|---|
| 1. nearer than the 1 mm mesh on every counted wall | **missed**, 28 of 30. The sheet's 3 mm rib at true poses, seeds 0 and 2: −0.054 and −0.050 against +0.030 and +0.035 |
| 2. nearer than fine_walls on at least 80 % | **missed**, 15 of 30 (50 %); median gain 0.000 mm |
| 3. none more than 0.1 mm too thin | met. The most is −0.054 |
| 4. part median no worse than 1 mm + 0.005 | met on all 12 runs |
| 5. open loops ×1.00 | met |

What the 30 readings show:
- **At true poses the snap does what it was built for on the standing walls.**
  - 1 mm wall: +0.092 / +0.033 / +0.205, against fine_walls' +0.248 / +0.110 / +0.290.
  - 2 mm wall: −0.007 / +0.010 / −0.008, against +0.010 / −0.064 / −0.112.
  - It is nearer than fine_walls on all 6 standing-wall readings at true poses.
  - The part's median error is the best of the three versions on all 6 true-pose runs: walls 0.058 to 0.060 against fine_walls' 0.066 to 0.074; sheet 0.042 against 0.058 to 0.059.
- **On the sheet at true poses both versions are within ±0.09 mm,** and the snap is nearer on only 4 of 9 readings.
  - fine_walls' small readings there come from faces pulled inward (−0.02 to −0.04) that an outward tail cancels.
  - The snap leaves each face where the raw depth puts it (+0.01 to +0.05).
  - The scorecard's plane-gap reading is sensitive to the tails, and does not separate these two cases.
- **At tracked poses the snap is worse than fine_walls on most readings** (walls +0.04 to +0.10 thicker; part median worse on 5 of 6).
  - Tracking puts the frames of a wall's two sides 0.3 to 1.0 mm apart. The snap places each face on its own frames, so it reproduces that offset faithfully.
  - fine_walls' fused model averages part of it away.
  - Without right poses the snap has nothing better to stand on.
- **The 3 mm rib's thinning comes from fine_walls** (−0.048 to −0.089 at true poses: its region is grown by whole 8 mm bricks). The snap after it brings it partly back.
- **The 0.5 mm wall is not reachable by any mesh method on these recordings.**
  - One face is barely seen.
  - Even the raw depth reads that wall's faces 0.06 to 0.14 mm out (at that thickness the stereo matcher blurs the two faces together).

**What this leaves.**
- The snap is a method for scans whose poses are right: dots mode (X23), where the frames sit within 0.03 mm of true poses.
- On markerless scans it should not run.
- Two measurements would settle it before any engine work:
  1. The snap on dots-mode recordings of the standing walls (`tests/test_app_process_dots.py` makes them). It is judged by the same rule, with "tracked" meaning dots-tracked.
  2. A reading per face, or one with trimmed tails, beside the plane gap, so that a lucky cancellation is not scored as accuracy.
- Neither was run.

### Dots mode: the rule, fixed before the runs (2026-12-12)

The owner asked for the snap on dots-mode scans.
- **Recordings** (`C:\Users\root\ohs-thin\render_dots.py`), frames in turn as in X23 task 4a:
  - **Standing walls:** `fins_dots_scene` (targets 50 to 100 mm apart on the base plate and the table, none on a wall). 240 frames at 60 a second, the scorecard's fins motion.
  - **Sheet:** the same placing of targets on the sheet's table and foot. 480 frames at 20 a second, its 400° orbit.
  - Seeds 0 to 2 of each.
- **Runs:** 12, that is 2 scenes × 3 seeds × 2 kinds of poses: dots mode's own poses (no Straighten: its anchors from targets are not written) and true poses on the same recording. Each run has three versions: the 1 mm mesh, fine_walls, and the snap (r4, as above).
- **Judging:** the scorecard's judge, on the scorecard's fins and sheet truth (the targets are stickers of no thickness).
- **A wall counts** as before: each face has at least 1,000 raw points in the core region, counted on the true-pose run.

The decision is taken on the **dots-pose runs**, with the same five rules as the full comparison:
1. nearer than the 1 mm mesh on every counted wall;
2. nearer than fine_walls on at least 80 % of the counted readings, with a median gain above 0;
3. none more than 0.1 mm too thin;
4. part median no worse than the 1 mm mesh's + 0.005 mm;
5. open loops ×1.00.

Reported beside it, not deciding:
- the snap at dots poses against the snap at true poses, per wall: does it follow dots as it follows true poses (within 0.05 mm)?
- a per-face reading (the median offset of each face's vertices from the true face), beside the plane gap;
- the uncounted walls.

### Dots mode: result (2026-12-12): not adopted

All 36 runs finished, no frame lost. Dots mode's path came within 0.03 to 0.04 mm median (0.11 mm largest) on the
standing walls and 0.12 to 0.17 mm (0.32 mm largest) on the sheet. Output: `C:\Users\root\ohs-thin\verdict_dots.txt`.

**The rule, on the 15 counted walls at dots poses:**

| rule | result | |
|---|---|---|
| 1. nearer than the 1 mm mesh on every wall | **missed**, 14 of 15 | sheet s0, 3 mm rib: snap -0.069 mm, 1 mm mesh -0.049 mm |
| 2. nearer than fine_walls on 80 % | **missed**, 11 of 15 (73 %), median gain +0.044 mm | lost on the sheet's flange on all three seeds (+0.081 to +0.108 against fine_walls' +0.021 to +0.049) and the 1 mm rib of s2 |
| 3. none more than 0.1 mm too thin | kept | thinnest -0.092 mm |
| 4. part median | kept | the snap is best on all 6 dots runs: 0.071 to 0.077 mm on the walls (1 mm mesh 0.100 to 0.109), 0.046 to 0.049 mm on the sheet (0.113 to 0.127) |
| 5. open loops | kept | x1.00 |

**Where the snap helps:** the standing walls' 1 mm wall at dots poses: +0.074, +0.136, +0.273 mm against fine_walls'
+0.152, +0.279, +0.385 (plane gap); per face +0.001, -0.003, +0.068 against +0.080, +0.116, +0.194. The same as at true
poses: dots poses do not undo it.

**Where it loses:** the sheet's 2 mm flange, seen from both sides by many views, where fine_walls was already near
(+0.02 to +0.05 mm). The snap reads it +0.08 to +0.11 mm. The same miss decided the full comparison.

**Reported, not deciding:**
- **Snap at dots poses against at true poses:** within 0.05 mm on 14 of 18 plane-gap readings; out on the walls' 1 mm
  wall at s2 (-0.090), the sheet's 1 mm rib at s0 and s2 (+0.083, +0.090) and its flange at s2 (+0.137, where the
  true-pose flange read -0.056). Per face all 18 are within 0.064 mm.
- **Per-face reading:** nearer than the 1 mm mesh 14 of 15, nearer than fine_walls 11 of 15: the same count as the
  plane gap.
- **Uncounted 0.5 mm wall** (340 to 685 points on its less-seen face): snap +0.364 to +0.504 against fine_walls' +0.427
  to +0.526. Better, still far off.
- **The earlier 12 runs, read per face** (`faces_old.txt`): at true poses the snap's sheet faces read +0.026 to +0.030
  (flange), +0.028 to +0.062 (1 mm rib) and -0.051 to +0.015 (3 mm rib); fine_walls -0.045 to -0.063, +0.058 to
  +0.086, -0.021 to -0.073. At tracked (markerless) poses the snap changes little: the tracking's own share dominates.

**Decision:** not adopted, by the rule fixed before the runs. The snap stays out of Make mesh. Its plain gain (the
part median, the less-seen face of the 1 mm wall) is real at dots poses, but it costs the well-seen sheet flange a
few hundredths of a millimetre, the case fine_walls already handles. A version that leaves walls with enough views
on both sides alone would be a new arm with a new rule, not a rescue of this one.

## Running it on this laptop
- **Recordings:** `python tools/scorecard.py render --scenes fins sheet --seeds 0 1 2 --cache C:/ohs-sc`. That is 1,080 frames rendered on the processor: about 20 to 40 min and 2.5 GB. The work drive's recordings are not here.
- **The three arms:**
  - the 1 mm baseline: `baseline --chain app --scenes fins sheet --seeds 0 1 2 --save thin-1mm`;
  - `--set-param process.fine_walls=true`;
  - the candidate.
- **Time:** each arm is about 10 to 15 min of 12 Make mesh jobs.
- **Disk:** a depth spool per recording is about 8.5 GB in all.
- **First:** check that `ohs.compute.get_device()` picks the NVIDIA card. fine_walls has never run on this laptop.
