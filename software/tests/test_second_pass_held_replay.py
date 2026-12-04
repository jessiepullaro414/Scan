"""The second-pass helper's replay (``tests/second_pass_sim.py``): with ``held=True`` a recording replayed through the
real server is recorded whole, every frame once and in order, on every run (``HeldReplay``); by default the helper
uses the app's own replay, unchanged. Short simulated recording, no processing."""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
requests = pytest.importorskip("requests")

from ohs.app.config import Config  # noqa: E402
from ohs.devices import camera  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.server.app import create_app  # noqa: E402
from ohs.server.testing import ServerThread  # noqa: E402

N = 24


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    from recordings import scan_recording

    root = tmp_path_factory.mktemp("held-replay")
    rec = scan_recording(root / "rec", scene="bracket", n_frames=N, image_size=(640, 400), realistic=True,
                         depth_every=0, seed=3, overwrite=True)
    cfg = Config()
    cfg.paths.calibration = str(root / "no-calibration.json")
    app = create_app(cfg, projects_dir=root / "projects", demo_dir=root / "demo", static_dir=root / "static",
                     data_dir=root / "data", config_path=root / "config.toml")
    with ServerThread(app) as srv:
        pid = requests.post(srv.url + "/api/projects", json={"name": "Held"}, timeout=60).json()["id"]
        yield {"url": srv.url, "studio": app.state.studio, "pid": pid, "rec": rec}


def _recorded(env, sid) -> RecordingReader:
    return RecordingReader(env["studio"].projects.recording_dir(env["pid"], sid))


def test_a_held_replay_records_every_frame_in_order_on_every_run(env):
    from second_pass_sim import HeldReplay, scan_through_server

    src = RecordingReader(env["rec"])
    want = [int(i) for i in src.indices]
    assert len(want) == N
    real = camera.ReplayCamera
    for run in range(3):
        n0 = len(HeldReplay.opened)
        out = scan_through_server(env["url"], env["rec"], {"project_id": env["pid"], "name": f"Held {run}"}, held=True)
        assert out["status"] == 200, out
        assert len(HeldReplay.opened) == n0 + 1  # the server's camera was the held one
        assert camera.ReplayCamera is real  # and the app's own is back afterwards
        rec = _recorded(env, out["scan_id"])
        assert [int(i) for i in rec.indices] == want, f"run {run + 1}"
        assert list(rec.times()) == list(src.times())  # the recorded frame times, as the recording has them


def test_by_default_the_helper_uses_the_apps_own_replay(env):
    from second_pass_sim import HeldReplay, scan_through_server

    n0 = len(HeldReplay.opened)
    out = scan_through_server(env["url"], env["rec"], {"project_id": env["pid"], "name": "Plain"})
    assert out["status"] == 200, out
    assert len(HeldReplay.opened) == n0  # no held replay was made
    idx = [int(i) for i in _recorded(env, out["scan_id"]).indices]
    assert 0 < len(idx) <= N and idx == sorted(set(idx))  # the plain replay: in order, some frames may be lost
