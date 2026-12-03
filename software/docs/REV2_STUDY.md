# Rev2 study: what the professional scanners do, and what a hobbyist can build

Written 2026-11-28 at the owner's question ("if we wanted to get better results (rev2) would we want to explore
how they do it? or should we look at the 10K plus scanners?"). Research only: no code, design or setting was
changed for it, and nothing in it has been built or measured.
Every fact carries a source tag ([R1] and so on, or the S-numbers of `software/docs/SCANNER_COMPARISON.md`)
and a mark of how it was obtained: **read** (on the page or in the document's text), **saw** (in a picture),
**search** (in a search engine's summary of the page, the page itself not opened), or **inferred** (my own
reasoning or arithmetic, shown). Prices are approximate, in US dollars unless stated, as seen on 2026-11-28
or on the date given. Patents are cited for what they teach; nothing here says whether any of them is in
force or what it permits. Anyone building on a patented method should check that for themselves.

---

## Summary

**Should rev2 learn from the $10,000+ scanners? Yes, but the first lesson is cheaper than new optics.**

The claim made to you holds in its main lines and needs three corrections.

- **Holds: the layout.** The patents behind the first self-positioning handheld scanner put two cameras about
  170 to 200 mm apart with the laser pattern projected from between or beside them, and LEDs around the lenses
  lighting retro-reflective targets [R1][R2][R3][R4] (read). The current professional scanners use 22 to 81
  blue laser lines at laser Class 2 or 2M [R9][R10][R13][R14][R15] (read).
- **Holds: targets, calibration and proof.** Every professional laser scanner's figure read here comes with
  targets or a photogrammetry step, and is tested to VDI/VDE 2634 Part 3 or ISO 10360 in an ISO 17025 laboratory
  [R9][R10][R13][R14] (read). The length term (the "b" in a + b·L) falls when scale bars or photogrammetry are
  added: Creaform 0.040 to 0.015 mm/m with scale bars, Scantech 0.035 to 0.012 mm/m with a photogrammetry
  unit [R9][R13] (read; makers' claims).
- **Correction 1: targets do not separate professional from consumer.** Consumer blue-laser scanners need
  targets too: Creality says its blue laser mode must use markers [R18] (read). The one independent test of
  low-cost scanners still found a target-tracked Revopoint MetroX 0.40 mm off on a flat plate, and its authors
  blamed scale calibration [S20] (read, in the comparison document). What separates the tiers in the sources
  is the **scale**: a calibrated length in the calibration and in the target map, and a test against a
  calibrated artefact.
- **Correction 2: "a stiff frame" is a maker's claim, not a documented method.** No professional maker read
  here publishes its frame material or warm-up rule; one claims a moulded carbon frame [R43] (search). The
  arithmetic is still clear (section C): a 150 mm bar of printed ASA that warms 10 K changes the scanner's
  scale by about 0.1 %, twice the 0.05 % length you need; carbon fibre changes it by about 0.0002 %.
- **Correction 3: blue lines are not the whole story.** Scantech adds infrared lines for large areas [R14]
  (read), and markerless professional scanners exist but are sold at 0.1 mm, not 0.02 mm [S24].

**What this means for OpenHandScan.** Of the four weak results, the two that tracking causes (thin walls read
0.5 to 1.3 mm thick because the two sides are placed 0.3 to 1.0 mm apart; a 1.3 m panel 0.12 to 0.5 % wrong
in length) are exactly what targets fix in the professional scanners. The simulator already showed it in
part: AprilTags 300 mm apart cut the panel's length error to 0.018 to 0.048 % (`VALIDATION.md`, "Tags as
anchors on a large part"). AprilTags failed on thin walls because only 2 or 3 were in view and their corners
scatter 0.28 to 0.37 mm (`VALIDATION.md`, "Thin walls in Markers mode"). Small round retro-reflective dots,
lit by LEDs around each lens, are what the professional scanners use instead; by the arithmetic in section A
a frame seeing eight of them should be placed to about 0.03 to 0.05 mm even with rev1's 60 mm cameras
(inferred, not measured). The holes over open space and the merge are not mainly hardware problems; the
image-edge hole reading (ENGINE_PLAN X15) already reads Ø25 holes within 0.06 mm in simulation.

**Recommended first step:** build rev1 as designed and measure it with a home verification kit (ball bar,
flat plate, stepped block, drilled plate, long bar; about $150 to $300, option D below), including a check of
the calibration's absolute scale against a measured length. In parallel, at no cost, run the simulator with a
150 mm baseline (it already accepts the baseline and the laser layout as settings) to price option B before
buying anything. The first hardware change after that is option A: retro-reflective dots and LED rings on
rev1, about $20 to $50 in parts.

---

## The direction chosen (owner, 2026-11-28)

Asked whether a rev2 should reuse rev1's camera board twice (two narrow pairs at the ends of the head), the
owner answered: "No ultimately, we want the best accuracy so we should march toward that". So rev2 is judged
by accuracy, not by how much of rev1 it reuses or how little it costs. The owner then put the goal in one
sentence: "The most accurate scanner that someone could make at their house." That sets two limits at once:
accuracy decides between designs, and everything in it must be buyable, printable and adjustable by a maker
at home, with the proof run at home too. What follows from the study:

1. **Every step is proven by measurement.** The verification kit (option D) and a tool that turns its scans
   into the standards' numbers come first, on rev1, because without them no later step can be shown to help.
   The tool is built (2026-11-28: `tools/verify_scan.py`, how to use it in `VERIFY.md`); the kit is not bought
   and nothing is measured.
2. **A traceable scale.** The calibration board measured, then scale bars seen by the scanner itself.
3. **Positioning by targets** (option A's dots and LED rings, a solved target map), as every accurate laser
   scanner read here does. Stickers on or around the part are therefore part of the accurate mode (read
   from the owner's answer; not said in so many words).
4. **A wide, stiff, triggered camera pair** (option B, on carbon), with the best global-shutter sensors that
   can be had, not rev1's board. More than two cameras only if they are triggered together and the
   measurements show blind spots that two leave.
5. **The surface from laser lines** (option C) last, under whatever laser policy the owner sets.

Not on this path: two of rev1's boards as two unsynchronised narrow pairs, and staying on one 60 mm board.
Nothing in this list is built or measured.

## A. Positioning

### A1. How the professional scanners hold their position

| Scanner | How it holds its place | Length term without / with extra help | Source |
|---|---|---|---|
| Creaform HandySCAN BLACK Elite, EVO series | Retro-reflective targets on or around the part; the scanner builds the target map as it goes ("integrated photogrammetry" in the maker's words); optional MaxSHOT photogrammetry camera and Accu+ scale bars | EVO 0.040 mm/m; EVO Plus and Elite 0.015 mm/m with the scale bars; with MaxSHOT 0.025 or 0.015 mm/m | [R9][R10][R11][R20] read |
| Scantech SIMSCAN-E | Positioning method not stated on the maker's page; optional MSCAN-L15 photogrammetry | 0.035 to 0.012 mm/m | [R13] read |
| Scantech KSCAN-Magic | Built-in infrared photogrammetry, area 3,760 × 3,150 mm; a 1 m reference bar | 0.030; 0.020 with the bar; 0.012 with MSCAN-L15 | [R14] read |
| Shining 3D FreeScan (laser mode) | Markers, at least 4 in view, 20 to 100 mm apart; "video photogrammetry" on the UE Pro2 said to remove the need for coded markers | 0.03, or 0.015 mm/m in the photogrammetry mode (reseller figure) | [R16][R17] read; [R19] search |
| ZEISS T-SCAN hawk 2 | Reference points; "satellite mode" for parts of several metres without built-in photogrammetry or coded markers; ships with three calibrated carbon length standards | 0.015 mm/m | [R15] read |
| Artec Point | Not target-free | 0.035 mm/m | [S25] read earlier |

What the makers say about doing without targets: Creaform writes that targets cannot yet be dropped [S22];
Artec's Neo uses them only where tolerances matter [S62]; Creality requires them in blue laser mode [R18]
(all read). ZEISS's and Shining 3D's newest modes drop *coded* targets, not targets [R15] (read), [R19]
(search).

### A2. The targets themselves

- **What they are.** A round retro-reflective dot (glass beads on film, of the road-sign kind) inside a black
  ring. Lit from beside the lens, it sends the light back toward the source, so it appears as a bright, sharp
  ellipse on a dark ground at very short exposure [R2] (read). 3M Scotchlite 7610 is named by one photogrammetry
  paper as the usual film (search summary of an ISPRS 2011 paper, not opened).
- **Sizes.** 3 mm and 6 mm inner diameter for handheld scanners: Creaform's dealer sells 3 mm for the BLACK
  series and 6 mm for the others (search); Shining 3D: 3 mm is the smallest read in laser mode, 6 mm in
  infrared mode [R16] (search summary of the same help pages); Creality mixes both [R18] (read). At rev1's
  focal length (720 px at 1280 px width, `ohs/sim/nominal.py`) and 250 mm, a 6 mm dot is 6 × 720 / 250 = 17 px
  across and a 3 mm dot 8.6 px (inferred).
- **Spacing and number in view.** Creality: every pair of neighbouring frames must share at least four
  targets; 60 to 100 mm apart for the Raptor's crossed lines, 20 to 50 mm for its parallel fine lines, 80 to
  150 mm for the Sermoon S1 [R18] (read). Shining 3D: at least 4 (laser mode) or 3 (tracker mode) in view, 20
  to 100 mm apart in laser mode, about 0.5 m with its optical tracker [R16][R17] (read). The Creaform patent
  needs at least three targets in common for a frame to be used [R1] (read). A university lab's Creaform
  procedure says roughly a hand's width apart (search).
- **How to place them.** Random, never in lines, triangles or circles (a regular pattern matches itself in
  several ways); not on sharp curves, edges, holes or engraving; after any scanning spray, never before; on a
  rigid support, not a mat or fabric that can move [R16][R18] (read). Over- or under-exposure stops them being
  found [R18] (read).
- **Coded against uncoded.** Coded targets carry a ring pattern that names them; photogrammetry uses them to
  join images taken from far apart. The handheld scanner itself uses plain dots and tells them apart by the
  pattern of distances to their neighbours [R1][R3] (read).

### A3. The lights around the lenses

- The patents put two sets of LEDs around the cameras, "as close as possible" to the optical axes, at the same
  wavelength as the laser, with interference filters in front of the lenses passing only that wavelength
  [R1][R2] (read). Revopoint's MetroX has a ring of six blue LEDs around each camera [S78] (read and saw,
  2026-11-28).
- Why close: retro-reflective film is specified at observation angles of 0.2° to 1° between the light and the
  viewer (ASTM E810 test points named in a 3M patent, search), and returns most at the smallest angle. At
  250 mm, 1° is 250 × tan(1°) = 4.4 mm off the lens axis (inferred). An LED ring around rev1's 14 mm lens
  holder puts the LEDs about 9 to 10 mm off axis, about 2.1° at 250 mm (inferred): the dots will still light
  up, more weakly. This is the first thing to test on rev1 (option A).

### A4. Building and solving the target map

- **While scanning** (the self-positioning patent, priority 2005-03-11, US 7,912,673, granted 2011-03-22
  [R1], read): in each frame the dots are found in both cameras, triangulated with the epipolar constraint,
  matched against the map so far by the consistency of their mutual distances, and the frame's pose is solved
  by least squares (dual quaternions or Levenberg-Marquardt on the reprojection error). New dots are added to
  the map and re-seen dots averaged. The laser points of that frame are carried into the part's frame with the
  same pose. The map "can easily reach several hundreds" of targets. Hébert's 2001 paper describes the
  principle: two synchronised cameras and a light pattern projector [R6] (search: abstract and record only).
- **With a separate photogrammetry camera** (US 8,082,120, priority 2005-03-11, granted 2011-12-20 [R3],
  read): the patent states the problem itself: on large objects positioning errors accumulate. Its answer is a
  high-resolution camera used from about 1.75 m that photographs all the targets, coded ones identified
  individually and plain ones by their layout, and a bundle adjustment (one least-squares solve of all camera
  poses and all target positions together) gives the target map in one piece. The handheld scanner then
  positions itself against that fixed map instead of chaining frame to frame.
- **Scale bars.** A bundle adjustment fixes shape, not size; a bar of known length in the photographs sets the
  size. Creaform's MaxSHOT is tested to VDI/VDE 2634 Part 1 on 35 lengths of traceable artefacts and claims
  0.025 mm/m (0.015 mm/m Elite), and states that the combined system can never be better than the scanner's own
  figure [R11] (read). ZEISS ships three calibrated carbon length standards [R15]; Scantech quotes a 1 m
  reference bar [R14] (read).

### A5. What "volumetric accuracy a + b × L" means, and where b comes from

- In the makers' footnotes, the single "accuracy" figure is the **probing error (size)** on a sphere; the
  "volumetric accuracy" is the **sphere spacing error**, the error of a measured distance between two sphere
  centres, both evaluated to VDI/VDE 2634 Part 3 [R13][R14] (read). So a = what the scanner gets wrong on a
  small feature; b = how the error grows with the distance across the part.
- Where b comes from, by the sources: it falls when a calibrated length is added (scale bars, a reference bar,
  photogrammetry) [R9][R11][R13][R14] (read), and the patent names error accumulation over a large part as the
  cause [R3] (read). Two mechanisms follow (inferred): (1) **scale**: any error in the scanner's own scale
  (baseline, calibration board, temperature) makes every length wrong by the same fraction, a pure b term;
  (2) **drift**: a target map built frame by frame accumulates small pose errors, growing with the path.
- An independent measurement supports the makers' magnitude on a small volume: a HandySCAN BLACK Elite measured
  46,440 sphere-centre distances on a 216-sphere lattice with a mean absolute error of 0.009 mm, best at the
  maker's 300 mm stand-off, with the error growing quadratically away from it [R7] (read).

### A6. What rev1's software already has, and what the dots change

- `ohs/track/markers.py`: an AprilTag map triangulated in stereo, poses by Kabsch and reprojection, map refined by
  alternating least squares. `ohs/track/tag_anchors.py`: tags as anchors in Straighten, a joint solve of keyframe
  poses and tag poses with a never-worse check. `ohs/align/pairwise.py` and X19: a tag-held pose between scans.
- The measured weak point is the tag itself: corner scatter 0.39 px across the image (`VALIDATION.md`, X8 step
  2) and 2 to 3 tags in view (X17).
- What dots would give, by arithmetic (inferred; assumed centroid precision 0.05 px, which is the "better than
  1/20 pixel" a vision-metrology review gives for ellipse methods [R41], search):
  - one dot's position across the view: z · σ / f = 250 × 0.05 / 720 = 0.017 mm;
  - along the view, from stereo: z² · √2 · σ / (f · B) = 62,500 × 0.071 / (720 × 60) = 0.10 mm at rev1's 60 mm;
    0.041 mm at 150 mm;
  - a frame seeing 8 dots spread across the view: about 0.10 / √8 = 0.036 mm (60 mm) or 0.015 mm (150 mm) in
    depth. That is ten times smaller than the 0.3 to 1.0 mm that tracking now puts between a wall's two sides.
  These numbers ignore bias (X17 saw the tags' pose biased inward, not only scattered) and the dots all lying
  on the table's plane; both are reasons to measure before believing them.

---

## B. Optics

### B1. Camera spacing, resolution and lenses

- Patents: baseline "typically around 200 mm" for sub-millimetre accuracy at 300 to 400 mm [R1][R2]; 190 mm
  [R3]; an example of 170 mm, 5.7 mm lenses and about 30° between the optical axes, with the projector between
  the cameras [R4] (all read). Revopoint MetroX: about 150 mm, scaled from a picture [S78] (saw, estimate).
  No maker read here states its cameras' resolution.
- **Depth step against spacing** (inferred): stereo depth error δz = z² · δd / (f · B), with z the distance, δd
  the matching error in pixels, f the focal length in pixels, B the baseline. At z = 250 mm, δd = 0.1 px:

  | Cameras | f (px) | B (mm) | δz (mm) |
  |---|---|---|---|
  | rev1 (OV9281, 1280 px) | 720 | 60 | 62,500 × 0.1 / 43,200 = 0.145 |
  | same cameras, 150 mm apart | 720 | 150 | 0.058 |
  | 1600 px sensor (OV2311), same field, 150 mm | 900 | 150 | 0.046 |

  With rev1's 83° lens the two views still overlap over 444 − 150 = 294 mm of the 444 mm wide field at 250 mm
  (inferred, from the field width 1280 / 720 × 250), so 150 mm needs no toe-in.
  **Measured in the simulator since (2026-12-03, `VALIDATION.md`, "Task 4b (h)"):** that holds for the middle
  of the view only. At 150 mm the stereo matcher loses near, sloped and edge-of-view surfaces (on a bracket
  its cover of the visible surface falls from 91 to 49 %), and scanning without targets loses its hold:
  with true depth the tracker holds 0.2 to 0.3 mm at 150 mm, with the matcher's depth it jumps by
  millimetres or is lost. Positioning on targets is not touched by this. A wide pair therefore needs
  matcher work, toe-in, or targets; which, is open.
- The cost of a wide baseline (inferred): inside a hole or close beside a standing wall, fewer points are seen
  by both cameras. The professional answer is a separate single-line mode for deep holes [R13][R14][R15]
  (read).

### B2. Shutter, exposure and synchronisation

- All are global-shutter monochrome cameras in the sources that say. The cameras must expose together, or
  within a window where the scanner has not moved [R4]; a microcontroller fires the cameras and the selected
  laser together at a set rate [R5] (both read).
- The HandySCAN in the Polytechnique test was usable between 0.15 and 0.5 ms exposure, and the best exposure
  depended on distance [R7] (read). At 100 mm/s hand speed, 0.2 ms smears the image by 0.02 mm at the part
  (inferred).
- A narrow filter at the laser and LED wavelength removes room light [R1][R2][R4][R5] (read). Rev1 has none,
  because its red dot projector and red lasers share the camera; a rev2 with blue lasers must pass both
  colours or take them in separate frames (inferred; rev1's firmware already alternates frames, `VALIDATION.md`,
  "Dot frames and laser frames in turn").

### B3. Why blue

- Scantech's patent says it plainly: red laser light shows more speckle (a grainy pattern from the surface's
  roughness that shifts the line's apparent centre), blue shows less and draws sharper lines; blue's drawback
  is eye hazard [R5] (read; a patent's background, not a test). Machine-vision makers' articles say the same
  (search, not opened). No independent comparison of 450 against 650 nm on triangulation accuracy was found.
- The physics (Dorsch, Häusler and Herrmann, Applied Optics 1994 [R27]; formula as quoted by later papers,
  original not read): speckle limits a laser triangulation point to δz ≈ C · λ / (2π · sin u · sin θ), with C
  the speckle contrast (1 for a laser), λ the wavelength, u the half-angle of the lens's opening seen from the
  part, θ the triangulation angle. For rev1 (inferred; the lens's f-number is not known, f/2 assumed: f = 720
  × 3 µm = 2.16 mm, opening 1.08 mm, sin u = 0.54 / 250 = 0.0022; θ = atan(122 / 250) = 26° to the farther
  camera, which `ohs/vision/laser.py` uses):
  - red 650 nm: 0.00065 / (6.283 × 0.0022 × 0.44) ≈ 0.11 mm per point;
  - blue 450 nm: ≈ 0.076 mm per point (the ratio is just 450 / 650 = 0.69);
  - a lens opened to f/1.4 cuts both by about 0.7.
  The simulator has no speckle, so this is an error the simulated results do not contain. Averaging along the
  line and over frames reduces it; only the real scanner can say by how much.
- Penetration: blue scattering less inside paint and plastic is stated in the project's own research plan
  (comparison document, section 5), not re-sourced here.

### B4. How many lines, and how they are made

- Creaform: 22 + 1, 30 + 1 or 46 + 1 blue lines [R9][R10]; Scantech: 63 crossed + 17 parallel + 1 [R13], 17
  crosses + 7 parallel + 11 infrared + 1 [R14]; ZEISS: several crosses + 1 single line [R15] (all read).
- Made by: a line generator (a cylindrical or Powell lens, or a diffractive element after a lens) per laser,
  or a diffractive element that copies one line into many parallel lines; two such elements turned 90° make a
  cross (patents found by search, not opened). A diffractive pattern is designed for one wavelength and distorts
  at large angles if the laser differs (a maker of such elements, search).

### B5. Telling lines apart and matching them between the cameras

- One line is easy: each epipolar line (the line in the second image where a point of the first can appear)
  crosses it once. Many lines are not [R4] (read).
- Creaform's method (US 10,271,039, priority 2014-02-05, granted 2019-04-23 [R4], read): cut each image's
  lines into blobs; for each epipolar plane, try every triple (a blob in camera 1, a blob in camera 2, one of
  the calibrated laser planes); score each triple by how closely the three rays meet; keep the triple that
  scores best over many epipolar planes and reject ambiguous ones. The laser plane is the third constraint.
  The same idea appears in academic work: the projector as a virtual third camera (KAIST, 2004 [R45], search)
  and binocular epipolar matching checked against the light-plane equation (Scientific Reports, 2024 [R44],
  search).
- Rev1 tells its two lines apart by their direction in the image (`ohs/vision/laser.py`) and checks each point
  against the right camera (`stereo_check`), which is the same third constraint for two planes.

### B6. Finding the line's centre to a fraction of a pixel

- Steger's line detector (1998 dissertation [R28], search) is the common reference; it reports better than a
  tenth of a pixel on real images. Rev1 uses a ridge filter and the half-level midpoint of the raw profile
  (`ohs/vision/laser.py`), which is unbiased for symmetric profiles.

### B7. Laser classes

- Class 2: visible, safe for accidental exposure because the eye blinks or turns away; 2M: the same but not
  with magnifiers or binoculars; 3R: up to five times the Class 2 limit, at most 5 mW visible [R25] (read). So
  the Class 2 limit for a visible continuous laser is 1 mW (inferred from those two statements). Every
  professional scanner read here is Class 2 or 2M, under IEC 60825-1 [R9][R10][R13][R15] (read). Rev1's red
  lines are 5 mW modules, Class 3R by that rule (comparison document; inferred).
- In the US, laser products sold or imported must comply with 21 CFR 1040.10 and may use IEC 60825-1 Ed. 3 under
  the FDA's Laser Notice 56 [R26] (search). How this applies to an open design that others build themselves was
  not found; ask before publishing a blue-laser design (section E4).

---

## C. Frame, temperature and calibration

### C1. Materials

| Material | Expansion (×10⁻⁶ per K) | Stiffness (GPa) | Source |
|---|---|---|---|
| Printed ASA | about 95 (moulded grades 80 to 110) | about 2.0 across layers | [R38] search; [R37] search |
| Aluminium | 23 | about 69 (handbook; not re-sourced) | [R36] read |
| Steel | 10.8 to 12.5 | | [R36] read |
| Float glass (plate) | 9.0 | | [R36] read |
| Granite | 7.9 to 8.4 | | [R36] read |
| Pultruded carbon tube | −0.2 | 127 to 134 | [R35] read |

What it means (all inferred, with the formula ΔL = L · α · ΔT):

- **Scale.** A uniform expansion of the bar that holds the cameras changes the scanner's scale by α · ΔT. For
  ΔT = 10 K: ASA 950 ppm (0.095 %), aluminium 230 ppm (0.023 %), carbon 2 ppm. Your target for long parts is
  0.05 %. A uniform change can be corrected from a temperature reading; an uneven one (a warm camera at one end)
  bends the bar and cannot be corrected so simply.
- **Laser position on rev1.** The vertical laser sits on an ASA arm 92 mm from the camera centre. 10 K moves it
  92 × 95 × 10⁻⁶ × 10 = 0.087 mm; with the farther camera 122 mm away the depth at 250 mm moves by about
  250 × 0.087 / 122 = 0.18 mm. A tilt of the laser plane by 0.01° moves the depth by z² · δα / b = 62,500 ×
  0.000175 / 122 = 0.09 mm.
- **Sag.** An unbraced 10 × 10 mm ASA arm, 92 mm long, holding a 10 g laser module tilts at its end by
  F · L² / (2 · E · I) = 0.098 × 8,464 / (2 × 1,970 × 833) = 0.00025 rad = 0.015°; turning the scanner upside
  down doubles the change to 0.03°, about 0.26 mm of depth. Rev1 has a brace that this ignores, so the real
  figure should be smaller; it is a reason to check, not a finding. The same load on a 20/18 mm carbon tube,
  75 mm out, tilts it 0.0001°.
- Rev1's two cameras sit on one circuit board, so its stereo baseline is set by the board, not the ASA. A rev2
  with two separate cameras makes the bar the baseline, and then the bar's material matters directly.

### C2. Warm-up and temperature compensation

- No professional maker read here states a warm-up time or how it compensates temperature. Operating ranges are
  given: 5 to 40 °C (Creaform) [R9], −10 to 40 °C (Scantech) [R13] (read). Creality claims "AI" temperature
  compensation on its Sermoon models, and Scantech claims a moulded carbon frame on its NimbleTrack that keeps
  one calibration valid for long [R43] (search; marketing, not tests). The one consumer field
  check read failed twice in a heatwave before a recalibration [S56] (read earlier). A closed car reaches 70 to
  80 °C (README), far outside every professional range.

### C3. Factory and user calibration

- Creaform: a serialised calibration plate made for that one scanner, 14 positions guided by the software,
  recommended at every use, plus a yearly factory calibration; pressure and temperature changes are named as the
  reason [R12] (read). ZEISS: a one-shot calibration ("Hyperscale") and calibrated carbon length standards for
  the user's own check [R15] (read). Each Creaform scanner ships with its own test certificate [R10] (read).
- **What rev1 does differently, and the gap it shows.** Rev1 calibrates on a ChArUco page printed at home and
  glued to picture-frame glass. The page has a 100 mm scale bar to check with calipers, and the calibration
  report's "scale error" compares the cameras' board size with the *printed* size and accepts ±0.5 %
  (`ohs/server/calib_results.py`, `ohs/app/cli.py`). That check cannot see a printer that scaled the page:
  the board's real square size sets the scanner's scale, so a 0.1 % printer error is a 0.1 % length error on
  every part (inferred). Calipers read to about ±0.02 to 0.03 mm (comparison document's parts list), which on
  a 100 mm bar is ±0.03 %, on a 200 mm board edge ±0.015 % (inferred). The professional plate is measured by
  its maker; a hobbyist's must be measured over its longest length, and the measured square size entered
  (`[calib] square_mm` already exists, `ohs/app/config.py`).
- **When it drifts.** Rev1 already has the signs, measured in the simulator: the row error between the cameras,
  each laser line against the finished mesh, the gyro against tracking (`ohs/calib/health.py`,
  `ohs/calib/drift.py`). What none of them sees is a pure scale change: the row error does not see the baseline
  at all (`ohs/calib/health.py`, read). Only a known length can.

---

## D. Proof: what the standards require

| Document | What it is | What is measured | Artefacts |
|---|---|---|---|
| VDI/VDE 2634 Part 3 (Dec 2008) | German guideline for optical systems that join several views; the only one written for handheld scanners [R21][R7] (read) | probing error, sphere spacing error, length measurement error; re-verification at intervals [R21] (read contents) | low-cost artefacts measured like ordinary parts [R21]; in practice a ball bar (two spheres on a bar) and a flat plate in several positions [R7]; a dumbbell of two 75.6 mm spheres 199.5 mm apart in one study [R8] (read) |
| ISO 10360-13:2021 | International acceptance test for optical 3D measuring systems [R22] (read preview) | probing form dispersion error PForm.Sph (spread of points about a fitted sphere), probing size error PSize.Sph, distortion error DCC (a sphere-centre distance inside one view), flat-form distortion error DForm.Pla (thickness of the band holding 95 % or all points on a test flat), volumetric length error EVol and bidirectional length error EBi over joined views [R22] (read) | spheres, a test flat, calibrated test lengths, typically sphere centre-to-centre (Annex B) [R22] (read) |
| ISO 10360-8:2013 | The same for coordinate measuring machines with optical distance sensors [R23] (search) | length measurement error, probing errors [R23] (search) | |
| ISO/IEC 17025:2017 | Not a test of the scanner: the rules for a laboratory's competence, traceability and uncertainty statements [R24] (search) | | |

How the two papers read here did it:
- Kalinowski, Hindmarch and Luhmann (ISPRS 2022 [R8], read): a CMM-calibrated textured dumbbell in three
  positions inside a 450 × 300 × 250 mm frame, three scans each, room at 20 °C, spheres fitted with a free
  radius after dropping at most 3 % outliers. Sphere spacing error 0.03 mm for a Creaform GO!SCAN and an Artec
  Eva, 0.3 mm for an Artec Spider. Their rule: the reference must be 5 to 10 times more accurate than the
  scanner.
- Bonin, Khameneifar and Mayer (Sensors 2021 [R7], read): 54 precision balls on a plate at four heights,
  measured on a CMM; size, form and centre distances without any registration to the reference.

### D1. Which of these an open project can run at home

| Test (standard name) | Home artefact | Reference measurement | Approximate cost (2026-11-28, not checked on listings) | Buy |
|---|---|---|---|---|
| Probing form and size (PForm.Sph, PSize.Sph) | A 25.4 mm grade 25 steel or ceramic ball, matt coated | Grade 25 means 0.6 µm (0.000025 in) sphericity [R40] (search); the coat's thickness must be measured with calipers before and after (±0.02 mm) | $5 to $20 for a few balls | [Amazon search](https://www.amazon.com/s?k=1+inch+grade+25+chrome+steel+ball) |
| Sphere spacing (SD, DCC) | Two such balls glued to a carbon tube, 200 to 300 mm apart | Calipers over the outsides minus the two diameters: about ±0.03 mm | $20 to $40 | [Amazon search](https://www.amazon.com/s?k=pultruded+carbon+fiber+tube+20mm) |
| Flatness (DForm.Pla) | A float-glass sheet or a small granite surface plate, matt coated or with paper laminated | Granite plates are sold by flatness grade; float glass is flat enough for a 0.1 mm check, not certified | $15 (glass) to $60 to $120 (granite) | [Amazon search](https://www.amazon.com/s?k=granite+surface+plate+12+x+18) |
| Steps and edges (Kersten's staircase [S20]) | Gauge blocks stood on the plate, or a stepped block milled to measured heights | Gauge blocks are made to a grade; calipers check | $30 to $80 for a set | [Amazon search](https://www.amazon.com/s?k=gauge+block+set) |
| Holes | A drilled or reamed plate, holes measured with pin gauges or calipers | Pin gauges (take the set's own stated tolerance; not checked here) | $20 to $60 | [Amazon search](https://www.amazon.com/s?k=pin+gauge+set) |
| Length over the part (EVol, EBi) | A carbon tube 1 to 1.3 m with two balls, or targets at its ends | The hard one: a Class I steel tape allows ±(0.1 + 0.1 L) mm = ±0.23 mm at 1.3 m [R39] (search), only three times better than the 0.65 mm (0.05 %) you need; the 5 to 10 times rule [R8] calls for ±0.07 to 0.13 mm, which needs a long caliper, a machine shop's CMM or a calibration service | $20 to $40 for the bar, more for the reference | [Amazon search](https://www.amazon.com/s?k=carbon+fiber+tube+1000mm) |

Notes (inferred):
- Carbon for the long bar, because aluminium grows 23 µm per metre per kelvin: 1.3 m warming 5 K grows 0.15 mm.
- Every result is reported as the standards do: the error's largest value and spread over several positions in
  the working volume, the surface preparation (coat, its thickness), the temperature, and the reference's own
  uncertainty. A result that the reference cannot resolve is reported as "within X", not as a number.
- What the home kit cannot do: claim conformance to VDI/VDE 2634 or ISO 10360. Say "following the method of".

---

## E. What a hobbyist can build in late 2026

### E1. Two separate global-shutter cameras with a hardware trigger

| Camera | Sensor, resolution | Interface | Trigger | Price seen | Source |
|---|---|---|---|---|---|
| Arducam B0332 | OV9281, 1280 × 800 mono (rev1's sensor) | USB 2 (UVC) | Solder pads F and G, 3.3 V rising edge, ≥ 2 µs; trigger mode switched with a camera control | $49.99 (Arducam store) | [R29] read; [R30] search |
| Arducam B0322 | OV2311, 1600 × 1200 mono | USB 2 (UVC) | Same pads | $142.84 (RobotShop) to $157 | [R29] read; [R31] search |
| Raspberry Pi Global Shutter Camera | IMX296, 1456 × 1088 mono or colour, C/CS lens | CSI to a Raspberry Pi | XTR input, 1.8 V; exposure = the low pulse + 14.26 µs; several cameras on one pulse | $50 (2023) | [R32] read; [R33] read |
| Basler ace 2 a2A1920-160umBAS | IMX392, 1920 × 1200 mono, 160 fps | USB 3 | Opto-isolated input | €329 net (Basler), $359 (US reseller) | [R34] search |

What synchronising them takes (inferred unless marked):
- The Pico already switches the emitters and, since firmware 1.3.0, alternates frames. One more output drives
  both cameras' trigger inputs with one pulse; the lasers and LED rings are switched on the same pulse.
- The USB cameras stream MJPEG in trigger mode (Arducam's note says to choose an MJPEG mode fast enough [R29],
  read). Compression blurs a laser line's centre; the simulator has no MJPEG (comparison document). A raw mode
  or USB 3 camera avoids it at a higher price.
- Two cameras means two streams to pair by time stamp; rev1's camera code already reads the camera's own clock
  (`VALIDATION.md`, "Frame times from the camera's own clock").
- Both cameras on one USB 2 controller may not have the bandwidth; test before designing the housing.

**Looked up 2026-11-29** (a second pass, for the owner's question whether the 1600 × 1200 cameras are much
better; "read" and "search" as elsewhere, the pages named):
- **The two sensors have the same pixel; one has a larger area.** OV9281: 3.0 µm pixels, 1/4", 3.84 × 2.4 mm
  (read, commonlands.com/pages/image-sensors/ov9281). OV2311: 3.0 µm, 1/2.9", 1600 × 1300 active, about
  4.8 × 3.9 mm (read, ovt.com/sensors/OV2311). So at the same field of view the OV2311 samples 1.25 times
  finer across, through a lens 1.25 times longer (inferred); the table in B1 stands. The Arducam board
  states 1600 × 1200 (whether it crops the sensor: not confirmed).
- **Neither Arducam board has a usable uncompressed mode.** B0332: MJPEG at 100 to 120 fps at 1280 × 800, YUY2
  at 10 fps. B0322: MJPEG at 50 fps at 1600 × 1200, YUY2 at 5 fps (both read, a reseller's specification
  pages, welectron.com; €56.90 and €109 there with tax). In trigger mode the OV2311 board is said to reach
  45 fps in MJPEG and 5 fps in YUY2 (search). So a rev2 on these boards measures laser lines and target
  edges through JPEG compression, whichever sensor.
- **An uncompressed camera on the same sensor exists.** e-con Systems See3CAM_20CUG: OV2311, 1600 × 1300, USB
  3.1 Gen 1 (Type-C), UVC, output Y8 and Y16 (raw 10 bit), 60 fps at full size, M12 mount with a 4.3 mm lens
  (57.6° across), board 30 × 30 mm; a hardware trigger input on the version without enclosure only
  (e-consystems.com/industrial-cameras/ov2311-monochrome-global-shutter-camera.asp and its FAQ page; read
  through a summary of the pages, so check on the page before relying on it). Not stated there: the trigger's
  pins, voltage and edge, a price for one ("USD 89" is a volume price), whether a private buyer can order one.
  Its lens is narrower than rev1's 83°: 275 mm wide at 250 mm, of which two cameras 150 mm apart share
  125 mm (inferred), so the lens would be changed.
- **Others up to about $250 each** (search unless marked): Teledyne FLIR Firefly S FFY-U3-16S2M-S (IMX296,
  1440 × 1080, USB 3, $234, read at the maker; trigger and formats of this model not confirmed); Daheng
  MER2-160-227U3M (IMX273, 1440 × 1080, USB3 Vision, a trigger input on the standard model, about €240).
  Both have fewer pixels across than the OV2311.
- **Not found:** either sensor's response at 450 against 650 nm (no curve could be read), full well and read
  noise, the lenses' f-numbers, anything on two such cameras on one USB controller (e-con's FAQ warns of
  corrupted frames with several cameras on one USB host), the Arducam boards' US prices on the day (their
  pages refused the reader).

### E2. The bar

- Carbon tube (20 mm outside, 18 mm inside, pultruded) for the camera bar: near-zero expansion, about 65 times
  stiffer than ASA [R35] (read; ratio inferred, 130 / 2 GPa). [Amazon search](https://www.amazon.com/s?k=20mm+x+18mm+carbon+fiber+tube+pultruded),
  approximately $10 to $25.
- Aluminium extrusion or a machined flat bar: stiff, cheap, easy to mount, but 23 ppm/K (section C1); fine if
  the scanner is calibrated at the temperature it works at and the temperature is logged.
  [Amazon search](https://www.amazon.com/s?k=2020+aluminum+extrusion+300mm), approximately $10.
- Printed ASA stays for the shell, the grip and the covers, but nothing that sets a distance between optical
  parts should rest on it alone (inferred from C1).

### E3. Targets and LED rings

- Retro-reflective target stickers, 3 mm and 6 mm, black ring: [Amazon search](https://www.amazon.com/s?k=3D+scanner+reference+markers+6mm+retroreflective),
  approximately $10 to $25 per 1,000. Magnetic, reusable targets also exist (a Creaform dealer's tips page,
  https://cati.com/?p=128646, read).
- LEDs: six to eight per lens, as close to the lens as the holder allows. On rev1 they must not be the laser
  red if the dot frames are to stay free of them; on a rev2 with blue lasers, blue LEDs as Revopoint does
  [S78]. Red: [Amazon search](https://www.amazon.com/s?k=3mm+red+LED+620nm), blue: [Amazon search](https://www.amazon.com/s?k=3mm+blue+LED+470nm),
  approximately $5 to $10. One logic-level MOSFET channel from the Pico (rev1 has one for the LED projector).
- LED eye safety is assessed for lamps under a separate standard (IEC 62471; named from general knowledge, not
  sourced here); a few indicator LEDs are far below any concern, a bright ring at the eye's distance should
  still be checked.

### E4. Blue line lasers and the laser class

- What is on the market (search): a Class 1 450 nm module of 0.4 mW from a German maker (Picotronic, price not
  seen); a 1 mW 450 nm diode without line optics, about £56 (Quarton via DigiKey); a 20 mW 450 nm line
  module of Class 2M at $1,425 (Z-Laser via Edmund Optics). Cheap 450 nm line modules on Amazon are commonly
  sold at several to tens of mW (my reading of the market, not verified on listings): at that power they are
  Class 3R or 3B by the limits in B7.
- The conservative rule for a builder (inferred, and the owner's decision): use only modules whose class the
  maker states, measure every module's output with a laser power meter before it goes into a head, keep each
  emitter at or below 1 mW visible, treat any unmeasured module as Class 3R or worse, and wear goggles rated
  for the wavelength while aligning. The standard is IEC 60825-1 (and in the US 21 CFR 1040.10 for products
  sold) [R25][R26]. Note that blue is less visible to the eye than red at the same power, so the blink reflex
  that Class 2 relies on is weaker in practice (general knowledge, not sourced here).
  Power meter: [Amazon search](https://www.amazon.com/s?k=laser+power+meter+450nm), approximately $100 to $300.
  Goggles: [Amazon search](https://www.amazon.com/s?k=450nm+laser+safety+glasses+OD4).
- Several parallel lines from one diode need a multi-line diffractive element designed for 450 nm; DOE makers
  sell them as a specialised part (search, maker page [frlaserco.com multi-lines](https://frlaserco.com/Products/Optics/Diffractive-Optical-Elements-DOEs/Multi-Lines)).
  Spreading the same power over more lines lowers each line's brightness.
- Rev1's OV9281 sensitivity at 450 nm against 650 nm was not checked; look it up in the sensor's datasheet
  before buying blue.
- **Looked up 2026-11-29:** no 450 nm line module with a stated class at or below 1 mW was found, and the
  0.4 mW Class 1 module named above was not found again. What makers state: Picotronic 450 nm line modules of
  15 mW (90° fan, line under 1 mm at 300 mm, €409.90) and of 10 mW (30° fan, €849.90), both "Class 2M" (read,
  shop.picotronic.de/en/p/70132281 and /70139426; shipping to the US not stated); Z-Laser ZX20, 20 mW, 2M
  (search); Laser Components FLEXPOINT, built to a requested class, price on request (search). A fanned line
  can be Class 2M above 1 mW because the class is judged by what can enter the eye's pupil, not by the total
  power (inferred; the pages do not explain it); 2M is not safe through a magnifier or a lens. Amazon's cheap
  450 nm line modules state "less than 5 mW" with classes that contradict each other ("Class IIIA", "Class
  IIIr", "Class II" at 5 mW) (search; sellers' claims, pages not opened). Blue against red: one sensor
  maker's article claims two to three times less noise on polished surfaces, without data (read,
  newequipment.com, claim only); the sensor's response at 450 nm could not be read anywhere; still no
  independent comparison.

### E5. A calibration plate

- For the cameras: rev1's ChArUco page, but printed by a print shop on rigid board or laid on float glass, and
  its square size measured over the whole board with calipers and entered (C3). A professionally made glass or
  aluminium ChArUco target is sold by specialised makers (for example [calib.io](https://calib.io/), maker page,
  not opened); cost not checked.
- For the target map: a few retro dots on the carbon ball bar's ends turn it into a scale bar seen by the
  scanner itself (inferred; the professional scale bars of A4 are the model).

---

## Rev2 options

The software referred to below is all in `software/ohs`. "Helps" estimates are reasoning, not measurements;
each names what it rests on.

### Option A: rev1 plus retro-reflective targets and LED rings (cheapest)

**Parts** (approximate, 2026-11-28): target stickers $10 to $25; 12 to 16 LEDs and resistors $5 to $10; one
MOSFET $2; a reprinted faceplate. **Total about $20 to $50**, plus the verification kit (option D).

**Housing.** Only the faceplate (`hardware/scanner.scad`, the board-specific part) changes: a ring of LED
sockets around each lens, wired to a new Pico channel.

**Which weak results it should help, and how much.**

| Result | Expected effect | Reasoning and uncertainty |
|---|---|---|
| Long plain panel, 0.12 to 0.5 % | Down to about 0.02 to 0.05 % if dots are seen 2 or more at a time along the part | AprilTags 300 mm apart already gave 0.018 to 0.048 % (mesh) in simulation, and 0.007 to 0.021 % where tags 150 mm apart acted (`VALIDATION.md`, X8 steps 2 and 3); dots 50 to 100 mm apart put many in every frame. Uncertain: the absolute scale is then set by the calibration (C3), not by the dots, unless a scale bar is added |
| Thin walls, 0.5 to 1.3 mm thick | Possibly to about 0.1 to 0.3 mm | A dot-held frame pose of 0.03 to 0.05 mm (A6) against today's 0.3 to 1.0 mm side-to-side offset; the mesh's own share (0.1 to 0.7 mm, X16) remains unless the Markers-mode thin-wall rule is fixed (ENGINE_PLAN small things). Uncertain: X17 found the tags' pose biased, and dots on one plane are weak in tilt |
| Holes over open space | Little | The mesh fills the hole regardless of the pose; the image-edge reading (X15) is the remedy and is already within 0.06 mm tracked on Ø25 |
| Merge | Merges should stop being worse than the better scan when both see the same fixed dots | A common target map is how the professional apps join scans [R1][R3]; X19 already holds a pose from tags. Beating the better scan still depends on the fusion (X7: even at true poses a fused merge loses good surface) |

**Software.** Already there: the stereo target map and pose solve (`track/markers.py`), anchors in Straighten
with a never-worse check (`track/tag_anchors.py`, `track/posegraph.py`), the tag-held merge (`align/pairwise.py`,
X19), frames in turn (firmware ALT, `app/in_turn.py`, `track/pose_between.py`). New: a dot detector (threshold,
ellipse fit, sub-pixel centre), matching plain dots by the distances to their neighbours, a bundle adjustment
of the dot map, a firmware channel and exposure for the LED frames, a simulator scene with dots.

**Risks.** The LEDs sit about 2° off axis at 250 mm (A3) and the dots may come back weak; the red dot
projector and lasers light the dots too (take the dot images in their own frames); the sticker workflow is a
change of habit for the user; the X17 inward bias may be the tag model's, or may come back with dots.

**Measure on rev1 first.** Contrast of a 6 mm dot under a ring at 150, 250 and 400 mm; the scatter of a dot's
centre over 100 frames with the scanner still; how many dots a frame sees on a real part with stickers at 50
to 100 mm.

### Option B: a wide two-camera bar with rev1's lasers moved between the cameras

**Parts** (approximate): two Arducam B0332 OV9281 USB cameras with trigger pads, about $100 [R30], or two
OV2311 B0322, about $290 to $315 [R31]; a 20/18 mm carbon tube $10 to $25; two M12 lenses if not included
$20; LED rings and targets as in A; a USB hub $20; ASA for a new head. **About $150 to $400**, reusing the
Pico, IMU, LED projector, line lasers and switches.

**Housing.** A new head: the cameras clamped to the carbon bar 150 mm apart; the LED dot projector and both
line lasers on the bar between the cameras (no more arms); the shell and grip in ASA around it, the shell
carrying no optical distance. Head width about 200 to 210 mm, like the MetroX [S78] (inferred).

**Which weak results it should help.**

| Result | Expected effect | Reasoning and uncertainty |
|---|---|---|
| Stereo depth per frame | 2.5 times smaller (0.145 to 0.058 mm per 0.1 px at 250 mm); 3.1 times with OV2311 | B1 formula; the 0.32 mm median per-frame stereo error (comparison document) would scale the same way only if matching error stays in pixels |
| Thin walls | Better than A alone: tracking's depth and the dots' depth both improve 2.5 times | Same reasoning; occlusion near a standing wall gets worse (B1) |
| Long panel | As A, with the dots' depth 2.5 times better; a carbon bar keeps the scale steady with temperature (C1) | |
| Holes | Possibly worse inside deep holes (occlusion); the image-edge reading needs one camera and does not care | B1, inferred |
| Laser points | Each line seen by two cameras 150 mm apart; but each camera is now about 75 mm from the laser against 122 mm, so a single-camera laser point is about 1.6 times noisier, and the two-camera match must carry it | Inferred from `ohs/vision/laser.py`'s farther-camera rule |

**Software.** Already there: calibration of any baseline (`calib/stereo.py`, `calib/laser_planes.py` for any
plane set), rectification, health limits (to be re-measured per baseline), the simulator's `baseline` and
laser-layout settings (`sim/nominal.py`). New: capture from two cameras with a shared trigger and pairing by
time stamp (`devices/camera.py` reads one stereo device today), laser points triangulated from both cameras
with the laser plane as the check, a new head design, new limits in `calib/health.py`.

**Risks.** Trigger mode and MJPEG on these USB cameras (E1); USB bandwidth for two streams; the calibration
board must fill a wider view (a larger board); more weight and a longer head; two lens focuses to set.

**Measure first.** In the simulator, at no cost: the scorecard at baseline 150 mm with the lasers between the
cameras (the settings exist). On rev1: the real stereo matching error in pixels and the real laser scatter
(speckle, B3), because if the laser points already dominate the result the wider baseline buys less.

### Option C: option B with blue multi-line lasers

**Parts** (approximate): three to seven 450 nm line modules of stated class at or below 1 mW, or one diode with
a 450 nm multi-line diffractive element; a laser power meter $100 to $300; goggles $20 to $50; possibly blue
LED rings and a dual-band filter. **About $250 to $800 on top of B**, the spread set by where Class 2 blue
modules can be bought (E4).

**Housing.** The laser block in the middle of the bar grows; a filter holder in front of each lens if used.

**Which weak results it should help.**
- **Thin walls and edges:** many more laser samples per frame. Rev1's lines come within 3 mm of only 12 to 21 %
  of the surface (comparison document); laser-only frames halve the laser samples' error on walls (p90 0.07
  to 0.08 mm against 0.16 to 0.19, `VALIDATION.md`, "Dot frames and laser frames in turn"). With many lines
  the dense surface could become laser-based as in the professional scanners (inferred, large uncertainty).
- **Speckle:** 0.69 times red's at the same lens and angle (B3).
- **Long panel and merge:** nothing direct; more crossings for Straighten's laser adjustment (`track/curve_ba.py`),
  whose held-out check today refuses most real-pose cases.

**Software.** Already there: several planes per family and their separation in calibration
(`calib/laser_planes.py`), per-point plane choice (`vision/laser.py`, `assign_planes`), the crossings adjustment.
New and large: labelling many lines and matching them between two cameras with the plane as third constraint
(B5; the published method is patented [R4], check before building on it), a pattern that keeps lines apart
across the working depth, a simulator model of a multi-line pattern.

**Risks.** Eye safety and the legal side of publishing a blue-laser design (E4); the sensor's blue
sensitivity; the red dot projector and a blue filter do not mix; the biggest software change of the four.

**Measure first.** On rev1: how much of the error budget is the laser's own (speckle on real paint) against
tracking and fusion. If the real laser points are already as good as the simulator's, blue buys little.

### Option D: the home verification kit (do this with rev1, before any of the above)

**Parts:** section D1. **About $150 to $300** for balls, carbon bar, glass or granite plate, gauge blocks or a
stepped block, a drilled plate; a long-length reference costs more or needs a shop's help.

**What it gives.** The first real numbers: probing form and size on a sphere, sphere spacing over 200 to 300
mm, flatness on a plate, step heights, hole diameters, length over 1 m, each at several places and
orientations, with the temperature written down. It also gives the calibration's absolute scale, which nothing
on rev1 checks today (C3).

**Software.** Already there: fits of planes and cylinders, comparison with a reference mesh, the report. New: a
sphere fit (none in `ohs/cad`), a small verification tool that computes the VDI-style numbers from scans and
writes them in the VALIDATION style.

**Risk.** The references are only as good as calipers (±0.02 to 0.03 mm) except the gauge blocks and balls;
the long length is the weak one (D1).

---

## Recommended order of work

1. **Build rev1 and run option D on it.** Nothing in this study is worth more than the first measured sphere,
   plate and ball bar. Include: the board's real square size measured and entered; a length check against a
   measured bar; the laser-plane check with the scanner held level, on its side and upside down (C1, sag); a
   reading cold and after 30 minutes on (warm-up).
2. **In the simulator, in parallel and free:** the scorecard at a 150 mm baseline with lasers between the
   cameras (option B's value), and a scene with retro dots (option A's value).
3. **Option A on rev1:** a reprinted faceplate with LED rings, stickers, a dot detector. It tests the
   professional positioning principle with rev1's own cameras and the software that exists.
4. **Decide on option B** from what steps 1 to 3 measured: if tracking still sets the error after A, a wider
   bar is the next lever; if the laser's own scatter does, look at C.
5. **Option C last**, and only with modules of stated class.

## The owner's decisions

1. **Targets as the accurate mode.** Accept that the best results need stickers on or around the part (as
   every laser scanner read here does), and make dot targets the marker mode in place of AprilTags.
2. **One board or two cameras.** Whether rev2 becomes a new, wider head with two separate triggered cameras on
   a carbon bar (new calibration, new capture code, more weight), or stays on the ELP board.
3. **Laser policy.** Whether OpenHandScan publishes blue-laser designs at all, and if so under a rule such as
   "stated Class 2 modules, each measured at or below 1 mW".

**Answers so far (2026-11-29),** to the three things a first picture of the rev2 head left open:
- **Which cameras.** The owner leans to the 1600 × 1200 ones: "In my mind the 1600 x 1200 ones but are they
  that much better really?" On paper (B1) they are 1.25 times finer than rev1's sensor at the same field:
  0.058 to 0.046 mm per 0.1 px at 250 mm, against the 2.5 times the wider bar gives. Nothing bought, nothing
  measured. Looked up the same day (E1): both Arducam boards send JPEG at any useful frame rate, whichever
  sensor; an uncompressed USB 3 camera on the 1600-pixel sensor exists (e-con See3CAM_20CUG), its price for
  one and its trigger wiring not yet known.
- **Blue multi-line lasers.** "If it's better and we can get them we should consider it". Read as: blue stays
  on the path, last, if a measurement shows that the laser's own scatter limits the result and if modules of a
  stated class can be bought. The rule itself (decision 3) is not set. Looked up the same day (E4): none
  found at or below 1 mW; stated Class 2M line modules of 10 to 20 mW cost about €410 to €850 and more.
- **More than two cameras.** "I don't think it will be needed". Two cameras, then; the condition in "The
  direction chosen", item 4, stands.

---

## What could not be verified

- **Camera resolution and exact baseline of any professional scanner.** Not stated by any maker read; the
  baselines here are from patents (170 to 200 mm) and a scaled picture of the MetroX (about 150 mm).
- **Warm-up times and temperature compensation methods** of professional scanners: not published on the pages
  read.
- **The speckle formula**: taken from later papers' quotations; the 1994 original was not read, and rev1's lens
  f-number is assumed.
- **Centroid precision of retro dots** (0.05 px used): from a search summary of a review, not read; the 0.03 to
  0.05 mm pose estimate rests on it.
- **Trigger-mode frame rates** of the Arducam USB cameras: one search summary gave about 45 fps in MJPEG for the
  OV2311; the maker's page read did not state it.
- **Blue line module classes** on the hobby market: not checked on listings.
- **Creaform's own target spacing rule**: its user manual is behind a login; only a dealer's and a lab's notes
  were found.
- **VDI/VDE 2634 Part 3 and ISO 10360-13 limits and procedures** beyond their contents pages and definitions:
  the full texts are sold. The ISO Online Browsing Platform presented a bot check and was left alone.
- **ISO 10360-8 and ISO/IEC 17025**: from ISO's pages via search, not opened.
- **Patents**: read on Google Patents for dates and teaching; no claim was analysed and nothing is said about
  their status.
- **Prices** marked approximate were not opened on a listing on 2026-11-28 unless a source is given.

---

## Sources

New in this study (read = opened and read; search = from a search engine's summary):

- [R1] US 7,912,673 B2, Auto-referenced system and apparatus for three-dimensional scanning (Hébert, Saint-Pierre, Tubic; Creaform), priority 2005-03-11, granted 2011-03-22. https://patents.google.com/patent/US7912673 (read)
- [R2] US 8,140,295 B2, Auto-referenced sensing device for three-dimensional scanning, priority 2005-03-11, filed 2010-12-03, granted 2012-03-20. https://patents.google.com/patent/US8140295B2/en (read)
- [R3] US 8,082,120 B2, Hand-held self-referenced apparatus for three-dimensional scanning, priority 2005-03-11, filed 2009-12-02, granted 2011-12-20. https://patents.google.com/patent/US8082120B2/en (read)
- [R4] US 10,271,039 B2, Structured light matching of a set of curves from two cameras (Tubic, Soucy, Gignac, Caron; Creaform), priority 2014-02-05, filed 2015-02-04, granted 2019-04-23. https://patents.google.com/patent/US10271039B2/en (read)
- [R5] US 10,782,126 B2, Three-dimensional scanning method containing multiple lasers with different wavelengths and scanner (Zheng, Chen; Scantech Hangzhou), priority 2016-10-19, granted 2020-09-22. https://patents.google.com/patent/US10782126B2/en (read)
- [R6] P. Hébert, A self-referenced hand-held range sensor, 3DIM 2001, pp. 5-12, DOI 10.1109/IM.2001.924380. https://www.sciweavers.org/node/190861 (search: abstract)
- [R7] Bonin, Khameneifar, Mayer, Evaluation of the metrological performance of a handheld 3D laser scanner using a pseudo-3D ball-lattice artifact, Sensors 21 (2021) 2137. https://publications.polymtl.ca/9431/1/2021_Bonin_Evaluation_Metrological_Performance_Handheld_3D.pdf (read)
- [R8] Kalinowski, Hindmarch, Luhmann, Accuracy investigations of hand-held scanning systems using different dumbbell artefacts, ISPRS Archives XLIII-B2-2022, 401. https://isprs-archives.copernicus.org/articles/XLIII-B2-2022/401/2022/isprs-archives-XLIII-B2-2022-401-2022.pdf (read)
- [R9] Creaform HandySCAN 3D EVO series, technical specifications. https://www.creaform3d.com/en/products/portable-3d-scanners/handyscan-3d-evo-series/technical-specifications (read)
- [R10] Creaform HandySCAN BLACK Elite, technical specifications (= S21). https://www.creaform3d.com/en/portable-3d-scanner-handyscan-3d/technical-specifications (read)
- [R11] Creaform MaxSHOT 3D brochure, 2025. https://p7f.vogel.de/companies/69/38/693834658a93c/maxshot-3d-brochure-en-emea-20251119.pdf (read, text extracted)
- [R12] CATI, Calibrating the HandySCAN 3D. https://www.cati.com/?p=124892 (read)
- [R13] Scantech SIMSCAN-E product page (= S23). https://www.3d-scantech.com/product/simscan-e-intelligent-wireless-and-palm-sized-3d-scanner/ (read)
- [R14] Scantech KSCAN-Magic product page. https://www.3d-scantech.com/product/kscan-magic-composite-3d-scanner/ (read)
- [R15] Trilion, ZEISS T-SCAN hawk 2. https://www.trilion.com/zeiss-t-scan-hawk-2 (read)
- [R16] Shining 3D support, Preparation for laser scanning. https://support.shining3d.com/en/support/solutions/articles/60001191284-preparation-for-laser-scanning (read)
- [R17] Shining 3D FreeTrak documentation, scan preparation. https://docs.shining3d.com/freetrak/2.1.0.3/pro2/trakg1/en-us/operate-scan-preparation/ (read)
- [R18] Creality Wiki, Guidelines for using markers. https://wiki.creality.com/en/3d-scanner/tutorials/general/marker (read, in the browser)
- [R19] Shining 3D FreeScan UE Pro2 page. https://www.shining3d.com/metrology-solutions/laser-handheld-3d-scanner/freescan-ue-pro2 (search)
- [R20] Digital Engineering, Handheld self-positioning 3D laser scanner on market, 2023-02-07. https://www.digitalengineering247.com/article/handheld-self-positioning-3d-laser-scanner-on-market/Additive-Manufacturing (read)
- [R21] VDI/VDE 2634 Part 3, December 2008, contents and introduction. https://www.vdi.de/fileadmin/pages/vdi_de/redakteure/richtlinien/inhaltsverzeichnisse/1456386.pdf (read)
- [R22] ISO 10360-13:2021 preview (definitions). https://cdn.standards.iteh.ai/samples/74957/2f0abd9dec2147e0a5f78ba2e00e7ec7/ISO-10360-13-2021.pdf (read, text extracted)
- [R23] ISO 10360-8:2013 page. https://www.iso.org/standard/54522.html (search)
- [R24] ISO/IEC 17025:2017 page. https://www.iso.org/standard/66912.html (search)
- [R25] Lawrence Berkeley National Laboratory, Laser classification explanation. https://ehs.lbl.gov/resource/laser-classification-explanation/ (read, in the browser)
- [R26] FDA, Laser products: conformance with IEC 60825-1 Ed. 3 (Laser Notice 56). https://www.fda.gov/regulatory-information/search-fda-guidance-documents/laser-products-conformance-iec-60825-1-ed-3-and-iec-60601-2-22-ed-31-laser-notice-no-56 (search)
- [R27] Dorsch, Häusler, Herrmann, Laser triangulation: fundamental uncertainty in distance measurement, Applied Optics 33 (1994) 1306. https://cris.fau.de/publications/110424204 (search; formula as quoted by later papers)
- [R28] C. Steger, dissertation, 1998. https://iuks.in.tum.de/_media/members/steger/publications/1998/diss-1998-steger.pdf (search)
- [R29] Arducam, External trigger mode, OV2311 and OV9281 USB cameras. https://docs.arducam.com/UVC-Camera/Appilcation-Note/External-Trigger-Mode/OV2311-Global-Shutter/ (read)
- [R30] Arducam B0332 OV9281 USB camera. https://www.arducam.com/product/arducam-100fps-global-shutter-usb-camera-board-1mp-720p-ov9281-uvc-webcam-module-with-low-distortion-m12-lens-without-microphones-for-computer-laptop-android-device-and-raspberry-pi/ (search: price)
- [R31] RobotShop, Arducam 2MP OV2311 USB camera. https://www.robotshop.com/products/arducam-2mp-ov2311-global-shutter-monochrome-usb-camera-low-distortion-m12-lens (search: price)
- [R32] Raspberry Pi documentation, Global Shutter Camera. https://www.raspberrypi.com/documentation/accessories/global-shutter-camera.html (read)
- [R33] Raspberry Pi news, New Raspberry Pi Global Shutter Camera, 2023-03-09. https://raspberrypi.com/news/new-raspberry-pi-global-shutter-camera (read)
- [R34] Basler ace 2 a2A1920-160umBAS shop page. https://www.baslerweb.com/en/shop/a2a1920-160umbas (search)
- [R35] TAP Plastics, Pultruded carbon rods and tubes datasheet. https://www.tapplastics.com/image/pdf/Pultruded_Carbon_Rods__Tubes.pdf (read, text extracted)
- [R36] Engineering ToolBox, Linear thermal expansion coefficients. https://www.engineeringtoolbox.com/linear-expansion-coefficients-d_95.html (read)
- [R37] Polymaker PolyLite ASA. https://www.polymaker.com/polylite-asa/ (search: modulus)
- [R38] Material Data Center, Luran S (ASA) grades. https://www.materialdatacenter.com/ms/en/Luran+S/INEOS+Styrolution/4483 (search: expansion)
- [R39] OIML R 35-1, material measures of length. https://www.oiml.org/en/files/pdf_r/r035-1-e07.pdf (search)
- [R40] Precision ball grades (McMaster-Carr, Thomson listings). https://www.mcmaster.com/chrome-steel-balls (search)
- [R41] Vision metrology review, ISPRS Congress XXXV, commission 5, paper 672. https://www.isprs.org/proceedings/XXXV/congress/comm5/papers/672.pdf (search)
- [R42] Edmund Optics, Z-Laser ZX20 450 nm 20 mW line. https://www.edmundoptics.com/p/laser-zx20-450nm-20mw-45deg/46937/ ; Picotronic 450 nm module https://www.picotronic.de/picopage/en/product/detail/id/362822/category/12 (search)
- [R43] Scantech NimbleTrack (reseller page). https://3dmart.com.tw/en/products/scantech-nimbletrack-wireless-3d-scanning-system (search)
- [R44] Multi-line laser reconstruction with binocular epipolar and light-plane constraints, Scientific Reports, Oct 2024. https://doaj.org/article/47999e5bf9614aaab66a0cc537298588 (search)
- [R45] Kim et al., multi-stripe trinocular sensor, IROS 2004. https://dspace.kaist.ac.kr/bitstream/10203/1615/1/MYKim_IROS04_10_1.pdf (search)

Reused from `software/docs/SCANNER_COMPARISON.md` (read there; not re-opened today unless said): [S20] Kersten,
Marsmann, Przybilla, ISPRS 2026; [S22] Creaform blog on targets; [S24] Artec Leo listing; [S25] Artec Point
listing; [S56] 3DVF on the MetroY Ultra CMM Edition; [S62] Engineering.com on the Artec Neo; [S78] Revopoint
MetroX page (re-read 2026-11-28 by the comparison's author).

Repository files read: `software/docs/SCANNER_COMPARISON.md` (summary, 3.1, 3.2, 5, 6), `hardware/scanner.scad`
header, `README.md` top, `PARTS.md` table, `software/VALIDATION.md` (X8 steps 2 and 3, X16/X17, Markers mode,
frames in turn, X15), docstrings of `ohs/track/markers.py`, `tag_anchors.py`, `curve_ba.py`,
`ohs/calib/board.py`, `stereo.py`, `laser_planes.py`, `drift.py`, `health.py`, `ohs/vision/laser.py`,
`ohs/server/calib_results.py`, `ohs/sim/nominal.py`.
