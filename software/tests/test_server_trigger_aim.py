"""The trigger lights the lasers and dots first, to aim the scanner (the owner, 2026-12-13: "when i press the trigger i
want to turn the laser on").

With a connected scanner that has a control board and nothing running: a short press with every level at 0 switches the
lasers and dots on at the levels a scan starts with, and says what the next press does; a short press while something is
lit starts the scan in the last-used project, or switches them off when no scan can start (and says why); a long press
switches them off. Lit by the trigger, they switch off by themselves after ``AIM_TIMEOUT_S`` without a press (levels set
on the Device page do not). A scan start, a calibration, the self-test, a disconnect and closing the app end the aim
state, so no late switch-off ever reaches a scan; a calibration or the self-test switches the aim light off before it
sets its own levels. No aim while the start-up check after connecting runs, nor with a scan profile of all 0. Without a
control board nothing changes.

The fakes are those of test_server_devices.py (``FakeCamera`` and ``SimPico``, which runs the real firmware behind an
in-memory port). The presses are handed to ``Studio._handle_trigger`` as the events thread does, except in the test of a
real press; the clock is ``Studio._clock``, so nothing sleeps for two minutes.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("open3d")

from test_app_live import FakeCamera, SimPico  # noqa: E402

from ohs.app.config import Config  # noqa: E402
from ohs.app.live import with_laser_scales  # noqa: E402
from ohs.calib import drift as drift_mod  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.server import studio as studio_mod  # noqa: E402
from ohs.server.protocol import ApiError, sentence  # noqa: E402
from ohs.server.studio import Studio  # noqa: E402
from recordings import scan_recording  # noqa: E402

SCAN_LEVELS = (60.0, 40.0, 80.0)  # a scan profile other than the default 100 %, so the levels are seen to come from it
AIM_ON = "EMIT 60 40 80"
OFF = "EMIT 0 0 0"


@pytest.fixture(scope="module")
def sim_rec(tmp_path_factory) -> Path:
    return scan_recording(tmp_path_factory.mktemp("aimrec") / "rec", n_frames=3, image_size=(640, 400), seed=5,
                          depth_every=0)


class _Rig:
    def __init__(self, tmp_path: Path, sim_rec: Path, pico: bool = True, calibrated: bool = True,
                 scan_levels: tuple = SCAN_LEVELS, lasers4: bool = False, drift_gate: threading.Event | None = None) -> None:
        self.sp = (SimPico(channels=5) if lasers4 else SimPico()) if pico else None
        cfg = Config()
        cfg.paths.calibration = str(sim_rec / "calibration.json") if calibrated else str(tmp_path / "none.json")
        cfg.paths.scans_dir = str(tmp_path / "scans")
        cfg.emitters.profiles["scan"] = tuple(scan_levels)
        if lasers4:  # the 4-laser build, own channels, unequal brightness shares
            cfg.lasers.lines = ["vertical", "horizontal", "vertical_2", "horizontal_2"]
            cfg.lasers.own_channels = True
            cfg.lasers.brightness = {"vertical_2": 50.0, "horizontal": 80.0}
        f = RecordingReader(sim_rec).frame(0)
        cam = FakeCamera(size=(640, 400), fps=30.0, images=(f.left, f.right))

        def pico_factory(_cfg):
            if self.sp is None:
                raise ConnectionError("no Pico found (USB VID 0x2E8A); set PicoParams.port")
            return with_laser_scales(self.sp.pico(), cfg)  # as DeviceManager's own factory

        def drift_check(frames, stereo):
            if drift_gate is not None:
                drift_gate.wait(20)
            return drift_mod.drift_check(frames, stereo)

        self.st = st = Studio(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo",
                              static_dir=tmp_path / "static", data_dir=tmp_path / "data",
                              config_path=tmp_path / "config.toml", camera_factory=lambda _c: cam,
                              pico_factory=pico_factory, drift_check=drift_check)
        self.now = 1000.0
        st._clock = lambda: self.now
        self.told: list[tuple[str, str]] = []
        real = st.notify
        st.notify = lambda level, msg: (self.told.append((level, sentence(msg))), real(level, msg))
        st.startup()
        self.connect(wait=drift_gate is None)

    def connect(self, wait: bool = True) -> None:
        """Connect the camera; ``wait``: until the start-up check after connecting has finished (no aim before)."""
        self.st.connect("camera")
        if wait:
            _wait(lambda: (self.st.devices.launch_check() or {}).get("state") != "running", timeout=30,
                  what="the start-up check")

    def press(self, kind: str = "short") -> None:
        """As the events thread hands a press on (an ApiError becomes a warning)."""
        try:
            self.st._handle_trigger(kind)
        except ApiError as e:
            self.st.notify("warn", str(e))

    def emits(self) -> list[str]:
        return self.sp.emits() if self.sp is not None else []

    def last(self) -> str:
        e = self.emits()
        return e[-1] if e else ""

    def levels(self) -> tuple:
        return tuple((self.st.devices.emitter_levels() or {}).values())

    def infos(self) -> list[str]:
        return [m for lv, m in self.told if lv == "info"]

    def close(self) -> None:
        self.st.shutdown()
        if self.sp is not None:
            self.sp.close()


@pytest.fixture
def rig_factory(tmp_path, sim_rec):
    made: list[_Rig] = []

    def make(**kw) -> _Rig:
        r = _Rig(tmp_path / f"r{len(made)}", sim_rec, **kw)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def _wait(cond, timeout: float = 10.0, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


NO_PROJECT_OFF = "The lasers and dots are off now: to scan, choose a project and press Start in the app."
OLD_HINT = "Trigger pressed: choose a project and press Start in the app to begin scanning."


def test_a_short_press_lights_the_scan_levels_then_the_next_starts_the_scan(rig_factory):
    r = rig_factory()
    st = r.st
    pid = st.projects.create("Bracket")["id"]
    st.last_project = pid
    sent: list[tuple] = []
    pico = st.devices._conn.pico
    real_set = pico.set_emitters
    pico.set_emitters = lambda *a, **kw: (sent.append(a), real_set(*a, **kw))[1]
    n = len(r.emits())
    r.press("short")
    assert st.session is None and r.emits()[n:] == [AIM_ON] and r.levels() == SCAN_LEVELS
    assert st.devices._conn.scan_levels is None  # what a later scan uses is not changed
    assert st.devices.state()["pico"]["emitters"] == {"vertical": 60.0, "horizontal": 40.0, "dots": 80.0}  # Device page
    assert r.infos()[-1] == ("The lasers and dots are on: press the trigger again to start scanning in “Bracket”, "
                             "or hold it for 1 s to switch them off.")
    r.press("short")  # lit: the scan starts in the last-used project, as before
    assert st.session is not None and st.session.state == "scanning"
    assert r.emits()[n:] and all(e == AIM_ON for e in r.emits()[n:]), r.emits()[n:]  # never off in between
    assert sent and all(a == SCAN_LEVELS for a in sent), sent  # the same call as a scan's: each laser's share alike
    assert st._aim is None
    st.stop_scan()
    assert r.last() == OFF


def test_when_no_scan_can_start_the_next_press_switches_them_off_and_says_so(rig_factory):
    r = rig_factory()
    st = r.st
    r.press("short")
    assert r.last() == AIM_ON and st.session is None
    assert r.infos()[-1] == ("The lasers and dots are on: the next press of the trigger switches them off; to scan, "
                             "choose a project and press Start in the app.")
    r.press("short")
    assert r.last() == OFF and st.session is None and r.levels() == (0.0, 0.0, 0.0)
    assert r.infos()[-1] == NO_PROJECT_OFF
    # a project that is gone is no project
    pid = st.projects.create("Gone")["id"]
    st.last_project = pid
    st.projects.delete(pid)
    r.press("short")
    assert r.last() == AIM_ON and "choose a project" in r.infos()[-1]
    r.press("short")
    assert r.last() == OFF and st.session is None and st.last_project is None and r.infos()[-1] == NO_PROJECT_OFF


def test_without_a_calibration_it_says_so_and_the_next_press_switches_them_off(rig_factory):
    r = rig_factory(calibrated=False)
    st = r.st
    st.last_project = st.projects.create("Door")["id"]
    r.press("short")
    assert r.last() == AIM_ON and st.session is None
    assert r.infos()[-1] == ("The lasers and dots are on: the next press of the trigger switches them off; to scan, "
                             "calibrate the scanner in Setup first.")
    r.press("short")
    assert r.last() == OFF and st.session is None
    assert r.told[-1] == ("warn", "The scanner is not calibrated yet. Calibrate it in Setup, or try the app with the "
                                  "simulator.")


def test_levels_set_on_the_device_page_and_a_long_press(rig_factory):
    r = rig_factory()
    st = r.st
    st.set_emitters({"vertical": 30})  # lit by hand, no project: a short press switches off
    assert r.last() == "EMIT 30 0 0"
    r.press("short")
    assert r.last() == OFF and st.session is None and r.infos()[-1] == NO_PROJECT_OFF
    # lit by hand with a project: the scan starts, as before
    st.last_project = st.projects.create("Hood")["id"]
    st.set_emitters({"dots": 20})
    r.press("short")
    assert st.session is not None and st.session.state == "scanning"
    st.stop_scan()
    # a long press while idle: off, nothing else (by hand and by the trigger)
    st.set_emitters({"vertical": 30})
    n = len(r.told)
    r.press("long")
    assert r.last() == OFF and st.session is None
    assert [m for _, m in r.told[n:] if "trigger" in m.lower() or "lasers" in m.lower() or "scan" in m.lower()] == []
    r.press("short")
    assert r.last() == AIM_ON
    r.press("long")
    assert r.last() == OFF and st.session is None and st._aim is None


def test_lit_by_the_trigger_they_switch_off_after_the_timeout_and_by_hand_they_do_not(rig_factory):
    r = rig_factory()
    st = r.st
    assert studio_mod.AIM_TIMEOUT_S == 120.0
    r.press("short")
    r.now += studio_mod.AIM_TIMEOUT_S - 0.1
    st._aim_check()
    assert r.last() == AIM_ON
    r.now += 0.2
    st._aim_check()
    assert r.last() == OFF and r.levels() == (0.0, 0.0, 0.0)
    assert r.infos()[-1] == "The lasers and dots switched off by themselves after 2 minutes without a scan."
    n = len(r.told)
    st._aim_check()
    assert r.told[n:] == []  # said once
    # the events thread checks by itself: nothing but the clock moves here
    r.press("short")
    assert r.last() == AIM_ON
    n = len(r.infos())
    r.now += studio_mod.AIM_TIMEOUT_S + 1
    _wait(lambda: any("by themselves" in m for m in r.infos()[n:]), what="the events thread to switch them off")
    assert r.last() == OFF and r.levels() == (0.0, 0.0, 0.0)
    # levels set by hand are not timed out, also when the trigger lit them first
    r.press("short")
    st.set_emitters({"vertical": 50})
    r.now += 10 * studio_mod.AIM_TIMEOUT_S
    st._aim_check()
    time.sleep(0.3)
    assert r.last() == "EMIT 50 40 80" and st._aim is None


def test_setting_levels_by_hand_ends_the_aim_state_before_it_applies_them(rig_factory):
    """Review 2b: the aim state is cleared, under the lock, before the levels set by hand go out, so the expiry can
    never switch those off."""
    r = rig_factory()
    st = r.st
    r.press("short")
    r.now += 10 * studio_mod.AIM_TIMEOUT_S  # expired, not yet checked
    seen = {}
    real = st.devices.set_emitters

    def set_emitters(levels, **kw):
        seen["aim"] = st._aim
        seen["locked"] = st._lock._is_owned()
        return real(levels, **kw)

    st.devices.set_emitters = set_emitters
    st.set_emitters({"vertical": 50})
    assert seen == {"aim": None, "locked": True}
    st._aim_check()
    assert r.last() == "EMIT 50 40 80"


def test_a_scan_start_ends_the_aim_state_so_no_late_switch_off_reaches_the_scan(rig_factory):
    r = rig_factory()
    st = r.st
    pid = st.projects.create("Fender")["id"]
    r.press("short")
    st.start_scan(pid)  # the Start button, not the trigger
    assert st._aim is None
    r.now += 10 * studio_mod.AIM_TIMEOUT_S
    st._aim_check()
    time.sleep(0.3)  # the events thread's own check too
    assert st.session is not None and st.session.state == "scanning" and r.last() == AIM_ON
    assert not any("switched off by themselves" in m for m in r.infos())
    st.stop_scan()
    assert r.last() == OFF


def test_a_paused_scan_resumes_and_the_expiry_never_touches_a_scan(rig_factory):
    r = rig_factory()
    st = r.st
    pid = st.projects.create("Paused")["id"]
    st.last_project = pid
    st.start_scan(pid)
    st.pause_scan()
    assert r.last() == OFF
    r.press("short")  # resumes, never aims
    assert st.session.state == "scanning" and st._aim is None and r.last() == AIM_ON
    r.now += 10 * studio_mod.AIM_TIMEOUT_S
    st._aim_check()
    assert st.session.state == "scanning" and r.last() == AIM_ON
    r.press("short")  # pauses
    assert st.session.state == "paused" and r.last() == OFF and st._aim is None
    r.now += 10 * studio_mod.AIM_TIMEOUT_S
    st._aim_check()
    time.sleep(0.3)
    assert st.session.state == "paused" and r.last() == OFF
    assert not any("by themselves" in m for m in r.infos())
    st.stop_scan()


def test_a_calibration_switches_the_aim_light_off_before_it_sets_its_own_levels(rig_factory):
    """Review 1: the stereo and motion sensor steps (levels 0, 0, 0) leave nothing lit; the laser step lights its own
    profile after the aim light went off, and nothing switches that off later. A press reaches the calibration."""
    r = rig_factory()
    st = r.st
    for kind, own in (("stereo", None), ("imu", None), ("lasers", "EMIT 100 100 0")):
        r.press("short")
        assert r.last() == AIM_ON, kind
        n = len(r.emits())
        st.calibration.start(kind)
        try:
            assert st._aim is None, kind
            assert r.emits()[n:] == ([OFF] if own is None else [OFF, own]), (kind, r.emits()[n:])
            r.now += 10 * studio_mod.AIM_TIMEOUT_S
            st._aim_check()
            time.sleep(0.3)
            assert r.last() == (own or OFF) and st.calibration.active, kind
            if kind == "lasers":  # review 2a: a press decided as idle just before the start leaves its levels alone
                st._idle_press("long")
                st._idle_press("short")
                assert r.last() == own and st.calibration.active
            if kind == "stereo":  # a press during a calibration goes to it, and never lights the aim light
                got = []
                st.calibration.on_trigger = got.append
                m = len(r.emits())
                r.press("short")
                r.press("long")
                assert got == ["short", "long"] and len(r.emits()) == m
                del st.calibration.on_trigger
        finally:
            st.calibration.cancel()
        assert r.last() == OFF


def test_the_self_test_switches_the_aim_light_off_even_while_it_is_queued(rig_factory):
    """Review 1: a self-test that waits for a free worker still switches off what the aim lit, at once."""
    r = rig_factory()
    st = r.st
    release = threading.Event()
    blockers = [st.jobs.submit("block", lambda ctx: release.wait(20)) for _ in range(2)]
    try:
        _wait(lambda: all(j.state == "running" for j in blockers), what="the workers to be busy")
        r.press("short")
        assert r.last() == AIM_ON
        job = st.setup.start_selftest()
        assert job.state == "queued" and st._aim is None
        assert r.last() == OFF
        n = len(r.emits())
        r.press("short")  # the self-test is there: no aim light
        r.press("long")
        assert len(r.emits()) == n and st._aim is None
        st.jobs.cancel(job.id)
    finally:
        release.set()
    for j in blockers:
        st.jobs.wait(j.id, 20)


def test_the_aim_light_never_switches_on_during_the_self_test(rig_factory):
    """The camera self-test disconnects the device and reads the trigger on its own (setup.start_selftest): while it
    has the device busy, or its job is there before that, a press never lights the lasers; a long press leaves the
    levels alone."""
    r = rig_factory()
    st = r.st
    st.set_emitters({"vertical": 30})
    release = threading.Event()
    job = st.jobs.submit("selftest", lambda ctx: release.wait(10))
    try:
        _wait(lambda: st.jobs.active("selftest"), what="the self-test job")
        n = len(r.emits())
        r.press("long")
        r.press("short")
        assert len(r.emits()) == n and st._aim is None and st.session is None
    finally:
        release.set()
    st.jobs.wait(job.id, 10)
    st.devices.set_busy("Running the self-test…")
    try:
        n = len(r.emits())
        r.press("long")
        r.press("short")
        assert len(r.emits()) == n and st._aim is None and r.last() == "EMIT 30 0 0"
    finally:
        st.devices.set_busy(None)


def test_no_aim_light_while_the_start_up_check_runs(rig_factory):
    gate = threading.Event()
    r = rig_factory(drift_gate=gate)
    st = r.st
    try:
        _wait(lambda: (st.devices.launch_check() or {}).get("state") == "running", what="the start-up check")
        n = len(r.emits())
        r.press("short")
        r.press("long")
        assert len(r.emits()) == n and st._aim is None and st.session is None
    finally:
        gate.set()
    _wait(lambda: (st.devices.launch_check() or {}).get("state") != "running", timeout=30, what="the check to end")
    r.press("short")
    assert r.last() == AIM_ON


def test_a_scan_profile_of_all_zero_keeps_the_old_trigger(rig_factory):
    r = rig_factory(scan_levels=(0.0, 0.0, 0.0))
    st = r.st
    n = len(r.emits())
    r.press("short")
    assert len(r.emits()) == n and st._aim is None and r.infos()[-1] == OLD_HINT
    st.last_project = st.projects.create("Dark")["id"]
    r.press("short")  # starts at once, as before
    assert st.session is not None and st.session.state == "scanning"
    st.stop_scan()


def test_four_lasers_the_aim_sends_what_a_scan_start_sends(rig_factory):
    r = rig_factory(lasers4=True)
    st = r.st
    assert st.devices.pico_per_laser()
    st.last_project = st.projects.create("Four")["id"]
    n = len(r.emits())
    r.press("short")
    aim = r.emits()[n:]
    assert len(aim) == 1 and aim[0] != AIM_ON, aim  # each laser's share is in it
    r.press("short")
    assert st.session is not None and st.session.state == "scanning"
    st.stop_scan()
    m = len(r.emits())
    st.start_scan(st.last_project)  # a scan from Start, from all off
    scan = [e for e in r.emits()[m:] if e != OFF]
    assert scan and all(e == aim[0] for e in scan), (aim, scan)
    st.stop_scan()


def test_disconnect_a_lost_control_board_and_closing_end_the_aim_state(rig_factory):
    r = rig_factory()
    st = r.st
    # disconnect, then connect again: no late switch-off, no message
    r.press("short")
    st.disconnect()
    assert st._aim is None and r.last() == OFF
    r.connect()
    n_emits = len(r.emits())
    r.now += 10 * studio_mod.AIM_TIMEOUT_S
    st._aim_check()
    assert len(r.emits()) == n_emits and not any("by themselves" in m for m in r.infos())
    # the control board is lost (as the events thread reports it)
    r.press("short")
    assert r.last() == AIM_ON
    st._handle_lost("pico", "The control board disconnected, so the lasers are off. Check its USB cable, then press "
                            "Connect again.")
    assert st._aim is None
    r.now += 10 * studio_mod.AIM_TIMEOUT_S
    st._aim_check()
    assert not any("by themselves" in m for m in r.infos())
    # closing the app: off, and nothing left to time out
    st.disconnect()
    r.connect()
    r.press("short")
    assert r.last() == AIM_ON
    st.shutdown()
    assert st._aim is None and r.last() == OFF


def test_a_real_press_goes_through_the_events_thread(rig_factory):
    r = rig_factory()
    r.sp.press(0.08)
    _wait(lambda: r.last() == AIM_ON, what="the aim light")
    r.sp.press(1.2)
    _wait(lambda: r.last() == OFF, what="the long press to switch off")
    assert r.st.session is None


def test_without_a_control_board_nothing_changes(rig_factory):
    r = rig_factory(pico=False)
    st = r.st
    r.press("short")
    assert st._aim is None and st.session is None
    assert r.infos()[-1] == OLD_HINT
    st.last_project = st.projects.create("No board")["id"]
    r.press("short")  # starts at once, as before
    assert st.session is not None and st.session.state == "scanning"
    st.stop_scan()
