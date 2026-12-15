"""The app compacts a scan's uncompressed recording (``.pgm`` frame files) to PNG when it is idle, and stops when a
scan starts (``ohs.io.recording.RecordingCompactor`` wired in ``ohs.server.studio.Studio``). Every wait is bounded."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from ohs.app import live
from ohs.app.config import Config
from ohs.io import recording as rmod
from ohs.io.recording import RecordingReader

pytestmark = pytest.mark.slow


def _wait(cond, timeout: float = 60.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return bool(cond())


@pytest.fixture
def server(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("open3d")
    requests = pytest.importorskip("requests")
    from ohs.server.app import create_app
    from ohs.server.demo import DemoParams, demo_path, generate_demo
    from ohs.server.testing import ServerThread

    monkeypatch.setattr(live, "_free_bytes", lambda path: 500 << 30)
    generate_demo(demo_path(tmp_path / "demo"), DemoParams(n_frames=12, image_size=(640, 400)))
    cfg = Config()
    cfg.paths.calibration = str(tmp_path / "no-calibration.json")
    app = create_app(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                     data_dir=tmp_path / "data", config_path=tmp_path / "config.toml")
    with ServerThread(app) as srv:
        assert requests.post(srv.url + "/api/device/connect", json={"source": "sim"}, timeout=60).status_code == 200
        pid = requests.post(srv.url + "/api/projects", json={"name": "Pgm"}, timeout=60).json()["id"]
        yield srv, app.state.studio, pid, requests


def _scan(srv, studio, pid, requests, n: int, stop: bool = True) -> Path:
    r = requests.post(srv.url + "/api/scan/start", json={"project_id": pid, "mode": "markerless"}, timeout=60)
    assert r.status_code == 200, r.text
    rec_dir = None
    try:
        assert _wait(lambda: studio.session is not None and getattr(studio.session, "n_recorded", 0) >= n, 60.0)
        rec_dir = Path(studio.session.rec_dir)
    finally:
        if stop or rec_dir is None:
            assert requests.post(srv.url + "/api/scan/stop", timeout=60).status_code == 200
    return rec_dir


def test_a_scan_is_compacted_after_stop_when_the_app_is_idle(server):
    srv, studio, pid, requests = server
    rec = _scan(srv, studio, pid, requests, 3)
    assert _wait(lambda: not rmod.needs_compaction(rec), 120.0)
    meta = rmod._read_meta(rec)
    assert meta["frame_format"] == "png" and meta["compacted"]["done"]
    r = RecordingReader(rec)
    assert len(r) == meta["compacted"]["frames"] >= 3
    assert all(n.endswith(".png") for n in r._files)
    assert not any(p.suffix == ".pgm" for p in (rec / "frames").iterdir())
    r.frame(0)


def test_starting_a_scan_stops_the_compaction(server, monkeypatch):
    srv, studio, pid, requests = server
    gate = threading.Event()
    started: list[str] = []
    real = rmod._convert_one

    def gated(src):
        started.append(src.name)
        gate.wait(60)
        return real(src)

    with studio.compactor.paused():  # nothing compacts scan 1 before the gate is in place
        rec1 = _scan(srv, studio, pid, requests, 2 * rmod.COMPACT_WORKERS + 2)
        monkeypatch.setattr(rmod, "_convert_one", gated)
    try:
        studio.compactor.kick()
        assert _wait(lambda: len(started) >= 1)  # compacting scan 1, a frame in hand
        n_before = len(studio.compactor.results)
        rec2 = _scan(srv, studio, pid, requests, 1, stop=False)  # a second scan starts
        gate.set()
        assert _wait(lambda: len(studio.compactor.results) > n_before)
        assert studio.compactor.results[-1]["stopped"]
        assert rmod.needs_compaction(rec1)  # left for later, readable as it is
        assert len(started) <= 2 * rmod.COMPACT_WORKERS  # no new frame was started after the scan began
        RecordingReader(rec1).frame(0)
    finally:
        gate.set()
        requests.post(srv.url + "/api/scan/stop", timeout=60)
    # the scan stopped: the app is idle again and both recordings are compacted
    assert _wait(lambda: not rmod.needs_compaction(rec1) and not rmod.needs_compaction(rec2), 120.0)


def test_thinning_a_half_compacted_recording_drops_both_files_of_a_dropped_frame(tmp_path, monkeypatch):
    """FEATURE_PLAN R3 on a recording a compaction left half way: a dropped row's other file (the PNG of a .pgm row,
    the pgm file of a .png row whose deletion was stopped) goes too; kept rows keep theirs."""
    import numpy as np

    from ohs.server.keep import _thinning
    from ohs.types import StereoFrame

    base = np.add.outer(np.arange(40), np.arange(96)).astype(np.uint8)
    rec = tmp_path / "scan" / "recording"
    with rmod.RecordingWriter(rec, frame_format="pgm", purpose="scan", app="OpenHandScan Studio") as w:
        for i in range(12):
            w.write_frame(StereoFrame(i, 100.0 + i / 60.0, base + np.uint8(i), base // 2))

    def cut(point, r):
        if point == "csv_replaced":
            raise KeyboardInterrupt("power cut")

    monkeypatch.setattr(rmod, "_compact_step", cut)
    with pytest.raises(KeyboardInterrupt):
        rmod.compact_recording(rec, chunk=6)  # rows 0-5 name PNGs, every pgm file is still there
    monkeypatch.setattr(rmod, "_compact_step", lambda point, r: None)
    for k in (7, 9):  # PNGs of later rows made before a cut (frames.csv still names their pgm files)
        rmod._convert_one(rec / "frames" / f"{k:06d}.pgm")
    plan = _thinning(tmp_path / "scan", {}, Config())
    assert plan["refusal"] is None
    want = {"000001.png", "000003.png", "000005.png", "000007.pgm", "000009.pgm", "000011.pgm",  # dropped rows
            "000001.pgm", "000003.pgm", "000005.pgm", "000007.png", "000009.png"}  # and their other files
    assert set(plan["files"]) == want and len(plan["files"]) == len(want)
