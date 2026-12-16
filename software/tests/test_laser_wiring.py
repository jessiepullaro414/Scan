"""[lasers] channels: which control-board wire lights each laser, a setting instead of swapping two leads.

The map is a choice per laser; the default (no map) is exactly as before. CROSSED below is only an example of a map
that crosses the families: a build whose modules were turned a quarter in their bores so that the wire on channel h
lights an upright line (named vertical_2) and the wire on channel v2 a level line (horizontal). Each laser then takes
its own family's level times its own brightness share, on the wire that lights it. SIDES is the map that makes the
names match the sides on a build whose two vertical lasers are on each other's wire (v = left, v2 = right). These tests
send the real EMIT lines to the real firmware state machine (``firmware/main.py`` behind a fake port: no real board is
ever opened).
"""
from __future__ import annotations

import tomllib

import pytest

from ohs.app.config import Config, ConfigError, LasersConfig, load_config, merge_into, render_template
from ohs.app.live import with_laser_scales
from ohs.devices.pico import Pico, PicoError, PicoParams
from test_devices_pico import FW, SimPico, pct

FOUR = ["vertical", "horizontal", "vertical_2", "horizontal_2"]
CROSSED = {"vertical": "v", "vertical_2": "h", "horizontal": "v2", "horizontal_2": "h2"}  # an example (docstring)
SIDES = {"vertical": "v2", "vertical_2": "v"}


def _cfg(channels=None, brightness=None, lines=FOUR, own=True) -> Config:
    cfg = Config()
    cfg.lasers = LasersConfig(lines=list(lines), own_channels=own, brightness=dict(brightness or {}))
    if channels is not None:
        cfg.lasers.channels = dict(channels)
    return cfg


def _emits(s: SimPico) -> list[str]:
    return [c for c in s.received if c.startswith("EMIT")]


# --------------------------------------------------------------------------- the EMIT lines a board gets
def test_without_a_wiring_the_emit_lines_are_as_before():
    """The default (no map) sends exactly what it sent before: three levels while the second lasers follow."""
    s = SimPico(channels=5)
    try:
        cfg = _cfg(brightness={"vertical_2": 50, "horizontal_2": 80})
        with with_laser_scales(Pico(PicoParams(), transport=s.port), cfg) as pico:
            pico.set_emitters(60, 20, 0)
            assert _emits(s)[-1] == "EMIT 60 20 0 30 16" and s.duties() == pct(60, 20, 0, 30, 16)
            for name, line in (("vertical", "EMIT 60 0 0 0 0"), ("horizontal", "EMIT 0 20 0 0 0"),
                               ("vertical_2", "EMIT 0 0 0 30 0"), ("horizontal_2", "EMIT 0 0 0 0 16")):
                pico.set_emitters(60, 20, 0, only=(cfg.lasers.channel_of(name),))
                assert _emits(s)[-1] == line, name
            pico.all_off()
            assert _emits(s)[-1] == "EMIT 0 0 0" and s.duties() == [0] * 5
        with with_laser_scales(Pico(PicoParams(), transport=s.port), _cfg(lines=["vertical", "horizontal"])) as pico:
            pico.set_emitters(60, 20, 0)
            assert _emits(s)[-1] == "EMIT 60 20 0"
    finally:
        s.close()


def test_a_crossed_wiring_lights_each_laser_at_its_own_familys_level():
    s = SimPico(channels=5)
    try:
        cfg = _cfg(CROSSED, brightness={"vertical_2": 50, "horizontal": 80})
        with with_laser_scales(Pico(PicoParams(heartbeat_s=0.2), transport=s.port), cfg) as pico:
            pico.set_emitters(60, 20, 0)
            # wire v: vertical 60; wire h: vertical_2 60 x 50 %; wire v2: horizontal 20 x 80 %; wire h2: horizontal_2 20
            assert _emits(s)[-1] == "EMIT 60 30 0 16 20" and s.duties() == pct(60, 30, 0, 16, 20)
            assert pico.emitters == (60, 20, 0) and pico.channels == (60, 30, 0, 16, 20)
            assert pico.status()["emit"] == (60, 30, 0, 16, 20)
            pico.set_emitters(60, 20, 40)
            assert _emits(s)[-1] == "EMIT 60 30 40 16 20"
            # one laser at a time: each laser's own wire, nothing else lit
            for name, line in (("vertical", "EMIT 60 0 0 0 0"), ("vertical_2", "EMIT 0 30 0 0 0"),
                               ("horizontal", "EMIT 0 0 0 16 0"), ("horizontal_2", "EMIT 0 0 0 0 20")):
                pico.set_emitters(60, 20, 0, only=(cfg.lasers.channel_of(name),))
                assert _emits(s)[-1] == line, name
            # a family asked off stays dark on whichever wires its lasers are
            pico.set_emitters(0, 20, 0)
            assert _emits(s)[-1] == "EMIT 0 0 0 16 20" and s.duties() == pct(0, 0, 0, 16, 20)
            pico.set_emitters(60, 0, 0)
            assert _emits(s)[-1] == "EMIT 60 30 0 0 0" and s.duties() == pct(60, 30, 0, 0, 0)
            pico.all_off()
            assert _emits(s)[-1] == "EMIT 0 0 0" and s.duties() == [0] * 5 and pico.channels == (0,) * 5
    finally:
        s.close()


def test_a_new_connection_follows_the_wiring(monkeypatch):
    """Every client the app makes goes through with_laser_scales: a reconnect lights the same wires."""
    s = SimPico(channels=5)
    try:
        cfg = _cfg(CROSSED)
        for _ in range(2):  # connect, disconnect, connect again
            with with_laser_scales(Pico(PicoParams(), transport=s.port), cfg) as pico:
                pico.set_emitters(60, 20, 0)
                assert _emits(s)[-1] == "EMIT 60 60 0 20 20"
        assert _emits(s)[-1] == "EMIT 0 0 0"  # close switched every laser off
    finally:
        s.close()

    import ohs.devices.pico as pico_mod
    from ohs.server.devices import DeviceManager

    class NoPort:  # never opens anything: only what the factory sets on a new client is looked at
        def __init__(self, params=None, transport=None, laser_scales=None):
            self.laser_scales = (1.0, 1.0, 1.0, 1.0)
            self.laser_families = (0, 1, 0, 1)

    monkeypatch.setattr(pico_mod, "Pico", NoPort)
    made = DeviceManager._default_pico(_cfg(CROSSED, brightness={"vertical_2": 50}))
    assert made.laser_families == (0, 0, 1, 1) and made.laser_scales == (1.0, 0.5, 1.0, 1.0)


def test_firmware_before_1_2_refuses_a_wiring_that_mixes_families(monkeypatch):
    monkeypatch.setattr(FW, "FW_VERSION", "1.1.0")
    s = SimPico(channels=3)
    try:
        with with_laser_scales(Pico(PicoParams(), transport=s.port), _cfg(CROSSED)) as pico:
            n = len(_emits(s))
            with pytest.raises(PicoError, match="wiring"):
                pico.set_emitters(60, 20, 0)
            assert len(_emits(s)) == n and s.duties() == [0, 0, 0]  # nothing sent, nothing lit
            pico.set_emitters(0, 0, 50)  # the dots alone need no laser wire
            assert _emits(s)[-1] == "EMIT 0 0 50"
            pico.all_off()
            assert _emits(s)[-1] == "EMIT 0 0 0" and s.duties() == [0, 0, 0]
    finally:
        s.close()


# --------------------------------------------------------------------------- the setting
def test_the_wiring_setting_and_its_problems(tmp_path):
    assert Config().lasers.channels == {} and LasersConfig().problems() == []
    crossed = LasersConfig(lines=FOUR, channels=dict(CROSSED), brightness={"vertical_2": 50, "horizontal": 80})
    assert crossed.problems() == []
    assert [crossed.channel_of(n) for n in FOUR] == ["v", "v2", "h", "h2"]
    assert crossed.channel_scales() == (1.0, 0.5, 0.8, 1.0)  # per wire: vertical, vertical_2, horizontal, horizontal_2
    assert crossed.channel_families() == (0, 0, 1, 1) and LasersConfig(lines=FOUR).channel_families() == (0, 1, 0, 1)
    assert crossed.separate()
    # a laser left out keeps its own wire
    part = LasersConfig(lines=FOUR, channels={"vertical": "v2", "vertical_2": "v"})
    assert part.problems() == [] and [part.channel_of(n) for n in FOUR] == ["v2", "h", "v", "h2"]

    def probs(**kw) -> str:
        return "; ".join(LasersConfig(lines=FOUR, **kw).problems())

    assert "vertical_3" in probs(channels={"vertical_3": "v"})
    assert "v3" in probs(channels={"vertical": "v3"})
    assert "more than one laser" in probs(channels={"vertical": "h", "horizontal": "h"})
    left = probs(channels={"vertical_2": "h"})  # horizontal, left out, would take h too
    assert "horizontal" in left and "left out" in left
    assert "own_channels" in probs(channels=dict(CROSSED), own_channels=False)
    # the file: an inline table, round trip, bad values refused with the key
    p = tmp_path / "c.toml"
    p.write_text('[lasers]\nlines = ["vertical", "horizontal", "vertical_2", "horizontal_2"]\n'
                 'channels = { vertical = "v", vertical_2 = "h", horizontal = "v2", horizontal_2 = "h2" }\n',
                 encoding="utf-8")
    cfg = load_config(p)
    assert cfg.lasers.channels == CROSSED and cfg.warnings == []
    back = Config()
    assert merge_into(back, tomllib.loads(render_template(cfg))) == [] and back.lasers == cfg.lasers
    assert "\nchannels = {}\n" in render_template(Config())
    for text, match in (('channels = 3', "lasers.channels"), ('channels = { vertical = 2 }', "lasers.channels"),
                        ('channels = { vertical = "h" }', "lasers.channels")):
        p.write_text(f'[lasers]\nlines = ["vertical", "horizontal", "vertical_2", "horizontal_2"]\n{text}\n',
                     encoding="utf-8")
        with pytest.raises(ConfigError, match=match):
            load_config(p)


def test_the_self_test_lights_each_laser_by_its_wiring():
    from ohs.app.selftest import emitter_checks

    class PerLaser:
        per_laser = True

    got = emitter_checks(_cfg(CROSSED), PerLaser())
    assert got == [("vertical line laser (right)", 0, ("v",)), ("horizontal line laser (top)", 1, ("v2",)),
                   ("vertical line laser (left)", 0, ("h",)), ("horizontal line laser (low)", 1, ("h2",)),
                   ("dot projector", 2, None)]
    assert emitter_checks(_cfg(), PerLaser())[:4] == [
        ("vertical line laser (right)", 0, ("v",)), ("horizontal line laser (top)", 1, ("h",)),
        ("vertical line laser (left)", 0, ("v2",)), ("horizontal line laser (low)", 1, ("h2",))]


def test_the_lasers_step_lights_the_lasers_by_their_wires():
    from ohs.server.calibration import _channel_order

    assert _channel_order(FOUR) == ["vertical", "horizontal", "vertical_2", "horizontal_2"]  # as before
    crossed = LasersConfig(lines=FOUR, channels=dict(CROSSED))
    assert _channel_order(FOUR, crossed.channel_of) == ["vertical", "vertical_2", "horizontal", "horizontal_2"]
    # two lasers of a family swapped: the wires in the board's order, but a family's lasers in their named order, so
    # that the first line of a family seen is named as the first laser of that family
    swap = LasersConfig(lines=FOUR, channels={"vertical": "v2", "vertical_2": "v"})
    assert _channel_order(FOUR, swap.channel_of) == ["vertical", "horizontal", "vertical_2", "horizontal_2"]


def test_a_laser_that_draws_the_other_direction_is_told_in_plain_words():
    from ohs.server.calibration import _turned_notice

    # vertical_2 was lit alone and drew a level line (a module turned a quarter)
    drew = [("vertical", "vertical"), ("horizontal", "horizontal"), ("vertical_2", "horizontal"),
            ("horizontal_2", "horizontal")]
    text = _turned_notice(drew)
    assert text == ("The laser lit for “Vertical 2” draws a level line. Turn that laser a quarter turn in "
                    "its holder, or choose another wire for it under Settings › Line lasers › Wiring."), text
    assert _turned_notice([("vertical", "vertical"), ("horizontal", "horizontal")]) is None


# --------------------------------------------------------------------------- the settings route
def test_the_settings_route_saves_the_wiring_and_the_board_takes_it_at_once(tmp_path, demo_dir):
    from test_app_live import FakeCamera
    from test_app_live import SimPico as LiveSimPico
    from test_server_setup import _app, _get, _ok, _post, _refused

    from ohs.server.testing import ServerThread

    sp = LiveSimPico(channels=5)
    app = _app(tmp_path, demo_dir, camera_factory=lambda _c: FakeCamera(size=(1280, 800), fps=30.0),
               pico_factory=lambda c: with_laser_scales(sp.pico(), c))  # as DeviceManager's own factory
    studio = app.state.studio
    try:
        with ServerThread(app) as srv:
            url = srv.url
            s = _ok(_post(url, "/api/settings/lasers", {"lines": FOUR}))
            assert "channels" not in s["lasers"]  # no wiring: the reply is as before
            _ok(_post(url, "/api/device/connect", {"source": "camera"}))
            _ok(_post(url, "/api/device/emitters", {"vertical": 60, "horizontal": 20, "dots": 0}))
            assert sp.emits()[-1] == "EMIT 60 20 0"
            s = _ok(_post(url, "/api/settings/lasers", {"channels": CROSSED}))
            assert s["lasers"]["channels"] == CROSSED and studio.cfg.lasers.channels == CROSSED
            assert sp.emits()[-1] == "EMIT 60 60 0 20 20"  # applied to the lit lasers at once
            assert load_config(tmp_path / "config.toml").lasers.channels == CROSSED
            # refused: a wire twice, an unknown wire, an unknown laser; nothing written
            for bad, needle in (({"vertical": "h", "horizontal": "h"}, "wire"), ({"vertical": "v9"}, "wire"),
                                ({"vertical_3": "v"}, "not in the list of line lasers")):
                _refused(_post(url, "/api/settings/lasers", {"channels": bad}), 422, needle)
            _refused(_post(url, "/api/settings/lasers", {"channels": {"vertical": 3}}), 422)
            assert load_config(tmp_path / "config.toml").lasers.channels == CROSSED
            # a reconnect lights the same wires
            _ok(_post(url, "/api/device/disconnect"))
            _ok(_post(url, "/api/device/connect", {"source": "camera"}))
            _ok(_post(url, "/api/device/emitters", {"vertical": 60, "horizontal": 20, "dots": 0}))
            assert sp.emits()[-1] == "EMIT 60 60 0 20 20"
            # back to the standard wires: an empty map
            s = _ok(_post(url, "/api/settings/lasers", {"channels": {}}))
            assert "channels" not in s["lasers"] and sp.emits()[-1] == "EMIT 60 20 0"
            _ok(_post(url, "/api/device/disconnect"))
            assert _get(url, "/api/settings").status_code == 200
    finally:
        sp.close()


def test_the_wiring_is_refused_during_a_scan_or_a_calibration(tmp_path, demo_dir):
    from test_server_setup import _app, _ok, _post, _refused

    from ohs.server.testing import ServerThread

    app = _app(tmp_path, demo_dir)
    with ServerThread(app) as srv:
        url = srv.url
        _ok(_post(url, "/api/settings/lasers", {"lines": FOUR}))
        _ok(_post(url, "/api/device/connect", {"source": "sim"}))
        pid = _ok(_post(url, "/api/projects", {"name": "Wiring"}))["id"]
        assert _ok(_post(url, "/api/scan/start", {"project_id": pid}))["state"] == "scanning"
        _refused(_post(url, "/api/settings/lasers", {"channels": CROSSED}), 409, "scan is running")
        _ok(_post(url, "/api/scan/stop"))
        _ok(_post(url, "/api/calibration/start", {"kind": "stereo"}))
        _refused(_post(url, "/api/settings/lasers", {"channels": CROSSED}), 409, "calibration is running")
        _ok(_post(url, "/api/calibration/cancel"))
        assert load_config(tmp_path / "config.toml").lasers.channels == {}
        # wires per laser need each laser on its own wire; switching that off clears the wiring
        _ok(_post(url, "/api/settings/lasers", {"channels": CROSSED}))
        _refused(_post(url, "/api/settings/lasers", {"own_channels": False, "channels": CROSSED}), 422, "own wire")
        s = _ok(_post(url, "/api/settings/lasers", {"own_channels": False}))
        assert s["lasers"]["own_channels"] is False and "channels" not in s["lasers"]
        assert load_config(tmp_path / "config.toml").lasers.channels == {}
        # fewer lasers: the wires of the lasers that are gone go too; the others keep theirs
        _ok(_post(url, "/api/settings/lasers", {"own_channels": True, "channels": CROSSED}))
        s = _ok(_post(url, "/api/settings/lasers", {"lines": ["vertical", "horizontal"]}))
        assert s["lasers"]["channels"] == {"vertical": "v", "horizontal": "v2"}
        assert load_config(tmp_path / "config.toml").lasers.channels == {"vertical": "v", "horizontal": "v2"}
        _ok(_post(url, "/api/device/disconnect"))


def test_with_a_wiring_a_wire_no_laser_uses_stays_off():
    """Without a map a wire no laser uses follows its pair (the three-level EMIT, as before); with a map only the
    listed lasers' wires are driven, so a module left on a wire the settings no longer list is never lit."""
    two = LasersConfig(lines=["vertical", "horizontal"])
    assert two.channel_scales() == (1.0, 1.0, 1.0, 1.0) and two.channel_families() == (0, 1, 0, 1)
    moved = LasersConfig(lines=["vertical", "horizontal"], channels={"horizontal": "v2"})
    assert moved.problems() == [] and moved.channel_scales() == (1.0, 0.0, 1.0, 0.0)
    assert moved.channel_families() == (0, 1, 1, 1)
    s = SimPico(channels=5)
    try:
        cfg = _cfg({"horizontal": "v2"}, lines=["vertical", "horizontal"])
        with with_laser_scales(Pico(PicoParams(), transport=s.port), cfg) as pico:
            pico.set_emitters(60, 20, 0)
            assert _emits(s)[-1] == "EMIT 60 0 0 20 0" and s.duties() == pct(60, 0, 0, 20, 0)
    finally:
        s.close()


# --------------------------------------------------------------------------- firmware before 1.2.0 and a wiring
def test_firmware_before_1_2_refuses_every_wiring(monkeypatch):
    """Its EMIT drives each pair together: with any wiring chosen it would light other wires than the chosen ones
    ({vertical: v2} on two lasers lit the unused wire h2 and not the vertical laser), so nothing that lights a laser is
    sent; the dots alone and every laser off still are."""
    monkeypatch.setattr(FW, "FW_VERSION", "1.1.0")
    s = SimPico(channels=3)
    try:
        for cfg in (_cfg({"vertical": "v2"}, lines=["vertical", "horizontal"]), _cfg(SIDES)):
            assert cfg.lasers.problems() == []
            with with_laser_scales(Pico(PicoParams(), transport=s.port), cfg) as pico:
                n = len(_emits(s))
                for only in (None, (cfg.lasers.channel_of("vertical"),)):
                    with pytest.raises(PicoError, match="1.1.0") as e:
                        pico.set_emitters(60, 20, 0, only=only)
                    assert type(e.value).__name__ == "WiringFirmwareError"  # the app says it in its own words
                assert len(_emits(s)) == n and s.duties() == [0, 0, 0]  # nothing sent, nothing lit
                pico.set_emitters(0, 0, 50)
                assert _emits(s)[-1] == "EMIT 0 0 50"
                pico.all_off()
        with with_laser_scales(Pico(PicoParams(), transport=s.port), _cfg()) as pico:  # no wiring: as before
            pico.set_emitters(60, 20, 0)
            assert _emits(s)[-1] == "EMIT 60 20 0"
    finally:
        s.close()


def test_too_old_firmware_for_the_wiring_is_said_as_it_is(monkeypatch):
    """Not "check the USB cable": the board's firmware is too old for the wiring chosen (each switch-on path)."""
    from types import SimpleNamespace

    from ohs.server.devices import DeviceManager
    from ohs.server.protocol import ApiError

    monkeypatch.setattr(FW, "FW_VERSION", "1.1.0")
    s = SimPico(channels=3)
    try:
        cfg = _cfg(SIDES)
        with with_laser_scales(Pico(PicoParams(), transport=s.port), cfg) as pico:
            told: list[str] = []
            dm = object.__new__(DeviceManager)
            dm.cfg = cfg
            dm._conn = SimpleNamespace(pico=pico, source="camera", scan_levels=None)
            dm._notify = lambda level, msg: told.append(msg)
            dm._on_change = lambda: None
            assert dm.wiring_too_old() == "1.1.0"
            assert dm.emitters_to((60.0, 20.0, 0.0)) is False
            dm.scan_emitters_on("markerless")
            assert len(told) == 2 and all("firmware (1.1.0) is too old for the laser wiring" in m for m in told), told
            assert not any("USB" in m for m in told)
            with pytest.raises(ApiError) as e:
                dm.set_emitters({"vertical": 50.0})
            assert e.value.status == 409 and "too old for the laser wiring" in e.value.detail
            assert "1.2.0" in e.value.hint and "Wiring" in e.value.hint
            assert s.duties() == [0, 0, 0]
            pico.laser_wired = False  # no wiring: nothing to say
            assert dm.wiring_too_old() is None
    finally:
        s.close()


def test_what_a_wiring_change_means_is_said_in_the_app(tmp_path, demo_dir, monkeypatch):
    """A scan does not start dark when the board cannot follow the wiring; a wiring change during the self-test is
    refused; clearing the wiring by another change says so; a wiring saved over a laser calibration says what to check."""
    import test_app_live
    from test_app_live import FakeCamera
    from test_app_live import SimPico as LiveSimPico
    from test_server_setup import _app, _ok, _post, _refused, _wait

    from ohs.server.studio import WIRING_REFIT_TEXT
    from ohs.server.testing import ServerThread

    monkeypatch.setattr(test_app_live.FW, "FW_VERSION", "1.1.0")
    sp = LiveSimPico(channels=3)
    app = _app(tmp_path, demo_dir, camera_factory=lambda _c: FakeCamera(size=(1280, 800), fps=30.0),
               pico_factory=lambda c: with_laser_scales(sp.pico(), c))
    studio = app.state.studio
    told: list[str] = []
    say, dev_say = studio.notify, studio.devices._notify
    studio.notify = lambda level, msg: (told.append(msg), say(level, msg))
    studio.devices._notify = lambda level, msg: (told.append(msg), dev_say(level, msg))
    try:
        with ServerThread(app) as srv:
            url = srv.url
            _ok(_post(url, "/api/settings/lasers", {"lines": FOUR}))
            _ok(_post(url, "/api/device/connect", {"source": "camera"}))
            _wait(lambda: (studio.devices.launch_check() or {}).get("state") != "running", what="the start-up check")
            _ok(_post(url, "/api/device/emitters", {"vertical": 60, "horizontal": 20, "dots": 0}))
            assert sp.emits()[-1] == "EMIT 60 20 0"
            told.clear()
            _ok(_post(url, "/api/settings/lasers", {"channels": SIDES}))
            assert sp.emits()[-1] == "EMIT 0 0 0"  # lit the old way, which the new wiring does not fit: off
            assert any("firmware (1.1.0) is too old for the laser wiring" in m for m in told), told
            assert not any(WIRING_REFIT_TEXT in m for m in told)  # no laser calibration here
            _refused(_post(url, "/api/device/emitters", {"vertical": 60}), 409, "too old for the laser wiring")
            pid = _ok(_post(url, "/api/projects", {"name": "Wiring"}))["id"]
            _refused(_post(url, "/api/scan/start", {"project_id": pid}), 409, "too old for the laser wiring")
            # the self-test lights each laser by its wire: no wiring change meanwhile (the brightness is fine)
            active = studio.jobs.active
            monkeypatch.setattr(studio.jobs, "active", lambda kind=None: kind == "selftest" or active(kind))
            _refused(_post(url, "/api/settings/lasers", {"channels": {}}), 409, "self-test")
            _ok(_post(url, "/api/settings/lasers", {"brightness": {"vertical": 80}}))
            monkeypatch.setattr(studio.jobs, "active", active)
            # another change clears the wiring: said
            told.clear()
            s = _ok(_post(url, "/api/settings/lasers", {"own_channels": False}))
            assert "channels" not in s["lasers"]
            assert any("The wires chosen under Wiring were cleared" in m for m in told), told
            # a wiring saved over a laser calibration: what to check
            state = studio.setup.state

            def calibrated(*a, **k):
                d = state(*a, **k)
                d["calibration"]["lasers"] = list(FOUR)
                return d

            monkeypatch.setattr(studio.setup, "state", calibrated)
            _ok(_post(url, "/api/settings/lasers", {"own_channels": True}))
            told.clear()
            _ok(_post(url, "/api/settings/lasers", {"channels": SIDES}))
            assert any(m.endswith(WIRING_REFIT_TEXT) for m in told), told
            _ok(_post(url, "/api/device/disconnect"))
    finally:
        sp.close()


def test_the_lasers_step_says_once_when_two_lasers_are_on_each_others_wire():
    from test_laser_sheet_roles import _laser_report

    from ohs.server.calib_results import build_result

    planes, report = _laser_report(None)
    assert "notes" not in build_result("lasers", planes, report)  # as before
    report["families"] = {"vertical": {"names": ["vertical", "vertical_2"], "planes_found": 2, "one_at_a_time": True,
                                       "renamed": {"vertical": "vertical_2", "vertical_2": "vertical"}},
                          "horizontal": {"names": ["horizontal", "horizontal_2"], "planes_found": 2}}
    r = build_result("lasers", planes, report)
    assert r["notes"] == ["The two vertical lasers are wired the other way round from what their names say. The "
                          "calibration allows for it. To make the brightness sliders and the self-test name the right "
                          "one, choose their wires under Settings › Line lasers › Wiring."]
    assert not any("wired" in a["text"] for a in r["advice"]) and r["grade"] == "excellent"


@pytest.fixture(scope="module")
def demo_dir(tmp_path_factory):
    from ohs.server.demo import DemoParams, demo_path, generate_demo

    d = tmp_path_factory.mktemp("wiring_demo")
    generate_demo(demo_path(d), DemoParams(n_frames=12, image_size=(640, 400)))
    return d
