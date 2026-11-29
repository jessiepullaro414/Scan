"""Scans of reference artefacts turned into the accuracy standards' numbers (``ohs.inspect.verify``).

Usage (from ``software/``)::

    python tools/verify_scan.py my_check.toml [--out folder] [--name stem]

It reads a small description (TOML, or the same as JSON), fits the shapes on the scans the app
made, and writes ``<stem>.md`` (a section in the style of ``VALIDATION.md``) and ``<stem>.json``
(the same numbers) into ``--out`` (default: the description's folder; ``stem`` defaults to the
description's name plus ``_report``). The app need not be running: the scans are read from their
files. It prints the Markdown too. Exit status 0 when every shape was found, 1 when some were not
(they are listed in the report under "Not measured"), 2 when the description cannot be used.

**The scans.** A scan made by the app keeps its result in its project folder:
``<project>/scans/<scan>/result/mesh.ply`` (the mesh, with each vertex's sigma and the filled faces
marked; the best choice), ``mesh.stl``, ``mesh.obj`` (when exported), and the laser points
``laser_points.ply`` (a point cloud). The viewer's download of the mesh is the same ``mesh.ply``.
Any of them may be named; paths are relative to the description file. Filled faces and points
without a measurement are never used.

**Where a shape is.** Each shape is given by a *seed*, a point on or near it in the scan's own
coordinates (mm, as the viewer shows them: hover or click on the mesh and read the point), and a
*radius*: the points within that distance of the seed are the shape's candidates. The points that
lie off the fitted shape (the bar a ball is glued to, the table, a gauge block standing on a plate)
are set aside and counted in the report. Per shape, optional: ``shell_mm`` (how far a point may
lie from the shape and still count; default the larger of 0.5 mm and 8 times the points' robust
spread), ``outlier_share`` (the share of points the standards allow to drop as outliers, at most
0.1; default 0, none), ``fit`` (``"sphere"``, ``"plane"``, ``"cylinder"`` or ``"edge"``: a hole's
edge on the mesh, as the Fit tool's Hole), and ``grow = true`` (a plane or a cylinder grown from the
face nearest the seed, as the Fit tool does, instead of the radius).

**A complete example** (every key the tool knows; ``#`` starts a comment)::

    title = "Home kit on rev1, first round"
    date = "2026-12-05"
    scanner = "rev1, standard quality"
    surface = "balls and plate dusted with a matt spray, coat 0.010 mm by calipers"
    temperature_c = 21.5        # the room next to the artefacts during the scans
    temperature_u_c = 1.0       # how well the bar's temperature is known (default 1 K)

    [limits]                    # optional: a claimed maximum error per quantity (mm)
    sphere_spacing = 0.10
    probing_size = 0.10

    [artefacts.ball_a]          # one 25.4 mm grade 25 ball
    kind = "sphere"
    diameter_mm = 25.400        # the ball's nominal (grade 25: within 0.0025 mm)
    diameter_u_mm = 0.0025
    form_mm = 0.0006            # its sphericity (grade 25)
    form_u_mm = 0.005           # the coat's unevenness dominates: write your estimate
    coat_mm = 0.010             # the matt coat, from calipers before and after
    coat_u_mm = 0.005
    band = "all"                # the probing form band: "all" points, or "95" %
    # material = "steel"        # optional: the diameter taken to the temperature

    [artefacts.ball_b]
    kind = "sphere"
    diameter_mm = 25.400
    diameter_u_mm = 0.0025
    coat_mm = 0.010
    coat_u_mm = 0.005

    [artefacts.bar]             # the two balls on a carbon tube
    kind = "ball_bar"           # sphere spacing; "long_bar" for the length over the part
    ends = ["ball_a", "ball_b"] # two sphere (or hole) artefacts
    length_mm = 250.120         # centre to centre, measured at measured_at_c
    length_u_mm = 0.03          # calipers
    measured_at_c = 20.5
    material = "carbon"         # or alpha_per_k = 0.5e-6 (and alpha_u_per_k)

    [artefacts.plate]
    kind = "flat"
    flatness_mm = 0.005         # the plate's grade
    flatness_u_mm = 0.005
    band = "all"                # or "95"

    [artefacts.block]           # a gauge block standing on the plate
    kind = "step"
    height_mm = 10.000
    height_u_mm = 0.001
    material = "steel"

    [artefacts.hole6]           # a reamed hole, the largest pin gauge that goes in
    kind = "hole"               # or "pin" for a pin gauge scanned as a boss
    diameter_mm = 6.000
    diameter_u_mm = 0.005
    coat_mm = 0.010
    coat_u_mm = 0.005

    [[scans]]
    name = "position 1: bar across, near"
    file = "P1/scans/s1/result/mesh.ply"
    [scans.shapes]
    ball_a = { seed = [-120.0, 4.0, 310.0], radius_mm = 16.0 }
    ball_b = { seed = [130.0, 2.0, 305.0], radius_mm = 16.0, outlier_share = 0.03 }

    [[scans]]
    name = "position 2: plate and block"
    file = "P1/scans/s2/result/mesh.ply"
    [scans.shapes]
    plate = { seed = [0.0, 0.0, 300.0], radius_mm = 60.0 }
    block = { top = { seed = [80.0, 0.0, 290.0], radius_mm = 8.0 }, base = { seed = [110.0, 0.0, 300.0], radius_mm = 12.0 } }
    hole6 = { seed = [-40.0, 10.0, 300.0], radius_mm = 5.0 }   # fit "edge": a hole's edge on the mesh

What each kind gives: ``sphere``: the probing form and size errors; ``ball_bar`` / ``long_bar``:
the sphere spacing / length measurement error in every scan where both ends were found; ``flat``:
flatness; ``step``: the step height between its ``top`` and ``base`` planes; ``hole`` / ``pin``:
the diameter (a hole by its edge by default, a pin by a cylinder). Several scans of the same
artefact are several positions, summarised as the standards do (the largest error and the spread).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_SOFTWARE = Path(__file__).resolve().parents[1]
if str(_SOFTWARE) not in sys.path:
    sys.path.insert(0, str(_SOFTWARE))

from ohs.inspect.verify import report_markdown, run  # noqa: E402


def read_description(path: Path) -> dict:
    """The description as a dict, from TOML (``.toml``) or JSON (anything else)."""
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".toml":
        try:
            import tomllib
        except ImportError:  # Python 3.10
            raise ValueError("reading TOML needs Python 3.11 or later: write the description as JSON") from None
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"{path.name} is not valid TOML: {e}") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path.name} is not valid JSON: {e}") from None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Turn scans of reference artefacts into the accuracy standards' numbers.")
    ap.add_argument("description", type=Path, help="the description file (.toml or .json)")
    ap.add_argument("--out", type=Path, default=None, help="folder for the report (default: the description's)")
    ap.add_argument("--name", default=None, help="file name stem of the report (default: <description>_report)")
    ap.add_argument("--quiet", action="store_true", help="do not print the report")
    a = ap.parse_args(argv)
    try:
        if not a.description.is_file():
            raise ValueError(f"no description file at {a.description}")
        doc = read_description(a.description)
        out = run(doc, a.description.resolve().parent)
    except ValueError as e:
        print(f"verify_scan: {e}", file=sys.stderr)
        return 2
    folder = a.out or a.description.resolve().parent
    folder.mkdir(parents=True, exist_ok=True)
    stem = a.name or f"{a.description.stem}_report"
    md = report_markdown(out)
    (folder / f"{stem}.md").write_text(md, encoding="utf-8")
    (folder / f"{stem}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    if not a.quiet:
        sys.stdout.buffer.write((md + "\n").encode("utf-8"))
        sys.stdout.flush()
    return 1 if out["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
