"""Cameras mounted upside down (``[camera] upside_down``): a display and wording setting only.

* Off (the default): every byte the server sends is as before: ``/api/settings`` and ``/api/device`` carry no new key.
* On: the device state says ``upside_down: true`` (the app turns the pictures, swaps the panes, turns the 3D view);
  the calibration's words about where in the picture follow the turned picture; the laser result's note "wired the
  other way round" is left out where the 180-degree turn alone explains it. No number changes.
* The notice: with the setting off, gravity read by the motion sensor that says the pictures are upside down for a
  clear majority of a scan or of a calibration's views (:mod:`ohs.server.upright`) offers to switch it on, once.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ohs.app.config import Config, load_config

# --------------------------------------------------------------------------- the setting


def test_the_setting_is_off_by_default_and_read_from_the_file(tmp_path):
    assert Config().camera.upside_down is False
    p = tmp_path / "config.toml"
    p.write_text("[camera]\nupside_down = true\n", encoding="utf-8")
    assert load_config(p).camera.upside_down is True


pytest.importorskip("fastapi")
requests = pytest.importorskip("requests")

from ohs.server.app import create_app  # noqa: E402
from ohs.server.testing import ServerThread  # noqa: E402

T = 30


@pytest.fixture
def env(tmp_path):
    cfg = Config()
    cfg.paths.calibration = str(tmp_path / "device" / "calibration.json")
    cfg.paths.scans_dir = str(tmp_path / "scans")
    cfg.paths.printables_dir = str(tmp_path / "printables")
    app = create_app(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                     data_dir=tmp_path / "data", config_path=tmp_path / "config.toml")
    with ServerThread(app) as srv:
        yield {"url": srv.url, "root": tmp_path, "studio": app.state.studio}


def _get(url, path):
    r = requests.get(url + path, timeout=T)
    assert r.status_code == 200, r.text
    return r.json()


def _post(url, path, body):
    r = requests.post(url + path, json=body, timeout=T)
    assert r.status_code == 200, r.text
    return r.json()


def test_off_sends_what_it_sent_before(env):
    """Off: no new key in the settings or the device state (every byte as before)."""
    url = env["url"]
    s = _get(url, "/api/settings")
    assert "upside_down" not in s["camera"], s["camera"]
    assert set(s["camera"]) == {"index", "backend", "width", "height", "fps", "fourcc", "exposure", "gain", "swap_lr",
                                "second_index", "calib_exposure"}
    d = _get(url, "/api/device")
    assert "upside_down" not in d and "upside_down_hint" not in d, d


def test_switching_it_on_and_off(env):
    url, root, studio = env["url"], env["root"], env["studio"]
    s = _post(url, "/api/settings/camera", {"upside_down": True})
    assert s["camera"]["upside_down"] is True and studio.cfg.camera.upside_down is True
    assert "upside_down = true" in (root / "config.toml").read_text(encoding="utf-8")
    assert load_config(root / "config.toml").camera.upside_down is True
    assert _get(url, "/api/device")["upside_down"] is True
    s = _post(url, "/api/settings/camera", {"upside_down": False})
    assert "upside_down" not in s["camera"] and studio.cfg.camera.upside_down is False
    assert "upside_down" not in _get(url, "/api/device")
    # the other camera settings are untouched by it
    assert s["camera"]["index"] == 0 and s["camera"]["swap_lr"] is False


# --------------------------------------------------------------------------- the calibration's words
from ohs.server import calib_guide as guide  # noqa: E402

SIZE = (1280, 800)


def _views(regions, faces=()):
    out = []
    for c, r in regions:
        out.append(SimpleNamespace(center_uv=np.array([(c + 0.5) * SIZE[0] / 3, (r + 0.5) * SIZE[1] / 3]), face=None,
                                   tilt_deg=None, distance_mm=None))
    for f in faces:
        out.append(SimpleNamespace(center_uv=None, face=np.array(f, float), tilt_deg=30.0, distance_mm=None))
    return out


def test_the_place_in_the_picture_is_said_of_the_turned_picture():
    views = _views([(1, 1)])  # the middle is done: next, the top-left corner of the picture as the camera sends it
    h = guide.next_hint("stereo", None, views, SIZE, (15, 25))
    assert h["text"] == "Move the board to the top-left corner of the picture" and h["region"] == [0.0, 0.0, 0.3333, 0.3333]
    t = guide.next_hint("stereo", None, views, SIZE, (15, 25), turned=True)
    # the same place of the camera's picture (the app turns the box with the picture), named as the person sees it
    assert t["text"] == "Move the board to the bottom-right corner of the picture", t
    assert t["region"] == h["region"]
    edge = _views([(1, 1), (0, 0), (2, 0), (0, 2), (2, 2)])  # next: the top edge
    assert guide.next_hint("stereo", None, edge, SIZE, (15, 25))["text"].endswith("the top edge of the picture")
    assert guide.next_hint("stereo", None, edge, SIZE, (15, 25), turned=True)["text"].endswith("the bottom edge of the picture")


def test_the_tilt_is_said_as_the_person_sees_it():
    every = [(c, r) for c in range(3) for r in range(3)]
    views = _views(every)  # every place done, no tilt yet: the first asked for is the camera's "left"
    h = guide.next_hint("stereo", None, views, SIZE, (15, 25))
    # (calguide, 2026-12-17: the tilt words name the board's edge that goes away from the scanner)
    assert h["tilt"] == "left" and h["text"].startswith("Turn the board so its left side in the picture is farther"), h
    t = guide.next_hint("stereo", None, views, SIZE, (15, 25), turned=True)
    assert t["tilt"] == "left" and t["text"].startswith("Turn the board so its right side in the picture is farther"), t
    # left and right done (in the camera's terms): next "up", which the person sees as down
    lr = _views(every, faces=[(-1, 0, -1), (1, 0, -1)])
    assert guide.next_hint("stereo", None, lr, SIZE, (15, 25))["text"].startswith(
        "Tilt the top of the board away from the scanner")
    assert guide.next_hint("stereo", None, lr, SIZE, (15, 25), turned=True)["text"].startswith(
        "Tilt the bottom of the board away from the scanner")


# --------------------------------------------------------------------------- the laser result's note
FOUR = ["vertical", "horizontal", "vertical_2", "horizontal_2"]


def _report(families):
    from test_laser_sheet_roles import _laser_report

    planes, report = _laser_report(None)
    report["families"] = families
    return planes, report


SWAPPED = {"vertical": {"names": ["vertical", "vertical_2"], "planes_found": 2, "one_at_a_time": True,
                        "renamed": {"vertical": "vertical_2", "vertical_2": "vertical"}},
           "horizontal": {"names": ["horizontal", "horizontal_2"], "planes_found": 2, "one_at_a_time": True,
                          "renamed": {"horizontal": "horizontal_2", "horizontal_2": "horizontal"}}}
IN_ORDER = {"vertical": {"names": ["vertical", "vertical_2"], "planes_found": 2, "one_at_a_time": True},
            "horizontal": {"names": ["horizontal", "horizontal_2"], "planes_found": 2, "one_at_a_time": True}}


def test_a_half_turn_reverses_the_order_of_every_family():
    """Why the note is explained by the turn: turning the cameras 180 degrees about their axis turns x into -x and
    y into -y, so every sheet's intercept changes sign and each family's order is reversed exactly."""
    from ohs.calib.laser_planes import plane_intercept

    Rz = np.diag([-1.0, -1.0, 1.0])
    for fam, sheets in (("vertical", [((0.99, 0.0, 0.14), -30.0), ((0.99, 0.02, -0.14), 10.0)]),
                        ("horizontal", [((0.01, 0.98, 0.2), 25.0), ((0.0, 0.99, -0.12), -12.0)])):
        up = [plane_intercept((np.array(n) / np.linalg.norm(n), d), fam) for n, d in sheets]
        turned = [plane_intercept((Rz @ (np.array(n) / np.linalg.norm(n)), d), fam) for n, d in sheets]
        assert np.allclose(turned, [-x for x in up])
        assert np.argsort(turned).tolist() == np.argsort(up)[::-1].tolist()


def test_the_wiring_note_is_left_out_where_the_turn_explains_it():
    from ohs.server.calib_results import build_result

    planes, report = _report(SWAPPED)
    assert len(build_result("lasers", planes, report)["notes"]) == 2  # as before
    r = build_result("lasers", planes, report, turned=True)
    assert "notes" not in r, r.get("notes")
    # turned, but a family in the names' order: its wires really are the other way round
    planes, report = _report(IN_ORDER)
    assert "notes" not in build_result("lasers", planes, report)  # as before
    r = build_result("lasers", planes, report, turned=True)
    assert r["notes"] == [n.replace("vertical", fam) for fam in ("vertical", "horizontal")
                          for n in ["The two vertical lasers are wired the other way round from what their names say. "
                                    "The calibration allows for it. To make the brightness sliders and the self-test "
                                    "name the right one, choose their wires under Settings › Line lasers › Wiring."]]
    # a family not lit one at a time, or with a plane missing, tells nothing either way
    planes, report = _report({"vertical": {"names": ["vertical", "vertical_2"], "planes_found": 2},
                              "horizontal": {"names": ["horizontal", "horizontal_2"], "planes_found": 1,
                                             "one_at_a_time": True}})
    assert "notes" not in build_result("lasers", planes, report, turned=True)


# --------------------------------------------------------------------------- the notice's rule
from ohs.server import upright  # noqa: E402


def _samples(acc, n):
    a = np.asarray(acc, float)
    return [SimpleNamespace(t_host=0.001 * i, t_device=0.0, gyro=np.zeros(3), accel=a.copy()) for i in range(n)]


OWNER = (0.0, 8.0, -5.67)  # the owner's scanner held upright and level: +8 on y (|a| = 9.8)
UPRIGHT = (0.0, -9.8, 0.0)
DOWN = (0.0, -0.5, 9.79)  # pointed straight down at a table: gravity along the optical axis
SIDEWAYS = (9.8, 0.0, 0.0)  # held on its side


def test_gravity_says_upside_down_for_a_clear_majority_only():
    v = upright.UprightVote()
    v.add(_samples(OWNER, 600))
    assert v.says_turned(), v.counts()
    v = upright.UprightVote()
    v.add(_samples(UPRIGHT, 600))
    assert not v.says_turned()
    for other in (DOWN, SIDEWAYS):  # pointed down or held sideways: not upside down
        v = upright.UprightVote()
        v.add(_samples(other, 2000))
        assert not v.says_turned(), other
    v = upright.UprightVote()  # upside down for half of the scan, pointed down for the rest: not clear enough
    v.add(_samples(OWNER, 600) + _samples(DOWN, 600))
    assert not v.says_turned()
    v = upright.UprightVote()  # mostly upside down, a quarter upright: not four times as many
    v.add(_samples(OWNER, 1500) + _samples(UPRIGHT, 500))
    assert not v.says_turned()
    v = upright.UprightVote()  # too short to tell
    v.add(_samples(OWNER, upright.SCAN_MIN_SAMPLES - 1))
    assert not v.says_turned()
    v = upright.UprightVote()  # shaken (far from 1 g): not counted
    v.add(_samples((0.0, 15.0, 0.0), 2000))
    assert not v.says_turned() and v.counts()["counted"] == 0


def test_gravity_is_read_in_the_cameras_axes():
    """With a motion-sensor calibration, its mounting rotation (sensor -> cameras) turns the readings into the
    cameras' axes. The simulator's mounting is a quarter turn of the axes (not symmetric), so a mounting used
    transposed, or not at all, gets it wrong."""
    from ohs.sim.nominal import nominal_calibration

    R = nominal_calibration().imu.R_ci
    assert not np.allclose(R, R.T)
    v = upright.UprightVote(R_ci=R)
    v.add(_samples(R.T @ np.array(OWNER), 600))  # the sensor's reading of cameras that are upside down
    assert v.says_turned(), v.counts()
    v = upright.UprightVote(R_ci=R)
    v.add(_samples(R.T @ np.array(UPRIGHT), 600))  # ... and of cameras the right way up
    assert not v.says_turned() and v.counts()["upright"] == 600, v.counts()


def test_calibration_views_vote_one_each():
    v = upright.UprightVote(per_view=True)
    hist = _samples(OWNER, 300)
    for t in (0.05, 0.15, 0.25):
        v.add_view(hist, t)
    assert v.says_turned(), v.counts()
    v = upright.UprightVote(per_view=True)
    for t in (0.05, 0.15):
        v.add_view(hist, t)
    assert not v.says_turned()  # two views are too few
    v = upright.UprightVote(per_view=True)
    v.add_view(hist, 5.0)  # no reading near the view's time: no vote
    assert v.counts()["counted"] == 0


def test_the_notice_is_offered_once_and_never_with_the_setting_on(env):
    url, studio = env["url"], env["studio"]
    v = upright.UprightVote()
    v.add(_samples(OWNER, 600))
    studio.offer_upside_down("scan", v)
    hint = _get(url, "/api/device")["upside_down_hint"]
    assert hint["source"] == "scan" and hint["share"] >= 0.99, hint
    assert "upside_down" not in _get(url, "/api/settings")["camera"]  # never switched by itself
    _post(url, "/api/settings/camera", {"upside_down": True})
    d = _get(url, "/api/device")
    assert d["upside_down"] is True and "upside_down_hint" not in d
    studio.offer_upside_down("calibration", v)  # on: nothing to offer
    assert "upside_down_hint" not in _get(url, "/api/device")
    _post(url, "/api/settings/camera", {"upside_down": False})
    w = upright.UprightVote()
    w.add(_samples(UPRIGHT, 600))
    studio.offer_upside_down("scan", w)  # gravity says upright: nothing
    assert "upside_down_hint" not in _get(url, "/api/device")


def test_off_by_default_nothing_is_offered_without_a_reading(env):
    studio = env["studio"]
    studio.offer_upside_down("scan", None)
    assert "upside_down_hint" not in _get(env["url"], "/api/device")
    assert Path(env["root"]).is_dir()


def test_the_stereo_result_names_the_cameras_as_the_person_sees_them():
    from ohs.server.calib_results import build_result

    value = SimpleNamespace(T=np.array([-60.0, 0.0, 0.0]))
    report = {"rms": 0.3, "coverage_left": 0.4, "coverage_right": 0.8, "views_used": 18, "views_total": 18,
              "max_tilt_deg": 30.0, "baseline_mm": 60.0}
    up = build_result("stereo", value, report, view_ids=list(range(18)))
    turned = build_result("stereo", value, report, view_ids=list(range(18)), turned=True)
    labels = lambda r: [m["label"] for m in r["metrics"] if m["label"].startswith("Coverage")]  # noqa: E731
    assert labels(up) == ["Coverage, left camera", "Coverage, right camera"]
    assert labels(turned) == ["Coverage, right camera", "Coverage, left camera"]
    assert [m["value"] for m in up["metrics"]] == [m["value"] for m in turned["metrics"]]  # the numbers as they were
    assert any("of the left picture" in a["text"] for a in up["advice"])
    assert any("of the right picture" in a["text"] for a in turned["advice"])


# --------------------------------------------------------------------------- the wiring, through the server
@pytest.fixture(scope="module")
def sim_demo(tmp_path_factory):
    pytest.importorskip("open3d")
    from ohs.server.demo import DemoParams, demo_path, generate_demo

    d = tmp_path_factory.mktemp("updown_demo")
    generate_demo(demo_path(d), DemoParams(n_frames=12, image_size=(640, 400)))
    return d


@pytest.fixture
def sim_env(tmp_path, sim_demo):
    from test_server_calibration import sim_factory

    cfg = Config()
    cfg.paths.calibration = str(tmp_path / "device" / "calibration.json")
    cfg.paths.scans_dir = str(tmp_path / "scans")
    cfg.paths.printables_dir = str(tmp_path / "printables")
    app = create_app(cfg, projects_dir=tmp_path / "projects", demo_dir=sim_demo, static_dir=tmp_path / "static",
                     data_dir=tmp_path / "data", config_path=tmp_path / "config.toml", sim_camera_factory=sim_factory)
    with ServerThread(app) as srv:
        _post(srv.url, "/api/device/connect", {"source": "sim"})
        yield {"srv": srv, "url": srv.url, "studio": app.state.studio}


@pytest.mark.slow
def test_a_stereo_calibration_on_the_simulator_speaks_of_the_turned_picture(sim_env):
    """The setting reaches the calibration: the live hint names the place as the person sees the turned picture,
    and the result names the cameras as the person sees them."""
    from test_server_calibration import _solve, _views

    from ohs.server.testing import LiveReader, recv_until

    url = sim_env["url"]
    _post(url, "/api/settings/camera", {"upside_down": True})
    hints: list = []

    def placed(m, p, raw):  # a hint for a place other than the middle (the middle is the middle either way)
        h = m.get("hint") if m["type"] == "calib" else None
        if h and h.get("region") and [round(h["region"][0] * 3), round(h["region"][1] * 3)] != [1, 1]:
            hints.append(h)
        return bool(hints)

    with LiveReader(sim_env["srv"].ws_url) as ws:
        _post(url, "/api/calibration/start", {"kind": "stereo"})
        recv_until(ws, placed, timeout=90)
    h = hints[0]
    c, r = round(h["region"][0] * 3), round(h["region"][1] * 3)
    assert h["text"] == f"Move the board to {guide.REGION_NAMES[(2 - c, 2 - r)]} of the picture", h
    _views(url, 6)
    _job, s = _solve(url)
    labels = [m["label"] for m in (s["result"] or {}).get("metrics", []) if m["label"].startswith("Coverage")]
    assert labels == ["Coverage, right camera", "Coverage, left camera"], s["result"]
    _post(url, "/api/calibration/cancel", None)


def _sensor_samples(acc_cam, R_ci, n, t0):
    """``n`` motion-sensor samples (in the sensor's axes) of cameras that feel ``acc_cam``."""
    from ohs.types import ImuSample

    a = np.asarray(acc_cam, float)
    a = R_ci.T @ a if R_ci is not None else a
    return [ImuSample(t0 + 0.0024 * i, 0.0, np.zeros(3), a.copy()) for i in range(n)]


@pytest.mark.parametrize("acc, offered", [(OWNER, True), (UPRIGHT, False)], ids=["upside_down", "upright"])
def test_a_scan_held_with_the_cameras_upside_down_offers_the_setting(sim_env, acc, offered):
    """The scan session's motion-sensor samples reach the vote, and Stop turns its answer into the offer."""
    import time

    url, studio = sim_env["url"], sim_env["studio"]
    pid = _post(url, "/api/projects", {"name": "Held"})["id"]
    _post(url, "/api/scan/start", {"project_id": pid, "mode": "markerless"})
    session, calib = studio.session, studio.devices.calib
    R = calib.imu.R_ci if calib.imu is not None else None
    for _ in range(10):  # far more than the simulator's own samples meanwhile
        session.on_imu(_sensor_samples(acc, R, 500, time.monotonic()))
    _post(url, "/api/scan/stop", None)
    d = _get(url, "/api/device")
    if offered:
        assert d["upside_down_hint"]["source"] == "scan", d.get("upside_down_hint")
    else:
        assert "upside_down_hint" not in d, d["upside_down_hint"]
