# Checking the scanner's accuracy with home artefacts

How to measure what the scanner really does, with parts you can buy and a tool that needs no laboratory. It
gives the quantities the accuracy standards use (VDI/VDE 2634 Part 3, ISO 10360-13): how round and how large a
ball reads, the distance between two balls, how flat a plate reads, a step's height, a hole's diameter, a
length over a long part. Each comes with the uncertainty of your own reference, so a result is never more
exact than what you measured it against.

**Status (2026-11-28).** The tool is built and tested on made-up points and on one simulated scan. No real
artefact has been scanned with it yet, because no scanner is built yet. Report results as "following the method
of VDI/VDE 2634 Part 3 / ISO 10360-13", never as conformance to them.

The tool is `tools/verify_scan.py`; the code behind it is `ohs/inspect/verify.py` and `fit_sphere` in
`ohs/measure/fit.py`. What to buy is in `REV2_STUDY.md`, section D1.

## What you need

The artefacts (a precision ball, two balls on a carbon tube, a flat plate, a gauge block or stepped block, a
drilled plate, and for long parts a bar of 1 to 1.3 m), calipers, a room thermometer and a matt spray. If a
spray could leave a coat thicker than about 0.02 mm, use a thin developer-type spray.

## 1. Make each artefact usable

- **Coat everything shiny thinly and evenly.** Steel balls, glass and gauge blocks reflect too much to scan
  bare.
- **Measure the coat's thickness.**
  - Measure the ball's diameter with calipers at three places before coating, and three after, once the coat is
    dry.
  - The coat's thickness is half the mean increase. Write it as `coat_mm`.
  - The calipers cannot read it better than about ±0.01 mm, so write `coat_u_mm = 0.005` to `0.01`.
  - The tool adds twice the coat to a ball's or a pin's diameter and takes twice the coat off a hole's. On a
    step the coat cancels between the two faces.
  - The coat's unevenness also adds to the form a ball seems to have. Put your estimate (about the coat's
    thickness) into `form_u_mm`.
- **Ball.** A grade 25 ball is within 0.0025 mm in size and 0.0006 mm in form. Use the grade's numbers for
  `diameter_u_mm` and `form_mm`, not caliper readings.
- **Ball bar** (two balls on a carbon tube).
  - With calipers over the two balls' outsides, measure the largest length L_out at three turns of the bar.
  - Take each ball's diameter, D1 and D2 (the grade value is better than calipers).
  - The centre distance is `length_mm = mean L_out − (D1 + D2) / 2`.
  - Write `length_u_mm = 0.03` (calipers read to ±0.02 to 0.03 mm). Measure before coating, or subtract the coat.
  - Write down the room temperature while measuring as `measured_at_c`, and the tube's material
    (`material = "carbon"`).
  - With ±0.03 mm the tool can only resolve errors above 0.15 mm. Below that it says "within X", which is the
    honest answer.
- **Flat plate.** Use the granite plate's grade for `flatness_mm` and `flatness_u_mm`. Float glass is not
  certified: write 0.05 mm or so.
- **Gauge block.** Stand it on the plate and use its nominal size and grade (`height_u_mm` of about 0.001 mm or
  less).
- **Drilled plate.** Use the largest pin gauge that goes into the hole for `diameter_mm`, with the set's stated
  tolerance as `diameter_u_mm`.
- **Long bar** (1 to 1.3 m). A tape is not good enough (`REV2_STUDY.md`, D1). Get its length measured by a shop,
  or accept that most results will read "within X".

## 2. Scan

- Let the artefacts and the scanner sit in the room for an hour.
- Write down the room temperature next to the artefacts at the start and at the end. Use the mean as
  `temperature_c`, and half the change plus the thermometer's accuracy (at least 0.5 K) as `temperature_u_c`.
- Scan each artefact in several positions spread over the working volume: near, middle and far; left, centre
  and right; and for the bar at least along X, along Y, diagonal and tilted. VDI/VDE 2634 uses 7 positions; take
  at least 3, better 5 to 7. Each position is a separate scan.
- Scan each ball so that you see as much of it as you can: at least a third, ideally half. The tool reports the
  cap it saw and warns below 120°. A 60° cap gives a radius twelve times less certain than a half ball.
- Keep each region away from contacts: the table under a ball, and the glue where a ball meets the tube.

## 3. Find the shapes and write the description

- Open each scan in the app's viewer and read a point on each shape. For a ball, its top, the point farthest
  from the tube or table. For a plate, a clear area. For a block, its top and a spot of the plate next to it.
  For a hole, a point on the flat face just beside its edge.
- Write these as `seed` with a `radius_mm`:
  - ball: about 1.2 to 1.5 times its radius, but not reaching the tube or the table;
  - plate: well inside its edges, and away from blocks standing on it;
  - block top: a little smaller than its face;
  - hole: about 5 mm.
- The scan files are in the project's folder at `scans/<scan>/result/mesh.ply`. That file is the best choice:
  it keeps each vertex's sigma and marks the filled faces.
- Copy the example from the docstring of `tools/verify_scan.py` and change the numbers. The description is a
  TOML file (JSON also works).
- The references' ± are taken as "about 95 %" values (what a grade or a caliper's accuracy states). If you have
  a 1σ figure, double it.

## 4. Run it

From `software/`:

```
python tools/verify_scan.py D:\checks\kit1.toml
```

- It writes `kit1_report.md` and `kit1_report.json` next to the description.
- Read the "set aside" notes. If many points were set aside, or the tool warns about the shell, check the seed
  and radius, or give `shell_mm`.
- A result marked "within ± X" means your reference cannot judge the error more finely than X. That is not a
  failure, and not a pass either.
- A shape that is not found is listed under "Not measured" and the exit status is 1.

## What the numbers mean

| quantity | what it tells you |
|---|---|
| Probing form error | how far the scan's points spread about a perfect ball: the scanner's noise and local distortion |
| Probing size error | whether a small feature reads too large or too small |
| Sphere spacing error | whether a distance across the working volume is right: scale and tracking |
| Flatness | whether a flat surface reads flat: bending from calibration or tracking |
| Step height | whether small height differences are right |
| Hole or pin diameter | what the mesh does to edges and small round features |
| Length over a long part | scale over the whole part; the hardest to check at home |

## Limits

- References measured with calipers resolve only errors above about 0.15 mm.
- The fits' ± are statistical, widened for points that err together. They cannot see an error the whole shape
  shares.
- A hole's centre has no ± along its axis, so a length between two hole targets leaves that part out.
- The expansion coefficients are rounded handbook values.
