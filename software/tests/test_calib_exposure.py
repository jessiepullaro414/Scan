"""X4d: the app sets the camera's exposure itself (2026-12-14).

On the real scanner the camera kept the last manual exposure after the setting was taken out, so the
scans were nearly black; under automatic exposure the laser lines on the white board could not be
read. Now:

* the camera is opened in the configured state: automatic exposure switched on explicitly when no
  ``camera.exposure`` is set, else that value; ``restore_exposure()`` goes back to it at any time and
  ``apply_exposure()`` sets a value for a while without changing the configuration;
* the lasers and check steps set ``camera.calib_exposure`` (default -6) at their start on a real
  camera, step it by the paper's level (one step shorter above 140, one longer below 50, within
  [-8, -4], at most once a second, never during a one-at-a-time burst), say "switch on more light"
  when the longest is not enough, and every way they end puts the configured state back; the stereo
  and motion-sensor steps leave the exposure alone;
* X4b's laser dimming is off by default.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ohs.server import calib_guide as g


# --------------------------------------------------------------------------- 1. the camera
class FakeCap:
    """A VideoCapture that records what is set; ``refuse`` = (prop, value) pairs it rejects."""

    def __init__(self, backend="MSMF", refuse=()):
        self.backend, self.refuse, self.sent, self.props = backend, set(refuse), [], {}

    def set(self, prop, value):
        self.sent.append((prop, float(value)))
        if (prop, float(value)) in self.refuse:
            return False
        self.props[prop] = float(value)
        return True

    def get(self, prop):
        return self.props.get(prop, 0.0)

    def getBackendName(self):
        return self.backend

    def release(self):
        pass


def _exposure_sent(cap):
    return [(("auto" if p == cv2.CAP_PROP_AUTO_EXPOSURE else "exposure"), v) for p, v in cap.sent
            if p in (cv2.CAP_PROP_AUTO_EXPOSURE, cv2.CAP_PROP_EXPOSURE)]


def _camera(monkeypatch, exposure=None, backend="MSMF", refuse=()):
    from ohs.devices.camera import CameraParams, StereoCamera

    cam = StereoCamera(CameraParams(exposure=exposure))
    cap = FakeCap(backend, refuse)
    monkeypatch.setattr(cam, "_open_one", lambda index, api, width: cap)
    caps = cam._open_caps(cv2.CAP_MSMF)
    cam._caps, cam._backend = caps, backend
    return cam, cap


def test_open_without_a_configured_exposure_switches_automatic_exposure_on(monkeypatch):
    cam, cap = _camera(monkeypatch)
    assert _exposure_sent(cap) == [("auto", 0.75)], cap.sent


def test_open_with_a_configured_exposure_sets_it(monkeypatch):
    cam, cap = _camera(monkeypatch, exposure=-6.0)
    assert _exposure_sent(cap) == [("auto", 0.25), ("exposure", -6.0)], cap.sent


def test_v4l2_takes_the_menu_value_when_the_normalised_one_is_refused(monkeypatch):
    cam, cap = _camera(monkeypatch, backend="V4L2", refuse={(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75)})
    assert _exposure_sent(cap) == [("auto", 0.75), ("auto", 3.0)], cap.sent


def test_a_step_exposure_is_temporary_and_restore_goes_back(monkeypatch):
    cam, cap = _camera(monkeypatch)
    cap.sent.clear()
    cam.apply_exposure(-6.0)
    assert cam.params.exposure is None  # the configuration (and a re-open) is not changed
    cam.apply_exposure(-7.0)
    cam.restore_exposure()
    assert _exposure_sent(cap) == [("auto", 0.25), ("exposure", -6.0), ("auto", 0.25), ("exposure", -7.0),
                                   ("auto", 0.75)], cap.sent
    cam, cap = _camera(monkeypatch, exposure=-5.0)
    cap.sent.clear()
    cam.apply_exposure(-7.0)
    cam.restore_exposure()
    assert _exposure_sent(cap)[-1] == ("exposure", -5.0) and cam.params.exposure == -5.0


def test_the_replay_camera_ignores_it():
    from ohs.devices.camera import ReplayCamera

    assert hasattr(ReplayCamera, "apply_exposure") and hasattr(ReplayCamera, "restore_exposure")


def test_the_device_manager_passes_it_to_a_real_camera_only():
    from ohs.server.devices import DeviceManager

    got = []
    cam = SimpleNamespace(apply_exposure=lambda v: got.append(("apply", v)), restore_exposure=lambda: got.append("restore"))
    me = SimpleNamespace(_conn=SimpleNamespace(source="camera", camera=cam))
    assert DeviceManager.set_camera_exposure(me, -6.0) is True
    DeviceManager.restore_exposure(me)
    for source in ("sim", "replay"):
        me = SimpleNamespace(_conn=SimpleNamespace(source=source, camera=cam))
        assert DeviceManager.set_camera_exposure(me, -6.0) is False
        DeviceManager.restore_exposure(me)
    me = SimpleNamespace(_conn=SimpleNamespace(source="camera", camera=SimpleNamespace()))  # a camera without it
    assert DeviceManager.set_camera_exposure(me, -6.0) is False
    assert got == [("apply", -6.0), "restore"], got


def test_the_new_settings_and_their_defaults():
    from ohs.app.config import Config, _parse_toml, merge_into, render_template

    def load_config_text(text):
        c = Config()
        merge_into(c, _parse_toml(text, "test"))
        return c

    cfg = Config()
    assert cfg.camera.calib_exposure == -6.0 and cfg.emitters.auto_level is False
    assert load_config_text('[camera]\ncalib_exposure = "off"\n').camera.calib_exposure is None
    assert load_config_text('[camera]\ncalib_exposure = -7\n').camera.calib_exposure == -7.0
    cfg.camera.calib_exposure = None  # written so that it reads back as off, not as the default
    assert load_config_text(render_template(cfg)).camera.calib_exposure is None
    assert "disturb" in render_template(Config())  # the dimming option says why it is off


# --------------------------------------------------------------------------- 2. the session steps it
def _session(tmp_path, kind="lasers", start=-6.0, settle=0):
    from ohs.calib.board import CharucoSpec
    from ohs.server.calibration import CalibrationSession

    sent: list = []
    notes: list = []
    hub = SimpleNamespace(publish_json=lambda m: None, preview_hz=lambda: 0.0, publish_binary=lambda *a: None)
    s = CalibrationSession(kind=kind, target="device", spec=CharucoSpec(), calib=None, paper="letter", hub=hub,
                           rec_base=tmp_path, source_name="test", lines=("vertical", "horizontal"),
                           set_exposure=lambda v: sent.append(v) or True, exposure=start, settle_frames=settle)
    s._notify = lambda level, msg: notes.append((level, msg))
    return s, sent, notes


def _frame(k, t, paper, board=True, scene=None):
    d = g.Detection("lasers", k, t, (640, 400), np.zeros((8, 8), np.uint8))
    if board:
        d.T_cb = np.eye(4)
    d.paper = paper if board else None
    d.scene = scene if scene is not None else paper
    return SimpleNamespace(index=k, t_host=t), d


def _feed(s, frames):
    for k, t, paper, *rest in frames:
        s._saw_frame(k)  # what on_frame does with each delivered frame
        f, d = _frame(k, t, paper, *rest)
        s._step_exposure(f, d)


def test_the_session_steps_the_exposure_by_the_paper_within_its_limits(tmp_path):
    s, sent, notes = _session(tmp_path)
    s.apply_exposure()
    assert sent == [-6.0]
    _feed(s, [(1, 0.0, 200.0)])  # too bright: one step shorter
    assert sent == [-6.0, -7.0], sent
    _feed(s, [(2, 0.5, 200.0), (3, 0.9, 200.0)])  # not more often than every second
    assert sent == [-6.0, -7.0], sent
    _feed(s, [(4, 1.2, 200.0), (5, 2.4, 200.0), (6, 3.6, 200.0)])
    assert sent == [-6.0, -7.0, -8.0], sent  # never shorter than -8
    _feed(s, [(8, 4.8, 95.0), (9, 6.0, 120.0)])  # in range: left alone
    assert sent[-1] == -8.0 and len(sent) == 3
    _feed(s, [(k, 6.0 + 1.2 * k, 30.0) for k in range(10, 20)])  # too dark: longer, up to -4
    assert sent == [-6.0, -7.0, -8.0, -7.0, -6.0, -5.0, -4.0], sent
    assert s.to_dict()["camera_exposure"] == -4.0


def test_too_dark_at_the_longest_says_switch_on_more_light(tmp_path):
    s, sent, notes = _session(tmp_path, start=-4.0)
    s.apply_exposure()
    _feed(s, [(1, 0.0, 30.0), (2, 1.5, 30.0), (3, 3.0, 30.0)])
    assert sent == [-4.0]  # already the longest
    assert s._too_dark and notes == [("warn", g.MORE_LIGHT_NOTICE)], notes
    # the board lost in a dark picture: longer too (from a shorter start), and said at the longest
    s, sent, notes = _session(tmp_path / "2", start=-5.0)
    s.apply_exposure()
    _feed(s, [(1, 0.0, 20.0, False), (2, 1.5, 20.0, False), (3, 3.0, 20.0, False)])
    assert sent == [-5.0, -4.0] and s._too_dark, sent
    _feed(s, [(4, 4.5, 90.0)])  # light again
    assert not s._too_dark


def test_no_change_during_a_burst_and_frames_from_before_a_change_are_not_judged(tmp_path):
    s, sent, notes = _session(tmp_path)
    s.apply_exposure()
    s._burst = {"done": threading.Event()}
    _feed(s, [(1, 0.0, 200.0), (2, 2.0, 200.0)])
    assert sent == [-6.0]
    s._burst = None
    s._seen_index = 10  # frames 4-10 were already delivered when frame 3 is judged and the change sent
    f, d = _frame(3, 4.0, 200.0)
    s._step_exposure(f, d)
    assert sent == [-6.0, -7.0]
    for k in range(4, 11):  # lit at the old exposure: not judged
        f, d = _frame(k, 6.0 + k, 200.0)
        s._step_exposure(f, d)
    assert sent == [-6.0, -7.0]
    f, d = _frame(11, 20.0, 200.0)
    s._step_exposure(f, d)
    assert sent == [-6.0, -7.0, -8.0]


def test_a_session_without_an_exposure_to_set_sends_nothing(tmp_path):
    from ohs.calib.board import CharucoSpec
    from ohs.server.calibration import CalibrationSession

    hub = SimpleNamespace(publish_json=lambda m: None, preview_hz=lambda: 0.0, publish_binary=lambda *a: None)
    s = CalibrationSession(kind="lasers", target="device", spec=CharucoSpec(), calib=None, paper="letter", hub=hub,
                           rec_base=tmp_path, source_name="test", lines=("vertical", "horizontal"))
    f, d = _frame(1, 0.0, 250.0)
    s._step_exposure(f, d)
    s.apply_exposure()
    assert s.to_dict()["camera_exposure"] is None


# --------------------------------------------------------------------------- 2. every end puts it back
def _manager(session):
    from ohs.server.calibration import CalibrationManager

    calls: list = []
    dev = SimpleNamespace(detach=lambda: None, emitters_off=lambda: calls.append("off"), source="camera",
                          restore_exposure=lambda: calls.append("restore"), has_pico=False)
    jobs: list = []
    st = SimpleNamespace(_lock=threading.RLock(), devices=dev, jobs=SimpleNamespace(
        submit=lambda *a, **kw: jobs.append(kw) or SimpleNamespace(id="j1", active=True), cancel=lambda jid: None),
        notify=lambda *a: None, hub=SimpleNamespace(publish_json=lambda m: None), publish_device=lambda: None,
        setup=SimpleNamespace(target=lambda: "device"), cfg=SimpleNamespace(lasers=None))
    mgr = CalibrationManager(st)
    mgr.publish = lambda: None
    mgr.session = session
    return mgr, calls, jobs


def _fake_session(controlled=True):
    applied: list = []
    s = SimpleNamespace(id="cal-1", kind="lasers", target="device", active=True, state="capturing", recording=None,
                        _emit_lock=threading.RLock(), _lock=threading.RLock(), job_id=None, result=None,
                        exposure_controlled=controlled, stop=lambda: None, applied=applied)
    s.apply_exposure = lambda: applied.append("short")
    s.to_dict = lambda: {}
    return s


@pytest.mark.parametrize("how", ["cancel", "lost", "shutdown", "end"])
def test_every_end_puts_the_configured_exposure_back(how):
    s = _fake_session()
    mgr, calls, _ = _manager(s)
    if how == "cancel":
        mgr.cancel()
    elif how == "lost":
        mgr.on_device_lost("error", "the camera stopped sending pictures")
    elif how == "shutdown":
        mgr.shutdown()
    else:  # save, and anything else that ends a session, goes through _end
        mgr._end(s, keep=True)
    assert calls[-1] == "restore" and "off" in calls, calls


def test_a_step_that_does_not_set_the_exposure_leaves_it_alone_at_its_end():
    s = _fake_session(controlled=False)
    mgr, calls, _ = _manager(s)
    mgr.cancel()
    assert "restore" not in calls


def test_the_solve_puts_it_back_and_capturing_again_sets_the_short_one():
    s = _fake_session()
    s.begin_solve = lambda: {"recording": "rec", "views": [], "note": None}
    s.solve_aborted = lambda why=None: setattr(s, "state", "capturing")
    s.continue_ = lambda: setattr(s, "state", "capturing")
    mgr, calls, jobs = _manager(s)
    mgr._emitters_on = lambda s: None
    mgr.solve()
    assert calls == ["off", "restore"], calls
    s.state = "solving"
    jobs[0]["on_done"](SimpleNamespace(state="cancelled", error=None))  # back to capturing
    assert s.applied == ["short"]
    s.state = "result"
    mgr.continue_()
    assert s.applied == ["short", "short"]


# --------------------------------------------------------------------------- through the server
def _exposure_camera(calls, script="lasers"):
    """The virtual scanner as the camera, its page brightness following the exposure it is sent
    (2x per step; at -6 the paper is at about 170, too bright)."""
    from ohs.sim import board_camera as bc

    class ExposureCamera(bc.SimBoardCamera):
        def apply_exposure(self, value):
            calls.append(value)
            self._set_gain(2.2 * 2.0 ** (float(value) + 6.0))

        def restore_exposure(self):
            calls.append("restore")

        def _set_gain(self, k):
            ppm = bc.TEXTURE_PX_PER_MM * self.image_size[0] / 1280.0
            self._exposure = bc.LASER_EXPOSURE * k
            self._page = bc._Page(self.spec, self.paper, ppm, bc.INK_DN * self._exposure, bc.PAPER_DN * self._exposure)
            if self._renderers is not None:  # swapped in whole: a frame being drawn keeps the old one
                self._renderers = bc._Renderers(self.true_calibration.stereo, self._page, imu_scene=False,
                                                board_centre=self._centre_b[:2], exposure=self._exposure, seed=self.seed)

    return ExposureCamera(script, image_size=(640, 400), fps=8.0, realtime=True, dwell_s=2.5, move_s=0.4)


@pytest.mark.slow
def test_the_lasers_step_sets_steps_and_restores_and_the_stereo_step_sends_nothing(tmp_path):
    pytest.importorskip("fastapi")
    requests = pytest.importorskip("requests")
    from test_server_calibration import _app, _wait

    from ohs.server.demo import DemoParams, demo_path, generate_demo
    from ohs.server.testing import ServerThread

    calls: list = []
    cams = {"cam": _exposure_camera(calls)}
    (tmp_path / "device").mkdir()
    cams["cam"].true_calibration.save(tmp_path / "device" / "calibration.json")
    generate_demo(demo_path(tmp_path / "demo"), DemoParams(n_frames=12, image_size=(640, 400)))
    app = _app(tmp_path, tmp_path / "demo", camera_factory=lambda _c: cams["cam"])
    with ServerThread(app) as srv:
        url = srv.url
        assert requests.post(url + "/api/device/connect", json={"source": "camera"}, timeout=60).status_code == 200
        r = requests.post(url + "/api/calibration/start", json={"kind": "lasers"}, timeout=60)
        assert r.status_code == 200, r.text
        assert calls[:1] == [-6.0], calls
        _wait(lambda: -7.0 in calls, timeout=30.0, what="a step to a shorter exposure")
        _wait(lambda: requests.get(url + "/api/calibration", timeout=30).json()["camera_exposure"] == -7.0,
              timeout=10.0, what="the state's exposure")
        assert requests.post(url + "/api/calibration/cancel", timeout=60).status_code == 200
        assert calls[-1] == "restore", calls
        n = len(calls)
        r = requests.post(url + "/api/calibration/start", json={"kind": "stereo"}, timeout=60)
        assert r.status_code == 200, r.text
        assert requests.post(url + "/api/calibration/cancel", timeout=60).status_code == 200
        assert len(calls) == n, calls[n:]  # the stereo step leaves the exposure alone


# --------------------------------------------------------------------------- the review's points (X4d review)
def test_r1_a_late_send_after_the_end_sends_nothing(tmp_path):
    """The solve's done() and continue_() call apply_exposure outside Studio._lock: a cancel in between
    must win (it restored the exposure), so the late send is dropped."""
    s, sent, _ = _session(tmp_path)
    with s._lock:
        s.state = "stopped"
    s.apply_exposure()
    assert sent == [], sent


def test_r1_the_lasers_do_not_come_on_after_the_end():
    s = _fake_session()
    mgr, calls, _ = _manager(s)
    lit = []
    mgr.st.devices.has_pico = True
    mgr.st.devices.emitters_to = lambda levels, **kw: lit.append(levels)
    mgr._levels = lambda kind: (50.0, 50.0, 0.0)
    s.emitter_levels = lambda base: base
    mgr._emitters_on(s)
    assert lit == [(50.0, 50.0, 0.0)]
    s.active, s.state = False, "stopped"  # a cancel ran in between
    mgr._emitters_on(s)
    assert lit == [(50.0, 50.0, 0.0)], lit


def test_r2_a_camera_stuck_in_grab_does_not_block_the_exposure(monkeypatch):
    cam, cap = _camera(monkeypatch)
    cap.sent.clear()
    out = {}
    cam._cap_lock.acquire()  # the grab thread hangs inside grab()
    try:
        def go():
            out["apply"] = cam.apply_exposure(-6.0)
            out["restore"] = cam.restore_exposure()

        th = threading.Thread(target=go, daemon=True)
        th.start()
        th.join(8.0)
        assert not th.is_alive(), "apply_exposure / restore_exposure waited for the camera without a limit"
    finally:
        cam._cap_lock.release()
    assert out == {"apply": False, "restore": False} and cap.sent == [], (out, cap.sent)
    assert cam.apply_exposure(-6.0) is True and cam.restore_exposure() is True


def test_r2_a_restore_that_failed_is_tried_again_at_the_next_attach():
    import inspect

    from ohs.server.devices import DeviceManager

    answers = [False, True]
    got = []
    cam = SimpleNamespace(apply_exposure=lambda v: True,
                          restore_exposure=lambda: got.append("restore") or answers.pop(0))
    me = SimpleNamespace(_conn=SimpleNamespace(source="camera", camera=cam))
    me.restore_exposure = lambda: DeviceManager.restore_exposure(me)
    assert DeviceManager.set_camera_exposure(me, -6.0) is True
    assert DeviceManager.restore_exposure(me) is False  # the camera did not take it
    DeviceManager._retry_exposure(me)  # the next attach (a scan or a calibration step)
    assert got == ["restore", "restore"]
    DeviceManager._retry_exposure(me)  # done: nothing more
    assert got == ["restore", "restore"]
    me._conn = SimpleNamespace(source="camera", camera=cam)  # a new connection: its open sent the configured state
    DeviceManager.set_camera_exposure(me, -6.0)
    me._conn = SimpleNamespace(source="camera", camera=cam)
    DeviceManager._retry_exposure(me)
    assert got == ["restore", "restore"]
    assert "_retry_exposure" in inspect.getsource(DeviceManager.attach)


def test_r3_a_start_from_automatic_exposure_stays_at_minus_6_when_that_is_right(tmp_path):
    """The first frames after a send are still at the old (automatic) exposure: not judged."""
    s, sent, _ = _session(tmp_path, settle=3)
    s.apply_exposure()  # before the first frame: the device's frame indices are not known yet
    _feed(s, [(500, 0.0, 220.0), (501, 0.1, 225.0), (502, 0.2, 210.0)])  # still automatic: bright
    _feed(s, [(503 + k, 0.3 + 0.4 * k, 95.0) for k in range(10)])  # -6 has arrived: right
    assert sent == [-6.0], sent
    # after a step too: the next frames still show the old exposure
    s, sent, _ = _session(tmp_path / "2", settle=3)
    s.apply_exposure()
    _feed(s, [(10, 0.0, 200.0), (11, 0.1, 200.0), (12, 0.2, 200.0), (13, 0.3, 200.0)])
    assert sent == [-6.0, -7.0], sent
    _feed(s, [(14, 2.0, 200.0), (15, 2.1, 200.0), (16, 2.2, 200.0)])  # up to 3 frames after the step: old
    assert sent == [-6.0, -7.0], sent
    _feed(s, [(17, 2.3, 200.0)])
    assert sent == [-6.0, -7.0, -8.0], sent


def test_r4_without_the_board_a_plain_wall_does_not_lengthen_it(tmp_path):
    s, sent, _ = _session(tmp_path)
    s.apply_exposure()
    _feed(s, [(k, 1.2 * k, 47.0, False) for k in range(1, 8)])  # a plain wall at -6 reads 47
    assert sent == [-6.0] and not s._too_dark, sent
    _feed(s, [(k, 1.2 * k, 20.0, False) for k in range(8, 14)])  # really dark: the board lost in the dark
    assert sent == [-6.0, -5.0, -4.0] and s._too_dark, sent


def test_r6_the_end_restores_even_when_detach_or_stop_raises():
    for what in ("detach", "stop"):
        s = _fake_session()
        mgr, calls, _ = _manager(s)

        def boom():
            raise RuntimeError(what)

        if what == "detach":
            mgr.st.devices.detach = boom
        else:
            s.stop = boom
        with pytest.raises(RuntimeError):
            mgr._end(s)
        assert calls[-2:] == ["off", "restore"], (what, calls)