"""A scan is recorded uncompressed (``.pgm`` frame files) while it runs; everything that reads a recording reads it.

``ohs.io.recording`` (module docstring, "Frame files") and ``ohs.app.live.Recorder``: a recording the app makes for
a scan (``meta.json`` ``purpose`` "scan" from OpenHandScan Studio) writes its frames as ``.pgm`` files (the
processor time of PNG compression slowed the live tracking: X4q), unless ``[recording]
uncompressed_while_scanning`` is false or the recording's drive has less free space than
``live.UNCOMPRESSED_MIN_FREE_BYTES`` at the start (then PNG, as before, and the log says so). A drive that runs low
during the scan switches the frames that follow to PNG. Calibration recordings stay PNG.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from ohs.app import live
from ohs.app.config import Config, load_config, render_template
from ohs.io.recording import RecordingReader, RecordingWriter
from ohs.types import Event, StereoFrame

STUDIO_SCAN = {"purpose": "scan", "app": "OpenHandScan Studio", "scan_id": "s1"}
GiB = 1 << 30


def _frames(n: int, w: int = 96, h: int = 40, seed: int = 0) -> list[StereoFrame]:
    rng = np.random.default_rng(seed)
    return [StereoFrame(i, 100.0 + i / 60.0, rng.integers(0, 256, (h, w), dtype=np.uint8),
                        rng.integers(0, 256, (h, w), dtype=np.uint8)) for i in range(n)]


def _assert_same_frames(rec: Path, frames: list[StereoFrame]) -> None:
    r = RecordingReader(rec)
    assert len(r) == len(frames)
    for k, f in enumerate(frames):
        g = r.frame(k)
        assert g.index == f.index and g.t_host == pytest.approx(f.t_host, abs=1e-6)
        assert np.array_equal(g.left, f.left) and np.array_equal(g.right, f.right)


def _files(rec: Path) -> list[str]:
    import csv

    with open(rec / "frames.csv", newline="", encoding="utf-8") as fh:
        return [row["file"] for row in csv.DictReader(fh)]


def _meta(rec: Path) -> dict:
    return json.loads((rec / "meta.json").read_text(encoding="utf-8"))


@pytest.fixture
def plenty_of_disk(monkeypatch):
    monkeypatch.setattr(live, "_free_bytes", lambda path: 500 * GiB)


# --------------------------------------------------------------------------- the writer
def test_the_writer_writes_pgm_files_with_the_same_pixels(tmp_path):
    frames = _frames(5)
    with RecordingWriter(tmp_path / "r", frame_format="pgm") as w:
        for f in frames:
            w.write_frame(f)
    assert _files(tmp_path / "r") == [f"{i:06d}.pgm" for i in range(5)]
    assert sorted(p.name for p in (tmp_path / "r" / "frames").iterdir()) == [f"{i:06d}.pgm" for i in range(5)]
    assert _meta(tmp_path / "r")["frame_format"] == "pgm"
    _assert_same_frames(tmp_path / "r", frames)


def test_a_writer_without_a_format_writes_as_before(tmp_path):
    with RecordingWriter(tmp_path / "r") as w:
        w.write_frame(_frames(1)[0])
    assert _files(tmp_path / "r") == ["000000.png"]
    assert "frame_format" not in _meta(tmp_path / "r")


def test_an_unknown_format_is_refused(tmp_path):
    with pytest.raises(ValueError, match="frame format"):
        RecordingWriter(tmp_path / "r", frame_format="jpg")


def test_the_writer_switches_to_png_for_the_frames_that_follow(tmp_path):
    frames = _frames(6)
    with RecordingWriter(tmp_path / "r", frame_format="pgm") as w:
        for f in frames[:3]:
            w.write_frame(f)
        w.use_png("test", free_bytes=1)
        for f in frames[3:]:
            w.write_frame(f)
    assert _files(tmp_path / "r") == [f"{i:06d}.{'pgm' if i < 3 else 'png'}" for i in range(6)]
    m = _meta(tmp_path / "r")
    assert m["frame_format"] == "mixed" and m["frame_format_switch"]["after_frames"] == 3
    _assert_same_frames(tmp_path / "r", frames)


# --------------------------------------------------------------------------- the recorder
def _record(path: Path, frames, **kw) -> dict:
    rec = live.Recorder(path, **kw)
    for f in frames:
        assert rec.put_frame(f)
    rec.put_event(Event(frames[-1].t_host, "button", "down"))
    return rec.close()


def test_a_studio_scan_is_recorded_uncompressed(tmp_path, plenty_of_disk):
    frames = _frames(8)
    s = _record(tmp_path / "r", frames, meta=STUDIO_SCAN)
    assert s["n_frames"] == 8 and s["error"] is None
    assert _files(tmp_path / "r") == [f"{i:06d}.pgm" for i in range(8)]
    assert _meta(tmp_path / "r")["frame_format"] == "pgm"
    _assert_same_frames(tmp_path / "r", frames)


@pytest.mark.parametrize("meta", [{"purpose": "calib_imu", "app": "OpenHandScan Studio"}, {"purpose": "scan"},
                                  {"purpose": "test"}, None])
def test_other_recordings_stay_as_today(tmp_path, plenty_of_disk, meta):
    """Calibration recordings and recordings not made by the app's scan: PNG files, meta.json as before."""
    _record(tmp_path / "r", _frames(3), meta=meta)
    assert _files(tmp_path / "r") == [f"{i:06d}.png" for i in range(3)]
    assert "frame_format" not in _meta(tmp_path / "r")


def test_the_switch_off_records_png_as_today(tmp_path, plenty_of_disk):
    cfg = load_config(_write(tmp_path / "c.toml", "[recording]\nuncompressed_while_scanning = false\n"))
    assert cfg.recording.uncompressed_while_scanning is False
    _record(tmp_path / "r", _frames(3), meta=STUDIO_SCAN, **live.recorder_budget(cfg))
    assert _files(tmp_path / "r") == [f"{i:06d}.png" for i in range(3)]
    assert "frame_format" not in _meta(tmp_path / "r")


def test_the_switch_is_on_by_default_and_in_the_template(tmp_path):
    assert Config().recording.uncompressed_while_scanning is True
    text = render_template()
    assert "[recording]" in text and "uncompressed_while_scanning = true" in text
    assert load_config(_write(tmp_path / "c.toml", text)) == Config()
    # the default adds nothing to the recorder's arguments (they stay what they were)
    assert live.recorder_budget(Config()) == {"max_bytes": None, "max_seconds": None}


def test_too_little_free_space_at_the_start_records_png_and_says_so(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(live, "_free_bytes", lambda path: live.UNCOMPRESSED_MIN_FREE_BYTES - 1)
    with caplog.at_level(logging.WARNING, logger="ohs.app.live"):
        _record(tmp_path / "r", _frames(3), meta=STUDIO_SCAN)
    assert _files(tmp_path / "r") == [f"{i:06d}.png" for i in range(3)]
    m = _meta(tmp_path / "r")
    assert m["frame_format"] == "png" and "free" in m["frame_format_why"]
    assert any("PNG" in r.getMessage() and "free" in r.getMessage() for r in caplog.records)


def test_the_start_needs_ten_minutes_uncompressed_and_a_margin():
    assert live.UNCOMPRESSED_MIN_FREE_BYTES >= 600 * 2560 * 800 * 60 + live.UNCOMPRESSED_FLOOR_BYTES
    assert live.UNCOMPRESSED_FLOOR_BYTES >= 5 * GiB


def test_a_drive_running_low_during_the_scan_switches_to_png(tmp_path, monkeypatch, caplog):
    free = {"b": 500 * GiB}
    monkeypatch.setattr(live, "_free_bytes", lambda path: free["b"])
    monkeypatch.setattr(live, "DISK_CHECK_S", 0.0)  # check at every frame
    frames = _frames(8)
    rec = live.Recorder(tmp_path / "r", meta=STUDIO_SCAN)
    with caplog.at_level(logging.WARNING, logger="ohs.app.live"):
        for f in frames[:4]:
            rec.put_frame(f)
        t_end = time.monotonic() + 10
        while rec.n_frames < 4 and time.monotonic() < t_end:
            time.sleep(0.01)
        free["b"] = live.UNCOMPRESSED_FLOOR_BYTES - 1
        for f in frames[4:]:
            rec.put_frame(f)
        rec.close()
    names = _files(tmp_path / "r")
    assert names[:4] == [f"{i:06d}.pgm" for i in range(4)]
    assert names[-1].endswith(".png") and all(n.endswith((".pgm", ".png")) for n in names)
    assert _meta(tmp_path / "r")["frame_format"] == "mixed"
    assert any("PNG" in r.getMessage() for r in caplog.records)
    _assert_same_frames(tmp_path / "r", frames)


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- what reads a recording
def _as_pgm(src: Path, dst: Path) -> Path:
    """The same recording written again by the writer with .pgm frame files (IMU, events, calibration copied)."""
    r = RecordingReader(src)
    with RecordingWriter(dst, frame_format="pgm", source=r.meta.get("source", "sim")) as w:
        for k in range(len(r)):
            w.write_frame(r.frame(k))
        w.write_imu(r.imu_samples())
        for e in r.events():
            w.write_event(e)
    for name in ("meta.json", "calibration.json", "imu.csv", "events.csv"):
        if (src / name).exists():
            shutil.copy2(src / name, dst / name)
    if (src / "ground_truth").exists():
        shutil.copytree(src / "ground_truth", dst / "ground_truth")
    meta = _meta(dst)
    meta["frame_format"] = "pgm"
    (dst / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return dst


def test_the_replay_device_reads_a_pgm_recording(tmp_path, plenty_of_disk):
    from ohs.devices.camera import ReplayCamera

    frames = _frames(4)
    _record(tmp_path / "r", frames, meta=STUDIO_SCAN)
    cam = ReplayCamera(tmp_path / "r", realtime=False)
    cam.open()
    try:
        got = [cam.read(timeout=5.0) for _ in range(4)]
    finally:
        cam.close()
    for g, f in zip(got, frames):
        assert g.index == f.index and np.array_equal(g.left, f.left) and np.array_equal(g.right, f.right)


def test_the_demo_counts_pgm_frames(tmp_path):
    from ohs.server import demo

    (tmp_path / "frames").mkdir()
    for name in ("000000.png", "000001.pgm", "000002.pgm"):
        (tmp_path / "frames" / name).write_bytes(b"x")
    assert demo._count_frames(tmp_path) == 3


def test_thinning_a_pgm_recording_keeps_the_frames_standard_uses(tmp_path, plenty_of_disk):
    """FEATURE_PLAN R3 reads frame files by their frames.csv rows, whatever their extension."""
    from ohs.server.keep import _thinning

    sd = tmp_path / "scan"
    _record(sd / "recording", _frames(12), meta=STUDIO_SCAN)
    plan = _thinning(sd, {}, Config())
    assert plan["refusal"] is None
    assert plan["files"] == [f"{i:06d}.pgm" for i in range(12) if i % 2]
    kept = plan["frames_csv"].decode("utf-8").splitlines()[1:]
    assert [ln.split(",")[2] for ln in kept] == [f"{i:06d}.pgm" for i in range(0, 12, 2)]


# --------------------------------------------------------------------------- Make mesh, bit for bit
@pytest.mark.skipif(os.environ.get("OHS_COMPUTE", "").lower() != "cpu",
                    reason="the reference digests are the processor path's (OHS_COMPUTE=cpu)")
def test_make_mesh_gives_the_same_result_from_pgm_frames(tmp_path):
    """The recording of test_app_process_unchanged with .pgm frame files gives what its PNG files give, bit for bit."""
    pytest.importorskip("open3d")
    from test_app_process_unchanged import N, REFERENCE, fingerprint

    from ohs.app.process import ProcessParams, process_recording
    from recordings import scan_recording

    png = scan_recording(tmp_path / "png", n_frames=N, image_size=(640, 400), realistic=True, seed=4, depth_every=0)
    pgm = _as_pgm(png, tmp_path / "pgm")
    assert all(n.endswith(".pgm") for n in _files(pgm))
    a, b = RecordingReader(png), RecordingReader(pgm)
    assert np.array_equal(a.times(), b.times()) and np.array_equal(a.indices, b.indices)
    assert np.array_equal(a.imu_arrays()["gyro"], b.imu_arrays()["gyro"])
    for k in range(len(a)):
        assert np.array_equal(cv2.imread(str(png / "frames" / _files(png)[k]), cv2.IMREAD_GRAYSCALE),
                              cv2.imread(str(pgm / "frames" / _files(pgm)[k]), cv2.IMREAD_GRAYSCALE))
    got = fingerprint(tmp_path / "out_pgm", process_recording(pgm, tmp_path / "out_pgm", params=ProcessParams()))
    ref = fingerprint(tmp_path / "out_png", process_recording(png, tmp_path / "out_png", params=ProcessParams()))
    assert got == ref  # every result file and the report (without timings and paths), from the same frames
    # and the result files are those of the reference (the report's digest moves with the report's own keys)
    assert {k: v for k, v in got.items() if k != "report"} == {k: v for k, v in REFERENCE["default"].items()
                                                                  if k != "report"}


# --------------------------------------------------------------------------- the app, end to end
def test_the_app_records_a_scan_uncompressed(tmp_path, plenty_of_disk):
    """The real server on the simulator: the scan's frames are .pgm files, its meta.json says so."""
    pytest.importorskip("fastapi")
    pytest.importorskip("open3d")
    requests = pytest.importorskip("requests")
    from ohs.server.app import create_app
    from ohs.server.demo import DemoParams, demo_path, generate_demo
    from ohs.server.testing import ServerThread

    generate_demo(demo_path(tmp_path / "demo"), DemoParams(n_frames=12, image_size=(640, 400)))
    cfg = Config()
    cfg.paths.calibration = str(tmp_path / "no-calibration.json")
    app = create_app(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                     data_dir=tmp_path / "data", config_path=tmp_path / "config.toml")
    # the app compacts the recording once it is idle (tests/test_server_compaction.py): not while this test looks
    with ServerThread(app) as srv, app.state.studio.compactor.paused():
        assert requests.post(srv.url + "/api/device/connect", json={"source": "sim"}, timeout=60).status_code == 200
        pid = requests.post(srv.url + "/api/projects", json={"name": "Pgm"}, timeout=60).json()["id"]
        r = requests.post(srv.url + "/api/scan/start", json={"project_id": pid, "mode": "markerless"}, timeout=60)
        assert r.status_code == 200, r.text
        rec_dir = None
        try:
            for _ in range(200):
                s = app.state.studio.session
                if s is not None and getattr(s, "n_recorded", 0) >= 3:
                    rec_dir = Path(s.rec_dir)
                    break
                time.sleep(0.05)
        finally:
            requests.post(srv.url + "/api/scan/stop", timeout=60)
        assert rec_dir is not None
        names = _files(rec_dir)
        assert names and all(n.endswith(".pgm") for n in names)
        assert _meta(rec_dir)["frame_format"] == "pgm"
        r = RecordingReader(rec_dir)
        assert r.frame(0).left.shape[1] * 2 == r.frame(0).to_sbs().shape[1]
