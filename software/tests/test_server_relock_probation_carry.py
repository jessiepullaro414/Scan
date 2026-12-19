"""The result report of a stage fused at given poses carries the tracked pass's probation of unconfirmed re-locks
(ohs.app.pipeline, "A re-lock on probation").

Straighten and Build the surface fuse again at the poses of the track's tracked frames; that pass tracks nothing, so
its own report has no probation block. Found on the laptop (scan 161108): after Straighten the result report had no
``failures.relock_unproven`` and no ``params.pipeline.relock_probation``, though the tracked pass left 16 frames out.
The stage's report now takes them from the tracked pass (:func:`ohs.app.process.carry_probation`), with the warning.
"""
from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("open3d")
pytest.importorskip("requests")

from ohs.app.config import Config  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.server.app import create_app  # noqa: E402
from ohs.server.testing import ServerThread  # noqa: E402
from recordings import scan_recording  # noqa: E402
from test_server_process_studio import add_scan, base_url, post, run_job  # noqa: E402


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    root = tmp_path_factory.mktemp("probcarry")
    rec = scan_recording(root / "rec", n_frames=12, image_size=(640, 400), realistic=True, seed=4, depth_every=0)
    cfg = Config()
    cfg.paths.calibration = str(root / "no-calibration.json")
    app = create_app(cfg, projects_dir=root / "projects", demo_dir=root / "demo", static_dir=root / "static",
                     data_dir=root / "data", config_path=root / "config.toml")
    with ServerThread(app) as srv:
        yield {"srv": srv, "url": srv.url, "root": root, "studio": app.state.studio, "rec": rec}


def _rewrite(monkeypatch, rec):
    """The tracker's results rewritten (as in test_app_pipeline_relock_probation): frame 3 lost, 4 a re-lock without
    a vote, 6 lost again: 4-5 are left out by the probation."""
    from ohs.track.markerless import MarkerlessTracker

    times = RecordingReader(rec).times()
    lost_t = {round(float(times[k]), 6) for k in (3, 6)}
    relock_t = {round(float(times[4]), 6)}
    orig = MarkerlessTracker.track

    def track(self, depth_mm, intensity=None, t=None, R_prior=None, alt_depth=None):
        res = orig(self, depth_mm, intensity, t, R_prior, alt_depth)
        key = round(float(t), 6)
        if key in lost_t:
            res.ok = False
            res.info["reason"] = "few_inliers"
        elif key in relock_t and res.ok:
            res.info["lost_frames"] = 1
            res.info["imu_judge"] = {"vote": None, "why": "no base pose"}
        return res

    monkeypatch.setattr(MarkerlessTracker, "track", track)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_build_the_surface_result_report_carries_the_tracked_passs_probation(env, monkeypatch):
    _rewrite(monkeypatch, env["rec"])
    pid, sid = add_scan(env, "Probation carried", env["rec"])
    b = base_url(env, pid, sid)
    run_job(env, post(b + "/process/track", {"quality": "standard"}), "process_track")
    sd = env["root"] / "projects" / pid / "scans" / sid
    track = _read(sd / "process" / "track" / "report.json")
    block = track["imu"]["relock_probation"]
    assert block["frames_left_out"] >= 1 and track["failures"]["relock_unproven"] == block["frames_left_out"]
    said = [w for w in track["warnings"] if "left out of the mesh" in w]
    assert len(said) == 1
    run_job(env, post(b + "/process/fuse", {}), "process_fuse")
    for path in (sd / "process" / "fuse" / "report.json", sd / "result" / "report.json"):
        rep = _read(path)
        assert rep.get("poses") == "given", path  # the pass at given poses: nothing tracked there
        assert rep["imu"].get("relock_probation") == block, path
        assert rep["failures"].get("relock_unproven") == block["frames_left_out"], path
        assert rep["params"]["pipeline"].get("relock_probation") is True, path
        assert [w for w in rep["warnings"] if "left out of the mesh" in w] == said, path
