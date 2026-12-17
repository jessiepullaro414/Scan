# How to get industry-level accuracy from almost any hardware

Written 2026-12-16. This is a design study: nothing in it is built. It covers the method, not repairs to
today's engine. The numbers marked *simulation* come from small models I ran for this study
([scripts](industry_grade_study/)). They show that an idea can work, not what the real scanner will reach.

## 1. The answer

**Treat the scanner as an unknown and solve for it in every scan.** Expensive scanners buy accuracy with
stiff, calibrated hardware. This one should get it from computation: every picture of the part also says
something about the scanner, and a scan has thousands of pictures. The hardware then sets mostly the noise,
which more pictures reduce. The fixed errors that averaging never removes are solved for.

The real scanner supports this. Held still, its laser lines move by only 0.002 to 0.007 mm of depth.
Moved by hand, the same lines miss each other by about 0.8 mm (`VALIDATION.md`). The sensor repeats very well,
so the loss comes from how its pictures are interpreted and put together.

Four methods carry the plan. I would build them in this order:

| | Method | What it fixes | Result in simulation |
|---|---|---|---|
| 1 | **Fit the mesh to the raw points** instead of averaging into voxels | thick walls, small holes, round edges | 1.2 mm wall: 1.3 mm too thick → 0.01 mm |
| 2 | **Self-calibration with a caliper reading** | wrong length and bend on long parts | 870 mm length: 3.4 mm off → 0.16 mm |
| 3 | **Fit the laser to all pixels** instead of finding a line centre per picture | bare metal, glints, paint edges | glinting metal: 0.25 → 0.11 mm |
| 4 | **Scan until accurate:** a live map of the expected error | not knowing whether a scan is good | not simulated |

I found no scanner that does 2 or 4 this way, but I did not do a full patent search.

## 2. What "industry level" means

| Scanner | Claim | Price |
|---|---|---|
| [Bambu Lab S1](https://www.fabbaloo.com/news/bambu-lab-enters-the-3d-scanning-market-with-the-s1) (November 2026) | 0.02 mm, and 0.02 + 0.06 mm per metre | $1,699 |
| [Revopoint MetroX Pro](https://3dprinting.com/scanners/best-3d-scanners-for-medium-sized-items/) | 0.02 + 0.04 mm per metre | not checked |

These are the makers' claims. An [independent 2026 test](https://isprs-archives.copernicus.org/articles/XLIX-B1-2026/263/2026/isprs-archives-XLIX-B1-2026-263-2026.pdf)
scanned a flat 300 × 300 mm granite plate and reported this distance from a fitted plane:

| Scanner | Average | Scatter |
|---|---|---|
| Revopoint Pop 3 Plus | 1.68 mm | 0.96 mm |
| Revopoint MetroX | −0.40 mm | 0.29 mm |
| 3DMakerPro Moose | 0.89 mm | 0.60 mm |
| Hexagon MarvelScan (€40,000 to 60,000) | −0.04 mm | 0.08 mm |

The low-cost scanners claim 0.08 mm or better. On the plate they were several times worse, and the authors
describe the two Revopoint errors as systematic. The test did not include the Bambu S1.

**That gap is the opening in the market:** a low-cost scanner that does what it says, and says how sure it
is of each dimension. Targets I would hold us to:

- flatness within 0.1 mm over 300 mm;
- length within 0.05 % first (0.5 mm per metre), then 0.02 %;
- holes and walls within 0.1 mm;
- the stated ± true 95 times out of 100, on real reference parts.

Matching 0.06 mm per metre is not realistic with a short caliper as the only reference (section 4).

## 3. Method 1: fit the mesh to the raw points

**Today:** depth is averaged into 1 mm voxels. Each view also marks space behind the surface as solid, so a
thin wall seen from both sides grows, holes shrink and edges go round.

**Instead:** use the voxel mesh only as a first guess. Then move its surface until it explains the raw points,
with three rules:

1. A point may pull only on surface that faced the camera that saw it. The two sides of a thin wall can then
   never be mixed.
2. Each point counts by its real uncertainty, which is long along the viewing ray and short across it.
3. The surface prefers to be flat or sharply bent, not slightly round everywhere.

**Simulation** (a 2D cross-section, same points for both methods, errors in mm):

| Case | Method | 1.2 mm wall | 6 mm slot | Sharp corner |
|---|---|---|---|---|
| Good positions (0.05 mm random) | voxels | +1.33 | −0.63 | 0.71 |
| | fitted | **+0.01** | **0.00** | **0.02** |
| Two sides 0.2 mm apart (drift) | voxels | +1.44 | −0.67 | 0.74 |
| | fitted | **+0.17** | **−0.12** | **0.01** |
| Two sides 0.6 mm apart (drift) | voxels | +1.62 | −0.73 | 0.75 |
| | fitted | +0.48 | −0.36 | 0.01 |
| Depth smoothed as stereo does | voxels | +1.35 | −0.91 | 0.91 |
| | fitted | **+0.01** | **0.00** | 0.71 |

- The voxel errors are about the size the engine's own tests show (walls 0.5 to 1.3 mm too thick).
- A 0.6 mm wall also came back within 0.03 mm, so thin sheet metal survives.
- Drift passes straight through to the result. This method needs good tracking and does not replace it.
- Stereo smoothing keeps corners round. Sharp edges have to come from the laser points or the pictures.

**After that works:** compare the mesh with the camera pictures themselves and adjust both the mesh and the
camera positions ([Delaunoy and Pollefeys 2014](https://openaccess.thecvf.com/content_cvpr_2014/papers/Delaunoy_Photometric_Bundle_Adjustment_2014_CVPR_paper.pdf),
[Vu 2009](https://hal-enpc.archives-ouvertes.fr/hal-00834903)). For a ± at every point, see
[Stochastic Poisson Reconstruction](https://arxiv.org/abs/2206.15236) and its
[neural version](https://arxiv.org/abs/2309.11993).

**How it differs from what was tried:** other voxel weights and sizes are closed in `ENGINE_PLAN.md`. "Refine
from the images" moves the mesh using the dot pattern, which the real scanner does not have. This uses every
raw point and does not average across the two sides.

## 4. Method 2: the scan calibrates the scanner, with a caliper reading

**Idea:** solve the lens values, the angle and distance between the cameras, the scanner's path and the part
together in every scan. The app then asks for the one caliper measurement that would remove the most
uncertainty: "Measure across these two edges." The reading enters with its own ±, never as exact.

**Simulation** (900 mm unknown panel, 60 pictures, typical error over 6 trials):

| | Shape error | 870 mm length error |
|---|---|---|
| Calibration believed, as today | 1.06 mm | 3.4 mm (0.39 %) |
| Solved in the scan | 0.10 mm | 0.27 mm (0.03 %) |
| + 1 caliper reading | 0.08 mm | 0.16 mm (0.02 %) |
| + 3 caliper readings | 0.06 mm | 0.12 mm (0.014 %) |

The starting calibration was off by about 0.45 px in focal length and 0.015° between the cameras. With errors
three times larger, the result after three readings was almost the same (0.13 mm). That is the "any hardware"
claim in its simplest form.

- **The caliper is the limit.** A 0.03 mm error on a 140 mm reading is 0.02 %. A reading twice as long halves
  the length error it leaves.
- **Turning the scanner upside down did not clearly help.** In theory it separates the scanner's errors from
  the part's shape ([Evans, Hocken and Estler 1996](https://www.nist.gov/node/744211)). My trials showed no
  reliable gain, so I would not build on it.
- **It needs points it can find again.** The simulation had 900. Bare metal has few, so they must come from
  around the part: any textured sheet under it, such as a printed page or newspaper, mapped during the scan.
  Hexagon sells a version of this idea, with a
  [target backdrop instead of stickers](https://hexagon.com/products/marvelscan).

**Papers:** [Teichman 2013](https://www.roboticsproceedings.org/rss09/p27.html) and
[Zhou and Koltun 2014](https://openaccess.thecvf.com/content_cvpr_2014/papers/Zhou_Simultaneous_Localization_and_2014_CVPR_paper.pdf)
calibrate depth cameras from ordinary scans. [Schöps 2020](https://arxiv.org/abs/1912.02908) shows that standard
lens models leave a fixed depth error that averaging does not remove.
[Calibration Wizard](https://arxiv.org/abs/1811.03264) computes the most useful next view.
[Colosimo 2015](https://re.public.polimi.it/handle/11311/972841) corrects dense optical data with a few accurate
contact points. I found no paper that puts a handheld line laser, stereo cameras and a motion sensor into one such
solve.

This extends the open items X21 and X22 in `ENGINE_PLAN.md`.

## 5. Method 3: fit the laser to all pixels

**Today:** each picture gives one centre per laser line. If one side of the line falls on something brighter (a
scratch, a glint, a paint edge), the centre shifts toward it and the depth is wrong.

**Instead:** for each small patch of surface, take every picture in which a laser passed near it. Find the one
height and brightness map that explain all those pixels together. A bright scratch is then explained as
brightness, not height.

**Simulation** (25 pictures, 0.05 mm position noise, errors in mm):

| Surface | Scatter of one picture | Line centres averaged | All pixels fitted |
|---|---|---|---|
| Plain | 0.10 | 0.04 | 0.02 |
| Bright/dark edge | 0.51 | 0.08 | 0.04 |
| Machined marks | 0.40 | 0.20 | **0.05** |
| Glinting metal | 0.64 | 0.25 | **0.11** |

- **It does not explain the 0.8 mm crossing error** (tested on the recorded scans, 2026-12-16). Glints are not what
  makes the lines miss each other there. The calibration is: the angle between the cameras changes while the scanner
  is in use, and the laser sheets in the scans differ from the stored ones (`VALIDATION.md`, "A scan mends its own
  calibration"). The method still lowers the scatter in the simulator, but it waits until that error is gone.
- It still won when the fit assumed a line width 20 to 25 % wrong.
- Twenty-five pictures per patch is about 3 to 6 passes at the hand speeds recorded so far.

**Papers:** [Curless and Levoy 1995](https://graphics.stanford.edu/papers/spacetime/) showed these errors and fixed
them for a fixed scanner by following each point through time. [TurboSL 2024](https://www.dgp.toronto.edu/turbosl)
and [Neural Fields for Structured Light 2023](https://imaging.cs.cmu.edu/nfsl) fit the raw pictures directly, and
TurboSL also predicts its own error per pixel. Extending this to a moving handheld scanner is the new step.
Laser speckle also averages out only over different views: a moving diffuser cut its error by
[up to 63 %](https://www.acin.tuwien.ac.at/file/publications/iat/pre_post_print/csencsics_2022_I2MTC.pdf), and hand
motion should have a similar effect for free.

**A free live check:** each laser point can be measured three ways (left camera and laser, right camera and laser,
both cameras). Where the three disagree, the point is suspect and can count for less.

## 6. Method 4: scan until accurate

The solve in section 4 also predicts its own error. In the simulation, 75 to 100 % of the length errors fell within
two of its predicted sigmas, depending on the case (95 % would be ideal), so the prediction is usable but needs
work. Shown live, it changes how the product is used:

- The part is coloured by expected error, with the next best move: "two more passes here, from the left."
- The user sets a tolerance, and the app says when the scan has reached it, or that this hardware cannot.
- Each dimension comes with a ± that has been tested, which none of the claims in section 2 offer.
- **Any hardware:** other cameras and lasers plug in with rough starting values. The app works out what they can
  reach and says so.

The risk is a ± that is too small. `VALIDATION.md` already found fits that were too sure because neighbouring points
share errors. It has to be checked against real reference parts before anyone sees it.

## 7. Further ideas, not tested

| Idea | Why it is interesting | Catch |
|---|---|---|
| **A known block beside the part** (a 1-2-3 block or gauge block) | Scanning both under the same conditions lets the known error be subtracted, as [ISO 15530-3](https://www.iso.org/standard/53627.html) does for coordinate measuring machines | I found no one applying it to handheld scanners; the block must resemble the part |
| **LED ring for fine detail** | Shading gives surface direction, which is sharp where depth is noisy; combining both is proven ([Nehab 2005](https://gfx.cs.princeton.edu/pubs/Nehab_2005_ECP/NehEtAl05.pdf)). Rev2 already plans LED rings | Needs LEDs switched one by one; check patent US8294958 first |
| **A phone or TV as a light for glossy panels** | Reflections of a known pattern show very small dents, and [Willomitzer 2020](https://arxiv.org/abs/1907.10700) did it with a mobile device and no calibration beforehand | Best for nearly flat glossy surfaces; check patent US11336883B2 |
| **Alternating bright and dark pictures** | Black and shiny areas in one pass | Halves the useful picture rate |

## 8. What to do, in order

| Step | Work | Continue only if |
|---|---|---|
| 1 | **Find out if method 3 is right**, using the recorded scans. *Done 2026-12-16: it is not the cause of that error; the calibration is* | the 0.8 mm crossing error at least halves (it did not) |
| 2 | Fit the mesh to the raw points, on the simulator's 3D scenes and then a recorded scan | wall and hole errors at least halve, and no thin part is lost |
| 3 | Self-calibration with caliper readings, on a textured sheet. *A first part, from the scan's own laser lines, is built (FEATURE_PLAN X4s)* | a real 1 m length is within 0.05 % |
| 4 | All-pixel laser fit in the engine (step 1 did not pass: later, if at all) | better on every scorecard scene |
| 5 | The error map and tested ± | the ± holds 95 times out of 100 on real parts |
| 6 | **Publish the proof:** granite plate, gauge blocks, ring gauge, 1 m bar, with all raw data | – |

Step 1 came first because it was small, needed no new hardware and tested the main open question. Step 6 is what would
make this a real option in the market: buyers have claims from everyone and measurements from almost no one.

**What software cannot fix:**

- light that never reaches the camera: deep holes, mirrors, very black paint;
- red laser lines on shiny metal will stay noisier than the blue ones most competitors use;
- 60 mm between the cameras makes every pixel error count more than on a wider scanner;
- the live tracking loss, which has to be solved first for any of this to reach a user.

So rev2's wider, stiffer camera pair still pays off. These methods make each hardware step count for more.

## 9. Limits of this study

- The simulations are simple: 2D for the mesh and the laser, matched points for the calibration. They use 6 to 40
  trials each, and the light and noise settings are my assumptions.
- The laser fit was given the correct line shape, apart from the width test. The mesh test had no wrong matches.
- I read the key parts of the papers behind the main numbers. For the others I relied on abstracts and summaries.
- The makers' claims and prices in section 2 come from search summaries of the linked pages, which blocked my direct
  check. Confirm them before quoting them.
- Patents were not reviewed. Methods 2 to 4 and the LED ring need a check before anything is sold.
