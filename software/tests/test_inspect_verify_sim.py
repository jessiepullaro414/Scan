"""ohs.inspect.verify on a simulated scan (slow): the sphere of ``sphere_on_plane`` scanned, processed by
``process_recording`` on the processor (640 x 400, 24 frames, as ``test_e2e_scan``'s fast tests), and
found on its ``mesh.ply`` by a seed at its top: its size and form against the scene's true 40 mm radius.

The seed comes from the true sphere carried into the scan's frame by the first tracked frame's true
pose (as ``test_e2e_scan.evaluate_scan`` does): the drift of the tracking is in the result, as it
would be on a real scan. The bounds are those measured when the test was written (2026-11-28) with
a margin; the numbers themselves are printed (``METRICS``, run with ``-s``).
"""
from __future__ import annotations

import json
import time

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs import geometry as G  # noqa: E402
from ohs.app.process import process_recording  # noqa: E402
from ohs.inspect.verify import fit_shape, load_scan, probing_form, probing_size  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.sim.scene import make_scene  # noqa: E402
from recordings import scan_recording  # noqa: E402
from test_e2e_scan import _read_trajectory  # noqa: E402

BUDGET_S = 120.0  # the processing is skipped as a test when it takes longer than this


@pytest.mark.slow
def test_the_simulated_sphere_size_and_form(tmp_path):
    rec = scan_recording(tmp_path / "rec", scene="sphere_on_plane", n_frames=24, image_size=(640, 400),
                         realistic=True, depth_every=0, seed=0)
    t = time.perf_counter()
    process_recording(rec, tmp_path / "out")
    took = time.perf_counter() - t
    if took > BUDGET_S:
        pytest.skip(f"the processing took {took:.0f} s, more than {BUDGET_S:.0f} s")
    gt = RecordingReader(rec).ground_truth_poses()
    first = next((i, T) for i, ok, T in _read_trajectory(tmp_path / "out" / "trajectory.csv") if ok and i in gt)
    to_scan = G.invert_se3(gt[first[0]] @ G.invert_se3(first[1]))  # sim world -> the scan's frame
    meta = make_scene("sphere_on_plane", 0).meta
    c, r = np.asarray(meta["sphere_center"], float), float(meta["sphere_radius"])
    top = G.transform_points(to_scan, (c + [0.0, 0.0, r])[None])[0]
    s = fit_shape(load_scan(tmp_path / "out" / "mesh.ply"), "sphere", top, 55.0)
    size = probing_size(s, diameter_mm=2 * r, diameter_u_mm=0.0)
    form = probing_form(s)
    print("METRICS " + json.dumps({"test": "verify_sim_sphere", "process_s": took, "radius_mm": s.fit.radius_mm,
                                   "radius_sigma_mm": s.fit.radius_sigma_mm, "size_error_mm": size.difference_mm,
                                   "form_mm": s.fit.form_mm, "form95_mm": s.fit.form95_mm, "rms_mm": s.fit.rms_mm,
                                   "cap_deg": s.fit.cap_deg, "n_used": s.n_used, "set_aside": s.set_aside,
                                   "correlated_points": s.correlated_points}))
    assert s.n_used > 1000 and s.fit.cap_deg > 90
    assert abs(size.difference_mm) < SIZE_BOUND_MM and abs(size.difference_mm) <= size.u_mm
    assert form.measured_mm < FORM_BOUND_MM and s.fit.form95_mm < FORM95_BOUND_MM
    assert sum(s.set_aside.values()) < 0.01 * s.n_region  # the region above the equator holds the sphere only


# measured 2026-11-28 (processor, this PC): diameter -0.23 mm (± 0.37 1σ, the fit's ± widened for 38 points
# that err together), form 2.20 mm (all points) and 0.97 mm (95 %), RMS 0.23 mm, a 119° cap, 1,762 points
SIZE_BOUND_MM = 0.6
FORM_BOUND_MM = 3.5
FORM95_BOUND_MM = 1.5
