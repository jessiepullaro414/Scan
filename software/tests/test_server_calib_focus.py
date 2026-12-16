"""Laser focusing (FEATURE_PLAN X4m): the server side of Setup's "Focus the lasers" step (ohs.server.calib_focus).

The owner's four line lasers were out of focus (lines 11-14 px wide). He focused them with a scratch readout: one
laser lit steadily, a short exposure, a width reading several times a second, the best kept whatever happens. The
step does that in the app, and since it lights Class 3R lasers on a real scanner its guards are tested here: only one
laser is ever lit; every laser goes off on cancel, on finish, on a lost device, on an error in the worker and after
the idle limit; the camera's usual exposure comes back at every end; no reading is ever made from a picture taken
while the laser was off or just switched.

The rig is test_server_trigger_aim.py's (a real Studio, ``SimPico``: the real firmware behind an in-memory port) with
a camera that draws what the simulated control board lights: plain paper, and a Gaussian line per lit laser
(vertical lasers as columns, horizontal ones as rows), as the board lit it ``lag_s`` before the picture (a real
camera delivers its pictures late). Each picture remembers which lasers it shows, so a test can tell what a reading
was made from.
"""
from __future__ import annotations

import collections
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("open3d")

from test_app_live import FakeCamera, SimPico  # noqa: E402
from test_server_calib_warmup import _temperatures  # noqa: E402
from test_server_trigger_aim import _wait, sim_rec  # noqa: E402, F401 - sim_rec: the rig's recording (a fixture)

from ohs.app.config import Config  # noqa: E402
from ohs.app.live import with_laser_scales  # noqa: E402
from ohs.calib import laser_focus  # noqa: E402
from ohs.server import calib_focus  # noqa: E402
from ohs.server.protocol import ApiError, sentence  # noqa: E402
from ohs.server.studio import Studio  # noqa: E402
from ohs.types import StereoFrame  # noqa: E402

LASERS4 = ["vertical", "horizontal", "vertical_2", "horizontal_2"]
PWM = {"vertical": 0, "horizontal": 1, "vertical_2": 3, "horizontal_2": 4}  # the firmware's PWM of each laser
W, H = 640, 400
POS = {0: 240.0, 1: 150.0, 3: 420.0, 4: 270.0}  # where each laser's line falls in the picture


class LitCamera(FakeCamera):
    """A camera looking at white paper, drawing the lasers the simulated control board lit ``lag_s`` ago."""

    def __init__(self, sp: SimPico | None, lag_s: float = 0.0) -> None:
        super().__init__(size=(W, H), fps=30.0)
        self.sp, self.lag_s = sp, float(lag_s)
        self.sigma = {i: 3.0 for i in POS}  # the line's Gaussian width (px): a test "turns the lens"
        self.peak = 110.0  # the line's height above the paper (a test floods it)
        self.history: collections.deque = collections.deque(maxlen=4000)  # (time, lit PWMs)
        self.shown: collections.OrderedDict = collections.OrderedDict()  # id(picture) -> (frame index, lit PWMs)
        self.applied: list[float] = []
        self.restores = 0
        self._lock = threading.Lock()
        rng = np.random.default_rng(1)
        self._paper = (100.0 + rng.normal(0.0, 1.5, (H, W))).astype(np.float32)
        self._cols = np.arange(W, dtype=np.float32)
        self._rows = np.arange(H, dtype=np.float32)

    def lit_now(self) -> tuple:
        if self.sp is None:
            return ()
        d = self.sp.duties()
        return tuple(i for i in POS if i < len(d) and (d[i] or 0) > 0)

    def read(self, timeout: float = 1.0) -> StereoFrame:
        f = super().read(timeout)
        now = time.perf_counter()
        self.history.append((now, self.lit_now()))
        lit: tuple = ()
        for t, state in reversed(self.history):
            if t <= now - self.lag_s:
                lit = state
                break
        img = self._paper.copy()
        for i in lit:
            s = self.sigma[i]
            if i in (0, 3):
                img += (self.peak * np.exp(-0.5 * ((self._cols - POS[i]) / s) ** 2))[None, :]
            else:
                img += (self.peak * np.exp(-0.5 * ((self._rows - POS[i]) / s) ** 2))[:, None]
        left = np.clip(img, 0, 255).astype(np.uint8)
        with self._lock:
            self.shown[id(left)] = (f.index, lit)
            while len(self.shown) > 400:
                self.shown.popitem(last=False)
        return StereoFrame(f.index, f.t_host, left, left)

    def what(self, img) -> tuple | None:
        with self._lock:
            return self.shown.get(id(img))

    def apply_exposure(self, value) -> bool:
        self.applied.append(float(value))
        return True

    def restore_exposure(self) -> bool:
        self.restores += 1
        return True


class Rig:
    def __init__(self, tmp: Path, rec: Path, *, lag_s: float = 0.0, calibrated: bool = True, pico: bool = True,
                 own_channels: bool = True) -> None:
        self.sp = SimPico(channels=5) if pico else None
        cfg = Config()
        cfg.paths.calibration = str(rec / "calibration.json") if calibrated else str(tmp / "none.json")
        cfg.paths.scans_dir = str(tmp / "scans")
        cfg.lasers.lines = list(LASERS4)
        cfg.lasers.own_channels = own_channels
        self.cam = LitCamera(self.sp, lag_s)

        def pico_factory(_cfg):
            if self.sp is None:
                raise ConnectionError("no Pico found (USB VID 0x2E8A); set PicoParams.port")
            return with_laser_scales(self.sp.pico(), cfg)

        self.st = st = Studio(cfg, projects_dir=tmp / "projects", demo_dir=tmp / "demo", static_dir=tmp / "static",
                              data_dir=tmp / "data", config_path=tmp / "config.toml", camera_factory=lambda _c: self.cam,
                              pico_factory=pico_factory)
        self.told: list[tuple[str, str]] = []
        real = st.notify
        st.notify = lambda level, msg: (self.told.append((level, sentence(msg))), real(level, msg))
        self.msgs: list[dict] = []
        publish = st.hub.publish_json
        st.hub.publish_json = lambda m: (self.msgs.append(m) if m.get("type") == "calib" else None, publish(m))[1]
        st.startup()
        st.connect("camera")
        _wait(lambda: (st.devices.launch_check() or {}).get("state") != "running", timeout=30, what="the start-up check")

    @property
    def cal(self):
        return self.st.calibration

    def emits(self) -> list[str]:
        return self.sp.emits() if self.sp is not None else []

    def readings(self, laser: str | None = None) -> list[dict]:
        return [m["focus"]["reading"] for m in list(self.msgs)
                if m.get("kind") == "focus" and m["focus"]["reading"] and (laser is None or m["focus"]["laser"] == laser)]

    def summary(self, laser: str) -> dict:
        return next(x for x in self.cal.session.to_dict()["focus"]["lasers"] if x["name"] == laser)

    def close(self) -> None:
        self.st.shutdown()
        if self.sp is not None:
            self.sp.close()


@pytest.fixture
def rig_factory(tmp_path, sim_rec):  # noqa: F811
    made: list[Rig] = []

    def make(**kw) -> Rig:
        r = Rig(tmp_path / f"r{len(made)}", sim_rec, **kw)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def lit_lasers(emit: str) -> tuple[int, float]:
    """How many lasers an EMIT line lights, and its dots level (the 3-level form drives each pair together)."""
    v = [float(x) for x in emit.split()[1:]]
    lasers = v[0:2] + (v[3:5] if len(v) == 5 else v[0:2])
    return sum(1 for x in lasers if x > 0), v[2]


def ended(what: str, after: str = "", off: bool = True) -> str:
    """An ending notice as the step words it: the lasers known to be off (``off``) or not."""
    return sentence(f"{what} {calib_focus.OFF_TEXT if off else calib_focus.NOT_OFF_TEXT}{after}")


def all_off(r: Rig) -> bool:
    return r.cam.lit_now() == () and lit_lasers(r.emits()[-1])[0] == 0


def wait_found(r: Rig, laser: str, n: int = 1, timeout: float = 20.0) -> None:
    _wait(lambda: sum(1 for x in r.readings(laser) if x["found"]) >= n, timeout=timeout,
          what=f"{n} readings of the {laser} laser")


# --------------------------------------------------------------------------- one laser, and off at every end
def test_only_one_laser_is_ever_lit_and_cancel_switches_every_laser_off(rig_factory):
    r = rig_factory()
    n = len(r.emits())
    r.cal.start("focus")
    s = r.cal.session
    assert s.kind == "focus" and s.active
    wait_found(r, "vertical", 3)
    assert r.cam.lit_now() == (PWM["vertical"],)
    r.cal.focus_next()
    wait_found(r, "horizontal", 2)
    assert r.cam.lit_now() == (PWM["horizontal"],)
    r.cal.focus_laser("horizontal_2")
    wait_found(r, "horizontal_2", 2)
    r.cal.focus_laser("vertical_2")
    wait_found(r, "vertical_2", 2)
    r.cal.cancel()
    assert not r.cal.active and all_off(r)
    sent = r.emits()[n:]
    assert sent and all(lit_lasers(e)[0] <= 1 and lit_lasers(e)[1] == 0 for e in sent), sent  # one laser, no dots
    assert all(len(lit) <= 1 for _, lit in list(r.cam.history)), "two lasers were lit together"
    assert ("info", ended(calib_focus.CANCELLED_WORDS)) in r.told


def test_an_error_in_the_worker_switches_every_laser_off_and_ends_the_step(rig_factory, monkeypatch):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 2)
    restores = r.cam.restores
    monkeypatch.setattr(laser_focus, "measure", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    _wait(lambda: ("error", ended(calib_focus.FAILED_WORDS, calib_focus.FAILED_AFTER_WORDS)) in r.told, timeout=20, what="the step to end itself")
    assert not r.cal.active and all_off(r)
    assert r.cam.restores > restores  # the usual exposure back
    assert ("error", ended(calib_focus.FAILED_WORDS, calib_focus.FAILED_AFTER_WORDS)) in r.told
    assert "boom" not in " ".join(m for _, m in r.told)  # the program's words go to the log only


def test_a_switch_the_control_board_does_not_take_ends_the_step_with_every_laser_off(rig_factory, monkeypatch):
    monkeypatch.setattr(calib_focus, "COMPARE_EVERY_S", 0.3)  # the worker switches often
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    s = r.cal.session
    light = s._light

    def refused(names):
        if names:
            raise calib_focus.BoardError("the control board did not take the new levels")
        light(names)

    s._light = refused
    _wait(lambda: ("warn", ended(calib_focus.BOARD_WORDS, calib_focus.BOARD_AFTER_WORDS)) in r.told, timeout=20, what="the step to end itself")
    assert not r.cal.active and all_off(r)
    assert not [m for lv, m in r.told if lv == "error"]


@pytest.mark.parametrize("lost", ["camera", "pico"])
def test_a_lost_device_ends_the_step_with_every_laser_off(rig_factory, lost):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 2)
    restores = r.cam.restores
    n = len(r.emits())
    r.st._handle_lost(lost, "The scanner stopped.")
    assert not r.cal.active
    assert r.emits()[n:] and lit_lasers(r.emits()[-1])[0] == 0  # the off went out before the device was let go
    assert r.cam.restores > restores or lost == "camera"  # a lost camera may not take it any more


def test_after_ten_minutes_without_a_press_the_step_ends_itself(rig_factory, monkeypatch):
    now = [5000.0]
    monkeypatch.setattr(calib_focus, "_clock", lambda: now[0])
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    now[0] += 500.0
    r.cal.focus_laser("horizontal")  # a request: the limit starts again
    now[0] += 500.0
    time.sleep(0.5)
    assert r.cal.active
    r.st._handle_trigger("long")  # a press counts too, even a long one
    now[0] += 500.0
    time.sleep(0.5)
    assert r.cal.active and r.cal.session.to_dict()["focus"]["laser"] == "horizontal"
    restores = r.cam.restores
    now[0] += calib_focus.IDLE_S + 1.0
    _wait(lambda: ("info", ended(calib_focus.IDLE_WORDS, calib_focus.IDLE_AFTER_WORDS)) in r.told, timeout=10, what="the idle limit")
    assert not r.cal.active and all_off(r) and r.cam.restores > restores
    assert ("info", ended(calib_focus.IDLE_WORDS, calib_focus.IDLE_AFTER_WORDS)) in r.told


# --------------------------------------------------------------------------- the pictures a reading is made from
def test_a_reading_is_never_made_from_a_picture_taken_while_the_laser_was_off_or_just_switched(rig_factory,
                                                                                              monkeypatch):
    """The camera delivers its pictures 0.15 s late (4 to 5 pictures at 30 fps): a picture that arrives right after a
    switch still shows the lasers before it. Comparison pictures every 0.6 s and a laser picked every 0.8 s make
    many switches; every measured picture must show the current laser alone, every comparison picture none."""
    monkeypatch.setattr(calib_focus, "COMPARE_EVERY_S", 0.6)
    r = rig_factory(lag_s=0.15)
    seen: list[tuple] = []  # (the laser a reading went to, what its picture showed, what its comparison showed)
    pictures: dict = {}
    real = laser_focus.measure

    def measure(left, background=None, *a, **k):
        out = real(left, background, *a, **k)
        pictures[id(out)] = (r.cam.what(left), None if background is None else r.cam.what(background), out)
        return out

    monkeypatch.setattr(laser_focus, "measure", measure)
    r.cal.start("focus")  # the first laser is lit only after a comparison picture: the tracker is wrapped in time
    tracker = r.cal.session._tracker
    real_update = tracker.update

    def update(name, reading, t=None):  # the readings the step uses, with the pictures they were made from
        pic, bg, _ = pictures[id(reading)]
        seen.append((name, pic, bg))
        return real_update(name, reading, t)

    tracker.update = update
    for name in ["horizontal", "vertical_2", "horizontal_2", "vertical", "horizontal", "vertical_2"]:
        time.sleep(0.8)
        r.cal.focus_laser(name)
    time.sleep(1.5)
    r.cal.cancel()
    assert len(seen) >= 15, len(seen)
    for name, pic, bg in seen:
        assert pic is not None and bg is not None
        assert pic[1] == (PWM[name],), (name, pic)  # the laser being focused, alone, and fully switched
        assert bg[1] == (), (name, bg)  # the comparison picture: every laser off


def test_the_live_message_carries_the_reading_and_each_lasers_summary(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 8)
    m = [m for m in r.msgs if m.get("kind") == "focus" and m["focus"]["reading"] and m["focus"]["reading"]["found"]][-1]
    assert m["type"] == "calib" and m["state"] == "focusing" and m["image_size"] == [W, H]
    f = m["focus"]
    assert f["laser"] == "vertical" and f["label"] == "vertical" and f["phase"] == "reading"
    assert f["camera_exposure"] == -6.0
    rd = f["reading"]
    assert set(rd) == {"found", "reason", "width_px", "best_px", "verdict", "text", "note", "held", "restarted",
                       "sharpness", "saturated_share", "flooded", "family", "angle_deg", "background_used"}
    assert rd["family"] == "vertical" and abs(rd["angle_deg"]) < 1.0 and rd["background_used"] is True
    # 3 px Gaussian at 640 px: 7.1 px across at half height, 14.1 px at the tracker's 1280 px scale
    assert 12.5 < rd["width_px"] < 15.5 and rd["best_px"] <= rd["width_px"] + 1e-6
    assert rd["verdict"] in laser_focus.VERDICTS and rd["text"] and rd["note"] == laser_focus.PX_NOTE
    assert rd["sharpness"] > 0 and rd["saturated_share"] == 0.0 and rd["flooded"] is False
    lasers = {x["name"]: x for x in f["lasers"]}
    assert list(lasers) == LASERS4 and lasers["vertical"]["current"] and lasers["vertical"]["first_px"]
    assert lasers["horizontal"]["first_px"] is None and not lasers["vertical"]["accepted"]
    d = r.cal.session.to_dict()
    assert d["kind"] == "focus" and d["focus"]["laser"] == "vertical" and d["guidance"] == calib_focus.GUIDANCE_TEXT
    r.cal.cancel()


def test_a_flooded_line_shortens_the_exposure_to_its_floor_and_every_end_restores_it(rig_factory):
    r = rig_factory()
    r.cam.peak = 200.0  # 300 on 255: flooded
    r.cal.start("focus")
    assert r.cam.applied == [-6.0]
    _wait(lambda: r.cam.applied[-1:] == [calib_focus.EXPOSURE_FLOOR], timeout=20, what="the shortest exposure")
    time.sleep(1.5)
    assert r.cam.applied == [-6.0, -7.0, -8.0]  # one step at a time, never below the floor
    restores = r.cam.restores
    r.cal.cancel()
    assert r.cam.restores == restores + 1


# --------------------------------------------------------------------------- next, select, the trigger
def test_next_select_and_the_trigger(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 6)
    r.st._handle_trigger("short")  # the scanner's trigger: the next laser
    assert r.cal.session.to_dict()["focus"]["laser"] == "horizontal" and r.summary("vertical")["accepted"]
    wait_found(r, "horizontal", 1)
    r.st._handle_trigger("long")
    assert r.cal.session.to_dict()["focus"]["laser"] == "horizontal"
    assert r.told[-1] == ("info", sentence(calib_focus.LONG_PRESS_TEXT))
    with pytest.raises(ApiError) as e:
        r.cal.focus_laser("vertical_3")
    assert e.value.status == 400
    for kind in ("capture", "solve", "save", "continue_"):
        with pytest.raises(ApiError) as e:
            getattr(r.cal, kind)()
        assert e.value.status == 409 and "Laser focusing" in e.value.detail
    r.cal.focus_laser("horizontal_2")  # the last laser in the settings' order
    r.cal.focus_next()
    s = r.cal.session
    assert s.state == "finished" and not r.cal.active and all_off(r)
    assert ("info", ended(calib_focus.FINISHED_WORDS)) in r.told
    assert r.cal.state()["state"] == "finished" and r.cal.state()["focus"]["lasers"][0]["accepted"]
    r.cal.start("focus")  # a finished step does not block a new one
    assert r.cal.active
    r.cal.cancel()


def test_next_walks_the_lasers_in_the_settings_order(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    order = [r.cal.session.to_dict()["focus"]["laser"]]
    for _ in range(3):
        r.cal.focus_next()
        order.append(r.cal.session.to_dict()["focus"]["laser"])
    assert order == LASERS4
    r.cal.focus_next()
    assert r.cal.session.state == "finished" and all_off(r)


# --------------------------------------------------------------------------- the notice at the end
def _focus_from_wide_to_thin(r: Rig) -> None:
    r.cam.sigma[PWM["vertical"]] = 6.0
    r.cal.start("focus")
    _wait(lambda: r.summary("vertical")["first_px"] is not None, timeout=20, what="the first reading")
    first = r.summary("vertical")["first_px"]
    r.cam.sigma[PWM["vertical"]] = 3.0  # the lens turned: half as wide
    _wait(lambda: (r.summary("vertical")["best_px"] or 1e9) < 0.8 * first, timeout=20, what="a thinner line")


def test_a_focus_changed_by_more_than_ten_percent_says_to_redo_the_laser_calibration(rig_factory):
    r = rig_factory()
    calib = r.st.setup.load_calibration("device")
    assert calib is not None and calib.lasers, "the rig's calibration has laser planes"
    _focus_from_wide_to_thin(r)
    r.cal.cancel()
    assert ("warn", sentence(calib_focus.MOVED_NOTE)) in r.told


def test_no_notice_without_laser_planes_or_without_a_change(rig_factory):
    r = rig_factory()
    r.st.setup.load_calibration = lambda target: SimpleNamespace(lasers={})
    _focus_from_wide_to_thin(r)
    r.cal.cancel()
    assert not [m for _, m in r.told if "Redo the laser calibration" in m]
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 10)
    r.cal.cancel()
    assert not [m for _, m in r.told if "Redo the laser calibration" in m]


# --------------------------------------------------------------------------- the rules of starting
def test_no_warm_up_notice_for_laser_focusing(rig_factory):
    r = rig_factory()
    _temperatures(r, 0.3)
    assert r.st.devices.warmup()["state"] == "warming"
    n = len(r.told)
    r.cal.start("focus")
    assert r.cal.active and not [m for _, m in r.told[n:] if "warming up" in m]
    r.cal.cancel()


def test_it_starts_without_a_camera_calibration_and_never_with_a_scan(rig_factory):
    r = rig_factory(calibrated=False)
    with pytest.raises(ApiError):
        r.cal.start("lasers")  # the other laser step needs the cameras calibrated
    r.cal.start("focus")
    wait_found(r, "vertical", 2)
    pid = r.st.projects.create("Bracket")["id"]
    with pytest.raises(ApiError) as e:
        r.st.start_scan(pid)
    assert e.value.status == 409
    with pytest.raises(ApiError) as e:
        r.cal.start("stereo")
    assert e.value.status == 409
    r.cal.cancel()


def test_refused_on_a_replay_without_a_control_board_and_with_lasers_wired_in_pairs(rig_factory, sim_rec):  # noqa: F811
    r = rig_factory()
    r.st.connect("replay", str(sim_rec))
    with pytest.raises(ApiError) as e:
        r.cal.start("focus")
    assert e.value.status == 409 and "replayed recording" in e.value.detail
    r = rig_factory(pico=False)
    with pytest.raises(ApiError) as e:
        r.cal.start("focus")
    assert e.value.status == 409 and "control board" in e.value.detail and not r.cal.active
    r = rig_factory(own_channels=False)
    n = len(r.emits())
    with pytest.raises(ApiError) as e:
        r.cal.start("focus")
    assert e.value.status == 409 and "pairs" in e.value.detail and not r.cal.active
    assert r.emits()[n:] == [] and r.cam.applied == []  # refused before anything was sent


# --------------------------------------------------------------------------- the routes
def test_the_routes(tmp_path, sim_rec):  # noqa: F811
    requests = pytest.importorskip("requests")
    from ohs.server.app import create_app
    from ohs.server.testing import ServerThread

    sp = SimPico(channels=5)
    cfg = Config()
    cfg.paths.calibration = str(sim_rec / "calibration.json")
    cfg.paths.scans_dir = str(tmp_path / "scans")
    cfg.lasers.lines = list(LASERS4)
    cam = LitCamera(sp)
    app = create_app(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                     data_dir=tmp_path / "data", config_path=tmp_path / "config.toml", camera_factory=lambda _c: cam,
                     pico_factory=lambda _c: with_laser_scales(sp.pico(), cfg))
    try:
        with ServerThread(app) as srv:
            def post(path, body=None):
                return requests.post(srv.url + path, json=body, timeout=60)

            assert post("/api/device/connect", {"source": "camera"}).status_code == 200
            r = post("/api/calibration/start", {"kind": "focus"})
            assert r.status_code == 200, r.text
            assert r.json()["kind"] == "focus" and r.json()["focus"]["laser"] == "vertical"
            n = len(sp.emits())
            r = post("/api/device/emitters", {"vertical": 100, "horizontal": 100, "dots": 100})  # review mend A
            assert r.status_code == 409 and r.json()["detail"] == "Laser focusing has the lasers: finish or cancel it first."
            assert not [e for e in sp.emits()[n:] if lit_lasers(e)[0] > 1] and len(cam.lit_now()) <= 1
            r = post("/api/calibration/focus/laser", {"name": "horizontal_2"})
            assert r.status_code == 200 and r.json()["focus"]["laser"] == "horizontal_2"
            r = post("/api/calibration/focus/next")
            assert r.status_code == 200 and r.json()["state"] == "finished"  # horizontal_2 is the last laser
            r = post("/api/calibration/focus/next")
            assert r.status_code == 409 and r.json()["detail"] == "Laser focusing is not running."
            assert post("/api/calibration/start", {"kind": "focus"}).status_code == 200
            r = post("/api/calibration/capture")
            assert r.status_code == 409 and "Laser focusing" in r.json()["detail"]
            assert post("/api/calibration/focus/laser", {"name": "nope"}).status_code == 400
            r = post("/api/calibration/cancel")
            assert r.status_code == 200 and r.json()["state"] == "idle"
            assert cam.lit_now() == ()
            assert post("/api/device/emitters", {"vertical": 0}).status_code == 200  # after the step: as before
    finally:
        sp.close()


def test_it_starts_on_the_simulator_and_lights_the_virtual_lasers_one_at_a_time(tmp_path):
    """The simulator's virtual board with the line lasers (the Lasers step's scene) lights one laser at a time; its
    lines have a fixed width, so the width read there does not change with anything (no lens to turn)."""
    from ohs.server.demo import DemoParams, demo_path, generate_demo
    from ohs.sim.board_camera import SimBoardCamera

    generate_demo(demo_path(tmp_path / "demo"), DemoParams(n_frames=8, image_size=(320, 200)))
    made: list = []

    def sim_factory(script, cfg):
        cam = SimBoardCamera(script, spec=cfg.board.spec(), paper=cfg.board.paper, fps=5.0, image_size=(640, 400))
        made.append(cam)
        return cam

    cfg = Config()
    cfg.paths.calibration = str(tmp_path / "none.json")
    st = Studio(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                data_dir=tmp_path / "data", config_path=tmp_path / "config.toml", sim_camera_factory=sim_factory)
    st.startup()
    try:
        st.connect("sim")
        _wait(lambda: st.devices.connected, timeout=60, what="the simulator")
        st.calibration.start("focus")
        assert st.devices.sim_scene == "calib_lasers" and st.calibration.active
        _wait(lambda: made and made[-1].lit == ("vertical",), timeout=20, what="the vertical laser alone")
        st.calibration.focus_next()
        _wait(lambda: made[-1].lit == ("horizontal",), timeout=20, what="the horizontal laser alone")
        st.calibration.cancel()
        assert st.devices.sim_scene == "demo"
    finally:
        st.shutdown()


# --------------------------------------------------------------------------- the safety review's mends (2026-12-14)
def test_mend_a_the_device_page_cannot_light_the_lasers_while_focusing(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    n = len(r.emits())
    with pytest.raises(ApiError) as e:
        r.st.set_emitters({"vertical": 100, "horizontal": 100, "dots": 100})
    assert e.value.status == 409 and e.value.detail == "Laser focusing has the lasers: finish or cancel it first."
    assert all(lit_lasers(x)[0] <= 1 and lit_lasers(x)[1] == 0 for x in r.emits()[n:])
    r.cal.cancel()
    r.st.set_emitters({"vertical": 10})  # after the step, as before
    assert r.cam.lit_now() != ()


def _refuse_off(s, times: int) -> None:
    """The session's lasers: the next ``times`` every-laser-off commands are not taken by the board."""
    light = s._light
    left = [times]

    def refusing(names):
        if not names and left[0] > 0:
            left[0] -= 1
            raise calib_focus.BoardError("the control board did not take the new levels")
        light(names)

    s._light = refusing


@pytest.mark.parametrize("times, off", [(1, True), (2, False)])
def test_mend_b_the_lasers_are_said_off_only_when_the_board_took_the_off(rig_factory, times, off):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    _refuse_off(r.cal.session, times)
    t = time.monotonic()
    r.cal.cancel()
    assert time.monotonic() - t >= calib_focus.OFF_RETRY_S  # sent again after a pause
    level = "info" if off else "warn"
    assert (level, ended(calib_focus.CANCELLED_WORDS, off=off)) in r.told, r.told[-3:]
    if not off:
        assert "unplug the scanner's USB cable" in r.told[-1][1] and "The lasers are off" not in r.told[-1][1]


def test_mend_b_a_worker_end_whose_off_is_not_taken_says_so(rig_factory, monkeypatch):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    _refuse_off(r.cal.session, 10)
    monkeypatch.setattr(laser_focus, "measure", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    want = ("error", ended(calib_focus.FAILED_WORDS, calib_focus.FAILED_AFTER_WORDS, off=False))
    _wait(lambda: want in r.told, timeout=20, what="the not-confirmed notice")


def test_mend_d_a_worker_failure_during_the_start_ends_the_step_properly(rig_factory, monkeypatch):
    real_step, real_select = calib_focus.FocusSession._step, calib_focus.FocusSession.select

    def step(self, frame, t):
        if self._phase == "off":
            return real_step(self, frame, t)
        raise RuntimeError("boom")

    def select(self, name):
        real_select(self, name)
        time.sleep(0.6)  # the worker fails meanwhile, before the start has made it the session

    monkeypatch.setattr(calib_focus.FocusSession, "_step", step)
    monkeypatch.setattr(calib_focus.FocusSession, "select", select)
    r = rig_factory()
    restores = r.cam.restores
    out = r.cal.start("focus")
    assert out["state"] == "stopped" and not r.cal.active, out["state"]
    assert all_off(r) and r.cam.restores > restores and r.st.devices._sink is None
    assert ("error", ended(calib_focus.FAILED_WORDS, calib_focus.FAILED_AFTER_WORDS)) in r.told
    time.sleep(0.3)  # the worker's own end thread finds it ended: no second notice
    assert sum(1 for _, m in r.told if m.startswith(calib_focus.FAILED_WORDS)) == 1


def test_mend_e_a_frame_index_going_back_starts_the_counts_again(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    r.cam._t0 -= 30.0  # the index jumps 900 ahead ...
    time.sleep(0.3)
    r.cam._t0, r.cam._i = time.perf_counter(), 0  # ... then starts again at 0 (the camera's counter restarted)
    time.sleep(0.2)
    n = len(r.readings("horizontal"))
    r.cal.focus_laser("horizontal")
    _wait(lambda: sum(1 for x in r.readings("horizontal")[n:] if x["found"]) >= 2, timeout=6,
          what="readings after the index went back")
    r.cal.cancel()


def test_mend_f_a_failed_publish_does_not_turn_a_running_step_into_an_error(rig_factory, monkeypatch):
    r = rig_factory()
    monkeypatch.setattr(r.cal, "publish", lambda: (_ for _ in ()).throw(RuntimeError("hub gone")))
    out = r.cal.start("focus")
    assert out["kind"] == "focus" and r.cal.active
    monkeypatch.undo()
    wait_found(r, "vertical", 1)
    r.cal.cancel()
    assert all_off(r)


def test_mend_g_the_words(rig_factory):
    assert calib_focus.MOVED_NOTE == ("A laser's focus was changed, so its line may have moved a little. Redo the laser "
                                      "calibration before you scan.")
    r = rig_factory()
    r.cal.start("focus")
    for kind in ("focus", "lasers"):
        with pytest.raises(ApiError) as e:
            r.cal.start(kind)
        assert e.value.status == 409 and e.value.detail == "Laser focusing is already running."
    r.st._handle_lost("camera", "The scanner stopped.")
    assert ("error", ended(calib_focus.LOST_WORDS, " Connect the scanner again, then start the step again.")) in r.told
    assert not [m for _, m in r.told if "laser focus calibration" in m.lower()]
    r = rig_factory()
    r.cal.start("focus")
    r.st.disconnect()
    assert ("info", ended("Laser focusing ended because the scanner was disconnected.")) in r.told
    assert not r.cal.active and r.cam.lit_now() == ()


# --------------------------------------------------------------------------- the tests the review found missing
def test_the_workers_own_off_runs_even_when_the_managers_end_is_blocked_or_raises(rig_factory, monkeypatch):
    for how in ("blocked", "raises"):
        r = rig_factory()
        r.cal.start("focus")
        wait_found(r, "vertical", 1)
        gate = threading.Event()

        def focus_ended(s, why, how=how, gate=gate):
            if how == "blocked":
                gate.wait(30)
            else:
                raise RuntimeError("the end failed")

        monkeypatch.setattr(r.cal, "focus_ended", focus_ended)
        r.cal.session._on_end = focus_ended
        boom = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))  # noqa: E731
        with monkeypatch.context() as m:
            m.setattr(laser_focus, "measure", boom)
            _wait(lambda: r.cal.session.ending, timeout=20, what="the worker's end")
            _wait(lambda: r.cam.lit_now() == (), timeout=3, what="every laser off")
            assert lit_lasers(r.emits()[-1])[0] == 0 and r.cal.session.off_confirmed
        gate.set()
        monkeypatch.undo()
        r.cal.cancel()


def test_a_switch_refused_from_a_request_is_a_409_with_every_laser_off(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    s = r.cal.session
    light = s._light
    refuse = [1]

    def refusing(names):  # the request's own switch (every laser off first) is not taken; the retried off is
        if refuse[0]:
            refuse[0] -= 1
            raise calib_focus.BoardError("the control board did not take the new levels")
        light(names)

    s._light = refusing
    with pytest.raises(ApiError) as e:
        r.cal.focus_laser("horizontal")
    assert e.value.status == 409 and "could not be switched on alone" in e.value.detail
    assert all_off(r)
    r.cal.cancel()


def test_requests_and_presses_together_never_light_two_lasers_and_never_deadlock(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    stop = threading.Event()
    lit_while_active: list[tuple] = []

    def watch():
        while not stop.is_set():
            if r.cal.active:
                lit_while_active.append(r.cam.lit_now())
            time.sleep(0.005)

    def hammer(k):
        rng = np.random.default_rng(k)
        while not stop.is_set():
            what = rng.integers(0, 4)
            try:
                if what == 0:
                    r.cal.focus_laser(LASERS4[int(rng.integers(0, 4))])
                elif what == 1:
                    r.cal.focus_next()
                elif what == 2:
                    r.st._handle_trigger("short")
                elif not r.cal.active:
                    r.cal.start("focus")
            except ApiError:
                pass
            time.sleep(float(rng.uniform(0.0, 0.05)))

    threads = [threading.Thread(target=watch)] + [threading.Thread(target=hammer, args=(k,)) for k in range(4)]
    for th in threads:
        th.start()
    time.sleep(3.0)
    canceller = threading.Thread(target=r.cal.cancel)
    canceller.start()
    time.sleep(0.5)
    stop.set()
    for th in threads + [canceller]:
        th.join(timeout=20)
        assert not th.is_alive(), "a request or a press is stuck (deadlock)"
    r.cal.cancel()
    assert lit_while_active and all(len(x) <= 1 for x in lit_while_active), [x for x in lit_while_active if len(x) > 1]
    # (the board's own commands are not checked here: a press between two steps lights the aim light, as it should)
    assert not r.cal.active
    if r.st._aim is not None:  # a press after the last step ended lit the aim light, its answer (test_lasers_owned.py)
        assert lit_lasers(r.emits()[-1])[0] == 4, r.emits()[-3:]
        r.st._handle_trigger("long")  # which a long press switches off
    assert all_off(r)


def test_closing_the_app_during_the_step_switches_every_laser_off(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    r.st.shutdown()
    assert not r.cal.active and r.cam.lit_now() == ()
    assert r.sp.duties()[:2] == [0, 0] and r.sp.duties()[3:5] == [0, 0]


def test_end_twice_and_an_idle_end_racing_a_cancel(rig_factory, monkeypatch):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    s = r.cal.session
    with r.st._lock:
        r.cal._end(s, keep=True)
        r.cal._end(s, keep=True)
    assert not s.active and all_off(r)
    now = [0.0]
    monkeypatch.setattr(calib_focus, "_clock", lambda: now[0])
    r.cal.start("focus")
    wait_found(r, "vertical", 2)
    now[0] = calib_focus.IDLE_S + 10.0  # the idle end and a cancel at once
    t = threading.Thread(target=r.cal.cancel)
    t.start()
    t.join(timeout=20)
    assert not t.is_alive()
    time.sleep(0.5)
    assert not r.cal.active and all_off(r)
    ends = [m for _, m in r.told if m.startswith((calib_focus.IDLE_WORDS, calib_focus.CANCELLED_WORDS))]
    assert 1 <= len(ends) <= 2, ends


def test_the_heartbeat_keeps_a_lit_laser_lit(rig_factory):
    """The firmware switches every laser off 1.5 s after the last host line; the host's heartbeat must keep the
    lit laser lit between the step's own commands."""
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    n = len(r.emits())
    seen = []
    t_end = time.monotonic() + 3.0  # twice the watchdog, shorter than the time between comparison pictures
    while time.monotonic() < t_end:
        seen.append(r.cam.lit_now())
        time.sleep(0.05)
    assert r.emits()[n:] == [] or all(lit_lasers(e)[0] <= 1 for e in r.emits()[n:])
    assert all(x == (PWM["vertical"],) for x in seen), set(seen)
    r.cal.cancel()


# --------------------------------------------------------------------------- first run on the real scanner (2026-12-15)
def _levels_all_zero(r: Rig) -> None:
    """The board client's levels "as set" and the device state's are 0 after the step (no lasers lit later by a
    partial level change or a brightness change)."""
    assert tuple(r.st.devices._conn.pico.emitters) == (0, 0, 0), r.st.devices._conn.pico.emitters
    assert all(v == 0 for v in r.st.devices.state()["pico"]["emitters"].values()), r.st.devices.state()["pico"]


def _finish(r: Rig) -> None:
    r.cal.start("focus")
    for name in LASERS4:
        wait_found(r, name, 1)
        r.cal.focus_next()
    assert not r.cal.active


def test_after_cancel_the_stored_levels_are_zero(rig_factory):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    r.cal.cancel()
    _levels_all_zero(r)


def test_after_finish_the_stored_levels_are_zero_and_later_changes_light_no_laser(rig_factory):
    r = rig_factory()
    _finish(r)
    _levels_all_zero(r)
    n = len(r.emits())
    r.st.set_emitters({"dots": 20})  # a partial change, as POST /api/device/emitters {"dots": 20}
    r.st.devices.set_laser_scales((1.0, 0.5, 1.0, 0.5))
    later = r.emits()[n:]
    assert later and all(lit_lasers(e)[0] == 0 for e in later), later
    assert r.cam.lit_now() == ()


def test_after_finish_a_brightness_change_sends_no_lit_command(rig_factory):
    r = rig_factory()
    _finish(r)
    n = len(r.emits())
    r.st.devices.set_laser_scales((1.0, 0.5, 1.0, 0.5))
    assert all(lit_lasers(e)[0] == 0 for e in r.emits()[n:]), r.emits()[n:]
    assert r.cam.lit_now() == ()


def test_after_the_idle_end_the_stored_levels_are_zero(rig_factory, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(calib_focus, "_clock", lambda: now[0])
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    now[0] = calib_focus.IDLE_S + 10.0
    _wait(lambda: not r.cal.active, timeout=10, what="the idle end")
    _wait(lambda: any(m.startswith(calib_focus.IDLE_WORDS) for _, m in r.told), timeout=10, what="the notice")
    _levels_all_zero(r)


def test_after_a_worker_failure_the_stored_levels_are_zero(rig_factory, monkeypatch):
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    monkeypatch.setattr(laser_focus, "measure", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    _wait(lambda: any(m.startswith(calib_focus.FAILED_WORDS) for _, m in r.told), timeout=20, what="the notice")
    _levels_all_zero(r)
