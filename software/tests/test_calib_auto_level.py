"""The laser step sets the laser brightness by itself (calib_guide.LevelController, 2026-12-13).

On the real scanner the camera's automatic exposure made the laser lines either saturated bands
20-24 px wide (dim room, lasers at 100 %) or faint on a white page near 255 (bright room). The
calibration session now steps the two family levels down when a line is a saturated band and up
when it is too faint, only then, never above the step's profile level, frozen while a view is
being captured, and nothing is written to the settings.

The controller is tested on a model of the camera (the peak in DN proportional to the level and
clipped at 255, the saturated plateau growing with the overdrive); the measurement on the real
pictures; the session through the server with the virtual scanner as the camera and the real
firmware logic on a fake control board (``test_app_live.SimPico``).
"""
from __future__ import annotations

import random
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ohs.server import calib_guide as g

FAMS = ("vertical", "horizontal")
FOUR = ("vertical", "horizontal", "vertical_2", "horizontal_2")
NOW = Path(__file__).parent / "data" / "laser_lines_bright_real.jpg"  # four lit at 100 %, lines 20-24 px wide


# --------------------------------------------------------------------------- a model of the camera
def model_verdicts(levels, gain=8.0, bg=60.0, noise=0.0, rng=None):
    """What the guide would say per family at these levels: the line's peak above the paper is
    ``gain * level`` DN (with noise), clipped at 255; the saturated plateau grows with the overdrive.
    The extractor takes a plateau up to 7 px and needs a contrast of 20 DN (with a margin: 30)."""
    out = {}
    for fam, lv in levels.items():
        amp = gain * lv * (1.0 + (rng.gauss(0.0, noise) if rng else 0.0))
        over = (bg + amp) / 255.0
        plateau = 0.0 if over <= 1.0 else 3.0 + 6.0 * (over - 1.0)
        contrast = min(255.0, bg + amp) - bg
        out[fam] = "bright" if plateau > 7.0 else "faint" if contrast < 30.0 else "fine"
    return out


def run(ctrl, n, t0=0.0, dt=0.1, board=True, frozen=False, **kw):
    """n frames at 10 fps: ``(changes, t)``."""
    changes = 0
    t = t0
    for _ in range(n):
        if ctrl.update(model_verdicts(dict(ctrl.levels), **kw), t, board=board, frozen=frozen) is not None:
            changes += 1
        t += dt
    return changes, t


def test_from_full_power_it_comes_down_and_settles():
    ctrl = g.LevelController({"vertical": 100.0, "horizontal": 100.0})
    assert ctrl.levels == {"vertical": 100.0, "horizontal": 100.0} and not ctrl.changed
    changes, t = run(ctrl, 100)
    assert 0 < changes < 12 and ctrl.changed and ctrl.direction == "down"
    assert all(model_verdicts(dict(ctrl.levels))[f] == "fine" for f in FAMS), ctrl.levels
    assert run(ctrl, 1000, t0=t)[0] == 0  # steady: no change for a thousand frames


def test_from_the_floor_it_comes_up_and_settles_below_the_ceiling():
    ctrl = g.LevelController({"vertical": 60.0, "horizontal": 60.0}, start={"vertical": 2.0, "horizontal": 2.0})
    changes, t = run(ctrl, 150, gain=1.5)
    assert changes > 0 and all(model_verdicts(dict(ctrl.levels), gain=1.5)[f] == "fine" for f in FAMS), ctrl.levels
    assert all(v <= 60.0 for v in ctrl.levels.values())
    assert run(ctrl, 1000, t0=t, gain=1.5)[0] == 0


def test_with_noise_it_does_not_hunt():
    rng = random.Random(3)
    ctrl = g.LevelController({"vertical": 100.0, "horizontal": 100.0})
    run(ctrl, 100, noise=0.25, rng=rng)
    changes, _ = run(ctrl, 2000, t0=10.0, noise=0.25, rng=rng)
    assert changes <= 6, changes  # the bracket narrows: a few steps at most, then still


def test_ceiling_and_floor_hold():
    ctrl = g.LevelController({"vertical": 40.0, "horizontal": 40.0})
    run(ctrl, 300, gain=0.05)  # far too faint even at the ceiling
    assert ctrl.levels == {"vertical": 40.0, "horizontal": 40.0} and not ctrl.changed  # never above the profile
    assert ctrl.at_ceiling("vertical") and not ctrl.at_floor("vertical")
    ctrl = g.LevelController({"vertical": 100.0, "horizontal": 100.0})
    run(ctrl, 300, gain=500.0)  # saturated even at the floor
    assert ctrl.levels == {"vertical": g.LEVEL_FLOOR, "horizontal": g.LEVEL_FLOOR} and ctrl.at_floor("horizontal")


def test_board_not_found_never_up_and_frozen_never_changes():
    ctrl = g.LevelController({"vertical": 60.0, "horizontal": 60.0}, start={"vertical": 5.0, "horizontal": 5.0})
    assert run(ctrl, 200, gain=1.0, board=False)[0] == 0 and ctrl.levels["vertical"] == 5.0
    ctrl = g.LevelController({"vertical": 100.0, "horizontal": 100.0})
    assert run(ctrl, 200, frozen=True)[0] == 0 and ctrl.levels["vertical"] == 100.0


def test_it_waits_for_the_change_to_settle():
    ctrl = g.LevelController({"vertical": 100.0, "horizontal": 100.0})
    times = []
    t = 0.0
    for _ in range(40):
        if ctrl.update({"vertical": "bright", "horizontal": "fine"}, t, board=True) is not None:
            times.append(t)
        t += 0.05
    assert len(times) >= 2 and min(b - a for a, b in zip(times, times[1:])) >= g.LEVEL_SETTLE_S - 1e-9
    assert ctrl.levels["horizontal"] == 100.0  # a fine family is left alone


# --------------------------------------------------------------------------- the real pictures
def test_real_bright_pictures_measure_saturated():
    from ohs.calib.board import CharucoSpec
    from ohs.sim.nominal import nominal_calibration

    img = cv2.imread(str(NOW), cv2.IMREAD_GRAYSCALE)
    det = g.BoardDetector("lasers", CharucoSpec(), nominal_calibration((640, 400)), "letter", names=FOUR)
    d = det.detect(SimpleNamespace(image_size=(640, 400), left=img, right=img, index=0, t_host=0.0))
    v = g.exposure_verdicts(d)
    assert "bright" in v.values(), (v, d.exposure)


def test_the_too_wide_sentence_waits_for_the_floor():
    """With the session setting the brightness, a saturated wide line is said only at the floor,
    then as out of focus with the focus hint (no brightness slider advice)."""
    from ohs.server.calibration import _reason_hint

    d = g.Detection("lasers", 0, 0.0, (640, 400), None, T_cb=np.eye(4), names=g.STANDARD_LINES,
                    line_points={"vertical": 0, "horizontal": 40}, margin={"vertical": 0, "horizontal": 40},
                    lines_found={"vertical": [0], "horizontal": [40]}, too_wide={"vertical": (1, 24.0)},
                    exposure={"index": 0, "paper": 120.0, "vertical": {"plateau_px": 20.0, "contrast": None},
                              "horizontal": {"plateau_px": 0.0, "contrast": 90.0}})
    today = g.line_problems(d)
    assert today[0].startswith("the vertical laser line is too wide to measure: too bright or out of focus")
    d.auto_level = {"vertical": {"level": 36.0, "floor": False, "ceiling": False},
                    "horizontal": {"level": 100.0, "floor": False, "ceiling": True}}
    assert g.line_problems(d) == [today[-1]]  # only the old margin sentence while the level comes down
    d.auto_level["vertical"] = {"level": 2.0, "floor": True, "ceiling": False}
    first = g.line_problems(d)[0]
    assert first == "the vertical laser line is too wide to measure: out of focus (about 25 px; the app needs a thin line)"
    hint = g.next_hint("lasers", d, [], (640, 400), (6, 10))["text"]
    assert hint.startswith("Focus the laser: turn its focus ring") and "Brightness" not in hint
    assert _reason_hint(first) == g.FOCUS_ONLY_HINT and "Brightness" not in g.FOCUS_ONLY_HINT


def test_too_much_light_is_said_at_the_ceiling_only():
    from ohs.server.calibration import _reason_hint

    d = g.Detection("lasers", 0, 0.0, (640, 400), None, T_cb=np.eye(4), names=g.STANDARD_LINES,
                    line_points={"vertical": 0, "horizontal": 40}, margin={"vertical": 0, "horizontal": 40},
                    lines_found={"vertical": [0], "horizontal": [40]},
                    exposure={"index": 0, "paper": 240.0, "vertical": {"plateau_px": 0.0, "contrast": None},
                              "horizontal": {"plateau_px": 0.0, "contrast": 60.0}})
    old = g.line_problems(d)
    assert not any("too much light" in p for p in old)  # without the session's brightness: as today
    d.auto_level = {"vertical": {"level": 40.0, "floor": False, "ceiling": False},
                    "horizontal": {"level": 100.0, "floor": False, "ceiling": True}}
    assert g.line_problems(d) == old  # below the ceiling the session raises the level first
    d.auto_level["vertical"] = {"level": 100.0, "floor": False, "ceiling": True}
    p = g.line_problems(d)
    assert p[0] == g.TOO_MUCH_LIGHT and p[1:] == old
    assert g.next_hint("lasers", d, [], (640, 400), (6, 10))["text"] == g.TOO_MUCH_LIGHT_HINT
    assert _reason_hint(p[0]) == g.TOO_MUCH_LIGHT_HINT
    d.exposure["paper"] = 150.0  # a dim page: the line is faint for another reason
    assert g.line_problems(d) == old


def test_a_good_view_is_fine():
    from ohs.sim.board_camera import SimBoardCamera

    cam = SimBoardCamera("lasers", realtime=False, image_size=(640, 400))
    f = cam.frame_at(cam.dwell_times()[0])
    d = g.BoardDetector("lasers", cam.spec, cam.true_calibration, "letter").detect(f)
    assert g.line_problems(d) == [] and g.exposure_verdicts(d) == {"vertical": "fine", "horizontal": "fine"}


MORE_LINES = ("More laser lines are in view than the app is set up for: if your scanner has four line lasers, set "
              "Settings > Line lasers to Four and take the views again.")


def test_two_set_up_four_lit_the_view_warns():
    """Four thin lines lit, the app set up for two: the view is taken (as before) and warns."""
    from ohs.server.calibration import CalibrationSession
    from ohs.sim.board_camera import SimBoardCamera

    def warnings(lasers, names):
        cam = SimBoardCamera("lasers", realtime=False, lasers=lasers)
        det = g.BoardDetector("lasers", cam.spec, cam.true_calibration, "letter", names=names)
        d = det.detect(cam.frame_at(cam.dwell_times()[0]))
        me = SimpleNamespace(kind="lasers", stereo=False, spec=cam.spec, _det=det, lines=names)
        return g.usable_reason(d), CalibrationSession._view_warnings(me, d)

    reason, w = warnings(4, g.STANDARD_LINES)
    assert reason is None and w == [MORE_LINES]  # not refused: warned
    assert warnings(4, FOUR)[1] == [] and warnings(2, g.STANDARD_LINES) == (None, [])


def test_after_a_solve_the_session_levels_come_back():
    """The manager lights the lasers at the session's levels (after a solve back to capturing), and
    at the profile's levels exactly when the session does not set them (the off switch)."""
    from ohs.server.calibration import CalibrationManager, CalibrationSession

    sent = []
    dev = SimpleNamespace(source="camera", has_pico=True, emitters_to=lambda lv, only=None: sent.append(lv) or True)
    mgr = SimpleNamespace(st=SimpleNamespace(devices=dev), _levels=lambda kind: (100.0, 80.0, 0.0))
    s = SimpleNamespace(kind="lasers", emitter_levels=lambda base: base)
    CalibrationManager._emitters_on(mgr, s)
    s = SimpleNamespace(kind="lasers", laser_level={"vertical": 12.0, "horizontal": 15.0})
    s.emitter_levels = lambda base: CalibrationSession.emitter_levels(s, base)
    CalibrationManager._emitters_on(mgr, s)
    assert sent == [(100.0, 80.0, 0.0), (12.0, 15.0, 0.0)]


# --------------------------------------------------------------------------- the session, through the server
def _server_bits():
    pytest.importorskip("fastapi")
    pytest.importorskip("open3d")
    requests = pytest.importorskip("requests")
    from test_app_live import SimPico
    from test_server_calibration import _app, _wait

    return requests, SimPico, _app, _wait


def _step_emits(sp) -> list[str]:
    """The control board's EMIT commands from the step's start on (connecting switches them off first)."""
    e = sp.emits()
    k = next((i for i, x in enumerate(e) if x != "EMIT 0 0 0"), len(e))
    return e[k:]


def _lit(sp) -> list[str]:
    """The EMIT commands that light something (switching off is sent several times on the way out)."""
    return [x for x in sp.emits() if x != "EMIT 0 0 0"]


def _emit_levels(sp) -> tuple[float, ...]:
    """The last EMIT as five channels (V, H, dots, V2, H2); a three-level EMIT lights V2 / H2 as V / H."""
    e = sp.emits()
    if not e:
        return (0.0,) * 5
    v = [float(x) for x in e[-1].split()[1:]]
    return tuple(v[:5]) if len(v) >= 5 else (v[0], v[1], v[2], v[0], v[1])


_CHANNEL = {"vertical": 0, "horizontal": 1, "vertical_2": 3, "horizontal_2": 4}


def _level_camera(sp, gain: float, lasers: int = 2):
    """The virtual scanner as the camera: its laser stripes follow the levels the fake control board
    was sent last (``gain`` DN on the page at 100 %), so a stripe saturates at high levels."""
    from ohs.sim import board_camera as bc

    class LevelCamera(bc.SimBoardCamera):
        def read(self, timeout: float = 1.0):
            self._now = _emit_levels(sp)
            bc.LASER_DN = gain
            return super().read(timeout)

        def _stripe(self, name, T_cb):
            P, amp = super()._stripe(name, T_cb)
            now = getattr(self, "_now", (100.0,) * 5)
            return P, amp * (now[_CHANNEL.get(name, 0 if name.startswith("vertical") else 1)] / 100.0)

    return LevelCamera("lasers", image_size=(640, 400), fps=8.0, realtime=True, dwell_s=2.5, move_s=0.4,
                       lasers=lasers)


def _run_session(tmp_path, monkeypatch, *, gain, sigma=2.5, exposure=None, auto=True, until, timeout=60.0,
                 lasers=2, finish=None, cancel=True):
    """A laser step on the level camera with a fake control board; ``until(state)`` is polled with
    ``{"sp", "notes", "live", "url", "requests", "studio"}``, then ``finish(state)`` runs and the
    session is cancelled (``cancel``; else the app shuts down with it running). The state."""
    requests, SimPico, _app, _wait = _server_bits()
    from ohs.server.testing import LiveReader, ServerThread, decode
    from ohs.sim import board_camera as bc

    monkeypatch.setattr(bc, "LASER_SIGMA_PX", sigma)
    monkeypatch.setattr(bc, "LASER_DN", bc.LASER_DN)
    if exposure is not None:
        monkeypatch.setattr(bc, "LASER_EXPOSURE", exposure)
    sp = SimPico(channels=5 if lasers == 4 else 3)
    cam = _level_camera(sp, gain, lasers)
    (tmp_path / "device").mkdir()
    cam.true_calibration.save(tmp_path / "device" / "calibration.json")
    demo = tmp_path / "demo"
    from ohs.server.demo import DemoParams, demo_path, generate_demo

    generate_demo(demo_path(demo), DemoParams(n_frames=12, image_size=(640, 400)))
    app = _app(tmp_path, demo, camera_factory=lambda _c: cam, pico_factory=lambda _c: sp.pico())
    studio = app.state.studio
    studio.cfg.emitters.auto_level = auto
    if lasers == 4:
        studio.cfg.lasers.lines = list(FOUR)
        studio.cfg.lasers.own_channels = True
    notes: list = []
    real_notify = studio.notify
    studio.notify = lambda level, msg, *a, **kw: (notes.append((level, msg)), real_notify(level, msg, *a, **kw))[1]
    cfg_file = tmp_path / "config.toml"
    before = cfg_file.read_bytes() if cfg_file.exists() else None
    state = {"sp": sp, "notes": notes, "live": [], "requests": requests, "studio": studio}
    with ServerThread(app) as srv, LiveReader(srv.ws_url) as ws:
        url = state["url"] = srv.url
        r = requests.post(url + "/api/device/connect", json={"source": "camera"}, timeout=60)
        assert r.status_code == 200, r.text
        r = requests.post(url + "/api/calibration/start", json={"kind": "lasers"}, timeout=60)
        assert r.status_code == 200, r.text
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            while True:
                try:
                    m, _ = decode(ws.recv(timeout=0))
                except TimeoutError:
                    break
                if isinstance(m, dict) and m.get("type") == "calib":
                    state["live"].append(m)
            if until(state):
                break
            time.sleep(0.2)
        state["session"] = requests.get(url + "/api/calibration", timeout=30).json()
        state["capture"] = requests.post(url + "/api/calibration/capture", timeout=60)
        if finish is not None:
            finish(state)
        if cancel:
            r = requests.post(url + "/api/calibration/cancel", timeout=60)
            assert r.status_code == 200, r.text
    state["config_untouched"] = (cfg_file.read_bytes() if cfg_file.exists() else None) == before
    return state


@pytest.mark.slow
def test_the_session_lowers_saturated_lines_and_captures_at_a_frozen_level(tmp_path, monkeypatch):
    def until(st):
        s = st["requests"].get(st["url"] + "/api/calibration", timeout=30).json()
        st["views"] = s["views"]
        return len(s["views"]) >= 1

    st = _run_session(tmp_path, monkeypatch, gain=4000.0, until=until, timeout=90.0)
    sent = [tuple(float(v) for v in e.split()[1:4]) for e in _step_emits(st["sp"])]
    assert sent[0] == (100.0, 100.0, 0.0) and sent[-1] == (0.0, 0.0, 0.0)  # on at the profile, off at the end
    lowered = [x for x in sent[1:] if x != (0.0, 0.0, 0.0)]
    assert lowered and all(v < 100.0 and h < 100.0 and d == 0.0 for v, h, d in lowered), sent
    assert max(v for v, _, _ in lowered[1:] or [(0.0, 0, 0)]) < lowered[0][0], sent  # below the first step, ever after
    assert st["views"], "no view was captured"
    view = st["views"][0]
    assert (view["laser_level"]["vertical"], view["laser_level"]["horizontal"], 0.0) in lowered
    told = [m for lv, m in st["notes"] if m.startswith("Laser brightness")]
    assert len(told) == 1 and told[0].startswith("Laser brightness set to ") and "not overexposed" in told[0], told
    assert st["config_untouched"]
    assert st["live"] and all(set(m["laser_level"]) == {"vertical", "horizontal"} for m in st["live"])
    assert st["live"][-1]["laser_level"]["vertical"] < 100.0
    rec = Path(st["session"]["recording"])
    meta = "".join(p.read_text(encoding="utf-8") for p in rec.glob("*.json"))
    assert '"laser_level"' in meta


@pytest.mark.slow
def test_the_off_switch_lights_the_lasers_as_before(tmp_path, monkeypatch):
    st = _run_session(tmp_path, monkeypatch, gain=4000.0, auto=False, until=lambda st: False, timeout=8.0)
    assert _lit(st["sp"]) == ["EMIT 100 100 0"] and st["sp"].emits()[-1] == "EMIT 0 0 0", st["sp"].emits()
    assert not any(m.startswith("Laser brightness") for _, m in st["notes"])
    assert all("laser_level" not in v for v in st["session"]["views"])
    assert st["live"] and all("laser_level" not in m for m in st["live"])
    assert st["config_untouched"]


@pytest.mark.slow
def test_too_much_light_on_the_board_is_said(tmp_path, monkeypatch):
    """A page near white (bright room) and faint lines at the profile's level: the level stays, the
    refusal names the light."""
    def until(st):
        r = st["requests"].post(st["url"] + "/api/calibration/capture", timeout=60)
        st["refusal"] = r.json() if r.status_code == 409 else None
        return st["refusal"] is not None and "too faint" in st["refusal"]["detail"]

    st = _run_session(tmp_path, monkeypatch, gain=12.0, exposure=1.08, until=until, timeout=60.0)
    assert st["refusal"]["detail"] == ("Not captured: the laser lines are too faint against the paper: there is too "
                                       "much light on the board."), st["refusal"]
    assert st["refusal"]["hint"] == g.TOO_MUCH_LIGHT_HINT
    assert _lit(st["sp"]) == ["EMIT 100 100 0"], st["sp"].emits()  # never above the profile
