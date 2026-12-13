"""DeviceManager + Studio with the camera source: a fake camera and the real Pico firmware logic.

``FakeCamera`` and ``SimPico`` come from test_app_live.py (``SimPico`` runs ``firmware/main.py``
behind an in-memory serial port, so the host client speaks the real protocol). The camera sends
a rendered simulator frame over and over, with that recording's calibration as the configured
one. Covered: emitters follow the scan (scan profile on start, off on pause, user levels kept
for resume, off on stop / disconnect / shutdown / camera loss), connecting without a Pico (a
warning, no emitters, no IMU), the trigger (short press: start / pause / resume, long press:
stop) and the replay IMU/event feed of looped recordings.
"""
from __future__ import annotations

import csv
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("open3d")

from test_app_live import FakeCamera, SimPico  # noqa: E402

from ohs.app.config import Config  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.server.devices import ReplayFeed  # noqa: E402
from ohs.server.protocol import ApiError  # noqa: E402
from ohs.server.studio import Studio  # noqa: E402
from recordings import scan_recording  # noqa: E402


@pytest.fixture(scope="module")
def sim_rec(tmp_path_factory) -> Path:
    return scan_recording(tmp_path_factory.mktemp("devrec") / "rec", n_frames=3, image_size=(640, 400), seed=5,
                               depth_every=0)


class DyingCamera(FakeCamera):
    """Stops working after ``die_after`` frames, like an unplugged camera."""

    def __init__(self, *a, die_after: int = 10**9, **kw) -> None:
        super().__init__(*a, **kw)
        self.die_after = die_after

    def read(self, timeout: float = 1.0):
        if self.n_read >= self.die_after:
            raise RuntimeError("camera 0 delivered no frame for 3.0 s")
        return super().read(timeout)


def _studio(tmp_path: Path, sim_rec: Path, pico: SimPico | None = None, die_after: int = 10**9):
    cfg = Config()
    cfg.paths.calibration = str(sim_rec / "calibration.json")
    f = RecordingReader(sim_rec).frame(0)
    cam = DyingCamera(size=(640, 400), fps=30.0, images=(f.left, f.right), die_after=die_after)

    def pico_factory(_cfg):
        if pico is None:
            raise ConnectionError("no Pico found (USB VID 0x2E8A); set PicoParams.port")
        return pico.pico()

    st = Studio(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                data_dir=tmp_path / "data", config_path=tmp_path / "config.toml",
                camera_factory=lambda _cfg: cam, pico_factory=pico_factory)
    st.startup()
    return st, cam


def _wait(cond, timeout: float = 20.0, what: str = "condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def _last_emit(sp: SimPico) -> str:
    return sp.emits()[-1] if sp.emits() else ""


def test_emitters_follow_the_scan_and_go_off(tmp_path, sim_rec):
    sp = SimPico()
    st, cam = _studio(tmp_path, sim_rec, pico=sp)
    try:
        code, dev = st.connect("camera")
        assert code == 200 and dev["source"] == "camera" and dev["camera"]["connected"]
        pico = dev["pico"]
        assert pico["connected"] and pico["firmware"].startswith("ohs-fw") and pico["imu"] == "LSM6DSOX"
        assert pico["emitters"] == {"vertical": 0.0, "horizontal": 0.0, "dots": 0.0}
        assert dev["calibration"]["loaded"] and dev["calibration"]["image_size"] == [640, 400] and dev["imu_stream"]
        _wait(lambda: st.devices.state()["imu_temp_c"] == 30.1, what="the IMU temperature")  # firmware 1.1 C lines
        dev = st.set_emitters({"vertical": 40})
        assert dev["pico"]["emitters"]["vertical"] == 40.0 and _last_emit(sp) == "EMIT 40 0 0"
        pid = st.projects.create("Camera scan")["id"]
        assert st.start_scan(pid)["state"] == "scanning"
        assert _last_emit(sp) == "EMIT 100 100 100"  # the [emitters] scan profile
        s = st.session
        _wait(lambda: s.n_recorded > 15 and s.n_processed > 3, what="recorded and processed frames")
        assert st.status_message()["emitters"] == {"vertical": 100.0, "horizontal": 100.0, "dots": 100.0}
        st.pause_scan()
        assert _last_emit(sp) == "EMIT 0 0 0" and st.session_state()["state"] == "paused"
        n = s.n_recorded
        time.sleep(0.3)
        assert s.n_recorded == n  # paused: nothing recorded
        st.set_emitters({"dots": 50})  # stored for the resume, not switched on while paused
        assert _last_emit(sp) == "EMIT 0 0 0"
        st.resume_scan()
        assert _last_emit(sp) == "EMIT 100 100 50"
        _wait(lambda: s.n_recorded > n + 5, what="frames after resume")
        scan = st.stop_scan()["scan"]
        assert _last_emit(sp) == "EMIT 0 0 0" and scan["status"] == "recorded" and scan["n_frames"] > 20
        rec = st.projects.recording_dir(pid, scan["id"])
        with open(rec / "events.csv", newline="", encoding="utf-8") as fh:
            events = [(r["kind"], r["value"]) for r in csv.DictReader(fh)]
        assert ("session", "pause") in events and ("session", "resume") in events
        assert len(RecordingReader(rec).imu_arrays()["t_host"]) > 100  # the Pico's IMU was recorded
        # ... and its temperature: the latest reading handed over at the start, then about 1 Hz
        temp = RecordingReader(rec).temperature()
        assert len(temp["celsius"]) >= 1 and np.all(temp["celsius"] == 30.1)
        assert RecordingReader(rec).meta["temperature_c"]["first"] == 30.1
        # the next scan starts from the profile again; shutting down while scanning saves it, emitters off
        st.start_scan(pid)
        assert _last_emit(sp) == "EMIT 100 100 100"
        _wait(lambda: st.session is not None and st.session.n_recorded > 5, what="second scan frames")
        sid = st.session.scan_id
        st.shutdown()
        assert _last_emit(sp) == "EMIT 0 0 0" and all(d == 0 for d in sp.duties())
        assert st.projects.get_scan(pid, sid)["status"] == "recorded" and cam.closed
    finally:
        st.shutdown()
        sp.close()


def test_camera_without_pico_connects_with_a_warning(tmp_path, sim_rec):
    st, _ = _studio(tmp_path, sim_rec, pico=None)
    try:
        code, dev = st.connect("camera")
        assert code == 200 and dev["connected"] and dev["pico"]["connected"] is False and dev["pico"]["firmware"] is None
        assert any("control board (Pico or ESP32) was not found" in w and "firmware" in w for w in dev["warnings"])
        assert dev["imu_stream"] is False and dev["pico"]["error"]
        assert st.set_emitters({"vertical": 30})["pico"]["emitters"]["vertical"] == 0.0  # ignored, no error
        pid = st.projects.create("No Pico")["id"]
        st.start_scan(pid)
        assert st.session.use_imu is False
        _wait(lambda: st.session.n_processed > 2, what="processed frames")
        assert st.stop_scan()["scan"]["n_frames"] > 0
        with pytest.raises(ApiError) as e:
            st.connect("usb")
        assert e.value.status == 400 and e.value.hint
    finally:
        st.shutdown()


def test_camera_loss_stops_and_saves_the_scan(tmp_path, sim_rec):
    sp = SimPico()
    st, cam = _studio(tmp_path, sim_rec, pico=sp, die_after=120)  # ~4 s at 30 fps: the scan is running by then
    try:
        st.connect("camera")
        pid = st.projects.create("Unplugged")["id"]
        sid = st.start_scan(pid)["scan_id"]
        assert _last_emit(sp) == "EMIT 100 100 100"
        _wait(lambda: not st.devices.connected, timeout=20, what="the device to drop")
        _wait(lambda: st.session is None, timeout=10, what="the scan to stop")
        scan = st.projects.get_scan(pid, sid)
        assert scan["status"] == "recorded" and scan["n_frames"] > 0
        assert _last_emit(sp) == "EMIT 0 0 0" and "camera" in (st.devices.last_error or "")
        assert st.devices.state()["error"] and st.session_state()["state"] == "idle"
    finally:
        st.shutdown()
        sp.close()


def test_trigger_short_and_long_presses(tmp_path, sim_rec):
    sp = SimPico()
    st, _ = _studio(tmp_path, sim_rec, pico=sp)
    try:
        st.connect("camera")
        _wait(lambda: (st.devices.launch_check() or {}).get("state") != "running", what="the start-up check")
        pid = st.projects.create("Trigger")["id"]
        sp.press(0.08)  # all off: the lasers and dots light to aim (X3), no scan
        _wait(lambda: _last_emit(sp) == "EMIT 100 100 100", what="the aim light")
        assert st.session is None
        st.last_project = pid
        sp.press(0.08)  # short, lit: start in the last project
        _wait(lambda: st.session is not None and st.session.state == "scanning", what="trigger start")
        _wait(lambda: st.session.n_recorded > 5, what="frames")
        sp.press(0.08)  # short: pause
        _wait(lambda: st.session is not None and st.session.state == "paused", what="trigger pause")
        sp.press(0.08)  # short: resume
        _wait(lambda: st.session is not None and st.session.state == "scanning", what="trigger resume")
        sp.press(1.2)  # long: stop
        _wait(lambda: st.session is None, what="trigger stop")
        scans = st.projects.get(pid)["scans"]
        assert len(scans) == 1 and scans[0]["status"] == "recorded" and _last_emit(sp) == "EMIT 0 0 0"
    finally:
        st.shutdown()
        sp.close()


def test_firmware_switching_off_by_itself_is_told_and_nothing_relights(tmp_path, sim_rec):
    """Review F1: the firmware stops the motion sensor and switches every emitter off after a failed
    sensor read (``E imu-read ...``, ``L emitters-off exception``). The app says so once, shows the
    levels at 0, stops counting on the motion sensor, and never lights an emitter again by itself."""
    sp = SimPico()
    st, _ = _studio(tmp_path, sim_rec, pico=sp)
    told: list[tuple[str, str]] = []
    try:
        st.connect("camera")
        real_notify = st.devices._notify
        st.devices._notify = lambda level, msg: (told.append((level, msg)), real_notify(level, msg))
        st.set_emitters({"vertical": 50, "horizontal": 50, "dots": 50})
        assert _last_emit(sp) == "EMIT 50 50 50" and st.devices.imu_available()
        real_read = sp.imu.read_raw
        calls = {"n": 0}

        def failing_read():
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError(5, "EIO")
            return real_read()

        sp.imu.read_raw = failing_read
        _wait(lambda: [m for lv, m in told if lv == "warn"], timeout=2.0, what="a warning")
        warns = [m for lv, m in told if lv == "warn"]
        assert len(warns) == 1 and "lasers" in warns[0] and "motion sensor" in warns[0], warns
        assert not st.devices.imu_available() and st.devices.state()["imu_stream"] is False
        assert st.devices.emitter_levels() == {"vertical": 0.0, "horizontal": 0.0, "dots": 0.0}
        time.sleep(0.5)
        assert all(d == 0 for d in sp.duties()) and _last_emit(sp) == "EMIT 50 50 50"  # nothing switched back on
        assert len([m for lv, m in told if lv == "warn"]) == 1  # one warning, not one per loop pass
    finally:
        st.shutdown()
        sp.close()


def test_port_in_use_by_another_program_is_said_so(tmp_path, sim_rec):
    """Review F3: a port another program holds open (Thonny, a serial monitor) is not 'not found'."""
    import serial

    class BusyPico:
        def open(self):
            raise serial.SerialException("could not open port 'COM5': PermissionError(13, 'Access is denied.', None, 5)")

        def close(self):
            pass

    st, _ = _studio(tmp_path, sim_rec, pico=None)
    st.devices.pico_factory = lambda _cfg: BusyPico()
    try:
        code, dev = st.connect("camera")
        assert code == 200 and dev["pico"]["connected"] is False
        assert any("another program" in w for w in dev["warnings"]), dev["warnings"]
        assert not any("was not found" in w for w in dev["warnings"]), dev["warnings"]
        assert "another program" in dev["pico"]["error"]
    finally:
        st.shutdown()


@pytest.mark.parametrize("text", [
    "ClearCommError failed (PermissionError(13, 'Access is denied.', None, 5))",  # pulled out right after opening
    "Pico write failed: WriteFile failed (PermissionError(13, 'Access is denied.', None, 5))",  # gone during HELLO
])
def test_a_board_lost_after_its_port_opened_is_still_not_found(tmp_path, sim_rec, text):
    """Review 2 of F3: only a port that could not be opened is 'in use by another program'; a board that
    goes away after its port opened keeps the old 'not found' words."""
    import serial

    class LostPico:
        def open(self):
            raise serial.SerialException(text)

        def close(self):
            pass

    st, _ = _studio(tmp_path, sim_rec, pico=None)
    st.devices.pico_factory = lambda _cfg: LostPico()
    try:
        code, dev = st.connect("camera")
        assert code == 200 and dev["pico"]["connected"] is False
        assert any("control board (Pico or ESP32) was not found" in w for w in dev["warnings"]), dev["warnings"]
        assert not any("another program" in w for w in dev["warnings"]), dev["warnings"]
    finally:
        st.shutdown()


def test_a_firmware_stop_during_the_connect_is_told(tmp_path, sim_rec):
    """Review 2 of F1: a stop that lands after the board opened but before the app watches it is told once."""
    sp = SimPico()
    st, _ = _studio(tmp_path, sim_rec, pico=sp)
    told: list[tuple[str, str]] = []

    def factory(_cfg):
        p = sp.pico()
        real_open = p.open

        def open_then_stop():
            hello = real_open()
            sp.port.push(b"L emitters-off watchdog\r\n")
            _wait(lambda: p.firmware_stops == 1, timeout=2.0, what="the stop to arrive")
            return hello

        p.open = open_then_stop
        return p

    st.devices.pico_factory = factory
    real_notify = st.devices._notify
    st.devices._notify = lambda level, msg: (told.append((level, msg)), real_notify(level, msg))
    try:
        st.connect("camera")
        _wait(lambda: [m for lv, m in told if lv == "warn"], timeout=2.0, what="a warning")
        time.sleep(0.3)
        warns = [m for lv, m in told if lv == "warn"]
        assert len(warns) == 1 and "heard nothing from the PC" in warns[0], warns
    finally:
        st.shutdown()
        sp.close()


def test_replay_feed_tiles_loop_passes(sim_rec):
    reader = RecordingReader(sim_rec)
    times = reader.times()
    feed = ReplayFeed(reader, loop=True)
    span = feed.span
    assert span == pytest.approx(times[-1] - times[0] + np.median(np.diff(times)))
    per_pass = len(feed.imu_t)
    assert per_pass > 0 and feed.imu_t.min() >= times[0] and feed.imu_t.max() < times[0] + span
    samples, events = feed.take(times[0] + 3 * span - 1e-9)
    t = np.array([s.t_host for s in samples])
    assert len(t) == 3 * per_pass and np.all(np.diff(t) > 0)  # three passes, no overlap, monotonic
    assert events == []  # the trigger events of a sim recording lie outside the looped period
    more, _ = feed.take(times[0] + 3 * span + 0.01)
    assert all(s.t_host > t[-1] for s in more)
    once = ReplayFeed(reader, loop=False)
    s1, e1 = once.take(1e12)
    assert len(s1) == len(reader.imu_arrays()["t_host"])
    assert [e.value for e in e1 if e.kind == "button"] == ["down", "up"]
    assert len([e for e in e1 if e.kind == "temperature"]) == len(reader.temperature()["t_host"]) > 0
    assert once.take(1e12) == ([], [])
