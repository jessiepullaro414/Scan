# Feature plan: the six "Later" items

Written 2026-11-17 from the code as it is at `main` = 274239b. It covers the six larger items of
[`ROADMAP.md`](ROADMAP.md), section 4, that do not wait for anything else:

| | Item | What the user gets |
|---|---|---|
| **K** | Kept features and a coordinate system | Fits and measurements stay with the scan, have names, and the part can be set on its own axes. Not one of the six: it is what Inspection and Scan to CAD both stand on. |
| **I** | Inspection | Sections, comparison with a reference model, gap and flush, a report. |
| **C** | Scan to CAD | The fitted shapes as a STEP file and a FreeCAD macro, with suggested nominal sizes to approve. |
| **H** | Calibration health | Valid / Check recommended / Recalibration required, with the step to redo. |
| **N** | Next-best-view guidance | Where to scan again, and from which side. |
| **R** | Data retention | How much raw data a project keeps, what it costs on disk, and a safe way to free space. |
| **P** | Presets by object type | "What are you scanning?" sets sensible values; every value stays open. |

**This is a proposal.** As the roadmap says, each item still needs the owner's go-ahead. Nothing
here is started.

## Rules

The rules of [`MAINTENANCE_PLAN.md`](MAINTENANCE_PLAN.md) hold: one task, one commit; the test is
written first and seen to fail; tests are never loosened; engine work is tested on the GPU path
and with `OHS_COMPUTE=cpu`. On top of them:

1. **Defaults do not move.** A task may add an option that is off, or a file next to the existing
   ones. Anything that changes a scan's result, a mesh edit's output or a file the app already
   writes waits for the owner's yes. Such tasks are marked **(owner)**.
2. **No new dependency without a yes.** Marked **(dep)**. The plan is written so that the first
   version of every item needs none.
3. **Measured before claimed.** Each item has a measuring task with a stop rule. What the
   simulator cannot show waits for the real scanner and is marked **(hw)**.
4. **The app warns, it does not block** (roadmap, principle 4). Health states, weak areas and
   retention warnings are shown and written into the report; none of them stops a scan.
5. Written up in `VALIDATION.md` (numbers) and `APP_API.md` (routes) in the same commit.

Sizes: **S** up to half a day, **M** one to two days, **L** several days. They are guesses.

## Suggested order

1. **K1–K3** (kept features, extents and relations in the engine, coordinate system).
2. **C1–C2** (STEP and FreeCAD export): small once K is there, and the first thing a
   reverse-engineering user asks for.
3. **I1–I4** (sections, reference comparison, report, then gap and flush).
4. **H1–H4** (calibration health), best before the first real scans, because that is when a
   calibration will first go stale.
5. **N1–N2** (where to scan again, a second pass).
6. **R1–R3** (disk use, freeing space, modes).
7. **P1–P3** (presets), last on purpose: the roadmap asks for presets "where measurements show
   the settings matter", and real scans will say more than the simulator.

K comes first whatever else is chosen for I or C. H, N, R and P do not depend on K or on each
other, so any of them can be taken first.

## Decisions for the owner

| # | Question | Suggestion |
|---|---|---|
| D1 | How is the report made into a PDF? | First a self-contained HTML report that prints cleanly (the system's "Save as PDF"), no dependency. A PDF library (fpdf2 or reportlab, a few MB) only if a one-click PDF file is wanted. |
| D2 | STEP: our own small writer, or OpenCascade (OCP / CadQuery)? | Our own writer for planes, cylinders, circles, points and axes. It is a text format and these shapes are simple. OpenCascade is LGPL and would add hundreds of MB to the exe; it is only needed to *read* STEP or to write free-form surfaces, and neither is planned. |
| D3 | How do we know a STEP file opens in real CAD? | Tests read the file back with a small reader of our own. Beyond that, either the owner opens the test files in their CAD program, or FreeCAD is installed on this PC for a round-trip test (an install: needs a yes). |
| D4 | Retention: which mode is the default? | Keep everything, as today, until real recordings show the sizes. The roadmap's three names stay (Standard / Engineering / Full); the default is the owner's choice. |
| D5 | Presets: which ones, and what are they called? | Decided after P1's measurements. "General" is today's behaviour, unchanged. |
| D6 | May `mesh.ply` carry one more value per vertex (how many independent looks it had)? | Needed by N1 to say *why* an area is weak. It adds a property and changes no existing one. |
| D7 | The CPU path: switch on the depth fix, the velocity guard and the stricter ray-cast threshold together (`MAINTENANCE_PLAN.md` F14, "Cw8")? Open since 2026-11-20. | Yes. It is better on every scene in position and rotation (dark brackets 167 to 42 mm and 249 to 0.9 mm, thin plates 36 and 50 to 5.7 mm), tracks every frame, and lets the calibration status judge the lasers and the IMU on that path. It misses the rule on one number: the car panel's tracker against the gyro, 0.0087° a frame instead of 0.0081°. The GPU path stays bit for bit. |
| D8 | Guidance at half resolution (N1): at 640x400 the guided passes show no gain on either path, and the loop's test is skipped on the CPU path for that reason. Does that matter? Open since 2026-11-20. | No for now: the scanner's cameras are 1280x800, where guided passes beat random ones on 4 of 5 seeds. Keep the skip, and look again when poses for the sides a scan never saw are built. |
| D9 | Hole filling can triangulate the same hole differently from run to run (`MAINTENANCE_PLAN.md` F15). Make it repeatable? Open since 2026-11-20. | Yes, as an option first: it changes which triangles an edit makes (not what was measured), so by the standing rule it is built off and switched on after a look. |
| D10 | The calibration status's limits (a board check older than 14 days, 2 of the last 3 scans, 0.3 px at launch) are provisional. | Leave them until the real scanner has been measured (H5). |

**Decided by the owner (2026-11-20):**
- **D7:** yes. The CPU path's improvements (the depth fix, the velocity guard and the stricter
  ray-cast threshold, `MAINTENANCE_PLAN.md` F14) are switched on for that path, with the one
  number that is worse (the car panel's tracker against the gyro) accepted.
- **D8:** no, guidance at half resolution does not matter for now; the loop's test stays skipped
  on the CPU path.
- **D9:** yes. Hole filling is made repeatable from run to run, built as an option that is off
  first (`MAINTENANCE_PLAN.md` F15).
- **D10:** the calibration status's limits wait for the real scanner; no problem.

**Decided by the owner (2026-11-19):**
- **D5:** the presets and their names are chosen from P1's measurements; "General" stays
  exactly today's behaviour and stays the default.
- **D6:** yes. `mesh.ply` may carry each vertex's count of independent looks, with every
  existing value unchanged.
- **D4** is not changed: new scans are kept in full; a scan is moved to a lighter mode by
  hand (R2).
- **The CPU path** (`MAINTENANCE_PLAN.md` F14): a fix that changes what that path produces
  is adopted when it measures better on every test scene and leaves the GPU path bit for
  bit unchanged; investigating and iterating there is welcome.
- **Standing rule for work done unattended:** anything that would change GPU-path scan
  results or the output of a mesh edit is built as an option that is off; the switch waits
  for the owner.

**Decided by the owner (2026-11-17):**
- **D1:** go ahead with Inspection; the report is a self-contained HTML page that prints to PDF.
- **D2:** our own small STEP writer. **D3:** FreeCAD is on this PC for the round-trip check (a
  portable copy of 1.1.4 under `C:\Users\Garage\Tools\`; the installer needs an administrator
  prompt).
- **An approved relation and the CAD file** (asked after C3): the user gets the option. When a
  relation is approved, they choose whether one of its two shapes moves to suit it in the
  export, and which one, or whether it stays listed only.
- **Offers that only a known bias allows** (asked after C3): not assumed. A Ø 14.3 boss may
  well be a Ø 14.3 boss. By default only the ± makes an offer; the user can choose to see the
  bias-only ones as well, marked as such.
- **K3:** with a hole as the origin its centre is the origin; strict 3-2-1 stays a switch.
  Asked again on 2026-11-17 whether changing the default would be an improvement: it would
  not (the hole's centre as the origin is what measuring machines do and what the tests ask
  for), so it stays.
- **The merge of several scans** (2026-11-17, "Go ahead and fix it"): it must keep thin parts
  and each part's foot; the table is kept out with the single-scan rule, not by cutting 2 mm
  off every frame. It changes merged scans.
- **The alignment from shape, `MAINTENANCE_PLAN.md` F11** (2026-11-17): we cannot know what
  the parts will be. The alignment should find the pose from whatever angle the scans were
  taken when enough of the part is shared, and when it is not sure it must say so and let the
  person align the scans (picked points), not accept a guess.
- **Smoothing's "within 2σ" limit** (2026-11-17): "if it doesn't protect the edges it's
  probably not worth it". It was added with smoothing as a safety limit; measured, it holds
  back only well-measured surface and protects no edge. **Settled the same day ("Off edges
  is fine"):** the "Body panel" and "Bracket / mechanical" recipes smooth away from edges
  instead (`away_from_edges`); on the bracket the edge vertices made worse fall from 23–46 %
  to 1.4–2.9 % (`VALIDATION.md`, "Smoothing's "within 2σ" limit on today's engine"). The
  Smooth tab's own switch for the limit is **off by default** since the same day ("Off by
  default please"); it can still be turned on.

---

## K. Kept features and a coordinate system

**Today:** a fit lives in the viewer's memory (`useState` in `ui/src/pages/ViewerPage.tsx`) and
is gone when the page closes. Fits are numbered, not named. The engine gives a plane no outline
and a cylinder no length; the UI works those out for drawing (`summarizeRegion`,
`ui/src/lib/fits.ts`). Relations between two fits (distance, angle) are computed in the UI only,
and only the distance between parallel planes has a ±. There is no coordinate system: every
number is in the scan's own frame.

### [x] K1. Fits and measurements are kept with the scan (M)
- **What:** `scans/<sid>/features.json` (with a `format_version`): each feature has an id, a name
  the user can change, the kind, the fitted shape with its ± values, the click it was grown from
  (point, kind, tolerances), its warnings, and the mesh version it was fitted on. Two-point
  measurements and relations between two features are kept in the same file.
- **Where:** new `ohs/measure/features.py` (the records, load, save, validation); routes
  `GET/POST/PATCH/DELETE /api/projects/{pid}/scans/{sid}/features` beside the fit route
  (`ohs/server/app.py:537`, `ProcessManager.fit`); the viewer's Fits and Measurements panels
  read and write through a store instead of `useState`.
- **When the mesh changes** (an edit, Make mesh again): the features stay, marked "fitted on an
  earlier mesh", with one button to fit them again from their saved clicks. Nothing is refitted
  silently.
- **Test first:** save, reload and rename over the API; a feature saved on mesh version 3 is
  marked after an edit and comes back within its ± after "fit again".
- **Done when:** closing and reopening the viewer shows the same named fits.
- **Done 2026-11-17.** `ohs/measure/features.py` (the file, checked on every read and write,
  written through a temporary file), `ohs/server/features.py` and eight routes under
  `.../features` (`APP_API.md`, "Kept features"). A fit click in the viewer now keeps the fit;
  fits, distances and relations can be renamed (double-click, or the pencil); each fit's region
  is kept in its own file (`features/<id>.npy`) for the mesh it was fitted on. After an edit a
  fit shows "Fitted on an earlier mesh" and one "Fit again" button refits all such fits on the
  server from their saved clicks; one that cannot be refitted stays, marked, with the reason.
  - *Found in review, test first:* a fit whose whole region had been cut away was fitted again
    on the nearest other surface, under the same name. Now refused ("the surface under this fit
    is gone") when the nearest measured face is more than 2 mm and 1.5 of its own longest edge
    from the saved click.
  - Checked in the app on a real scan of 804,382 triangles: a plane kept, renamed, there again
    after a reload; marked after an edit; fitted again with its name.
  - Tests: 37 on both paths (the file, the routes), 51 UI checks (the mock routes, the store).
  - `extent`, null at first, is filled since K2 reached the app (below).

### [x] K2. Extents and relations move into the engine (M)
- **What:** `RegionFit` gains the extent of its region: a plane's outline (the region's boundary
  projected onto the plane, plus its oriented rectangle), a cylinder's span along its axis and
  the arc it covers, a hole's edge loop (`RegionFit.edge` exists; `processing.py:1808` does not
  send it). New `ohs/measure/relate.py` with the relations the UI has today (`relate` in
  `fits.ts`) plus the distance between two hole centres, each with a ± from both fits.
- **Why in the engine:** the report (I3) and the CAD export (C1) need the same numbers the viewer
  shows. One source, and the UI displays it.
- **Test first:** on the synthetic meshes of `tests/test_measure_*` the engine's relations equal
  the UI's numbers to 1e-6; ±2σ covers the true relation about 95 % of the time over seeded
  trials, as for the fits themselves.
- **Engine done 2026-11-17.** `RegionFit.extent` (`region_extent` in `ohs/measure/region.py`;
  in `to_dict(with_extent=True)`, so today's answers keep their keys) and
  `ohs/measure/relate.py` (`relate`, with a 1σ on every relation that can have one). The values
  equal the viewer's on a shared set of cases; ±2σ covers the truth 94.5–98 % of the time; the
  fits are unchanged (`VALIDATION.md`, "Relations between two fits, and where a fit's region
  lies").
  - *Found by trying it in the app:* the first version's plane outline took 23 s on a real-size
    scan (every loop tested against every other; the synthetic meshes have a handful of loops,
    the scan's table 2,810). Now 0.12–0.14 s there, with a test on a plate of 529 holes.
  - **Known limits:** a hole's direction has no ±, so angles with it have none; the ± of skew
    axes is up to 1.4 times off on part-round cylinders (the fits keep no full covariance).
- **In the app, done 2026-11-17.** A kept fit carries its extent: the small part in
  `features.json` (a plane's rectangle, area and loop counts; a cylinder's span and arc; a
  hole's edge up to 128 points), a plane's outline in its own file
  (`features/<id>.outline.npz`, served by `GET .../features/{id}/outline`). `POST .../fit`
  answers exactly what it did. Kept relations and the viewer's two-fit card show the engine's
  record with its ± (`GET .../features/relate?a=&b=`); where the engine has no ±, the card says
  why in the engine's words. Each fit's card shows its size (a plane's two sides and area, a
  cylinder's length and arc), and the 3D outline is the engine's rectangle or span and arc.
  - A fit kept before this has no extent: a note with "Fit again" measures it on its own mesh
    (the shape stays identical, so the part's frame stays current).
  - On a real-size scan (804,372 triangles; the table's outline 60,627 points in 720 loops):
    the kept fit's record is about 1.3 kB and `GET .../features` answers in 18 ms; the outline
    is 2.4 MB as JSON, in its own file; keeping the fit takes 1.5 s, the fit's own time.
  - Checked in the app on that scan: the note and "Fit again", the size and area, the rectangle
    drawn, the relation card with the engine's ±.
  - Tests: a new file for the routes (`test_server_extent.py`), 383 pass on both paths over the
    measure and kept-features files; 28 UI test files.
  - `test_server_features.py` asserted a kept fit's extent was None (K1's state); that line
    now asserts the plane's extent.
  - **Left, seen on the way:** writing a 1.27M-face region's file takes about 0.8 s on the
    simulated door scan (K1's `save_faces`): worth a look. Not seen by eye: a cylinder's arc
    and span drawn in 3D (no cylinder on the scans at hand).

### [x] K3. A coordinate system for the part (M)
- **What:** the 3-2-1 rule from kept features: a plane gives the first axis, a second plane or an
  axis gives the direction of the second, a hole centre or a point gives the origin. Stored in
  `features.json` as the part's frame. The viewer shows the axes and can show every number in
  that frame. Downloads stay in the scan's frame unless the user picks "in the part's frame".
- **Where:** `ohs/measure/frame.py`; a "Coordinate system" panel in the viewer.
- **Test first:** on a box with a hole, the frame built from (top face, side face, hole) puts the
  hole's centre at the origin and the faces on the axes to within their ±; a mesh exported in the
  frame and loaded again has the hole at the origin.
- **Engine done 2026-11-17** (`ohs/measure/frame.py`, `part_frame` and `PartFrame`; 151 tests on
  both paths). The primary is a plane; the secondary a side face, an axis lying along the
  primary, or a second hole across it ("face, hole, hole"); the origin a hole, a cylinder, a
  point or a third face (a corner). Signs come from where the features lie, never from a
  normal's sign, so the same features always give the same frame; two switches flip an axis.
  - *A choice made:* with a hole as the origin, the hole's centre **is** the origin (the test
    above asks for it), which is "level, turn, origin" as measuring machines do it: the primary
    sets three degrees of freedom, the secondary one, the hole two. The strict 3-2-1 count (the
    side face is X = 0 and the hole sets only Y) is the option `secondary_zero`; three faces are
    strict 3-2-1 by themselves.
  - The frame's ± is carried over from the fits'; ±2σ covers the true frame as it should
    (`VALIDATION.md`, "The part's coordinate system").
- **Server and viewer done 2026-11-17.** `POST / DELETE .../features/frame` build the frame from
  three kept fits and keep it under `frame` in `features.json`; a refusal is answered in the
  engine's words, and a fit made on an earlier mesh may not be used. `GET
  .../features/frame/mesh.ply` and `mesh.stl` give the current mesh in the part's frame; the
  ordinary downloads are byte-identical with or without a frame (`APP_API.md`, "The part's
  frame").
  - The viewer's "Coordinate system" panel: three slots filled from the kept fits, the axis
    names, two flips and "Strict 3-2-1", each with a card on hover; the frame's ± and warnings;
    the part's axes drawn at its origin; one switch, "Numbers in the part's frame", for the
    positions and directions in the fits and measurements panels (sizes, distances, angles and
    ± do not change with the frame); "STL / PLY in the part's frame" in the Download panel.
  - The frame is **out of date** when a fit it was built from was deleted, fitted again or
    changed; it is then shown dashed with the reasons and a "Build again" button. Nothing is
    rebuilt on its own. A rename does not count.
  - Each fit's card now also shows its position and direction (it showed none before, so the
    switch would have had nothing to change).
  - `ProcessManager.mesh_arrays` is the public way to the current mesh; the kept features no
    longer read private members (K1's note).
  - Checked in the app on a simulated bracket scan (715,226 triangles) with one real fit and two
    made up for the check: built, the axes drawn, the hole's centre reads 0, 0, 0 with the
    switch on, the STL in the part's frame downloads with all its triangles.
  - Tests: 14 for the routes and 3 for the file on both paths, 60 UI checks.
  - **Left:** picking a point (not a kept fit) as the origin in the viewer (the route takes
    one); the frame's ± on meshes of simulated scans.

---

## I. Inspection

**Today:** fits (plane, cylinder, hole), a two-point ruler, the deviation map of an edited mesh
against the measured one (`ohs/mesh/offset.py`, `surface_offset`), the Check answer, the Lasers
shading. No section or clipping plane, no reference model, no report other than the processing
`report.json`. Mesh readers for PLY, STL and OBJ exist (`load_mesh`, `ohs/track/export.py:405`)
but nothing can be uploaded.

### [x] I1. Sections (M)
- **What:** cut the mesh with a plane: a kept plane moved along its normal, a plane of the part's
  frame (K3), or three clicked points. The engine returns the cut as ordered lines in the plane's
  own 2D coordinates, each point with its sigma. The viewer hides one side of the cut and shows
  the 2D profile in a panel, where two clicks measure a distance. Download as **DXF** and **SVG**
  at 1:1 in mm (both are text formats: our own writers, no dependency).
- **Where:** new `ohs/mesh/section.py`; route `POST .../section`; `viewer/SectionPanel.tsx`.
- **Test first:** a box cut square gives a rectangle of the true size, closed; a cylinder cut at
  an angle gives an ellipse with the right axes; the DXF read back gives the same points; a cut
  through a filled (not measured) area marks that stretch as not measured.
- **Engine done 2026-11-17.** `ohs/mesh/section.py`: the cutting plane from a point and a
  normal, a fitted plane moved along its normal, a plane of the part's frame ("Z = 12") or
  three points; `section` gives ordered lines (closed where the surface is closed) in the
  plane's 2D axes and in 3D, each point with its sigma, each stretch measured or filled, with
  lengths, signed areas and the bounding box. The drawing is seen from the side the normal
  points to, "up" is Z (Y for a nearly level cut), in the part's axes when there is a frame,
  and never mirrored. `ohs/cad/dxf.py` (R12, mm, two layers) and `ohs/cad/svg.py` (1:1, a
  scale bar) write it.
  - A cut of a real-size scan takes about 30 ms; the numbers are in `VALIDATION.md`,
    "Sections". FreeCAD 1.1.4 reads the DXF back to 1e-6 mm.
  - Tests: 42 on both paths, with a DXF reader of our own (`tests/dxf_reader.py`).
  - `section` is not exported from `ohs/mesh/__init__.py` because a function of that name would
    hide the module: import `ohs.mesh.section`.
- **In the app, done 2026-11-17.** `POST .../section` cuts the current mesh; the plane is
  named by a kept plane and an offset, an axis of the part's frame and a value, a point and a
  normal, or three points. `.../section/section.dxf` and `.svg` are the downloads. Kept
  sections live in `features.json` (`sections`: a name and the plane as numbers, not the
  lines) and are cut again on the current mesh when opened; the answer says when the mesh has
  changed since. Deleting a fit leaves a section defined from it as it is (`APP_API.md`,
  "Sections").
  - *The Section tool* (key S): the plane from a kept plane with an offset to type or drag,
    from the part's frame, or from three clicks; the plane shown faintly and the cut drawn on
    the model; "Hide the part in front"; a panel with the 2D profile (measured stretches
    solid, not-measured dashed red, a scale bar, named axes) that can be zoomed and panned;
    two clicks on the profile measure a distance, snapping to its points; Keep with a name;
    DXF and SVG.
  - *While dragging:* a compact answer (2D points only, at most 20,000, the longest lines
    first; the numbers and the downloads always hold the whole cut), one request at a time
    with only the newest waiting, and the plane itself moves at once.
  - Checked in the app on the real-size scan (804,372 triangles): a cut 40 mm off the table
    shows the ball's arc (46.9 mm), hiding the front works, two clicks read 32.193 mm, Keep
    and both downloads work. A cut exactly in the noisy table's plane has 3,218 lines and
    211,086 points; the panel shows the longest and says so.
  - Tests: 12 for the routes on both paths; 91 UI checks.
  - **Left:** not seen by eye: the part's frame mode and the three-click mode against the real
    engine. A cut lying exactly in a noisy fitted plane takes 0.9 s in the engine, and that
    is where the tool opens (offset 0 on the first kept plane): worth a better first offset.

### [x] I2. Comparison with a reference model (L)
- **What:** load an STL, OBJ or PLY as the reference, align the scan to it, and show the
  Deviation shading against it with a tolerance: "93 % within ± 0.5 mm", and the areas outside.
- **Where:** an upload route that stores the file under `<project>/references/`; alignment
  through `scan_cloud_from_mesh` and `align_pair` (`ohs/align/pairwise.py`), started from the
  shape, from picked point pairs (the Align page has both) or from the part's frame (K3); the
  map through `surface_offset`, which already takes any reference mesh.
- **Two ways to align, and the report says which:** a best fit hides an overall shift or bend; an
  alignment on datums (K3) shows it. Both are offered.
- **Units:** a reference whose size is 25.4 or 1,000 times off is asked about, not guessed.
- **Not in this task:** a STEP file as the reference (it needs OpenCascade to read, D2).
- **Test first:** a simulated scan against its scene's own mesh reads the known scan error (the
  numbers of `VALIDATION.md`); the same scan against a reference with one face moved 1 mm shows
  that face 1 mm off and the rest unchanged.
- **Engine done 2026-11-17.** `ohs/inspect/reference.py`: `read_reference` (STL, OBJ, PLY;
  refusals in words; the winding made consistent, an inside-out model turned round; a
  reference about an inch, cm, m or µm factor off is a finding to confirm, never guessed), three
  alignments (`align_by_shape`, `align_by_points` with or without a refinement,
  `align_by_datums` from the part's frame with no fit), the deviation per vertex with the
  scan's sigma beside it, and the answer for a tolerance (shares by area, worst values, robust
  statistics, the areas outside as regions, each saying whether it exceeds the scan's own
  uncertainty). A best fit given the datums also says how far it is from the datum pose.
  - *Not on the reference:* scan surface more than 3 mm from the reference, outside its box
    or facing the other way (the table, clamps) counts in no share; reference area the scan
    did not cover is reported.
  - At real size (the bracket on its table, 715,226 triangles): 0.5 s to read, 4.7 s to align
    from the shapes, 0.3 s for the deviation; the pose is found with the table in the scan;
    87 % within ± 0.3 mm. Numbers in `VALIDATION.md`, "A scan compared with a reference model".
  - Tests: 12 on both paths (one marked slow, 11 s, on a cached recording).
  - *Found on the way:* the alignment engine accepted a pose turned 180° when stray points
    were left on the table; worked round here, and written up as `MAINTENANCE_PLAN.md`, F11,
    because the Align page uses the same engine.
  - The simulator has no true mesh for its scenes built from primitives (the test builds the
    bracket's itself).
- **In the app, done 2026-11-17.** References belong to a project (`<project>/references/`:
  the file as it came, a display copy, an index); a file is added as the raw request body
  (no upload package needed), 100 MB at most, its name never used as a path. A scan's
  comparison is kept in `scans/<sid>/comparison.json` (the reference, the units decision, the
  alignment and its pose, the tolerance; not the arrays). Aligning from the shape runs as a
  job with progress and cancel; the deviation is served like the existing deviation shading;
  a tolerance answers in 0.02 s (`APP_API.md`, "References and the comparison with one").
  - *The viewer's "Compare with a reference" panel:* add or pick a reference; the units
    question with both sizes when the engine is not sure; how to align (from the shape, on
    the part's axes, from points picked side by side on scan and reference) with a card on
    hover for each; the result in words; the reference as a faint ghost; the shading
    "Reference" (key 7) with a tolerance, grey for what is not on the reference; the sentence
    and a share bar; what was not compared; the areas outside the tolerance, each saying
    plainly whether it exceeds the scan's own uncertainty and flying to its place.
  - Checked in the app against the real engine: the simulated bracket scan (715,226
    triangles) against the bracket's true shape, added as an STL: aligned from the shape in a
    few seconds with the table set aside, "86 % within ± 0.3 mm (8.5 % above, 5.1 % below)",
    the table grey, 38 areas listed.
  - Tests: 10 for the routes on both paths; 38 UI test files.
  - **Left:** not seen by eye: the units question, the point picker and "on the part's axes"
    against the real engine; a real file dropped on the panel. On the CPU path's preview mesh
    of the ball-on-a-table test scan the engine keeps the table as part of the part (774 mm
    instead of about 105 mm) and so asks about units for a reference of the right size: an
    engine edge in `ScanSurface.part_cloud` to look at. `test_fit_a_plane_on_the_table`
    failed once for the agent on the CPU path under load and passed on the rerun.

### [x] I3. The report (M) **(D1)**
- **What:** one page per scan: project and scan, date, calibration and its health (H3), how the
  scan was made (mode, quality, preset), the Check answer at the user's tolerance, the kept
  features with their ± and names, relations, sections, the comparison with the reference, and
  every warning that was not resolved (principle 4). Pictures of the model with the features
  marked. Also the features as CSV and JSON.
- **Where:** `ohs/report/` builds one self-contained HTML file (pictures inside it); the viewer's
  Download panel gets "Report". Pictures come from the viewer's canvas, rendered to an image on
  request (nothing does that today).
- **Stated in the report:** a ± is the spread from scan to scan, not the accuracy; no accuracy
  figure until the reference parts have been measured (roadmap, "On accuracy claims").
- **Test first:** the report of a simulated scan with three kept features holds exactly those
  names and numbers; an unresolved warning appears; the file opens with no network access.
- **Engine done 2026-11-17** (the owner: an HTML page that prints to PDF). `ohs/report/`:
  `build_html` makes one self-contained page from plain data, every part optional; in order:
  the head, **the warnings that were not resolved** (each linked to its part), what the
  numbers mean (a ± is the spread from scan to scan, not the accuracy; no accuracy figure
  until the scanner is measured against reference parts), how the scan was made, the
  calibration (its health says "not assessed" until H3 exists), the Check answer, the part's
  coordinate system, pictures, the measured features with their ± and approved nominals
  ("nominal Ø 14 (measured 14.021 ± 0.001)", "check again"), distances, relations (and whether
  one moves a shape in the CAD files), sections (the drawing, with a note that it is not 1:1
  here), the comparison with a reference, the flush along a seam with why gap is not offered.
  - *Self-contained and safe:* no script, no link to anything outside the file, a content
    policy that forbids loading anything, every text from the data escaped; drawings and
    pictures are embedded as images, so an SVG cannot run code. The same data gives the same
    bytes.
  - *Prints cleanly:* portrait with margins that suit A4 and Letter, black on white, table
    heads repeated, rows and drawings not split, page numbers where the browser allows.
  - `features_csv` (one row per fit and per relation, values and ± in separate columns, text
    that could be read as a spreadsheet formula made safe) and `features_json`.
  - Looked at as a picture of the example (headless Edge, screen and print styles): the parts
    read in order and a fit named with markup shows as text. The example printed to a 6-page
    PDF; its paging has not been looked at.
  - Tests: 21 on both paths.
  - A long section title is cut off in the SVG (`ohs/cad/svg.py`); the report titles drawings
    itself.
- **In the app, done 2026-11-17.** `ohs/server/report.py` collects a scan's data, each part
  from its own manager and only what exists: names, date, version; the processing report; the
  calibration from the setup state; the Check answer at the tolerance asked for; the kept
  features as the API shows them (so "check again" is there), the frame, relations and CAD
  moves; kept sections cut on the current mesh; the kept comparison; a kept seam's flush; the
  pictures sent along. `POST .../report/report.html`, `features.csv` (with a byte-order mark)
  and `features.json`. The report is built on request and written nowhere.
  - *Pictures:* the viewer draws the 3D view once and copies it in the same tick (no permanent
    drawing buffer), with the fits' labels drawn on; at most 6 pictures, 3 MB each, 12 MB in
    all. They live in the page until it closes.
  - *The Download panel's "Report" group:* the tolerance to report against (the Check panel's
    until edited), "numbers in the part's frame", "Add this view to the report" with the
    views as small pictures, and Report (HTML), Features (CSV), Features (JSON). The older
    button is now "Processing report (JSON)", so the two cannot be confused.
  - At real size (804,372 triangles, a kept plane and a kept section): 0.44 s, a page of
    22 kB; the scan's folder is byte-identical before and after.
  - Tests: 13 for the flush and report routes on both paths; 42 UI test files.
  - **Left:** the report holds one seam (the first, or the one chosen); the features CSV has
    no seams; the calibration shown is the app's current one, not the one the scan was made
    with (the recording has its own copy: to use); the printed look with pictures has not
    been looked at.

### [x] I4. Gap and flush (L, an experiment)
- **What:** between two panels: the user clicks either side of the seam; the engine follows the
  seam, takes a section across it every few millimetres, and reads the gap (edge to edge, in the
  panels' surface) and the flush (the step between the two surfaces). Result: lowest, mean and
  highest along the seam, and a small chart.
- **The risk:** a scanned edge is rounded and can be 0.2–0.5 mm off (`VALIDATION.md`, the gap
  guard and the holes), and a gap is two edges. Flush reads surfaces, which the scanner does
  well.
- **Measure first:** a new simulator scene of two panels with a known gap (2–6 mm) and flush
  (0–2 mm); scan it tracked and at true poses.
- **Stop rule:** flush is shipped if it reads within 0.2 mm. Gap is shipped only if its bias is
  steady enough to state (the same within 0.2 mm across the scene's gaps); otherwise the tool
  shows flush alone and says why.
- **Measured 2026-11-17: flush is offered, gap is not** (`VALIDATION.md`, "Gap and flush
  between two panels").
  - *Flush:* the mean along a seam is within 0.04 mm of the truth in all six scans (flush 0 to
    2 mm, tracked and at true poses); a single station is within 0.15–0.25 mm 95 % of the
    time; the stated ± covers 94–100 % at 2σ.
  - *Gap:* the scan closes every gap of 2–6 mm (a valley about 1 mm deep where the gap is;
    neither edge is in the mesh), at true poses as with tracking. The readings are 1–4 mm off
    and their bias changes by 0.8–1.3 mm across gap sizes, against the rule's 0.2 mm. It is
    the known filling of narrow openings over a far, dark background; nothing done to the mesh
    afterwards recovers it, and the laser points end 1.5–2.6 mm short of the edges.
  - *Built:* the scene `panel_seam` (`ohs/sim/scene.py`; the existing scenes cast bit-identical
    rays before and after), `ohs/inspect/gapflush.py` (`measure_gap_flush` from two clicks:
    a section every 3 mm, each station marked with what it saw, lowest / mean / highest along
    the seam; the gap is worked out for the record with `GAP_OFFERED = False` and the reason
    in `GAP_NOTE`), `tools/gapflush_study.py` to repeat the study (5.5 minutes), 9 light tests
    on synthetic plates on both paths.
- **In the app, done 2026-11-17.** `POST .../flush` measures from two clicks, one on each
  panel; kept seams live in `features.json` (`seams`: a name and the two clicks, not the
  stations) and are measured again when opened; the stations as CSV (`APP_API.md`, "Flush
  along a seam"). The Flush tool (key U): the mean first, as the number to trust, with "each
  station ± about …"; lowest and highest and where; which panel stands proud, in words; a
  small chart of the flush along the seam with its ± band and the untrusted stations hollow;
  "Gap: not offered" with the engine's reason on hover; Keep, rename, delete. On the model:
  the clicks, the seam and the stations coloured by flush.
  - At real size (the study's tracked scan with 2 mm of flush, 190,522 triangles): 0.7 s, 86
    stations, mean 2.023 mm against a true 1.999 mm.
  - **For gap to become measurable** the depth must stop
    filling narrow gaps: that is pipeline work (the roadmap's "small holes stay closed"), and
    a real seam, with an inner panel close behind it, may read differently: to be tried on
    the real scanner **(hw)**.

---

## C. Scan to CAD

**Today:** nothing. The roadmap's rule stands: fitted shapes, not "any mesh becomes CAD".

### [x] C1. A STEP writer for fitted shapes (M) **(D2, D3)**
- **What:** `ohs/cad/step.py` writes the kept features as STEP (AP214): each plane as a flat face
  with its outline, each cylinder as a cylindrical face over its measured span and arc with its
  axis, each hole as a circle on its plane, points, and the part's coordinate system (K3). Names
  carry over. In the part's frame when there is one.
- **Test first:** the file read back by a small reader in the tests gives every shape's
  parameters to 1e-6 mm; the entity references are all resolved; a fixed set of test files is
  kept for the check in real CAD (D3).
- **Done 2026-11-17** (the owner: our own writer; FreeCAD on this PC for the check).
  `ohs/cad/shapes.py` (`cad_shapes`: the kept fits, their outlines and the part's frame as
  shapes to export) and `ohs/cad/step.py` (`write_step`: AP214 text, millimetres, the same
  input gives the same bytes). One named thing per shape: each plane and cylinder face, each
  hole's circle, an axis line for every cylinder and hole, and with a frame the part's X, Y and
  Z lines and its origin.
  - *A plane's edge:* by default the fit's rectangle, four clean edges. As an option
    (`boundary="outline"`) the real outline: its largest outer loop and its real holes,
    simplified to 0.5 mm (never more than 2 mm), at most 5,000 points.
  - *Found on the real scan, test added:* the first outline option gave a face FreeCAD called
    not valid on the table of a real-size scan (684 pits of scan noise kept as holes, the
    tolerance pushed to 64 mm, loops crossing; the outer loop also touches itself at 95
    points). Now holes under 3 % of the outline's size are left out as pits (at most the 50
    largest stay), the writer checks every loop itself (`face_problems`: simple, holes
    strictly inside, none touching) and never writes a face it has not checked; one that
    cannot be mended becomes the rectangle, with a note. That table: 1 mm, 2,039 points and 48
    holes, 2.0 MB, 1 s, valid in FreeCAD.
  - *In FreeCAD 1.1.4* (`tools/freecad_check.py`, run by the tests when FreeCAD is found):
    every sample opens with all shapes valid, planes as planes and cylinders as cylinders
    (a full round and a part round), the numbers equal to 6e-14 mm, and each shape under its
    fit's name, odd characters included. FreeCAD's STEP import does not show lone points, so
    the origin shows as where the three axis lines meet. Other CAD programs: not tried.
  - Sample files for a CAD program: `python tools/step_samples.py <folder>` (five files).
  - Tests: 21 on both paths (our own reader, `tests/step_reader.py`; the FreeCAD round trips
    are skipped where FreeCAD is not installed).
  - **Left:** the export in the app (C2); the hole rule looks at size only, so on a table with
    gaps in the measured surface some kept "holes" are gaps (the notes say what was left out).

### [x] C2. Export from the app, and a FreeCAD macro (S)
- **What:** "For CAD" in the viewer's Download panel: the STEP file, and a FreeCAD macro
  (`.FCMacro`, a short Python text) that builds the same planes, cylinders, circles and axes as
  named objects. A new allowed file in `RESULT_FILES` (`ohs/server/projects.py`).
- **Test first:** the route returns both files for a scan with kept features and a clear message
  for a scan with none; the macro's numbers equal the features'.
- **Done 2026-11-17.** `ohs/cad/fcmacro.py` writes the same shapes as a FreeCAD macro: a new
  document named after the part, each fit an object under its name, in groups (Planes,
  Cylinders, Holes, Axes, Points, Part frame), the notes as comments on top. A name is written
  as an escaped text constant, so it cannot run as code. `GET .../features/cad` says what
  would be exported (counts, the frame, notes, warnings, sizes), `.../features/cad/fits.step`
  and `.../fits.FCMacro` are the downloads (`?boundary=rectangle|outline`), built in memory
  from the kept fits; nothing on disk changes (`APP_API.md`, "For CAD"). They are served under
  the kept features, not as result files, so `RESULT_FILES` is unchanged.
  - The viewer's Download panel has "For CAD": STEP, FreeCAD macro, a switch "Planes with
    their real outline" with its cost on hover, and a line such as "1 fit (1 plane), in the
    scan's own frame" with the notes. Fits made on an earlier mesh are exported and named in
    a warning; an out-of-date frame is used and warned about. With no kept fit the buttons say
    why they are off.
  - The real outline's summary costs the server about a second for a large plane, so the
    panel reads it only when the switch is turned on or its help is opened (changed in
    review; it was read every time the kept fits changed).
  - *In FreeCAD 1.1.4:* the macro of every sample builds valid objects of the right kind in
    the right group, equal to the same shapes' STEP round trip to 6e-14 mm; a name full of
    quotes and code-like text comes back as the label. From the app on a real-size scan: both
    files, with the rectangle and with the real outline (4,607 edges), download and build a
    valid face.
  - Tests: 18 new (macro, routes) on both paths, the FreeCAD runs skipped where it is not
    installed; 39 UI checks.
  - **Left:** the approved sizes in the export (C3); seen only in FreeCAD's command-line
    program, not its window; a fit named like a group ("Planes") is "Planes (2)" in the macro.

### [x] C3. Suggested nominal sizes, for an engineer to approve (M)
- **What:** beside each measured value a suggestion: Ø 14.02 ± 0.03 → "14?", 89.7° → "90?", two
  planes 0.3° apart → "parallel?". A suggestion is made only where the round value lies inside
  the measurement's ±2σ *and* the known bias for that kind of feature (small bosses read
  0.15–0.25 mm small in radius; holes depend on the level they are read at). The engineer
  accepts, changes or ignores each one. The export uses accepted values and the report lists
  measured and nominal side by side. Nothing is rounded silently.
- **Test first:** a Ø 14.02 ± 0.03 boss suggests 14; a Ø 14.3 ± 0.03 one suggests nothing; an
  accepted nominal appears in the STEP file and the measured value stays in `features.json`.
- **Engine done 2026-11-17** (`ohs/cad/nominal.py`: `suggest_fit`, `suggest_relation`,
  `apply_nominal`; 25 tests on both paths). An offer names the value, the measured number and
  its ±, the round value, the difference, what allows it (±2σ alone, or a known bias, with the
  `VALIDATION.md` section it rests on) and a sentence the app can show. No offer comes with its
  reason too (already round, nothing fits, too many fit, no ±, a warning on the fit).
  - *Round values, coarsest first:* whole mm, then halves, then tenths; angles 0° and 90°, then
    30°, 45°, 60°, then whole degrees; "parallel", "perpendicular", "in one plane", "coaxial"
    for relations. Two that fit equally are both given.
  - *Known biases* are one table in the module (bosses Ø 13–17, the Ø 25 and Ø 10 holes with
    and without a wall, wall thickness 1–3 mm; true poses and tracked apart), each row quoting
    the document; a test reads `VALIDATION.md` and fails when a quote is gone. They are
    simulator numbers; where the document has none (bores, other sizes, every angle), no bias
    is used and the offer says so.
  - `apply_nominal` gives a copy of a fit's shape with the approved sizes; the measured shape
    is untouched.
  - *A choice to confirm:* the example above, Ø 14.3 ± 0.03, gets no offer as a plain cylinder
    (it is already round to a tenth). Told that it is a boss scanned with tracking, 14.5 is
    offered, marked "only because of a known bias" (bosses read 0.30–0.38 mm small in
    diameter there). That follows the rule; say if a bias alone should never make an offer.
  - **A cylinder says whether it is a boss or a bore (2026-11-17).** The offers need it: the
    two are biased differently. Each face of the fitted region votes with its area, away from
    the axis ("boss") or towards it ("bore"); 80 % must agree, else the form is unknown and a
    warning says so. It is in `RegionFit.form` (`to_dict(with_form=True)`), in the kept record
    (`form` in `features.json`; `POST .../fit` answers what it did), on the cylinder's card
    ("Form: Boss / Bore / Not known"), and `suggest_fit` reads it from a kept record. The fits
    are bit-identical; the vote costs 6 ms on a million-triangle tube. On the simulated bracket
    scan 44 of 45 cylinders clicked at random got a form. A cylinder kept earlier gets its
    form when it is next fitted again.
- **In the app, done 2026-11-17.** Approved values are kept with the scan: a `nominals` list on
  a kept fit or relation in `features.json` (which value, the nominal, suggested or entered,
  when, and the measurement it was approved against); the measured shape is never changed.
  Routes under `.../features/{id}/nominal` give the offers, approve one (the suggested value,
  or an entered one that makes sense for that kind of value) and remove it (`APP_API.md`,
  "Nominal values").
  - *In the viewer:* beside a cylinder's or a hole's diameter, and beside a kept relation's
    values, a chip such as "Ø 14?" (in the warning colour when a known bias alone allows it)
    with the engine's sentence on hover, and "Accept", "Other value…", "Ignore". An approved
    value shows as "nominal Ø 14" next to the measured one, with remove and edit. Ignoring
    hides the chip in this browser until the value is measured again.
  - *When the measurement changes:* approvals stay. One is marked **check again**, with the
    old and the new measured value, only when the new measurement no longer allows it by the
    engine's rule. Nothing is dropped or applied on its own.
  - *Tracked or true poses* (the biases differ): "true" only when the scan's report says the
    poses were given and equal to the true ones; everything else counts as tracked.
  - *The CAD export* uses approved sizes (a diameter or a radius) in the STEP file and the
    macro, lists each as "nominal 14 mm (measured 14.02 +/- 0.03 mm)" in the notes, and has a
    "Measured values only" switch that gives exactly the files without approvals. Approved
    relations (parallel, an angle, a distance) are listed in the notes and **not applied to
    the geometry**: turning one shape to suit another needs a rule for which one moves.
  - Checked in the app on the simulated bracket scan with a boss written in for the check
    (Ø 14.02 ± 0.03): the chip, Accept, "nominal Ø 14" on the card, the STEP cylinder at
    radius 7 with the approval and 7.01 with "measured only", the measured shape unchanged.
  - Tests: 14 new (routes, the file, the check-again rule) on both paths; 189 pass over the
    CAD, nominal and kept-features files; 33 UI test files.
  - **The owner's two decisions, done 2026-11-17** (see "Decided by the owner"):
    - *An approved relation can move a shape in the CAD files.* In a kept relation's card,
      "In the CAD file": Listed only (the default, as before) / Move the first fit / Move the
      second. `ohs/cad/moves.py` turns the chosen shape about its own point and slides it, by
      the smallest change, so the approved values hold on the exported shapes (checked to
      1e-9, or nothing moves); the other shape and the measured fits stay as they are. The
      notes say how far each shape was turned and slid. A shape is moved by one relation only,
      in the order the moves were chosen; one that an applied relation was measured against
      may not be moved afterwards. What cannot be applied stays listed, with the reason.
      "Listed only" gives byte-identical files to before.
    - *Offers that only a known bias allows are a choice, off by default.* The suggest
      functions take `with_bias` (off: the search runs as if no bias were known); the viewer
      has a switch "Offers a known bias allows" with what a known bias is on hover, kept as a
      preference. An approval remembers the rule it was made under, so "check again" judges
      it by that rule. The plan's Ø 14.3 boss gets no offer by default and "14.5?" (marked)
      with the switch on.
    - Checked in the app against the real engine: two planes 0.3° apart, "parallel" offered
      and approved with the second to move: the export turned it 0.3000° and reads 0° to
      1e-14; the card's three-way choice and the panel's line. (In review: long fit names
      pushed that choice past the card's edge; the labels are shorter now.)
    - Tests: 22 new for the moves (engine and routes); 211 pass on both paths over the CAD,
      nominal and kept-features files. Nine existing bias tests now ask for the bias
      (`with_bias=True`) and assert the same offers.
  - **Left:** not seen by eye: "check again", a bias chip and the bias switch against the real
    engine (the switch shows once a cylinder or a hole is kept); a moved file opened in
    FreeCAD's window. Wall-thickness biases are never offered in the app (it cannot tell that
    two planes are one wall's faces).
  - Seen on the way: `VALIDATION.md`, "Known limitations", still says small bosses read 0.1 mm
    small in radius; the newer sections say 0.15–0.28 mm. And
    `test_an_edit_marks_a_fit_and_fit_again_brings_it_back` failed once for the agent in a
    CPU-path run (the list of refitted fits differed); it passed 6 of 6 times straight after
    and in every run since. Noted, not chased.

**Not planned here:** sphere and cone fits, free-form surfaces, automatic CAD from a mesh
(`RESEARCH_PLAN.md` 4.8.7–4.8.8).

---

## H. Calibration health

**Today:** a row-error check on three idle frames at each connect (`ohs/calib/drift.py`,
`drift_check`, limit 0.6 px), shown as a drift alert; the 2-minute board check; each wizard step
can be redone alone, and redoing stereo drops lasers and IMU (`merge_calibration`). The
calibration file has no date; dates and the last check are in `<data_dir>/setup.json`. Each
recording carries a copy of its calibration. During a scan nothing watches the calibration:
laser points that disagree with the depth are counted (`n_rejected_by_depth`), not measured; the
rotation the tracker finds against the gyro's (`jump_deg`) is not saved.

### [x] H1. Each scan writes down what it saw of the calibration (M)
- **What:** a `health` block in the scan's `report.json`:
  - the row error on every 30th frame (`row_error`; done while processing, so the live frame
    pays nothing);
  - per laser line, the signed median distance between its points and the stereo depth, before
    the drop (today only the count of dropped points);
  - the laser points against the finished mesh (`laser_agreement`, `ohs/mesh/anchor.py:172`);
  - the tracker's median residual, and its rotation against the gyro's (`jump_deg`, added to
    `_frame_row` in `ohs/app/process.py`);
  - what Straighten had to correct (`straighten.json`);
  - the temperature at the scan and at the calibration.
- **Also:** the calibration file gains a creation time, an id and the temperature, as optional
  keys (old files load as before; `ScannerCalibration` must carry them through a save).
- **Test first:** the block is there with every key on both paths; the mesh and the poses are
  bit-identical with and without it.
- **Done 2026-11-18.** `report["health"]` (`ohs/calib/scan_health.py`, written by
  `process_recording`; `ProcessParams.health`, `row_error_every`): which calibration (`id`,
  `created`, `temperature_c`, per-step times), the temperatures, the row error on every 30th
  processed frame (in a thread), each laser line against the stereo depth before the depth
  check (`depth_gap`) and against the mesh (`laser_agreement_by_line`), the tracking residual
  and the tracker's rotation against the gyro's (`jump_deg`, now also in each `per_frame`
  row), and Straighten's correction (filled in by the server's stages). If the block fails
  the scan is still written. The calibration file has optional `id`, `created`,
  `temperature_c` and `steps`, stamped by `merge_calibration` on every save (the app's wizard
  and `ohs calibrate`); an old file loads and saves as it was.
  - *Measured* (`VALIDATION.md`, "What a scan sees of its calibration"): the values of a
    right calibration on the 600-frame bracket scan, and the cost, +2.6 s (2.7 %).
  - *The rule "bit-identical with and without" holds in part:* at given poses on both paths;
    tracked, on the GPU path only, because the CPU path's tracking does not repeat from run to
    run with or without the block (`MAINTENANCE_PLAN.md`, F13, new).
  - Tests: `tests/test_scan_health.py` (9), 2 more in `tests/test_server_process_studio.py`,
    and the saved file's stamps checked in two wizard tests of
    `tests/test_server_calibration.py` (added in review).
  - **Left:** a merged scan has no block; the four-laser per-line split has no test of its
    own; the laser cloud against the mesh builds its search tree twice (2.5 s of the cost);
    the horizontal line scatters six times as much against the stereo depth as the vertical
    one, which H2 must allow for.

### [x] H2. Which signs show a stale calibration, measured (M)
- **What:** process the same simulated recordings with a calibration that is slightly wrong:
  the cameras' angle (0.01–0.1°), the baseline (0.1–1 %), a laser plane's tilt and offset, the
  IMU's rotation and time offset. For each: how far each sign of H1 moves, and how far the mesh
  and its measurements move.
- **Stop rule:** a sign is used only if it moves clearly before the mesh is 0.1 mm off, and does
  not move as much on a hard but well-calibrated scene (dark, shiny, thin walls). The rest are
  dropped from the status and stay in the report.
- **Result:** a table in `VALIDATION.md` and two limits per kept sign ("check", "recalibrate").
- **Done 2026-11-18.** `tools/calib_health_study.py` (perturbation helpers importable, 98 runs
  kept as JSON, the tables rebuild from them), the limits in `ohs/calib/health.py` (`LIMITS`,
  `CPU_PATH`, `DROPPED`, `values()`; no status logic), `tests/test_calib_health_study.py` (41).
  - **Kept, GPU path, provisional until H5:** the row error 0.15 / 0.3 px (cameras); each laser
    line against the mesh 0.05 / 0.10 mm (lasers); the tracker against the gyro 0.015 / 0.03°
    (IMU). Everything else is dropped from the status and stays in the report, the laser points
    against the stereo depth among them (too loud on a speckled surface).
  - **What it takes to be 0.1 mm off:** 0.01–0.04° between the cameras, 0.1 % of baseline,
    0.02° or 0.05–0.1 mm of a laser plane. An IMU fault never cost 0.1 mm (to 5° and 20 ms).
  - **For H3:** read the row error first (a pitch moves the horizontal line too); yaw and
    baseline move both lines alike, a laser fault its own line only; a line missing from
    `laser_mesh.per_line` is a sign in itself (a pitch of 0.03–0.05° loses the horizontal
    line's points); on the CPU path use the row error only.
  - **What no sign catches rightly:** a camera roll reads as a vertical-laser fault; on the CPU
    path no laser or IMU fault can be seen; the margins are thin on a dark part and on a
    speckled one (`VALIDATION.md`, "Which signs show a stale calibration").
  - **For the owner:** the launch check's limit of 0.6 px comes late (the products are then
    0.12–0.17 mm off). Lowering it changes when the app's drift alert shows, so it is asked,
    not done.
  - **Left:** two faults at once, a bent head, negative directions, the four-laser build, the
    dark bracket's yaw crossing, the temperature (H5), Straighten's correction.

### [x] H3. The status (M)
- **Without a GPU (2026-11-20, the owner's decision).** The lasers and the IMU are judged on a
  scan processed without a graphics card when its report shows that path's defaults of D7 at
  full resolution; any other scan of that path is judged for the cameras only, with a note that
  says why (an earlier version, half resolution, or a setting turned off) and what would judge
  the rest. The setup state keeps each scan's case, and a scan kept from before counts as an
  earlier version (`MAINTENANCE_PLAN.md`, F14).
- **What:** `ohs/calib/health.py` joins the launch check, the age of the last board check and the
  last scans' health blocks into **Valid**, **Check recommended** or **Recalibration required**,
  with the part concerned (cameras, lasers, IMU) and the reason in words. It is part of the
  setup state the app already reads, and is written into each scan's report.
- **Test first:** with H2's perturbed calibrations the status names the right part; with the true
  calibration it stays Valid on every simulated scene, including the hard ones.
- **Done 2026-11-19.** In `ohs/calib/health.py`: `status()` joins the launch check, the last
  2-minute check and the last 3 scans made with this calibration (2 must agree) into Valid /
  Check recommended / Recalibration required, with the part, one sentence, `action` / `then`
  and the wizard step; `scan_status()` says the same of one scan alone and is written into its
  `report.json` as `health_status`. The setup state gains `calibration_health`; `setup.json`
  gains `scan_health` (the last 20 tracked scans' signs, recorded by the Track stage),
  `launch_source` and `last_check.parts`. Nothing blocks a scan.
  - **The rules, in order:** one scan is read row error first (over its limit: the cameras,
    and the lasers are not judged in that scan); both laser lines off the same way and alike:
    the cameras (yaw, baseline); one line off: the lasers, with "then redo the cameras";
    a line without points while the other has them: the lasers, "check"; the IMU on its own.
    Then 2 of the last 3 scans must agree; the launch check; the 2-minute check and its age;
    the worst wins, cameras before lasers before IMU.
  - **Choices made, for the owner to confirm** (each one constant, all provisional):
    a check older than 14 days: Check recommended; 2 of the last 3 scans; the launch check
    recommends a check from 0.3 px (its 0.6 px alert is unchanged; a right calibration read
    up to 0.148 px there, so 0.15 px cannot be used); a scan under 90 processed frames, or
    processed on the CPU path, judges the cameras only and says so.
  - *Measured* (`VALIDATION.md`, "The calibration's status"): replayed over H2's runs, of 19
    faults that cost 0.1 mm, 15 were warned with the right part (5 of them only at the first
    size run, already past 0.1 mm) and 4 with the wrong part first (camera roll; a pitch of
    0.01° read as the horizontal laser); none was silent; the true calibration is Valid on all
    seven scenes.
  - Tests: `tests/test_calib_health_status.py` (43), `tests/test_server_calib_health.py` (5),
    `tests/test_calib_health_scans.py` (6, each processing in a child process with a limit).
  - **On the way:** the agent's CPU-path test run hung for 21.5 hours and was stopped by
    hand, and the CPU path crashed natively in review as well. The cause was found and
    mended the same day, before this was committed (`MAINTENANCE_PLAN.md`, F6: Open3D's ray
    cast ran out of room in a buffer on every cast). The scan tests keep their child process
    and time limit as a guard.
  - **Left:** the pages (H4); the HTML inspection report still says "Health: Not assessed";
    scans processed before this are not counted until their Track is run again; deleted
    scans stay in `scan_health` until newer ones push them out; the four-laser build is not
    tested; the limits rest on 30 processed frames a second, which is what Standard quality
    processes whatever the recording's rate. The gyro sign is counted per processed frame, so
    at another rate (Best quality on a 60 fps recording, or frames picked by motion, off by
    default) it has not been measured: to settle with H5.
  - **Checked in the app (2026-11-19)**, real engine, simulator connected: the setup state
    reads Valid, "Nothing looks off for the cameras: the launch check (today) and the
    2-minute check (on 2026-11-09) found nothing wrong", lasers and IMU not judged. A
    355-frame scan tracked at Standard on the GPU wrote its own status into its report:
    Valid for all three parts (row error 0.048 px, laser lines 0.003 and 0.011 mm off the
    mesh, gyro 0.003° a frame). It was recorded with an older simulator calibration, so the
    setup state rightly did not count it (`scans.used` 0).

### [x] H4. In the app (S–M)
- **What:** the state on the device chip and the setup overview; a line on the Scan page when it
  is not Valid; on a scan's card and in its report, "scanned with a calibration that needed a
  check". The button goes to the one step to redo (the wizard already has "Redo" per step and
  the `recalibrate_stereo` action). Scanning is never blocked.
- **Done 2026-11-19.** The words are in `ui/src/lib/calibHealth.ts` (54 checks), the pieces in
  `ui/src/components/CalibHealth.tsx`. Amber with a triangle for "check", red with an octagon
  for "recalibrate", nothing loud for Valid; a part that was not judged is named as not
  judged, never as fine; "The limits are provisional until the real scanner has been
  measured." is said once where the detail is.
  - **The device chip:** "Calibrated", "Check recommended" or "Recalibrate", with a button
    beside it to the one wizard step ("Run the 2-minute check", "Redo the cameras", "Redo
    the lasers", "Redo the IMU"). The sidebar's Setup dot lights for it too.
  - **The setup overview:** a strip with the headline ("Check recommended for the lasers"),
    the engine's sentence, what to try next, what was not judged, and the button. It takes
    the place of the launch check's own line, which said the same.
  - **The Scan and Device pages:** one line with the button when the status is not Valid, in
    place of the drift callout. Start scan stays enabled; no dialog.
  - **A scan's row and its report:** "Scanned with a calibration that needed a check" (or
    "... that needed recalibrating"), the reason on hover; the same in the viewer's
    processing report. The row reads `Scan.result.report.health_status = {state, part,
    reason}`, kept by `report_summary` (`ohs/server/projects.py`).
  - **The HTML inspection report:** its Health row is the scan's own `health_status`; "Not
    assessed" stays for a scan processed before the status existed, and says why.
  - The in-browser demo takes `?health=check|recalibrate|cpu|old` to show each state.
  - Tests: `tests/test_server_report.py` (2 new), `tests/test_report_html.py` (new checks),
    `ui/src/lib/calibHealth.test.ts`.
  - *Checked in the app:* real engine with the simulator: the chip reads "Calibrated", the
    strip "Calibration valid. Nothing looks off for the cameras: ..." with "Not judged yet:
    the lasers and the IMU. A scan made with this calibration judges them."; the inspection
    report of a tracked 355-frame scan reads "Valid: This scan shows nothing off for the
    cameras, the lasers and the IMU." In the demo: "Recalibrate" on the chip, "Redo the
    cameras" opens the Stereo step, the Scan page shows the line and Start scan stays
    enabled, and a scan's row shows the amber line with its reason.
  - **Tidied the same day:** the button shows once (the Scan and Device pages keep their
    line with its button, and the header drops its button there); the Setup overview's
    Check card no longer repeats a failed 2-minute check or the launch check's drift beside
    the strip (the drift wording had come from the demo only).
  - **Left:** scans processed between H3 and H4 have no row line until they are processed
    again (their report shows it).

### H5. Limits from the real scanner **(hw)**
The simulator has no warm-up, no knocks and no loose screws. The limits of H2 are provisional
until scans on the real hardware over days and temperatures say otherwise.

**Not planned here:** correcting a calibration by itself during scans (`RESEARCH_PLAN.md`
4.9.4–4.9.5).

---

## N. Next-best-view guidance

**Today:** the Check answer lists the areas that miss a tolerance, each with a centre, a size
and a kind ("uncertain" or "not measured") (`ohs/mesh/check.py`, `weak_areas`). The viewer works
out a direction to *look* at an area, not one to *scan* it from. While scanning, the live model
is coloured by how many frames saw each 8 mm cell (`CoverageGrid`, `ohs/server/meshing.py`). A
finished scan cannot be continued; a second scan can be aligned and merged with the first.

### [x] N1. Why an area is weak, and where to scan it from (L) **(D6)**
- **What:** each area gets a reason and a suggested pose.
  - *Reason:* not seen at all (a hole or a shadow); seen only at a steep angle; seen too few
    times; seen from too far. For "too few times" the mesh must carry each vertex's count of
    independent looks (`nlook`, already in the model, dropped at `extract_mesh`): D6.
  - *Pose:* a few candidate directions around the area's normal at the working distance; each is
    tested against the mesh for being blocked by the part itself and for looking into the part;
    the best one is kept, with how much of the area it would see.
- **Where:** `ohs/mesh/check.py` (reason, normal) and new `ohs/guide/views.py` (the poses); the
  Check panel shows, per area, a small picture of where to hold the scanner.
- **[engine] Done 2026-11-19; the route and the Check panel follow.** Each listed area has a
  `normal`, a `reason` (`not_seen`, `steep`, `far`, `few_looks`, `edge` or `unknown`), every reason
  that holds, the numbers behind them, and what was missing when the answer is `unknown`.
  `mesh.ply` carries `float looks` per vertex (D6: added, every other value the same; absent on
  Open3D's model and after an edit in the app). `ohs/guide/views.py` gives each area a pose at the
  calibration's working distance (254 mm), tested against the mesh from both cameras, or says why
  it cannot be seen from outside; `plan_views` gives a short list.
  - **A fifth reason, `edge`,** was added by the agent: the mesh's own curvature term alone is above
    the tolerance, which another pass does not lower. Kept, but in review moved behind the reasons
    a second pass can act on: on a real-size scan at 0.1 mm the largest area was steep, far and on
    that term, and was told "no pose" (15 of 50 areas had a pose; now 29).
  - **The test's bar is met in part** (`VALIDATION.md`, "Why an area is weak, and where to scan it
    from"). On the first scan's own surface the guided passes gain +13.2 points against +8.4 for
    random ones (5 seeds, better on each in that run). On the whole part they do not (+23.4
    against +23.1): random passes from other sides find surface the first scan never saw. And
    the result moves from run to run (seed 0: +7.9 and +15.3; in a second run seed 1 lost to
    random), because samples are picked by vertex number.
  - **Left:** samples picked by position, so the same mesh always gives the same plan (with the
    route work); poses for the sides a scan never saw (nothing points to them today); the Check
    route does not ask for reasons yet (they take 13.5 s on a real-size scan against 1.3 s without);
    looks through the app's edits.
  - Guard: `tests/test_mesh_looks.py` (9), `test_mesh_check_reasons.py` (12), `test_guide_views.py`
    (10), `test_guide_loop.py` (5).
- **[route and panel] Done 2026-11-20.** `POST .../check/why` (`ProcessManager.check_why`)
  explains the areas of `POST .../check` for the same tolerance and mesh version: the reason, the
  numbers behind it, the pose to scan each area from or why there is none, and a plan of up to 3
  poses. The plain Check answers as before and as fast; the panel shows the areas at once and the
  reasons a few seconds later.
  - **The camera path** is the base stage's trajectory with the recording's calibration and the
    report's depth range. A merged scan uses each scan it was made from (its place from the
    merge's report); when one is gone or has changed since the merge, none is used and the answer
    names that scan (part of a camera path would make the rest look steep or far). At most 120
    frames are looked at, evenly in time, and the answer says so.
  - **Speed:** about 20 s on a real-size scan before; in the app now 8.3 s for the first call at
    0.1 mm on a busy PC, 2.7 s for another tolerance, at once when asked again (`VALIDATION.md`).
  - **The same mesh, the same answer:** samples are picked by position, not by vertex number
    (`tests/test_mesh_check_context.py` shuffles the mesh and expects the same reasons, poses and
    plan). The loop's five seeds now repeat exactly: guided +13.2 points against random's +8.4,
    better on 4 of 5 seeds.
  - **`looks` follows every edit** (`carry_looks`): smoothing keeps it, deleting keeps the rest
    in order, simplifying takes the nearest old vertex's, hole filling adds 0 ("no looks here").
    Undo, redo and a rebuilt step carry it; a cache file from before loads without it.
  - **The Check panel:** per area the reason in plain words, a small side view of the pose with
    the engine's sentence, and "Show where to hold the scanner", which draws the scanner, its view
    and a line to the area in 3D; below the list "3 places to scan from". "Make the mesh again"
    is now disabled with its sentence on a scan whose stages were freed (a leftover of R2).
  - *Checked in the app* on the 355-frame scan: at 0.3 mm 20 areas steep, 1 far, 29 without a
    reason the data can tell, 50 of 50 with a pose; the scanner and the plan are drawn. Found
    there: one plan line named 29 areas; it now names four and counts the rest.
  - Guard: `tests/test_server_check_why.py`, `test_mesh_check_context.py`,
    `test_mesh_carry_looks.py`, `ui/src/lib/checkWhy.test.ts`.
  - **The test's bar, as it stands:** met on the first scan's own surface (4 of 5 seeds), not on
    the whole part (+24.8 against +23.1: about the same), and at half resolution the guided
    passes show no gain on either path. The loop's test is skipped on the CPU path for that
    reason, its assertions unchanged: **for the owner to decide** whether guidance at half
    resolution matters.
  - **Left:** poses for the sides a scan never saw (nothing points to them today); the time on a
    quiet PC; a merged scan's poses use the first scan's camera; each open scan keeps its ray
    scene in memory for its current mesh version.
- **Test first, on the whole loop:** scan the simulated bracket from one side only; take the
  suggested poses; let the simulator scan from them; merge. The share of the surface that meets
  the tolerance must rise, and by more than with the same number of random poses.

### [x] N2. A second pass that joins the first (M)
- **Done 2026-11-20** (the task as written follows below; an Opus agent, two rounds).
  - **Start:** "Scan these areas" and "Scan from these places" in the Check panel open the Scan
    page for a pass that continues the scan (`continues` on `POST /api/scan/start`: the scan, the
    tolerance, the mesh version, the areas, the places, and whether the part was moved, said back
    in words). Places not worked out yet are fetched ("still being worked out") and filled in.
  - **The first scan is shown beside the live view, not laid over it:** a reference picture,
    faint, with the areas lit and the scanner at each place. Each scan tracks in its own frame
    until the two are aligned; aligning the live model every few seconds would cost 4.5 to 8 s a
    try and is mostly refused early in a pass, so an overlay would come and go or be wrong.
  - **After Stop:** the pass is made into a mesh (the first scan's preset unless another is
    picked), aligned to the first scan (the Align page's rule) and, only when the alignment is
    accepted, merged into a new scan: three ordinary jobs that can be followed, cancelled and
    continued (`ohs/server/passes.py`). Not accepted: nothing is merged, the pass stays as its own
    scan, and the app says so and offers the Align page. The first scan is never changed.
  - **Before and after** at the same tolerance, told on the surface both scans hold
    (`ohs/guide/passes.py`, `common_surface`: within 2.5 mm, normals within 60°, the nearest
    plane; tested on a 0.3 mm plate on its table), with what of the first scan is not in the
    merged scan said apart and why (the tables, when the part was moved). The whole meshes'
    shares are shown as what they are. The sentence that a merge adds coverage and does not yet
    make well-seen surface more accurate is on the Scan page and the card.
  - **A merge now follows the first scan's preset,** here and on the Align page: its voxel size
    and thin walls, a scan made with other values named in the merge's warnings, the merged
    scan's entry and report saying which preset. With General a merge is exactly as before (the
    same mesh on both paths).
  - **The test:** two simulated passes of the bracket through the routes at 1280x800, the part
    not moved, General, GPU path. Check share at 1 mm, first to merged: 0.916 to 0.928, 0.910 to
    0.923, 0.911 to 0.924 (on the shared surface 0.911 to 0.920); the asked area passes on 15 to
    33 % of its surface afterwards, where it passed nowhere. **The gain is small:** one short
    pass adds about one point. On the CPU path the chain and the shared-surface comparison run;
    there is no sigma there, so no shares.
  - *Found in review, in the real app with the simulator:* the Scan page sent "the part was
    moved" inverted, so an unmoved part was merged as a moved one and its table left out; the
    merge ignored the preset (two 0.5 mm scans merged at 1 mm); the card then said the share
    "fell by 35 points" (65 % to 30 %) with 47 lines "not in the merged scan", though nothing had
    got worse; and a pass set up before the reasons arrived was told no place had been worked
    out. All four mended. Checked again in the app: the setup is said back ("The part was not
    moved ..."), six places are listed, the merge is at 0.5 mm with both tables kept, and the
    card reads "On the surface both scans hold (over 99.9 % of the first scan's), the share that
    meets ± 0.3 mm stayed about the same: 65 % before, 65 % after" (a 12 s pass of the ball on
    its table, which adds little).
  - Guard: `tests/test_server_second_pass.py` (3), `test_server_merge_preset.py` (3),
    `test_guide_passes.py` (9), `ui/src/lib/pass.test.ts`, `ui/src/api/mock/pass.test.ts`.
  - **Left:** the comparison took 187 s on a 3.4-million-triangle merge on a busy PC (the card
    says "Comparing before and after…" meanwhile); the before and after is shown on the Scan
    page after Stop only, with no way to open it again later; a merge drops the first scan's
    edits (it fuses the frames again, as on the Align page); N1's plan can put a table-rim area
    first; at 640x400 tracked passes are refused by the aligner, rightly.
- **What:** "Scan these areas" from the Check panel starts a new scan that knows which scan it
  belongs to, with the first model shown faintly and the areas lit. After Stop the two are
  aligned and merged (the engine of the Align page), and the Check answer is shown before and
  after.
- **Said plainly in the app:** a merge adds coverage; it does not yet make the well-seen surface
  more accurate (`VALIDATION.md`, "Aligning and merging two scans").
- **Test first:** two simulated passes of the bracket through this route give one merged scan
  whose Check share is higher than the first pass's.

### [x] N3. Hints while scanning (L, an experiment)
- **Measured 2026-11-20; the stop rule is not met, so it is not in the app** (the task as written
  follows below; `VALIDATION.md`, "Hints while scanning").
  - **What was built to measure it:** `ohs/server/scan_hints.py`. Per 8 mm cell of the live
    model, on the thread that already builds it: how many frames saw it, how squarely (against
    the live mesh's normal; steep beyond the Check's 59.6°) and from how near. One target patch
    at a time, with hysteresis; one plain hint ("come round to the left", "move closer") through
    the 4-of-6 rule the slide and turn hints use, silent while the tracking has a hint.
  - **The experiment:** a simulated operator scans for 6 s in half-second stretches through the
    real scan session and, after each stretch, does what the hint on screen says. Compared with
    the same hand on its scripted path, and with the same hand making as many moves at random.
  - **The result** (Check share at 1.0 mm, mean of 3 seeds, follow / scripted / random): bracket
    0.781 / 0.714 / 0.792; car panel 0.543 / 0.560 / 0.596; bracket on the CPU path (2 seeds)
    0.735 / 0.753 / 0.768. Following the hints beats the scripted path on the bracket, but not
    random moves made as often: the gain is from moving more, not from where the hints point. On
    the car panel and on the CPU path it loses to both.
  - **Why, as far as seen:** at 8 mm the live cells cannot tell an unseen side of the part from
    the table's rim at the edge of the view, so most hints chase the rim.
  - **What is in the tree:** `ScanSession(guide=True)`, which nothing turns on. Off, it costs one
    test per frame, and poses, depth, laser points and the live mesh are the same with it on or
    off (hashes over 90 frames, 3 interleaved pairs). `tests/test_scan_hints.py` (14).
  - **Thin parts:** a part thinner than a cell shares its cells with the table and is lit with
    it, never hidden; the guide only reads.
  - **Left, if it is tried again:** a hint that knows which sides the part has not shown yet
    (the same gap as in N1); real scans.
- **What:** during the scan, areas the model has seen too little or too steeply are lit, with one
  hint at a time ("come round to the left", "tilt down"), through the filter the slide and turn
  hints already use (`WeakHintFilter`, `ohs/server/session.py`).
- **Stop rule:** kept only if, on simulated scans that follow the hints, the Check share after a
  fixed scan time is clearly higher than without, and the frame time does not grow.

---

## R. Data retention

**Today:** a scan keeps everything: one PNG per frame with both eyes (`recording/frames/`), the
IMU and events, its calibration; a folder for each stage (`process/track`, `straighten`,
`fuse`), each with its own mesh; the undo cache (the base and 10 steps, about 21 MB a step at a
million triangles); the result. A deleted project goes to `.trash`. There is no way to remove a
recording and keep the mesh, and the app shows no disk use. A simulated frame is about 1.3 MB;
if real frames are that size, a 2-minute scan at 60 frames a second is about 9 GB. Real sizes
have not been measured (roadmap question 9).

### [x] R1. Show what is on disk (S)
- **What:** per scan and per project, the size of the recording, the stages, the undo cache and
  the result; shown on the project page. A table in `VALIDATION.md` for the simulated scans:
  bytes per frame and per second, and each part's share.
- **Test first:** the sizes the route reports equal the files' sizes.
- **Done 2026-11-19.** `GET /api/projects/{pid}/disk` (`ohs/server/disk.py`) reports per scan
  the recording (and its frames), each stage folder, the undo history (`process/cache` and
  `process/selections`), the result and other files, plus the project's totals and the trash
  on its own. It is worked out on each request in the server's thread pool, nothing cached
  (a folder's time stamp does not change on Windows when a file deep inside grows): about
  50 ms for 4,700 files (6 GB). The project page asks for it after it has painted: a size on
  each scan's row with the parts on hover, one line for the project and one for the trash.
  - Guard: `tests/test_server_disk.py` (4; every size against an independent sum of the
    files, links and junctions not followed), `ui/src/lib/diskUse.test.ts` (20 checks).
  - *Measured* (`VALIDATION.md`, "What a scan takes on disk"): a simulated 1280x800 frame is
    1.2 MB at PNG level 1, 36 MB a second of scanning at 30 frames a second; the recording
    is about 80 % of a scan's folder, a stage run 19–24 MB, the undo history 13–95 MB, the
    result 62–65 MB. PNG levels above 1 save at most 4 % for 2 to 3 times the encoding time
    (for R4).
  - *Checked in the app:* "My first scan" reads 5.85 GB (recordings 4.85 GB), each scan's
    hover lists its parts, and the trash line says what one deleted project holds.
  - **Left:** real camera frames and a 60 frames a second recording (question 9); a size on
    the projects list; the in-browser mock has no such route (the page then shows no size);
    the trash is walked on every visit (7 ms for 1 GB today); freeing space is R2.

### [x] R2. Free space, on purpose (M) **(D4)**
- **Done 2026-11-19** (the task as written follows below). `ohs/server/keep.py`: `GET` /
  `POST .../scans/{sid}/keep` and `/api/projects/{pid}/keep`. New scans stay Full (D4 not
  changed). A scan's row shows "Keeps recording and result" or "Keeps result only"; its
  size is the button that opens the dialog, and the project has "Free space…".
  - **What goes.** *Recording and result* (Engineering): every stage folder under
    `process/`, `process/selections/` and the undo cache. *Result only* (Standard): that,
    and `recording/` but its `calibration.json` and `meta.json`. `result/`, the kept
    features and `process/state.json` stay in both. The current mesh becomes the base new
    edits start from, read from `result/mesh.ply` (it holds the current step bit for bit),
    so nothing has to be written but a shorter `state.json`.
  - **The promise is the truth.** Asking what a move would free changes nothing on disk, and
    "Frees X" is what the scan takes now minus what it takes afterwards; the move measures
    the folder before and after, and the two were equal in every test and in the app.
    (Found in review: the first version prepared the scan when the dialog opened, which
    grew it by up to 40 MB and overstated the saving; sent back and fixed.)
  - **Asked twice for the recording:** "Delete the recording for good? ... This cannot be
    undone", and the route refuses without `confirm: true`. A busy scan (recording,
    processing, or named by a queued or running job) is not moved. A failure half way leaves
    a scan that opens; freeing again finishes.
  - **Afterwards:** edits and their undo, fits, kept features, the Check answer, the report,
    downloads and aligning work in both. Make mesh after "recording and result" gives the
    same mesh bit for bit (both paths). What needs what was removed is refused in plain
    words, e.g. "this scan's recording was removed to free space (it keeps its result
    only), so its mesh cannot be made again from the frames".
  - **On the way:** "Refine with lasers" no longer asks for a recording it never read.
  - Guard: `tests/test_server_keep.py` (9), `ui/src/lib/keepMode.test.ts` (41 checks),
    `ui/src/api/mock/keep.test.ts` (22).
  - *Checked in the app* on a copy of the bracket project: "recording and result" on one
    scan planned and freed 58,988,885 bytes; "result only" on another planned and freed
    116,902,779 bytes, its row went from 167.1 MB to 55.7 MB, and afterwards an edit and its
    undo worked, the mesh downloaded, and Make mesh, Track and Refine were refused with the
    words above.
  - **Tidied the same day:** the Process page, its recipes and the viewer disable what a
    freed or merged scan cannot run, with one sentence beside it saying why and what brings
    it back (`ui/src/lib/keepMode.ts`, `stageBlock`); after "recording and result", Track or
    Make mesh opens the other stages again (a stage counts as on disk when it finished
    after the last freeing). The Align page marks a "result only" scan and says before a
    merge why it cannot be merged.
  - **Left:** the Check answer's "Make the mesh again" button is still offered on a freed
    scan; the move holds the app's main lock while it removes files (seconds for
    gigabytes); Refine with lasers on a "result only" scan, from the kept laser points,
    would be a new behaviour; in the demo a freed scan's row keeps its old size.
- **What:** the three modes, as what a scan keeps:
  - **Full:** everything, as today.
  - **Engineering:** the recording, and the result. Stage folders and the undo cache are removed
    (they can be rebuilt from the recording). Every number can still be checked and the mesh
    remade.
  - **Standard:** the result with its sigma, the laser points, the path, the report, the
    calibration and the kept features. No recording: the mesh can still be edited, measured and
    exported, but not remade, merged or refined from the images.
- A scan is moved to a lighter mode by the user, per scan or for a project. The dialog says how
  much is freed and what can no longer be done, and asks once more for Standard, because that
  cannot be undone. New scans are kept in full unless the owner decides otherwise (D4). Nothing
  is removed silently (roadmap).
- **Where:** `ohs/server/projects.py` (the mode in `project.json`), `ohs/server/processing.py`
  (`_need_recording` already answers "this scan has no recording").
- **Found on the way, its own small task:** "Refine with lasers" is refused without a recording
  although it only reads the stage's laser points.
- **Test first:** after Engineering, Make mesh gives the bit-identical mesh; after Standard,
  edits, fits, the Check answer and downloads work and Make mesh answers with the clear refusal.

### [x] R3. Keep only the frames the mesh used (M, an experiment)
- **Done 2026-11-20; the stop rule is met** (the task as written follows below). "Recording and
  result" can also remove the frames Standard quality skips (`thin: true` on the keep routes; in
  the dialog a third choice, "Keep the frames Standard quality uses, and the result", between
  R2's two).
  - **The same mesh.** On two simulated scans recorded at 60 frames a second (bracket, car
    panel) the Standard mesh from the thinned recording equals the one from the full recording
    in every value of every vertex and in every face, on the GPU and the CPU path; the camera
    path and the laser points are the same bytes (`VALIDATION.md`, "Keeping only the frames
    Standard uses"). The file may list the vertices in another order: two runs of the same full
    recording do too.
  - **How.** The frames that stay keep their own index, time stamp and file name; the motion
    sensor, the events, the calibration and the ground truth are not touched. The thinner
    recording measures 30 frames a second, so Standard takes every frame of it: the same frames.
    The recording halves (147.1 to 73.6 MB on the bracket).
  - **Best quality still runs** and then gives the Standard mesh. The dialog says so before,
    in numbers: 3.6 to 4.9 % less surface within 0.5 mm of the true shape and half the laser
    points on the two test scans.
  - **R2's promises hold:** the plan writes nothing and "Frees X" is the true net drop; it asks
    once more ("Delete the frames Standard quality skips? ... This cannot be undone"); a busy
    scan is not touched; a failure half way leaves a recording that opens, and the same choice
    again finishes it. Refused in plain words where Standard would pick other frames (frames
    picked by motion, a frame step other than 1, no rate limit) and on a recording of 30 frames
    a second or fewer ("Standard quality uses every one of them, so there are no frames to
    remove"): that is every example project today. The scan and its `meta.json` say what the
    recording holds now. New scans stay kept in full (D4).
  - Guard: `tests/test_server_keep_thin.py` (6, both paths), `ui/src/lib/keepMode.test.ts`
    (128 checks), `ui/src/api/mock/keep.test.ts` (37).
  - *Found in review:* the bit-for-bit test failed once on the GPU path with "faces differ".
    The comparison was at fault: that mesh holds two vertices with the same values in every
    bit, and which one a file lists first is chance. Faces are now compared by their vertices'
    values; three runs in a row pass.
  - *Checked in the app* on a throwaway project with one 60 frames a second scan (120 frames):
    the dialog planned 155,318,253 bytes and the move freed exactly that; the row went from
    277.6 MB to 129.5 MB and reads "Keeps recording (30 frames a second) and result"; 60 frame
    files stay. Make mesh at Standard afterwards: the camera path is the same bytes, and every
    one of the 389,649 vertices has the same position, sigma and count of looks. 12 of the
    769,362 faces differ, all of them faces the default recipe's hole filling made (24 normals
    with them): hole filling triangulates by vertex number, which changes from run to run with
    or without thinning (`MAINTENANCE_PLAN.md`, F15).
  - **Left:** the Process page does not repeat the Best warning beside the Best choice on a
    thinned scan; the HTML report does not say how many frames a recording holds; real 60 frames
    a second recordings (question 9).
- **What:** Standard quality uses 30 of the 60 frames a second. A recording thinned to those
  frames (still lossless) would halve Engineering.
- **Stop rule:** adopted only if the Standard mesh from the thinned recording is bit-identical,
  and Best quality's loss is stated in the dialog.

### R4. Smaller frames **(hw)**
Stronger lossless compression, or a lossy one for the frames between key frames, is decided on
real recordings (question 9). PNG's level is 1 today; the trade of size against saving speed is
measured in R1.

### [x] R5. Projects larger than memory (L, measure first)
- **Measured 2026-11-20; the stop rule is met, and one fix was made** (the task as written
  follows below; an Opus agent; `VALIDATION.md`, "Projects larger than memory").
  - **The project:** a copy of "My first scan" on a server of its own: eight scans at Best (0.36
    to 0.81 million triangles, one fused at 0.5 mm to 3.34 million), a 2,459-frame scan recorded
    through the Scan page, and merges of 7 scans (3,983 frames) and 8 scans (6,440 frames).
  - **Everything fits this PC** (19.8 GB; about 14 GB allowed for the server). The merge of
    eight scans, expected to be the heaviest job, peaks at 2.54 GB: fusing takes 0.3 GB whatever
    the number of frames, the rest is the final mesh.
  - **The largest peak was Make mesh, 8.44 GB,** all of it one step of Straighten: the laser
    crossings (`ohs/track/curve_ba.py`, `find_crossings`), at about 157 bytes for every pair of
    laser points within 3 mm among the 200 frames it samples. That number depends on how much
    the laser lines overlap, not on the scan's length: 46 million pairs on the example scans, 84
    million on a simulated scan held nearly still, which by that law needs about 14 GB.
  - **Fixed:** the pairs are filtered a piece at a time, in order. The crossings come out bit for
    bit the same, and so do the camera path, the laser points and the mesh of Make mesh on both
    paths (the agent's run on one scan). Make mesh went from 7.57 GB to 1.42 GB there, and the
    slow and nearly still simulated scans run their crossings at 2.28 GB.
  - **Memory comes back** after every job. On one server each opened scan keeps its Check arrays
    and its ray-casting scene until the server restarts: about 0.1 GB per million triangles a
    scan, 1.4 GB over this project.
  - **Not a problem, measured:** the cache files and `load_ply` read whole, undo and redo (at
    most 1.1 GB at 3.3 million triangles), the edits (0.24 GB plus 0.9 GB per million triangles
    at most), aligning eight scans (under 0.9 GB).
  - Guard: `tests/test_track_curve_ba_memory.py` (4: the same crossings as the old code bit for
    bit, and under 24 bytes a pair where the old code took 139), `tests/test_tools_memory_peaks.py`
    (3). Tool: `tools/memory_peaks.py` (Windows' own counters, no new dependency).
  - *In review:* one test of the tool failed when run after a test that had used more memory
    (Windows' peak counter is for a process's whole life); it now watches a process of its own.
  - **Left:** fusing at 0.5 mm takes 7.0 GB plus 2.2 GB of shared graphics memory at 3.34
    million triangles, the nearest thing to the limit now; the pairs themselves stay (16 bytes
    each, 1.3 GB at 84 million); the browser tab's own memory with eight meshes on the Align
    page was not measured (the meshes are 26 to 27 bytes a triangle once parsed; the page
    downloads up to eight full meshes, 255 MB here); a real 3,600-frame recording; the freeing
    dialog called a recording that holds 20 frames a second "30 frames a second".
- **What:** build a large project (eight scans at Best quality, the most the Align page takes at
  once) and record the peak memory of each page and job. Only what fails or swaps gets fixed. The likely places: the
  cache files are read whole (`_load_npz`, no memory mapping), `load_ply` reads the whole file,
  and the viewer holds every mesh it shows.
- **Stop rule:** if that project works on this PC without swapping, the task ends with the
  numbers written down.

---

## P. Presets by object type

**Today:** the choices are the quality (Preview / Standard / Best), the tracking mode
(markerless / markers), the voxel size at the Fuse stage, thin walls (auto / on / off), and four
built-in recipes for the edits after meshing ("Default", "Body panel", "Bracket / mechanical",
"Quick preview"; `BUILTIN_RECIPES`, `ohs/server/processing.py:137`). There is no object type and
no object size anywhere in the engine or the app.

### [x] P1. Which settings matter for which object (M)
- **Done 2026-11-20** (the task as written follows below; `tools/preset_study.py`,
  `VALIDATION.md`, "Presets: which settings matter, measured"). Seven scenes, three recordings
  each for the spread, one setting varied at a time around today's values.
  - **Only the voxel size passes the stop rule, and only for thin standing walls.** At 0.5 mm
    voxels, walls 0.5 / 1 / 2 mm thick read 1.03–1.08 / 1.32–1.45 / 2.18–2.43 mm instead of
    1.70 / 1.71–1.90 / 2.53–2.66 mm, on all three scans (their spread from scan to scan: 0.02 /
    0.19 / 0.13 mm). It costs 1.2 to 2.4 times the time.
  - **Everything else stays as it is:** quality, thin walls, the gap guard, the depth range,
    the fill size and the smoothing either change nothing beyond the spread or only make
    something worse (the gap guard trades the size of holes against thin walls; Preview is worse
    everywhere; a coarser voxel saves time on a door but opens a panel's hole by 1.4 to 2.4 mm).
  - **So, for D5: two presets.** "General" (today, the default) and one more, **"Thin sheet
    metal and small parts"**: voxel 0.5 mm, nothing else. A detailed casting wants the same
    value, so it is the same preset. No preset for large panels: the numbers give it no gain in
    accuracy.
  - **Thin parts:** a 0.5 mm plate lying flat reads 0.49 to 0.50 mm with every setting and
    recipe and is never removed. Standing walls read at least about 1.7 mm at 1 mm voxels and
    about 1.05 mm at 0.5 mm. A gap guard of 0 and Preview quality each delete one face of a
    0.5 mm standing wall: neither goes into a preset.
  - **Found on the way:** a depth range of 100 to 600 mm cannot run on this PC's GPU matcher
    (368 disparities against 256 work items a group) and falls back to the CPU; walls standing
    on a bare table could not be tracked (they slid 11 to 19 mm) until they stood on an 8 mm
    base; the same recording judged twice gave the same camera path and faces but a median
    error 0.004 mm apart (the study's own placement on the truth, most likely the vertex order
    again: `MAINTENANCE_PLAN.md`, F15).
  - **Not measured:** real scans; pairs of settings; Best quality on more than one recording;
    plates thinner than 0.5 mm; the CPU path; times on a quiet PC (the ratios are rough).
  - Guard: `tests/test_tools_preset_study.py` (5).
- **What:** on the simulated scenes (the car panel, the bracket, the sphere, and the large and
  detailed parts of `VALIDATION.md`, "Large and detailed parts") vary the handful of settings a preset could hold: voxel size, quality, thin walls, the gap
  guard, the depth range, the recipe (fill size, smoothing strength and where). For each: error,
  coverage, the fits' errors, time.
- **Stop rule:** a preset is made only where a setting changes a result by more than the spread
  from scan to scan. If two object types end with the same values, they are one preset.
- **Result:** a table in `VALIDATION.md` and the list of presets for the owner (D5).

### [x] P2. A preset is a named bundle, and "General" is today (M)
- **Done 2026-11-20** (the task as written follows below). `ohs/app/presets.py` (the built-in
  presets, the user's own in `<data_dir>/presets/`, the checks) and `ohs/server/presets.py`; the
  routes are in `APP_API.md`, "Presets".
  - **Two built-in presets, from P1:** "General", which names nothing, and "Thin sheet metal and
    small parts", which names one value: voxel 0.5 mm.
  - **What a preset can name:** the tracking mode, the quality, the voxel size, thin walls, a
    recipe and the Check tolerance. A value it does not name is General's. The depth range is not
    one: the app does not let the user set it.
  - **Traced:** the scan's preset and every value it resolved to are in the recording's
    `meta.json`, in the scan's entry, and in every stage's `report.json` (with the values the
    mesh was really made with); the HTML report has a "Preset" row.
  - **A value set by hand wins** and is recorded as changed from the preset; so does a value
    named in a request (the quality buttons, Fuse with its own voxel).
  - **A scan made before presets, and one whose preset was deleted, act as General** and say so.
  - **"General" is today, bit for bit:** Make mesh before and after the change gives the same
    track mesh and the same result mesh, compared as content, on the GPU and the CPU path (the
    agent's proof on a 12-frame recording); a guard test compares a General scan, a scan made
    before presets and the engine run directly with today's settings.
  - **Changed on the way:** `POST .../process` and `.../track` without a quality now mean "the
    preset's, else Standard" (the same for General); `report.json` carries a `preset` key.
  - Guard: `tests/test_presets.py` (4), `tests/test_server_presets.py` (6), both paths.
  - *Checked in the app:* a simulator scan started with "Thin sheet metal and small parts" was
    meshed at 0.5 mm voxels (334 of 334 frames tracked); its report says so, with the preset and
    what was used (Standard, thin walls auto, the Default recipe, tolerance 0.3 mm).
  - **Left:** no page for making a preset of one's own (the routes are there); the Track
    stage's quality picker does not start from a preset's quality.
- **What:** `ohs/app/presets.py`: a preset names values for the scan (mode, depth range), for
  Make mesh (quality, voxel, thin walls), a recipe, and a tolerance for the Check answer. Kept
  like recipes: built-in ones in the code, the user's own in `<data_dir>/presets/`. The scan
  stores the preset's name and every value it resolved to, in its recording and its report, so a
  result can be traced.
- **Test first:** with "General" the mesh is bit-identical to today's; a preset's values reach
  the pipeline; a value changed by hand wins over the preset and is recorded as changed.

### [x] P3. In the app (M)
- **Done 2026-11-20** (the task as written follows below). "What are you scanning?" on the Scan
  page (`ui/src/components/PresetPicker.tsx`): one choice per preset, with a card on hover that
  says what it changes, why (P1's numbers) and what it costs. The values it sets are shown and
  can be changed; a change reads "Changed by hand from 0.5 mm", with a link back to the preset's
  value. On the Process page a "Preset" box at the top of the stages
  (`ui/src/pages/process/PresetPanel.tsx`) shows the scan's preset, lets it be changed, and shows
  its values (mesh detail and thin walls always), each marked as from the preset, as in General
  or changed by hand. The Check panel starts with a preset's tolerance. No existing control was
  removed. The demo does all of it.
  - Guard: `ui/src/lib/presets.test.ts` (21 checks).
  - *Checked in the app:* the picker with its card on the Scan page; the Preset box on the
    Process page of the scan made with it.
- **What:** "What are you scanning?" in the Scan page's setup, with a card on hover for each
  preset that says what it changes and why (as for "Where to smooth"). Every value it sets stays
  visible and can be changed (roadmap, principle 2).

### P4. Later
- **Object size** (small / medium / large), kept apart from the type: it sets the depth range
  and the voxel, and a large object meets the tracking model's 768 mm cube.
- **"Auto" suggests a preset** and says why, from the first frames (the detail probe exists).
- **Surface presets** (dark, shiny): exposure and emitter levels. **(hw)**

---

## Asked for along the way

### [x] X1. Remove the surface the part stands on, for a single scan (M)
- **Asked by the owner 2026-11-17** ("That sounds cool"), after asking whether scans of a part
  standing up and lying down lose their table.
- **Today:** when several scans are merged and "The part was moved or turned over" is chosen,
  each scan's table is found and left out (`ohs/align/pairwise.py`, the support plane;
  `ohs/align/merge.py`), with about 2 mm of the part's bottom edge. A single scan keeps its
  table in the mesh; it is removed by hand with the selection tools on the Process page.
- **What:** one edit on the Process page, "Remove the table": the app finds the surface the
  part stands on, shows what it would remove, and removes it as an edit like the others
  (undo, redo, usable in a recipe, never part of the Default recipe). When no such surface is
  clear (a scan with no table; a part whose own largest face could be taken for one) it says
  so and removes nothing.
- **Measure first:** on the real-size simulated scans with known truth (the bracket on its
  table, the ball on its table): how much table is left, how much of the part is lost, and
  how the margin trades the two. The merge's 2 mm is a starting point, not a given: a mesh
  edit can keep faces that turn away from the table's plane (the part's walls) right down to
  it.
- **Test first:** a part on a table with noise: the table goes, the part's faces stay to within
  the stated margin; a scan without a table is refused in words; a part with a large flat top
  keeps its top; undo brings the table back bit for bit.
- **Done 2026-11-17.** `ohs/mesh/support.py` finds the table (the alignment's support-plane
  search, with three guards: something stands on it, little lies behind it, the part does not
  go on behind it beside what stands on it; up to three candidates, else a refusal in words)
  and the faces that are table: facing within 45° of the plane, at most a margin above it,
  joined to the plane's own region; everything behind the plane; loose crumbs within the
  margin. The part's walls stay down to the table.
  - *Measured* (`VALIDATION.md`, "Removing the table from a single scan"): at the default
    margin of 1 mm under 4 mm² of table is left near the bracket on all three views, and
    17–19 mm² of the part is lost, all within 1 mm of the table; the merge's 2 mm slab loses
    118–171 mm².
  - *The edit:* `remove_table` with `margin_mm`, in the history like the others (undo and redo
    bit for bit), usable in a user's recipe, in no built-in recipe. A refusal changes nothing.
    `POST .../process/remove-table/preview` answers the faces without removing them, and the
    edit that follows removes exactly those.
  - *On the Process page,* at the foot of the Floaters tab: "Find the table" highlights what
    would go and says how much ("699,380 faces (2,404 cm², 98 % of the mesh) are the table"),
    then Remove or Cancel; a card on hover says what it does, keeps and costs; the margin is
    an advanced value.
  - Checked in the app on the simulated bracket scan: the table found and highlighted,
    removed (the bracket alone left, 15,846 triangles), and brought back by undo.
  - Tests: 26 new (engine and routes); 73 pass on both paths with the mesh-edit and
    processing tests; 44 UI test files.
- **Thin parts lying flat (the owner, 2026-11-17: "the thing we scan may be a fraction of a
  millimetre; we need to be mindful of that").** As first built, the edit took any flat part
  thinner than the margin (1 mm) with the table. **First round, 2026-11-17:** a raised area
  inside the margin that is steady in height (a plateau, not a foot that rises into a wall)
  is kept as a thin part when it stands at least 4 times the scatter above the table, with a
  warning that it is now a piece of its own; between 2.5 and 4 times it goes with the table
  and the preview warns, saying where it is, how large and how high. The plane is fitted at
  the table's most common height, so a large sheet no longer pulls it up. Thick parts lose
  what they lost before (the bracket's numbers are unchanged).
  - *What the agent measured:* on synthetic tables with 0.05 mm of noise a part is kept from
    0.3 mm, with 0.1 mm of noise from 0.5 mm; on the ball scan's real table (flat to 0.08 mm)
    a disc is kept from 0.5 mm, warned about at 0.3 mm and lost without a word at 0.1 mm.
  - *What the review found on another scan:* on the bracket scan's table (flat to 0.07 mm, but
    the scan's own sigma there is 0.2 mm) a disc 40 mm across, 75 mm from the bracket, is kept
    at 0.8 mm, **goes with a warning at 0.5 mm, and goes without a word at 0.3 mm**. The
    scatter an area is judged against is the larger of the table's flatness and the scan's
    sigma, and the sigma is the larger one there. So "kept from 0.5 mm" does not hold on every
    scan, and a part can still vanish silently.
  - **Second round, 2026-11-17, done.** A raised area is now judged against the table right
    round it (the faces 3–10 mm outside it), not the vertex sigma. It is kept when it rises 4
    times that scatter, is parallel to the table, 20 mm across or more, on a table that is
    flat round it; otherwise it is warned about, drawn on the model in the warning colour and
    listed with "Look" and "Keep this" (the kept areas travel with the edit, so undo and redo
    stay bit for bit). Where the table itself rises in many places (a scan's border), one
    warning says so. The finding states the scan's own limit ("on this table a part thinner
    than 0.18 mm cannot be told from it; from 0.28 mm it stays"), and the hover card no
    longer promises a fixed number.
    - The review's disc on the bracket scan is now kept at 0.3, 0.5 and 0.8 mm. Across the
      four real tables, near the part and 75 mm out, nothing of 0.3 mm or more and 30 mm or
      more across is lost; the whole table is in `VALIDATION.md`, "A thin part lying flat on
      the table".
    - **Still lost without a word:** 0.1 mm everywhere, 0.2 mm in places, and small (10 mm)
      discs at a scan's border. A thin part near the border is at best in the "uneven"
      warning.
    - Checked in the app on the ball scan: three areas listed, "Look" turns the view to one,
      "Keep this" draws it green and takes it out of what is removed (785,092 → 784,973
      faces); nothing was removed.
    - Tests: 83 pass on both paths with the mesh-edit and processing tests.
  - **The merge of several scans has the same fault, and worse** (checked by the agent on
    `FramePipeline._clip_depth`): with "The part was moved or turned over" every depth pixel
    within 2 mm of each scan's table is left out before fusing, so a part thinner than 2 mm
    lying flat keeps 0 % of its pixels and vanishes from the merged scan; discs of 2.5 mm and
    more stay. The plateau rule cannot be used there as it is (the merge clips frames, not a
    mesh): it needs the table removed from the merged mesh instead, or a much smaller margin
    and this edit afterwards. For the owner.
  - **The merge, mended 2026-11-17 (the owner: "Go ahead and fix it").** Each scan's own mesh
    tells the merge where its table is bare and where the part or a thin part stands, as a
    map on the table's plane (`support_map` in `ohs/mesh/support.py`); each frame is clipped
    by that map (`FramePipeline`'s clip takes it), and what is left of a table in the merged
    mesh is taken out by the single-scan rule and counted. Raised areas the rule would only
    warn about are **kept** in a merge and named in a warning. A scan whose table cannot be
    told apart falls back to the old 2 mm cut for that scan alone, with a warning. The
    merge's report and the Align page say, for each scan, what was left out and what to look
    at. A part that was not moved merges exactly as before.
    - *Measured* (`VALIDATION.md`, "The merge of several scans keeps the part's foot and thin
      parts"): the bracket's bottom 4 mm, missing from every merge before, is half to two
      thirds there; a 1 mm and a 0.5 mm plate, gone before, are kept whole. Turned over, the
      plate reads 0.3–0.8 mm too thick (the fusion's thin-wall effect, not the map).
    - *Tried and dropped:* fusing everything and removing the tables afterwards: the tables
      fuse into sheets that touch the part, and 27,000–41,000 mm² of them is left.
    - Checked through the app on the bracket's front and side scans. Tests: 11 new, 99 pass
      on the GPU path and 95 on the CPU path with the alignment, pipeline and table tests.
    - **A small thin part beside a large one, mended the same day.** The small-piece
      cleaning keeps a piece that lies over a scan's thin part whatever its size
      (`clean_merged`) and says what it left out. What really lost a small area was the
      fusion's gap guard, which took the bare table the merge leaves out for missing depth
      and ate the rim of everything kept; it now judges the depth as the camera saw it
      (`seen` in `FramePipeline` and `ConfidenceTsdf.integrate`). The side scan's 14 mm area
      is in the merge (539 of 589 faces), the foot is covered as with the tables left in,
      and the report says of each thin part what is true of the merged mesh (`in_merge`).
      The price: 151–221 mm² of table left away from the part on the bracket and
      505–2,062 mm² on the plates, over raised areas kept on purpose; the share within
      ± 0.3 mm falls by 1–2 points; merges take 20–30 s. A scan nothing is clipped from is
      fused bit for bit as before (`tests/test_merge_guard.py`).
    - **Left:** the single-scan rule calls a few bare-table bumps thin parts on the plate
      scenes' tables (23–26 mm across, 0.25–0.30 mm high), and a merge then leaves table
      there; about 730 mm² of the table left on the turned-over plates is not traced.
  - **Seen on the way:** the merge of several scans cuts 2 mm off each part's foot
    (`support_margin_mm`); this rule could keep the part to within a millimetre there too.
    That would change merged scans, so it waits for the owner (done since, above). And the
    alignment's own "is this a table" test counted points just outside the plane's band,
    which on a noisy CPU-path mesh could take a real table for a face of the part (mended
    with `MAINTENANCE_PLAN.md`, F11: only what lies more than twice the band behind counts).

---

### [x] X2. Sections as lines, arcs and circles, and a row of sections (M)
*Asked for 2026-12-10, after a look at SolidCraft (an open-source CAD program; its "Fit Curves to Mesh Section" and
"Section Stack"). Ideas only: it is Rust, nothing of it is used.*
- **Why:** a section (I1) is downloaded as the cut's own points, thousands of short lines. To redraw a part in CAD
  one wants the straight stretches as lines, the round ones as arcs and circles with a radius, and often a row of
  cuts at a spacing, not one.
- **What, engine (X2a):** `ohs/mesh/section_fit.py` turns each measured stretch of a section into lines, arcs and
  whole circles that hold its points within a tolerance, and leaves the rest as the points they are ("kept as
  measured"). Each piece says how many points it stands for and how far they lie from it (largest and RMS); an arc
  says the angle it spans, and a short arc says that its radius is uncertain. A row of sections: the same plane
  moved along its normal at a spacing, over the whole part or between two distances; a plane that misses the part
  is listed, not skipped in silence. DXF and SVG write lines, arcs and circles as such; the row is one DXF with
  each cut at its own height.
- **Rules:** off unless asked for: a section, its numbers and both downloads are the same bytes as today without
  it. Nothing is dropped: every point of the cut belongs to exactly one piece, and the pieces of a line join end
  to end. No piece is accepted outside the tolerance. Not-measured (filled) stretches are never fitted and stay
  marked. Thin parts: the two faces of a 0.5 mm plate stay two lines 0.5 mm apart, and a short stretch is kept as
  measured, not removed. The tolerance comes from the scan's own sigma unless the user gives one, and the answer
  names it.
- **Test first:** a box cut square gives four lines that meet at the corners, to the true size; a cylinder cut
  square gives one circle of the true radius; a slot gives two lines and two half-circle arcs; a rounded corner
  gives line, arc, line with the true radius; a 0.5 mm plate and 0.5 mm walls keep their thickness; a free-form
  curve stays as measured; with noise of the scan's sigma the same shapes are found; the DXF read back gives the
  same lines, arcs and circles; without the option the files are byte for byte today's.
- **In the app (X2b):** in the Section tool "Lines and arcs" (the fitted pieces drawn over the cut, their count,
  the tolerance) and "Row of sections" (spacing, from, to), with the downloads; the guide's page follows.
- **Engine done 2026-12-10 (X2a).** `ohs/mesh/section_fit.py` (`fit_section`, `fit_line`, `section_row`, `fit_row`),
  `dxf_text(..., fitted=)`, `dxf_row_text`, `svg_text(..., fitted=)`; 65 tests of its own, on both paths. Beyond the
  rules above: a line or arc is accepted only when what is left over looks like noise, not like shape; the answer
  says in a number and a sentence what size of detail it never smooths over (0.48 mm high at sigma 0.03, 0.8 mm at
  0.05, 1.6 mm at 0.1, each 1 mm wide; nothing with an estimated noise at its cap), and a fitted file always holds
  the whole measured cut too (DXF layer `CUT`). Without sigma the noise is estimated from the line. Numbers and what
  is not done: VALIDATION.md, "Sections as lines, arcs and circles".
- **In the app, done 2026-12-10 (X2b).** Server: `fitted` and `tolerance_mm` on a cut, on a kept section and on
  the four downloads; `POST .../section-row` and `.../section-row.dxf`; ceilings that refuse in words (50,000
  points for a fitted cut, 100,000 for a fitted row, 500,000 for a plain row); 17 tests of its own (`APP_API.md`,
  "Lines and arcs, and a row of sections"). App: the switch "Lines and arcs" and the panel "Row of sections" in the
  Section tool; the guide's `measuring.md` and `to-cad.md` with two pictures. Each half reviewed independently and
  mended.
  - **Left:** not tried against the real engine in a browser (the demo and the tests only); the row as a job with
    progress and Cancel; telling a thread from noise; a cut of a real scan with its own sigma.

### [x] X3. The trigger lights the lasers first (S)
*Asked for 2026-12-13 by the owner, the day rev1 was built: "when i press the trigger i want to turn the laser on".*
- **Why:** with no scan running a trigger press either started a scan or, with no project chosen or no
  calibration, only showed a sentence. Nothing lit, so the scanner could not be aimed from the grip.
- **What (done 2026-12-13):** with a control board connected and nothing else using the scanner, a short press
  with the lasers and dots all off switches them on at the levels a scan starts with (each laser's share as for a
  scan; the next scan's levels are not touched). A short press while any of them is lit (by the trigger or by the
  Device page) starts the scan in the last-used project, or switches them off and says why when no scan can start.
  A long press switches them off. Lit by the trigger they switch off by themselves after 2 minutes
  (`AIM_TIMEOUT_S` in `ohs/server/studio.py`); levels set on the Device page are never timed out. They also go
  off the moment a calibration step or the self-test starts, before it sets its own levels. During a scan, a
  calibration and the self-test the trigger does what it did. While the start-up check after connecting runs, a
  press does nothing. Without a control board, or with a scan profile of all 0, nothing changes.
- **No new setting, route or app code:** the Device page's slider follows through the device message, the
  sentences are notices. Guide: scanning.md, setup.md, keys.md; software/README.md section 11.
- **Review:** an independent review found that the aim light stayed lit through a cameras or motion-sensor
  calibration started after it (shown with a probe), two small races and missing tests; all mended, each with a
  test that failed first. See VALIDATION.md, "The trigger lights the lasers first".
- **Tried on the real scanner 2026-12-13 (owner):** connected and not calibrated, presses switch the lasers and
  dots on and off, with the right sentences. **Left:** the scan start by the second press and the 2-minute
  switch-off were not tried on the real scanner. Idle, the first press no longer starts a scan: it takes two.

### [x] X3b. Firmware 1.4.0: the trigger lights the lasers with no program running (S)
*Asked for 2026-12-13 by the owner, right after X3: "I would like that to be the default state even if its not
calibrated. that way I can use it as a test to ensure its working before the software".*
- **Why:** X3 works only while the app is connected. With the app closed the board only reported the press, so a
  freshly built scanner could not be checked without software (the owner's first test showed nothing because the
  kill toggle was off, and nothing on the scanner itself could have told them).
- **What (done 2026-12-13, `firmware/main.py`):** a program is in control while its last line end came less than
  10 s ago (`HOST_IDLE_US`); from power-up until the first line and 10 s after the last one the board is on its
  own. On its own, a debounced trigger press lights every emitter channel at 100 % (the four-laser build's second
  lasers too) when all are off, and the next press puts them out. They also go out after 120 s
  (`TEST_TIMEOUT_US`) and at any line end from a program, before that line is handled. A trigger held at power-up
  lights nothing. With a program talking the firmware behaves as 1.3.2 did, byte for byte. No protocol change.
- **The app's side (`ohs/devices/pico.py`):** while connected with everything off it now sends `HB` every 3 s
  (`IDLE_HEARTBEAT_S`), on top of the clock re-sync every 5 s, so a connected program is never taken for absent.
  3 s is above the firmware's 1.5 s watchdog on purpose: a board lit behind the app's back (an `EMIT` whose reply
  was missed) still goes dark between two idle lines; 1 s would have kept it lit.
- **Review:** the builder found that an idle app was silent for up to 5 s (the first design said 3 s: a press could
  have lit everything during the self-test's trigger step); an independent safety review then found no way for the
  light to come on with a program in control or to stay on, and small items (an empty line did not count as a
  line; missing warnings and tests), all mended. See VALIDATION.md.
- **Docs:** firmware/README.md, docs/BUILD.md (bench test and first power-up: press the trigger with no program
  open; nothing lights: check the kill toggle first), guide setup.md and troubleshooting.md, software/README.md
  section 11.
- **Known limit:** a PC that freezes for more than 10 s while connected is taken for absent: a press then lights
  everything until the app's next line, the next press or 120 s.
- **On the real scanner 2026-12-13:** loaded onto the owner's Pico (read back the same, answers as 1.4.0); with
  no program open the owner pressed the trigger and all four lasers and the dots lit.
- **Left:** the second press, the 120 s limit and a press with the app connected were not reported from the real
  scanner; not tried on an ESP32.

### [x] X4. The laser step says why it finds no line (S)
*Asked for 2026-12-13 by the owner on the real scanner ("the laser step isnt working"; then "Yes, add that").*
- **Why:** the step only said that a line "misses the white page margin" while the real causes were four lasers
  lit with Line lasers on Two, and lines too wide to measure (out of focus, then overexposed).
- **What (done 2026-12-13, `ohs/server/calib_guide.py`):** when a line misses the margin, a closer look at the
  board's black squares counts the lit lines and measures their widths; the reason and the hint then name "more
  lines in view than set up" (fix: Line lasers to Four) or "too wide to measure: too bright or out of focus" (fix:
  lower the brightness, then focus), before the margin sentences. Words only; a good view costs nothing more.
- **Guide:** setup.md (Step 5) and troubleshooting.md. See VALIDATION.md, "The laser step says why it finds no line".
- **Left for X4b:** the app sets the laser brightness itself during the step; a warning on a view taken with more
  lines in view than set up; the closer look at most a few times a second.

### [x] X4b. The laser step sets the laser brightness itself (M)
*Asked for 2026-12-13 by the owner ("Yes, build that"), after no hand-set brightness let the step take a view.*
- **Why:** with the camera's automatic exposure the right laser level depends on the room light: 100 % in a dim
  room overexposes the lines on white paper, 75 % with the lights on leaves them too faint. The app controls the
  laser power, so it can find the level itself.
- **What (done 2026-12-13, `ohs/server/calibration.py`, `calib_guide.py`):** in the lasers and check steps, with a
  control board, a controller lowers a family's level while its lines are overexposed and raises it when they are
  too faint, never above the profile level, never during a capture, nothing saved. It acts only while the board's
  own levels are the ones it sent; after the board switches off by itself or a change by hand it stops for the
  step. New reason at the ceiling: too much light on the board. Each view records its level.
- **Setting:** `[emitters] auto_level` (on when built; **off by default since X4d, 2026-12-14**: the dimming
  disturbs the board's USB link on the owner's build). Off: the lasers stay at the profile level, as before.
- **Reviews:** two independent reviews before any real run: a relight after the board's own stop, then a deadlock
  in the fix's lock; both proved with stand-ins and mended with tests. See VALIDATION.md.
- **Guide:** setup.md (Step 5), troubleshooting.md; the Settings page labels the key.
- **Left:** to be tried on the real scanner; the same exposure problem while scanning; the app losing the control
  board when the PC is busy (seen 2026-12-13 under test load) and not reconnecting by itself.

### [x] X4c. The control board link holds when the app is busy (S)
*Found 2026-12-13 on the owner's scanner: the laser step lost the board twice with no USB disconnect.*
- **Why:** in a busy app process the thread that reads the board waits whole Windows timer ticks for every
  call into the serial library; replies come half a second late, the link stalls and the app gives the board up.
- **What (done 2026-12-13, `ohs/devices/pico.py`):** a 1 ms Windows timer and a 1 ms switch interval while a real
  board is open; the reader takes only bytes that are waiting; a 64 KiB receive queue. Measured on the real board
  with four busy threads: reply 553 ms before, about 50 ms after, no timeout. See VALIDATION.md.
- **Left:** the app reconnecting by itself after a lost board, and no laser step without one.

### [x] X4e. The laser step takes views from a hand-held scanner, whatever channel a laser is on (M)
*Asked for 2026-12-13 by the owner ("I am human and I cannot hold the scanner perfectly still", "you need to help
me in software"), after the guide found all four lines and refused every capture.*
- **Why:** the laser solve uses each one-laser frame on its own, so drift between the frames does not matter, only
  blur inside one exposure; and on the owner's build the lasers sit on other channels than their names say.
- **What (done 2026-12-13, `ohs/server/calibration.py`, `calib_guide.py`, `calib_results.py`,
  `ohs/app/calib_flow.py`, `ohs/calib/laser_planes.py`):** steady is a speed limit in the lasers step, the lasers
  take turns through the dark and a frame is named by the line it shows, every refusal says why, the check step
  says what it found, the solver names planes by geometry. 15 hand-held views in three minutes and a Good
  calibration on the real scanner. See VALIDATION.md.
- **Left:** X4d, X4f, the doubled "Not captured" in the panel.

### [x] X4d. The laser and check steps set the camera's exposure themselves (M)
*Found 2026-12-13 on the owner's scanner (VALIDATION.md, "The laser step on the real scanner").*
- **Why:** under automatic exposure the white paper clips and a laser line on it cannot be read; a short exposure
  (-6 with the room lights on) makes it readable, but left in the settings it makes scans nearly black. Dimming
  the lasers instead is the wrong tool (weaker line against the paper; the dimming disturbs the board's link).
- **What:** the lasers and check steps set a short exposure while they run (stepped by the page's level, about 60
  to 120 of 255) and put the automatic exposure back when they end (works on this camera); "switch on more
  light" when the board would no longer be found; X4b's laser dimming goes. Then the same idea for scanning.
- **Also open:** why dimmed (10 kHz) emitters disturb the board's link on this build.
- **Done 2026-12-14** (VALIDATION.md, "The app sets the camera's exposure itself"): automatic exposure is
  switched on at every camera open when none is configured (the camera keeps a manual value: that made the
  scans of 2026-12-13 nearly black); `camera.calib_exposure` (-6, stepped between -8 and -4 by the paper's level)
  while the lasers and check steps capture, the configured state back at every end; `emitters.auto_level` off by
  default (the option stays). On the real camera: 142 after an open that followed a manual -6, 47 at the step's
  -6, 142 again 67 ms after the restore.
- **Left:** the same idea for scanning (an exposure chosen for the scan, and a warning when the picture is too
  dark: with the no-dots work, X4i); a tighter steady rule at exposures longer than -6; the laser and check
  steps with the board in hand on the real scanner.

### [ ] X4f. A laser's channel is a setting the laser step learns (M)
*Found 2026-12-13: on the owner's build channels v and h draw horizontal lines, v2 and h2 vertical ones.*
- **Why:** the laser step copes (X4e), but brightness shares (`LasersConfig.channel_of`, `channel_scales`), the
  family levels in `Pico.set_emitters`, the self-test's names and levels and X4b's control still take the channel
  from the name, so on such a build they act on the other lasers.
- **What:** `[lasers] channels`, learned and written by the laser step from its channel table (told to the user),
  used wherever a name or a family becomes a channel. Default unchanged for a build wired as drawn.

### [x] X4g. Tracking holds on a sparse first model (M)
*Found 2026-12-13 on the owner's scanner, whose dot projector does not work (VALIDATION.md, "Scanning without the
dot projector").*
- **Why:** the graphics-card tracking model keeps only hits with 8 mm of observed surface around them; without
  dots the first frame's depth is in fragments, the model shows under 300 pixels and the scan is lost from the
  second frame for good.
- **What:** a second ray cast with a 2 mm border when the first is too sparse, and when the model really is
  fragmented; a dense scan must not change, bit for bit. A young model that stays lost may start again (off until
  the pipeline handles it).
- **Done 2026-12-14** (VALIDATION.md, "Tracking holds on a sparse first model"): on the card at the live size
  220726 tracks 211 of 385 frames (1 before), 220744 53 of 366; the 2 mm border is used only while the model is
  fragmented and the full border cannot register, and the tracker counts those poses. The re-seed is built and
  off. A limit by the model's age was tried first and was wrong (exactly 21 frames tracked).
- **Corrected the same day:** through the pipeline the first commit still lost the scan at its second frame
  (the detail probe would not hand a scan to the raw-depth tracker on its small border); mended
  (`_hands_over`), and the owner's first scan with it tracked 3,537 of 3,570 frames in Make mesh. The lesson for
  this series: a count on the tracker alone is not a count on the scan; run the real recordings through the
  pipeline from the frozen copy after every change, the last one included.
- **Seen on that scan, for later:** Make mesh took 27 minutes for a 2-minute scan; the path-jump warning names a
  frame number past the recording's count (7693 of 7139: the camera's own numbering after skipped frames?).
- **Left:** the long loss and the missing depth (X4i); the pipeline and the live session handling a re-seed;
  the report and the app showing the share of poses on the small border, the count carried over when the
  raw-depth tracker takes a scan over (X4i).
- **From the third review, to watch, not built:** after a first rescued frame the two trackers of the detail
  probe can decide differently on later frames than before (the rescued frame is in the model); and a scan with
  dots that loses a frame within its first 20 frames may take a small-border pose with no ratio test. Both act
  only from a frame that was lost before; the remedy if a scene ever shows it is to keep the small border off
  while the probe is open, or a ratio limit for the young rule.

### [x] X4h. A pose from the pictures' own detail: the module (L)
- **Why:** where the depth is missing altogether (220744: 0.14 % filtered depth) no ray-cast rule helps; the
  pictures still hold 110 corners with a depth per frame.
- **Done 2026-12-14:** `ohs/track/feature_odometry.py` with 23 tests, reviewed; 641 of 770 and 282 of 732 frames
  followed on two real recordings, desk within 1.2 mm median (VALIDATION.md). Nothing uses it yet.

### [x] X4i. Scanning can use it: built as an option, off (M)
*Built 2026-12-14; numbers and the reasons in VALIDATION.md, "A pose from the pictures' own detail in scanning".*
- **What:** `PipelineParams.feature_odometry` (False; settable from Python only). The depth tracker stays in
  charge; on a frame it lost, with sparse depth, the odometry's pose places the frame for at most 30 frames and
  150 mm: its laser points are added under a warning in the report, its depth is fused nowhere. The result says
  which source gave each pose (`info["source"]`, `frames.sources`, `features_frames.csv`), only when there are
  such frames.
- **Measured:** on the card 34 and 21 more frames on the two dark recordings (211 to 245, 53 to 74), 35 ms more
  on every awake frame. The owner's scan with the corrected exposure tracked 99 % without it.
- **Open before it can be on by default:** the later stages of Make mesh must leave these frames' depth out
  (the fuse at given poses needs a laser-only set; the Studio's stages must read and copy `features_frames.csv`;
  Straighten's edges; Refine; `measure/frame_depth`, `mesh/check`, `align/merge`, `align/tags`); the cost while
  awake (run it only from an ICP failure, for the run cap); the thin margin of the 6 % line in detail mode.
- **Idea kept for later:** ICP registered again from the odometry's pose, to rejoin after a loss (removed: no
  frame on the card, and it fused outside every guard).

### [ ] X4j. The app says what it sees (S)
- **What:** the app says when the dots are on and no pattern is seen (compare a dots-on with a dots-off picture),
  when the picture is too dark for depth, and when a scan runs on sparse depth (the tracker's count of poses on
  the small border; detail mode from the first frames).
- **Also, from X4h and the owner's first scan:** a descriptor-based relocaliser (220744 never found its desk
  again); the odometry's per-corner depth loop vectorised; offline processing at the live size as an option for
  dark recordings; Make mesh took 27 minutes for a 2-minute scan.

### [x] X4k. A scan gets the PC: jobs wait while it runs (S)
*From the owner's evening at the scanner, 2026-12-14: "it lost itself then when i rewinded it got all messed up"; "when i make a new scan i expect the last one to not process".*
- **Seen:** Studio starts Make mesh after every Stop. The owner started a 4-minute scan while the meshes of two short scans were being made: the camera skipped 2,862 of about 14,000 frames, a 2 s rewind covered 5 frames, tracking lost itself 23 times and found its place again on weak matches (7 with fitness under 0.35). The next long scan, with nothing behind it, lost itself 7 times and skipped 972 of 17,841.
- **Done:** from just before a scan's start to its stop the heavy job kinds wait at their next progress step, queued ones do not start, and they say "Waiting: a scan is running"; mesh edits run on; a waiting job can be cancelled; a failed start holds nothing (`ohs/server/jobs.py`, `Studio.start_scan`, `_stop_scan_locked`). Independent review: safe, no deadlock found; its mends are in. Numbers in VALIDATION.md.
- **Left:** stretches without a progress step still compete with a scan (building the mesh after the last frame, solver steps); the calibration steps do not hold the jobs yet (the Lasers step refuses pictures that come too slowly); the owner's wish that a new scan drops the last scan's mesh job, or that Make mesh starts only when asked, is open (asked 2026-12-14, not answered); a visible Stop for a running Make mesh beside "New scan" is with the interface session.

### [x] X4l. The scanner says when it is still warming up (S)
*Owner, 2026-12-14: "and yes build what you said abouve".*
- **Seen:** the cameras were calibrated at 18:42, 27 C, just after connecting. The owner's Check at 18:58 already failed it (rows +0.34 px, sizes -0.74 %, "recalibrate"); the scans at 31 to 33 C read 0.5 to 0.9 px. The scan of the afternoon, calibrated and scanned at about 26 C, read 0.1 px. The scan's health check stayed quiet because it compares with the temperature of the calibration's last step (30.3 C, the motion sensor), not with the camera step's (27.1 C).
- **What:** before a calibration step the app says when the board's temperature is still rising and suggests waiting (a notice, never a block); the health check compares a scan with the temperature of the camera step and of the laser step, each on its own; the guide says: connect, wait 15 to 20 minutes, then calibrate.
- **Done 2026-12-14:** `ohs/calib/warmup.py` reads the board's temperatures of the last minutes; the camera step, the laser step and the check give a notice when it still rises 0.10 °C a minute or more, or when the scanner was connected under 5 minutes ago and there are too few readings to tell (the step starts all the same; a replay or the simulator never warns). A scan's status now warns when the scan was 2.5 °C or more warmer or colder than the camera step or the laser step of its calibration, each on its own. Numbers and limits: VALIDATION, "The scanner says when it is still warming up".
- **Measured overnight, 2026-12-14 to 15** (VALIDATION "The warm-up measured overnight"): the camera alone warms the board by 3.3 °C (21.9 to 25.3 °C); cold to warm the rows tilt by 0.9 px per 1000 px (settled after 15 to 20 minutes) and the scanner reads 0.26 % smaller and 0.45 % nearer (settled after about 30 minutes; some of it may be the unmounted paper). The cameras cool within minutes of closing and need 10 to 15 minutes to come back. The rule fits a cold start (warming from 4.5 to 29 minutes) but says settled in the first minutes, and after a quick restart, when the board's sensor sees nothing.
- **Mended 2026-12-15:** in the first 10 minutes after connecting the notice is given even when the board's temperature reads flat ("connected only a few minutes ago"); a rising temperature still gives the warming notice with its own wait. Tested on the night's real temperatures.
- **Left:** The limits (0.10 °C a minute, 2.5 °C) fit one night on one scanner. The room matters as much as the warm-up: the board runs a few degrees above the room (31 to 33 °C in a room at about 27 °C, 25 to 26 °C in a room at about 21 °C; the owner's room estimates), so a calibration made in a warm room does not fit a scan in a cool one either; the scan's warning covers that case too. A rigid target (the board on glass) to split the scanner's size change from the paper's. Whether following the warmth in the calibration (a size and tilt term against temperature) is worth building: only after that. The first processing's report carries the warning in `health_status` only, not in `warnings`.

### [ ] X4m. A step to focus and straighten the lasers (M)
*Owner, 2026-12-14: "lets add a step to have them user focus the lasers and make them straight if that is the real issue! ... the heads of the lasers can be used to foucus. so help the uses!"*
- **Measured first** (the Lasers step's saved pictures of 2026-12-13 and 14, one laser lit at a time, on the board's white margin; `D:\OpenHandScan-work\scratch\lasers_rec\quality\QUALITY.md`): all four lines are 3.1 to 4.0 mm wide on the board (11 to 15 px at half maximum, 1280 px wide picture), none flooded (peaks 157 to 195): out of focus, on both nights. The laser rated Poor ("vertical", 0.66 to 0.75 mm) is the widest and faintest of its pair; the step lost its line on the margin (23 points in 11 views, where 443 can be read) and fell back to a fit on board + margin with 57 % inliers. On its margin points alone its plane fits to 0.19 mm: it is not crooked. `horizontal_2` bows 0.4 to 1.2 mm over 260 mm, the same way on both nights; its fit is still good.
- **Targets:** not the widths of today (those are the fault): a thin line, to be set once the owner has focused one; "done" means the thinnest point was found, not that a number was reached.
- **What:** one laser lit at a time on a flat white surface; live per laser: the line's thickness (with the best value so far), its bow from a straight line, its angle, and a word when it floods the picture; targets from lasers that calibrate well. Engine first, the screen with the interface session, the guide with it.
- **The owner focused all four lasers, 2026-12-14 22:10** (a scratch readout: one laser lit, its width as a beep pitch; scanner about 30 cm from paper). In the picture the lines went from 10.8 to 13.6 px wide to 4.3 to 5.1 px, about 1.4 to 1.6 mm on the paper at 350 mm (before: 2.7 to 3.4 mm at 280 mm). Each took 20 to 70 seconds (one took 6 minutes). They do not reach 1 mm, as the owner expected. Before focusing the beams were close to parallel (4.4 to 5.2 mm wide at 1 m). **The laser calibration made before is out of date: the Lasers step has to be redone.** The focus rings turn easily; the owner will fix them with hot glue.
- **Engine done 2026-12-14:** `ohs/calib/laser_focus.py` (`measure`: one line's width, lean, bow, straightness, with plain refusals; `FocusTracker`: thinner, passed, done, per laser) and `tools/laser_focus.py`. No target width: "done" means the thinnest point was found. Two rounds of independent review, then tested against the owner's real pictures and focusing runs (VALIDATION, "Laser lines: focusing on the real scanner").
- **Facts for the step:** on this build the channels `v` and `h` draw horizontal lines, `v2` and `h2` vertical ones (X4f is to learn that map). What worked for the owner: one laser lit steadily, a short fixed exposure (lowered when the line floods), a reading 8 times a second, a tone that rises as the line gets thinner, and "at the thinnest so far". A hand in the beam must never lose the best.
- **Server side done 2026-12-14:** the calibration kind `focus` (`ohs/server/calib_focus.py`, routes and the live message in APP_API): one laser lit at a time, about 6 readings a second, a comparison picture every few seconds, the exposure shortened when the line floods; every laser off on any ending, with the board's confirmation said or its absence. Two safety reviews before any run on the scanner. Its review also found an older fault in the board's client: a lost laser-off reply could leave lasers lit (mended, VALIDATION "A lost laser-off is left to the board's cut-off").
- **First run on the real scanner, 2026-12-15** (VALIDATION "The focus step's first run on the real scanner"): four lasers in turn, 30 to 36 readings each in 6 s, widths 3.4 to 3.8 px, every laser off at the end. It found one fault (the stored laser levels read 100 % after the step, so a later brightness change could light the lasers unasked): mended and tested.
- **The screen, 2026-12-15** (02381fb, mends 95488b7; VALIDATION "The focus screen and its review"): Setup, between Cameras and Lasers, optional and outside the seven steps; width now, best and first, the engine's words, a rising tone, the list of lasers, the direction each line draws. An independent read found four faults in the screen (a dropped stop the worst); mended and read again. Guide: setup.md, "Focus the lasers (optional)", no picture yet.
- **Left:** the owner turning a ring while the step runs, on the screen; the trigger as "next" on the real board; a picture of the screen for the guide; the simulator draws every line at one width, so the width never changes there; how the width changes over the scanning distances; gluing the rings and checking again.

### [ ] X4n. The laser planes from a recording of the board (M)
*Owner, 2026-12-14: "can we take more images in gerneral and you post process?"; "the smallest movement makes it give up".*
- **Why:** the Lasers step lights the four lasers in turn and needs about 1.5 s of stillness per view. With all lasers on, the board and the lines are in the same picture and nothing has to hold still.
- **What:** `tools/lasers_from_recording.py` (written, not yet run): every sharp picture of a scan of the board gives one view; fit, a held-out check on blocks of the recording, a comparison with the calibration; never writes the calibration. If it holds on the owner's recording: the Lasers step works this way.
- **Tool done 2026-12-14, on the simulator only:** `tools/lasers_from_recording.py`. A plane counts only when it passes its gates (90 % of its points fit, 0.5 mm, 200 points, 3 poses, direction known to 0.05 °) and a held-out check both ways; a laser not seen on the white margin is "NOT fitted", and anything doubtful makes the whole output "NOT USABLE" (exit code 1). Frames are refused when the board moved too fast or its corners are blurred. It never writes a calibration.
- **Left:** no real recording has been through it (the tool says so itself); the gates and the blur limit come from the simulator. It needs from the owner: a scan of the board with all lasers on, 60 to 90 seconds, moved slowly from near to far with several tilts, made after the lasers are glued. Then: compare with the Lasers step's planes, and decide whether the step should work this way.

### [ ] X4o. No camera work nobody uses (S)
*Owner, 2026-12-14: "when its processing we might want to turn off the window that has the camera open".*
- **Seen in the code:** the idle preview already drops from 10 to 2 pictures a second while a mesh is made and is only worked out for an open Scan page, but the capture thread reads and unpacks all 60 pictures a second while the scanner is connected.
- **What:** measure that cost on the real camera first (camera only); then no picture is unpacked that nothing uses while a job works, and the preview says it is paused. Camera code: review before the first run on the scanner.

### [ ] X4p. The cameras' drift is followed during a scan (M, after a measurement)
- **Seen:** in the 5-minute scan of 2026-12-14 the rows ran from +0.38 to +0.89 px (about 0.14 px a minute); the mesh's typical uncertainty was 0.84 mm.
- **First:** the study in `D:\OpenHandScan-work\scratch\rowdrift` (written, not yet run): the mismatch's shape over the picture, and what correcting it does to the depth. A row correction cannot see the -0.74 % in size; that needs its own answer.
- **Measured 2026-12-14 (the study ran; numbers in VALIDATION, "The cameras' row drift during a scan"):** the drift is mostly one number, a constant row offset. It was already +0.41 px on the board 16 minutes after the calibration, 0.45 to 0.62 px in the short scans, and ran from 0.31 to 0.85 px in the 5-minute scan (about 0.11 px a minute, with a step). A second term, the offset growing down the picture (+0.3 to +0.9 px per 1000 px), is in every scene scan but too noisy to follow from scan pictures. Rotations fit no better.
- **What correcting it gives (60 frames, processor path):** with the constant corrected, 2.8 % less depth noise, 1.4 % more valid depth, 13 % more laser points, and no shift of the surface. So the row drift does not explain the 0.84 mm uncertainty of that scan's mesh; that cause is still open.
- **Decision (planner):** build it later as cheap upkeep, constant only: a pool of about 400 matches from what the scan's health check already measures, at least 200 to update, each step capped at 0.3 px, applied to the right picture's map only. Not before the bigger causes. What it can never fix is the size error (-0.74 % at the check) and the 1.5 mm between laser and stereo depth: those need a calibration made at scanning temperature, or the lasers used as the reference for size, which is its own design.

### [ ] X4q. Live tracking keeps up and does not jump (L)
*Owner, 2026-12-15, after a scan with the real scanner: "we have to work on the tracking more ... it jumped. the bad calibration wouldnt make it jump. that is a performance bug."*
- **Seen and measured** (VALIDATION, "Live tracking on the owner's scan"): the live tracker handles 7.5 frames a second inside the app and 11.3 by itself; the depth step takes twice as long inside the app, the recorder suspected. Once a frame is lost half a second passes, the hand has moved 43 to 86 mm, and the re-lock starts with no translation, accepts a weak fit up to 160 mm away and fuses it at once: re-locks 58 and 94 mm from the true place.
- **X4q-1 (S), the processing thread: done 2026-12-15** (7.2 to 7.9 frames a second on the replay's first 30 s; VALIDATION "Live tracking: the recorder isolated"): laser line finding on about every third frame while scanning (the live points only feed the counter and the overlay; Make mesh works from the recording); mesh snapshots take at most a tenth of the thread and never while lost or just re-locked.
- **D2, second batch, done 2026-12-15:** a timed-out rewind is cancelled for certain or reported as still running, and no longer holds Stop; live processing comes back by itself after repeated errors, and the first frame after the pause must re-lock (`mark_lost`); the mesh worker's wait is capped (VALIDATION "A rewind that timed out is answered truthfully"). Left from the review: jobs held during a scan, the Studio lock across the other long waits, laser brightness by channel, the Pico heartbeat (needs the board), Make mesh while a recording is unfinished; the UI showing `live_processing` and `mesh_worker`.
- **D1, first batch of the technical-debt review of the live path, done 2026-12-15:** a camera thread that dies says so; exposure and gain do not hang on a stuck camera; Stop gives up on a drive that does not answer for 15 s and says what is kept; a recording torn by a power loss is trimmed to its whole frames at start-up (VALIDATION "A stuck drive, a dead camera thread and a power loss"). Left from the review: the session's rewind timeouts and the preview switched off after 25 errors, jobs held during a scan, the Studio lock across long waits, laser brightness by channel, the Pico heartbeat (needs the board); Make mesh while a recording is unfinished.
- **X4q-6 done 2026-12-16:** Make mesh keeps each frame's depth on disk for its later steps (`[process] keep_depth`, on): 185.9 to 166.9 s on a 20 s slice of the owner's scan, the result byte for byte the same (VALIDATION "Make mesh keeps each frame's depth for its later steps").
- **X4q-3, a check after a long loss: measured 2026-12-16 and NOT built.** One recording and one wrong re-lock cannot set its limits (VALIDATION "A check after a long loss"). The 90 mm twin along the intake runners stays open.
- **X4q-2, piece B done 2026-12-15:** the recording is compressed again while the app is idle, in chunks, crash-safe at every step, after two independent reads (VALIDATION "A scan's recording is compressed again"). Left: time it on a real scan; a time limit on the pause.
- **X4q-2, piece A done 2026-12-15:** scans are recorded as `.pgm` with the free-space guard (10.65 frames a second on the replay's first 30 s). Piece B (compacting when idle) is written, not connected: five review mends, then the lines in `studio.py` and `keep.py` (VALIDATION "A scan is recorded uncompressed").
- **X4q-2 (M), the recorder:** measured 2026-12-15: without it 9.5 frames a second against 7.2, and only an uncompressed write gets that back (8.9). Decision: a scan is saved uncompressed (.pgm, the same pixels) while scanning, with a free-space guard, and compacted to today's PNG when the app is idle. Before the measurement the plan read: first a replay without it, to show its share; then the cheapest change that keeps Make mesh's result the same (candidates: every second frame while Make mesh uses every second one anyway, a cheaper lossless encode, raw now and compress after Stop, the camera's own compressed pictures).
- **X4q-4a (S), the mesh snapshot: done 2026-12-15.** It held Python's lock for 144 to 165 ms every 1.5 s, stopping the tracker and the camera; it now waits for a still moment, 5 s at most. With X4q-1 and the uncompressed recording the replayed scan runs at 11.1 frames a second with no wrong re-lock (VALIDATION "The live mesh snapshot froze the app").
- **X4q-3 done 2026-12-15:** after a loss the live tracker compares starts (the last pose, and that pose carried along the last velocity), refuses a re-lock that lands in space the model has seen empty (over 12 %), judges that only for losses up to 4 s, and refuses a view too flat to hold the position. Whole-scan replays, frames more than 10 mm off: 231, 0, 0, 1 against the committed code's 184, 11, 106, 264, 9. **Open:** the twin 90 mm along the runners after a long loss (free space cannot see it; unique re-lock rejected by measurement, provisional re-lock held until more wrong cases are collected), and the same care in Make mesh's path (X4r-4). The guide's table of reasons and the live badge use different words for the older reasons (the badge shows the server's sentence): to be made one.
- **X4q-5 done 2026-12-15, as an option that is off:** `[live] depth_ahead` begins the next frame's depth while the current frame is tracked. Measured on the Radeon 680M: 12.9 to 15.4-15.9 frames a second, shown 50 ms later, tracking no better (the card is shared: ray cast and ICP slow from 5.6 / 14.1 to 12.2 / 25.7 ms). To do before it is turned on: the same replay on the NVIDIA laptop. Open from the same measurement (VALIDATION "Where the time goes by core"): Make mesh waits for the card 83 % of each frame and makes depth three to four times per run (reuse the track pass's depth; depth ahead of tracking with the same mechanism, design in the builder's notes); the first part of Straighten runs on one core (22.5 s of 59.8 s).
- **X4q-4b done 2026-12-15:** the preview mesh is extracted from a copy of the grid in a worker process kept for the scan: the scan thread is held 27 ms (median) instead of 111 to 126, stalls over 50 ms 4 instead of 38 to 40 on the owner's scan (VALIDATION "The preview mesh is made outside the app's process"). Left: the packaged exe checked, a cap on the adaptive time limit, a test of the free-memory reading. The task as planned:
- **X4q-4b (L), the snapshot outside the app's process:** a snapshot still stops everything for 155 ms when it comes. First try: copy the grid's blocks (milliseconds under the lock) and extract in a small worker process kept for the scan; rewind and fusion stay as they are. Needs the packaged exe checked (a spawned child).
- **X4q-3, the measurement (2026-12-15):** fitness cannot tell a right re-lock from a wrong one on this scan; the share of the frame that lands in space the model has seen as empty can (right at most 2.3 %, wrong at least 25 %; VALIDATION "What tells a wrong re-lock from a right one"). The rule below is rewritten for it: refuse above 12 %, compare several starts, then an accelerometer start once its bias can be known while scanning.
- **X4q-3 (M), the re-lock:** the hand's motion is carried through a loss; several starts are tried and compared instead of taking the first that passes; a weak fit far from every start is refused; a re-locked frame stays out of every model until the next frames agree. Live only at first; Make mesh after the scorecard.
- **Test of the whole:** the replay of the owner's scan again: the rate, the lost frames, and no re-lock more than a few mm from the Make mesh path at frames 57081 and 59792; the scorecard for anything that reaches Make mesh.
- **Beside it, a study (the owner the same day: "with the 1mm lasers it looks the same", "these are perfectly round and your version isnt"):** why the finished mesh is lumpy at 0.84 mm whatever the lasers and the calibration (the surface is made from the cameras' depth, the lasers only refine it; the lines disagree by up to 1 mm in the scan; one line lost three quarters of its points to the depth check), and what a surface from the lasers would give.

### [ ] X4r. Round things come out round: the mesh without dots (L)

The owner, 2026-12-15, with pictures of the mesh of their scan: "with the 1mm lasers it looks the same" and "these are perfectly round and your version isnt". The study (VALIDATION "Why the mesh of the owner's scan is lumpy") found the laser lines themselves good to 0.01 mm, and the error in where frames and laser sheets are placed: frames 0.3 to 0.8 mm from each other, one sheet 1.4 degrees off its calibration, one sheet aimed almost through the cameras, wrong re-locks inside Make mesh, and a ripple from the matcher. Every piece is judged on the scorecard (E-D1) and on the replay of this scan, and may thin or remove no thin part.

- **X4r-1 done 2026-12-15:** a laser's role comes from its calibrated plane; a sheet under 20 mm from the camera that measures it is left out of scans, counted and said in calibration and Setup (VALIDATION "A laser is judged by its calibrated plane"). One lens to turn on the owner's scanner ("horizontal"), not two: vertical_2 measures from the right camera at 81.6 mm. The sentence now says to rotate the whole laser in its holder (X4r-1b). Left: brightness by channel not by name family; a notice during a live scan. On the owner's scanner TWO lasers are rotated (the side one upright, the low one level): with one, three upright lines and one level do not fit the 2 + 2 settings; the one-at-a-time laser step already names a laser by the line it draws, whatever its lead.
- **X4r-1 found, 2026-12-15:** the sheet that measures nothing is a side laser whose line was turned level, and the low laser's line was turned upright: three leads sit on other channels than the guide's and each lens was turned to suit its channel's name (VALIDATION "The owner's four lasers"). So X4r-1 is now: a sheet's role comes from its calibrated plane, not its channel's name; laser calibration fails a sheet that cannot measure and says which way to turn the lens; such a sheet is left out of a scan with a line in the report. The owner turns two lenses and recalibrates. The build guide's lens step gets a check that does not depend on the lead (a side laser's line upright, a top or low laser's level).
- **X4r-1 (S), the sheet that measures nothing:** a laser sheet passing closer than about 40 mm to the camera that measures it is left out of the points, the crossings and the labelling, and calibration says so in plain words ("This laser's line cannot measure depth where it is aimed"). The owner checks where that laser sits.
- **X4r, the still recording against a wall (2026-12-15 night; VALIDATION "The scanner held still against a wall"):** still, a line repeats within 0.01 px and 0.0015 degrees, so the handheld per-frame tilt and offset of a line come with the motion, not the laser or the detection; dense stereo on the wall: 0.58 mm RMS a frame, 0.4 to 0.5 mm systematic (a saddle); the right picture drifts 0.15 px in 45 s as the cameras warm; and two sheets had moved since the morning (`horizontal_2` 8 to 10 mm, `vertical_2` 1.2 mm at 280 mm) with the engine silently refusing their points. **Next:** X4r-8 (S) the app says when a sheet no longer matches its calibration (per sheet: the share of points the check against the other camera refuses, live and in Make mesh's report, with the advice to redo the Lasers step); X4r-9 (S) the gyro bias from a still second of each recording; hardware advice: lock the lasers after focusing; repeat the wall check at two poses after recalibrating.
- **X4r-2 measured 2026-12-15 and NOT built:** every sheet is within 0.2 degrees and 0.45 mm at 300 mm of its calibration by four measures (the study's 1.44 degrees came from two frames of poor dense depth); fitting the sheets takes the crossings only from 0.79 to 0.72 to 0.76 mm and the held-out check refuses it. The misses are per frame and per line, not a pose and not a sheet (VALIDATION "The laser sheets are within 0.2 degrees"). Order now: X4r-3, then the per-frame line offset; a still-and-tapped recording on a stand, and a slow pass over a flat plate, when the owner has the scanner in hand. The task as planned:
- **X4r-2 (M), the sheets are mended in the scan:** the curve adjustment fits each sheet's tilt and offset along with the poses, the held-out crossings decide (today's guard), and a sheet found off is reported. Goal: crossings from 0.82 mm to under 0.3 mm on this scan.
- **X4r-3 measured 2026-12-15 and NOT built:** wrong-sheet points are 1.1 % of the level line's points (0.02 % in the fusion) and dropping them changes no crossing; the line's centre is as steady as an upright one's. Its extra miss is a tilt of the whole line in each frame (VALIDATION "The level line's points are not mislabelled"). Open on this thread: is the per-frame, per-line error the pose or the laser in its holder: a still recording and a tapped one with the owner's scanner in front of a flat surface; then X4r-4's per-frame pass or the hardware. The task as planned:
- **X4r-3 (S), a laser point must agree with what is seen:** stricter labelling for a family of sheets that can be taken for each other (the 13.7 mm tail).
- **X4r-4 (M), Make mesh's path:** no re-lock it cannot stand behind (X4q-3's rule, measured on the scorecard first), then one pass of every frame against the finished model before the last fusion (the doubled sheets, the 0.3 to 0.75 mm per frame).
- **X4r-11 done 2026-12-16 (step 1):** Refine with lasers moves the surface only where the laser lines of different moments (blocks of 3 s) confirm each other (`laser_lines.npz` beside each `laser_points.ply`): the owner's bosses no longer get worse by the step (VALIDATION "Refine with lasers moves the surface only where the laser lines agree"). **3b done 2026-12-16:** the Lasers step asks for near and far views of each laser and shows the depth error its fit leaves (VALIDATION "The Lasers step asks for near and far views of each laser"). Step 2 (a laser that misfits where lines cross) is set aside: as a removal it could throw out good lasers when the cameras' scale is 0.3 % off; as a note it cannot judge the owner's scan (about 100 crossings seen by both cameras, for four lasers) and costs 23 s. To be tried again on a scan with four lasers that measure. The lines' own shape into the mesh: measured, not built.
- **X4r-12 (study, one part left), bare metal from many pictures:** refining from many pictures, weighting the looks and other fusion settings do not help without dots; better placed frames do (mesh against the laser lines 0.285 to 0.175 mm). What is left, about 0.5 mm per pass, is neither a pose error nor one fixed stereo error. Steep views (over 60 degrees) read up to 0.3 mm too deep on the real scan; the matcher does not do that on a simulated slope (under 0.1 mm), and leaving such views out loses 28 to 43 % of the surface: not built.
- **X4r-13 done 2026-12-16 (optional), which wire lights which laser is a setting:** `[lasers] channels`, Settings > Line lasers > Wiring, for builds wired in another order. The owner's scanner calibrates and scans right without it (VALIDATION "The owner's four lasers"). With it came a light-safety fix: a brightness slider no longer lights the lasers that a step has left off.
- **X4r-14 done 2026-12-16, a long scan no longer fills the mesh model:** the owner's 192 s scan needs 172,127 blocks; the NVIDIA laptop's share (half of 8 GB) holds 131,056, so what was first seen after frame 58350 was left out. Now the blocks untouched the longest move to the computer's memory, bit for bit, and come back when the scan reaches them again. With this card's share forced to 131,056 the mesh of the whole scan is identical to the one with room for all (VALIDATION "A mesh model larger than its share of the graphics card"). Leaving out blocks that hold no surface (93 % of them) was measured and refused: every rule tried also lost some of the mesh. Not run on the laptop yet.
- **X4r-5 (S, a measurement first):** the fractions of a pixel of the graphics-card matcher; mend the sub-pixel step only if it shows the processor path's unevenness.
- **X4r-6 (M, after 1 to 4):** the laser points shape the surface where they are dense (finer than the 5 mm smoothing). Today it would make the surface worse (0.63 against 0.43 mm).
- **X4r-7 (S):** the "sigma" and "looks" shown without dots are honest for a scan without dots.
- **X4s (2026-12-16), a scan mends its own calibration:** the angle between the cameras changes while the scanner is in use, so no calibration step can be right for every scan. Before the camera is followed, the scan's laser lines correct the camera angle and the laser sheets, only when that fits clearly better on parts of the scan kept aside (`ohs.calib.selfcal`, `[process] self_calibrate`; `VALIDATION.md`, "A scan mends its own calibration"). Better on the three real scans (lines miss 1.16 -> 1.01, 1.50 -> 0.98 and 1.86 -> 0.77 mm), nothing changed on the 39 scorecard recordings. On by default since the app's real Make mesh was better with it on all three scans. Next, if wanted: follow the angle during a long scan; let the Lasers step calibrate the same way.
- **X4t (2026-12-16), the gauge knows "too close":** nearer than 150 mm the part drops out of the depth, so the gauge read the background and said "Good distance" while the tracking was being lost (owner's scan 161108). A small stereo search of its own (`ohs.server.near`, 160 x 100, 80 to 560 mm, middle of the view) now decides it a few times a second; the gauge, the tracking badge and the banner say "Too close". The limit follows the depth's real near end once the closer search is in.
- **X4u (2026-12-16), cameras mounted upside down:** `[camera] upside_down` (Settings, Cameras; off by default) shows the pictures, the 3D views and the calibration's "left", "right", "top", "back" turned by half a turn, as the person holds the scanner. Display only: recordings, calibration, poses and meshes are the same bytes. Gravity tells when a scan was held so (`ohs.server.upright`), and the app offers the switch once. Open: the 4-laser wiring names on the sliders still name the wires.
- **X4v (2026-12-17), depth nearer than 150 mm:** where a check finds the part nearer than that, the frame's depth is searched down to about 104 mm (`ohs.vision.near_depth`, `PipelineParams.near_depth` = "auto": markerless scans with the default nearest depth). It ends the slide at 60 s on the owner's scan 161108 and the 92 mm one on scan 10; a scan with nothing near is tracked and fused exactly as before (36 scorecard recordings identical). The check is a quarter-size match verified at full size; near parts with fine repeating detail (under about 4 mm) stay unseen, as before (`VALIDATION.md`, "Depth nearer than 150 mm"). The gauge's "Too close" follows the limit really reached. Open: the loss on 161108 at 80 s, where only cloth is in view.
- **X4w (2026-12-17), the motion sensor judges a re-lock:** a place found again after a loss is refused when it does not lie where the accelerometer and gyro carry the last two accepted poses (`ohs.track.accel_judge`, `PipelineParams.imu_judge` = "relocks"; limit 15 mm + 50 mm/s past 0.2 s lost; no vote past 1 s). It refuses the 92 mm wrong re-lock of the owner's scan 10 and takes the right one; the 36 scorecard recordings are identical (`VALIDATION.md`, "The motion sensor judges a re-lock"). Step 2 (judging every tracked frame, holding doubtful ones back from the surface) is not in: held frames survived a rewind. Open: slow slides, the lever arm's calibration.
- **X4x (2026-12-17), the depth pictures check Straighten:** before a straightened path is used, far-apart keyframes' depth is compared by the tracked and by the straightened path (`ohs.track.posegraph.depth_check`); when the depth fits the tracked path better the scan stays as tracked and Straighten reads Skipped with the reason (`depth_disagrees`). It refuses the bends of two simulated plates with rows of holes (16.84 and 8.83 mm RMS instead of 2.35 and 2.24) and keeps every gain tried; the scorecard is identical (`VALIDATION.md`, "The depth pictures check Straighten"). Cannot see a slide along a bare flat plate.
- **X4y (2026-12-18), lasers and motion sensor kept across a camera recalibration:** saving new cameras no longer drops them. Each is worked out again from the kept recording of its own step with the new cameras, else moved over with the frame while the laser points move under 0.3 mm, else dropped with the reason and the step to redo (`ohs.server.calib_carry`; `steps[part].carried` in the calibration file). The Scan page says before Start what a scan will lack (`calibration.missing`). On the owner's evening of 2026-12-17 three of four lasers come out within 0.17 to 0.27 mm (median) of their own redo (`VALIDATION.md`, "Lasers and motion sensor kept across a camera recalibration"). Open: the command line's `ohs calibrate stereo`; the motion sensor step's repeatability (about 1.5 deg between two recordings).
- **X4z (2026-12-18), the camera step says while capturing what the grade will say:** the capture screen shows the grade's own rows as a live checklist ("What a good result needs"), refitted in a background thread after every view; every row green means the result is graded good or better, and rows still being worked out never count as green. Coverage and hints treat the right picture like the left, tilt is asked for after 4 views and, on a first calibration, measured only once the first fit gives the lens (`ohs.server.calib_guide`, `calib_results.stereo_checks`; `VALIDATION.md`, "The camera step says while capturing what the grade will say"). Open: a live sharpness check of left against right; a trial on the real scanner.
- **X4aa (2026-12-18), a height mismatch Make mesh can correct is "usable", and the words follow the carry-over:** the Check step no longer fails on a left/right height mismatch of 0.3 to under 0.6 px alone when a horizontal laser is calibrated and `self_calibrate` is on; the status is Check recommended at most and follows the setting as it is now; a scan that corrected itself reads the same way; "then the lasers and the motion sensor" is gone from every message (`ohs.calib.health`, `ohs.server.calib_results`; `VALIDATION.md`, "A small height mismatch that Make mesh can correct is not a failure"). Open: `ohs/calib/drift.py` still names "a knock or a temperature change" for a start-up drift over 0.6 px.
- **X4ab (2026-12-18), carried-over notes are information:** on a camera result, a note that needs nothing done (lasers or motion sensor worked out again, or moved over) shows as information without a button; a note that asks for a step again, or says a part may be off, stays a warning with its button (`ui/src/lib/calibNotes.ts`, tested over every sentence `calib_carry` can make).
- **X4ac (2026-12-18), a re-lock nothing confirmed must hold for a second:** in Make mesh, a place found again after a tracking loss that the motion-sensor judge did not confirm keeps its frames and laser points out of the mesh until tracking has gone on for 1 s without a break; lost again first, they are left out, counted and said in a warning (`PipelineParams.relock_probation`, on in Make mesh for tracked markerless scans, off live). An agreeing re-lock right after a held run vouches for it only within 3 mm. Found on the owner's piston scan, whose last 16 frames were 2.8 to 32 mm off; on five whole real scans the result is the one before minus 16 and 9 misplaced frames on two of them (VALIDATION "A re-lock nothing confirmed must hold for a second before Make mesh uses it"). The pose "carry" across a loss, tried first, was left out: it misplaced 41 frames on the same scan. Owed: the graphics-card test path on the development PC and the scorecard scenes with the rule on.

### [x] X5. A stress check, and lighter parts for 3D printing (L)
*Asked for 2026-12-12, after a look at IMPLICIT (implicit.build: "lighter parts with lattices", in the browser).
Ideas only: nothing of it is used.*
- **Why:** a scanned part is often reprinted, in plastic or in metal. Before printing one wants to know where it is
  stressed under its load and whether it holds, and then to print it lighter: a solid skin, a lattice inside, and
  solid metal kept where the stress is.
- **Off unless asked for:** a switch in Settings ("Stress check and lighter parts", `[process] stress_check = false`). With it
  off, nothing of this shows and nothing changes. With it on, the scan's mesh is never changed: the stress is a
  colour map over it, and the lighter part is a new STL file beside it.
- **What, engine (X5a):** `ohs/fea/`, numpy and scipy only, no new dependency.
  - The closed mesh is cut into cubes (voxels) at a pitch chosen from the part's size and a ceiling on their number.
  - Linear-elastic finite elements on those cubes (eight-node bricks), solved without a global matrix (conjugate
    gradient, the diagonal as preconditioner).
  - Where the part is held and where it is pushed: a picked point grows to the face it lies on (normals within a
    limit, connected), as in CAD. A force in newtons with a direction, spread over its face.
  - A table of materials: typical values for printed PLA, PETG, ABS and nylon 12 and for printed AlSi10Mg, 316L and
    Ti-6Al-4V (stiffness, Poisson's ratio, yield strength, density). Every value can be changed.
  - The answer: von Mises stress and displacement per mesh vertex, the safety factor (yield over stress), the
    largest stress and where, the mass.
  - Lighter: a solid skin of a given thickness, a gyroid lattice of a given cell and wall inside it, and solid where
    the safety factor would fall under the target. Checked again with the lattice's own stiffness and strength
    (an estimate from published lattice scaling laws, said as such). The answer: mass before and after, the
    lowest safety factor, the lattice's walls, and closed cavities counted (a powder-bed print keeps its powder
    inside them: said).
- **Rules:** the stress is an estimate and the answer says so: linear elastic, small deflections, the cube pitch
  as resolution, printed plastic weaker across its layers. The app warns, it does not block. A mesh that is not
  closed is refused in words with the step that closes it. Work ceilings that refuse in words.
- **Test first:** a cantilever beam held at one end and pushed at the other: its tip deflection and its root
  stress to beam theory within 10 % (a coarse grid's known stiffness); a bar pulled along its length: stress F/A
  and stretch FL/EA within 2 %; a force twice as large gives twice the stress; a part not held is refused; a
  lattice of a given wall and cell gives that relative density within 10 %; the lighter part's mesh is closed, its
  outside is the original's, and its mass is what the answer says within 3 %.
- **In the app (X5b):** server routes as jobs with progress and Cancel; in the viewer, a panel "Stress check"
  (material, held faces, pushed faces with force and direction, Run) and a "Stress" colour map with its legend;
  "Make it lighter" (skin, cell, wall, target safety factor) and the STL download; the guide's page.
- **Done (2026-12-12 and 13):** X5a, X5b and the app, all behind `[process] stress_check` (off).
  - Engine `ohs/fea` (16 tests): a cantilever's tip within -0.7 % / +3.6 % of beam theory and its surface stress
    within 2 to 4 %, a pulled bar within 2 %; the lattice's wall within 0.1 %; an 80 x 40 x 20 mm PLA block 29.8 %
    lighter with a lowest safety factor of 4.3 in the lattice, its mesh closed (`VALIDATION.md`).
  - Server `ohs/server/stress.py` (6 tests through the manager), routes in `APP_API.md`; the app's tool, map, legend
    and "Make it lighter", with the demo answering every route; the guide's page `docs/guide/stress-check.md`.
  - **Left:** not tried with the real engine in the app, nor on a real (closed) scan; no drain holes, no graded
    lattice, no layer direction (a warning instead); the check is kept in memory only; no hotkey.

## What this plan leaves out

- Anything the roadmap marks as waiting for the real scanner, apart from the tasks marked
  **(hw)** above, which only say what will be measured then.
- A public plugin API, phase shift, Gray code and photogrammetry (roadmap, sections 4 and 5).
- A merged model more accurate than its best scan (M4): that waits on each scan's own surface
  error, not on these features.
