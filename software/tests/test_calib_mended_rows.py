"""A small left/right height mismatch that Make mesh corrects is not a failure (calwords, 2026-12-18).

Make mesh corrects the angle between the cameras from each scan's own laser lines (:mod:`ohs.calib.selfcal`,
``[process] self_calibrate``, on in Studio). So a calibration check that finds left and right 0.3 px to under 0.6 px
apart in height, and nothing else wrong, with the laser sheets the correction needs (a level line,
:func:`ohs.server.calib_results.corrects_height`) and that setting on, is "usable", not failed, and the calibration's
status is at most "Check recommended" from it, as long as the setting and the lasers still allow it. 0.6 px or more,
no level laser, the setting off, or another part failing: as before. A scan that corrected itself says so in its own
status (Part C), and a camera calibration no longer asks for the lasers and the motion sensor again (Part A: they are
kept when they still fit).
"""
from __future__ import annotations

import dataclasses
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ohs.calib import health  # noqa: E402
from ohs.server import calib_results  # noqa: E402
from ohs.server.calib_results import build_result, check_failed_parts  # noqa: E402
from test_calib_health_status import LINES, NOW, block  # noqa: E402

LASERS_OK = {"ok": True, "lasers": {"vertical": {"ok": True, "median_abs_mm": 0.08, "verdict": "good"},
                                    "horizontal": {"ok": True, "median_abs_mm": 0.11, "verdict": "good"}}}
LASERS_NOT_CHECKED = {"ok": None, "not_checked": True, "verdict": "no laser line was seen on the board's white margin"}
IMU_OK = {"ok": True, "median_residual_deg": 0.04, "verdict": "good"}
MENDS = {"lasers_calibrated": True, "self_calibrate": True}
CAN = ("Make mesh corrects this from each scan's own laser lines when the scan shows enough of them (not at Preview "
       "quality)")
MENDED_WORDS = (CAN + ". The live view and live tracking still use the stored calibration: redo the Cameras step "
                "(step 4) when you want those at their best.")


def _report(dv, scale=0.1, lasers=LASERS_OK, imu=IMU_OK):
    st_ok = dv is not None and dv < 0.3 and (scale is None or abs(scale) < 0.5)
    st = {"ok": st_ok, "mean_abs_dv_px": dv, "scale_error_pct": scale, "verdict": "x"}
    ok = st_ok and lasers.get("ok") is not False and imu.get("ok") is not False
    return {"stereo": st, "lasers": lasers, "imu": imu, "ok": ok, "verdict": "good" if ok else "cameras: x"}


def _check(dv, sim=False, **kw):
    mends = {k: kw.pop(k) for k in ("lasers_calibrated", "self_calibrate") if k in kw}
    return build_result("check", None, _report(dv, **kw), sim=sim, **mends)


def _old_words(dv):
    return (f"The left and right pictures no longer line up ({dv:.2f} px apart in height; under 0.3 px is wanted): "
            "calibrate the cameras again (step 4). The lasers and the motion sensor are kept when they still fit.")


# --------------------------------------------------------------------------- Part B: the check
@pytest.mark.parametrize("dv, scale", [(0.30, 0.1), (0.42, 0.1), (0.594, 0.1), (0.42, None)])
def test_the_band_is_usable_with_lasers_and_self_calibration(dv, scale):
    r = _check(dv, scale=scale, **MENDS)
    assert r["grade"] == "usable" and r["ok"] is True and r["rows_mended_px"] == pytest.approx(dv), r
    assert r["headline"] == "Usable: Make mesh can correct the height between the cameras"
    assert r["verdict"] == f"Left and right are off by {dv:.2f} px in height (under 0.3 px is wanted). " + MENDED_WORDS
    assert r["verdict_unmended"] == _old_words(dv)  # what the status says when the band no longer applies
    assert [a["text"] for a in r["advice"]] == ["Redo the Cameras step (step 4) when you want the live view and live "
                                                "tracking at their best."]
    assert check_failed_parts(_report(dv), rows_mended=True) == []


def test_the_band_on_the_simulator():
    r = _check(0.42, sim=True, **MENDS)
    assert r["grade"] == "usable" and r["ok"] is True and r["rows_mended_px"] == pytest.approx(0.42), r


@pytest.mark.parametrize("dv, kw", [
    (0.60, MENDS),  # the band's upper edge: as before
    (0.5996, MENDS),  # shown as "0.60 px": as before (judged on the value as shown)
    (0.75, MENDS),
    (0.42, {"lasers_calibrated": False, "self_calibrate": True}),  # no level laser
    (0.42, {"lasers_calibrated": True, "self_calibrate": False}),  # the setting off
    (0.42, {}),  # a caller that says nothing: as before
])
def test_outside_the_band_or_a_condition_off_it_fails_as_before(dv, kw):
    r = _check(dv, **kw)
    assert r["grade"] == "poor" and r["ok"] is False and r.get("rows_mended_px") is None, r
    assert r["verdict"] == _old_words(dv)
    assert check_failed_parts(_report(dv)) == ["cameras"]


@pytest.mark.parametrize("dv", [None, float("nan")])
def test_no_mismatch_measured_is_as_before(dv):
    r = _check(dv, **MENDS)
    assert r["grade"] == "poor" and r.get("rows_mended_px") is None, r
    assert r["verdict"].startswith("The board was not found in both the left and the right picture")


@pytest.mark.parametrize("dv", [0.12, 0.2999])
def test_below_the_band_nothing_changes(dv):
    for kw in (MENDS, {}):
        r = _check(dv, **kw)
        assert r["ok"] is True and r["grade"] in ("excellent", "good") and r["headline"] == "Calibration valid", r
        assert r.get("rows_mended_px") is None


def test_any_other_failure_keeps_the_cameras_failed():
    # the scale
    r = _check(0.42, scale=0.8, **MENDS)
    assert r["grade"] == "poor" and r.get("rows_mended_px") is None
    # a laser off its plane: the cameras are redone first, as before (the correction leans on those sheets)
    la = {"ok": False, "lasers": {"vertical": {"ok": False, "median_abs_mm": 0.62, "verdict": "x"},
                                  "horizontal": {"ok": True, "median_abs_mm": 0.1, "verdict": "good"}}}
    r = _check(0.42, lasers=la, **MENDS)
    assert r["grade"] == "poor" and r["ok"] is False and r.get("rows_mended_px") is None
    assert r["verdict"].startswith(_old_words(0.42) + " The vertical laser line lies 0.62 mm"), r["verdict"]
    assert r["advice"][0]["text"] == "Recalibrate the cameras (step 4): they may have moved."
    assert check_failed_parts(_report(0.42, lasers=la)) == ["cameras", "lasers"]
    # the motion sensor too
    r = _check(0.42, imu={"ok": False, "median_residual_deg": 0.31}, **MENDS)
    assert r["grade"] == "poor" and r["ok"] is False and r.get("rows_mended_px") is None


def test_lasers_not_checked_in_the_band_does_not_call_the_cameras_fine():
    r = _check(0.45, lasers=LASERS_NOT_CHECKED, **MENDS)
    assert r["ok"] is None and r["grade"] == "usable" and r["rows_mended_px"] == pytest.approx(0.45), r
    assert r["headline"] == "Height mismatch, lasers not checked"
    assert r["verdict"] == ("Left and right are off by 0.45 px in height (under 0.3 px is wanted). " + CAN + ". The "
                            "lasers were not checked: no laser line was seen on the board's white margin.")
    assert "fine" not in r["verdict"] + r["headline"]
    # without the band: as before
    r = _check(0.45, lasers=LASERS_NOT_CHECKED)
    assert r["ok"] is False and r["grade"] == "poor"


def test_the_limit_is_the_one_the_status_uses():
    assert calib_results.MENDED_DV_PX == health.MENDED_ROWS_PX == 0.6


def test_only_a_level_laser_opens_the_band():
    from ohs.sim.nominal import nominal_calibration
    from ohs.vision.laser import plane_family

    c = nominal_calibration((640, 400), realistic=True)
    assert c.lasers and calib_results.corrects_height(c)
    upright = {n: p for n, p in c.lasers.items() if plane_family(p) == "vertical"}
    assert upright and len(upright) < len(c.lasers)
    assert not calib_results.corrects_height(dataclasses.replace(c, lasers=upright))
    assert not calib_results.corrects_height(dataclasses.replace(c, lasers={}))
    assert not calib_results.corrects_height(None)


# --------------------------------------------------------------------------- Part B: the status
def _status(last, mends=True, **kw):
    return health.status(saved=(NOW - timedelta(days=2)).isoformat(), last_check=last, now=NOW, mends_rows=mends, **kw)


WHEN = (NOW - timedelta(hours=1)).isoformat()
USABLE = {"when": WHEN, "ok": True, "verdict": "x", "parts": [], "rows_mended_px": 0.42,
          "verdict_unmended": _old_words(0.42)}


def test_a_usable_check_is_at_most_check_recommended():
    s = _status(USABLE)
    assert (s["state"], s["part"]) == ("check", "cameras"), s
    assert s["reason"] == ("The last calibration check (today) found a left/right height mismatch of 0.42 px. " + CAN
                           + "; the live view and live tracking still use the stored calibration.")
    assert s["action"] == {"step": "stereo", "text": "Redo the camera calibration when you want the live view and "
                                                     "live tracking at their best"}
    # without the key (a passed check, or one from before it): as before
    s = _status({"when": WHEN, "ok": True, "verdict": "x", "parts": []})
    assert s["state"] == "valid"


@pytest.mark.parametrize("mends", [False, None])
def test_the_setting_off_or_unknown_now_reads_the_check_as_failed(mends):
    s = _status(USABLE, mends=mends) if mends is not None else health.status(
        saved=(NOW - timedelta(days=2)).isoformat(), last_check=USABLE, now=NOW)
    assert (s["state"], s["part"]) == ("recalibrate", "cameras"), s
    assert s["reason"] == "The last calibration check did not pass (today): " + _old_words(0.42)
    assert s["action"]["step"] == "stereo"
    # and its cameras' rows do not answer a launch drift
    lc = {"state": "drift", "dv_px": 0.83, "matches": 400, "message": "x", "when": (NOW - timedelta(hours=2)).isoformat()}
    s = health.status(saved=(NOW - timedelta(days=2)).isoformat(), last_check=USABLE, launch_check=lc, now=NOW)
    assert any(r["source"] == "launch_check" for r in s["reasons"])


def test_the_start_up_check_in_the_band_is_answered_by_a_standing_usable_check():
    lc = {"state": "ok", "dv_px": 0.45, "matches": 400, "message": "x", "when": NOW.isoformat()}  # after the check
    s = _status(USABLE, launch_check=lc)
    assert [r["kind"] for r in s["reasons"]] == ["rows_mended"], s["reasons"]
    s = _status(USABLE, mends=False, launch_check=lc)
    assert "launch_rows" in [r["kind"] for r in s["reasons"]]
    lc = dict(lc, dv_px=0.62)  # over the band: as before
    assert "launch_rows" in [r["kind"] for r in _status(USABLE, launch_check=lc)["reasons"]]


# --------------------------------------------------------------------------- Part C: a scan that corrected itself
@pytest.mark.parametrize("row, state", [(0.30, "check"), (0.45, "check"), (0.594, "check"), (0.5996, "recalibrate"),
                                        (0.60, "recalibrate"), (0.9, "recalibrate")])
def test_a_corrected_scan_says_so(row, state):
    s = health.scan_status(block(row=row), tracking_model="gpu", lines=[], mended=True)
    assert (s["state"], s["part"]) == (state, "cameras"), s
    assert s["reason"].startswith(f"This scan shows the stored calibration with a left/right height mismatch of "
                                  f"{row:.2f} px; Make mesh corrected the calibration for this scan from its own laser "
                                  "lines."), s["reason"]
    if state == "check":
        assert s["reason"].endswith("The live view and live tracking still use the stored calibration: redo the "
                                    "Cameras step when you want those at their best.")
        assert s["action"]["step"] == "stereo"
    else:
        assert s["reason"].endswith("A mismatch this large is too much to leave to it.")


def test_a_scan_that_did_not_correct_itself_is_as_before():
    s = health.scan_status(block(row=0.45), tracking_model="gpu", lines=LINES)
    assert s["state"] == "recalibrate" and s["reasons"][0]["kind"] == "rows" and "corrected" not in s["reason"]
    s = health.scan_status(block(row=0.2), tracking_model="gpu", lines=[], mended=True)  # under 0.3 px: as before
    assert s["state"] == "check" and s["reason"].startswith("This scan shows the two cameras slightly out of line")
    assert s["reason"].endswith(" This scan's mesh was made with the calibration corrected from its laser lines.")


def _item(row, mended, hours):
    return {"health": block(row=row), "tracking_model": "gpu", "lines": [] if mended else list(LINES),
            "when": (NOW - timedelta(hours=hours)).isoformat(), "scan": None, "mended": mended}


def test_corrected_is_said_only_of_scans_that_were_corrected():
    # A corrected 0.45, B not corrected 0.50, C corrected 0.40: B was not corrected
    s = health.status(scans=[_item(0.45, True, 1), _item(0.50, False, 2), _item(0.40, True, 3)], now=NOW)
    assert s["part"] == "cameras" and "corrected" not in s["reason"], s["reason"]
    # all corrected: said
    s = health.status(scans=[_item(0.45, True, 1), _item(0.40, True, 2)], now=NOW)
    assert s["state"] == "check" and "Make mesh corrected the calibration for them" in s["reason"], s["reason"]
    # a corrected scan at 0.90 among others never gets the mild words
    s = health.status(scans=[_item(0.90, True, 1), _item(0.20, False, 2)], now=NOW)
    assert "at their best" not in s["reason"], s["reason"]
    s = health.status(scans=[_item(0.90, True, 1), _item(0.45, True, 2)], now=NOW)
    assert "at their best" not in s["reason"] and "too much to leave to it" in s["reason"], s["reason"]


def test_the_report_and_the_setup_status_read_the_correction():
    rep = {"health": block(row=0.45), "self_calibration": {"used": True, "line_error_px": {"before": 0.8, "after": 0.3}},
           "lasers": {"planes": list(LINES)},
           "params": {"pipeline": {"use_lasers": True}, "compute": {"tracking_model": "gpu"}},
           "frames": {"processed": 120}}
    assert health.report_status(rep)["state"] == "check"
    assert health.report_status(dict(rep, self_calibration={"used": False}))["state"] == "recalibrate"
    it = health.scan_item(rep, when=(NOW - timedelta(days=1)).isoformat())
    assert it["mended"] is True
    s = health.status(saved=(NOW - timedelta(days=2)).isoformat(), scans=[it, dict(it)], now=NOW)
    assert (s["state"], s["part"]) == ("check", "cameras"), s
    assert s["reason"].startswith("The last 2 scans show the stored calibration with a left/right height mismatch of "
                                  "0.45 px; Make mesh corrected the calibration for them from their own laser lines.")


# --------------------------------------------------------------------------- Part A: the cameras alone
def test_redoing_the_cameras_no_longer_asks_for_the_lasers_again():
    assert health.STEPS["stereo"] == ("Redo the camera calibration (the lasers and the motion sensor are kept when "
                                      "they still fit; the app says so when one must be redone)")
    text = Path(health.__file__).read_text(encoding="utf-8") + Path(calib_results.__file__).read_text(encoding="utf-8")
    for old in ("then the lasers and the motion sensor", "then the lasers.", "needs them", "motion sensor again)",
                "redoing them redoes the rest", "for each scan from its laser lines"):
        assert old not in text, old


# --------------------------------------------------------------------------- the setup state, now
@pytest.fixture
def server(tmp_path):
    pytest.importorskip("fastapi")
    requests = pytest.importorskip("requests")
    from ohs.server.testing import ServerThread
    from test_server_calib_health import _app, _calibrate

    app = _app(tmp_path)
    with ServerThread(app) as srv:
        cal = _calibrate(tmp_path)
        st = app.state.studio

        def get():
            s = requests.get(srv.url + "/api/setup", timeout=30).json()
            return s, next(x for x in s["steps"] if x["id"] == "check")

        yield {"st": st, "get": get, "cal": cal, "root": tmp_path}


def _record_usable(st, ok=True):
    st.setup.record_last_check("device", ok, "x", parts=[], rows_mended_px=0.4237, verdict_unmended=_old_words(0.4237))


def test_the_check_step_says_the_band(server):
    st, get = server["st"], server["get"]
    st.cfg.process.self_calibrate = True
    _record_usable(st)
    s, step = get()
    assert s["last_check"]["rows_mended_px"] == pytest.approx(0.4237)
    assert step["state"] == "done" and step["summary"] == ("Checked today: left and right are off by 0.42 px in height, "
                                                           "which Make mesh can correct from each scan's own laser "
                                                           "lines"), step
    assert s["calibration_health"]["state"] == "check"
    # the setting turned off after the check: failed, as before
    st.cfg.process.self_calibrate = False
    s, step = get()
    assert s["calibration_health"]["state"] == "recalibrate" and s["calibration_health"]["part"] == "cameras"
    assert step["state"] == "warn" and step["summary"] == "The last check failed (today): " + _old_words(0.4237), step


def test_the_lasers_no_longer_level_after_the_check(server):
    from ohs.vision.laser import plane_family

    st, get, cal = server["st"], server["get"], server["cal"]
    st.cfg.process.self_calibrate = True
    _record_usable(st)
    assert get()[0]["calibration_health"]["state"] == "check"
    upright = {n: p for n, p in cal.lasers.items() if plane_family(p) == "vertical"}
    # the same calibration, its level laser gone (the file changed in place: the check still counts as after it)
    dataclasses.replace(cal, lasers=upright).save(server["root"] / "device" / "calibration.json")
    s, step = get()
    assert s["calibration_health"]["state"] == "recalibrate" and step["state"] != "done"


def test_lasers_not_checked_in_the_band_on_the_setup_step(server):
    st, get = server["st"], server["get"]
    st.cfg.process.self_calibrate = True
    _record_usable(st, ok=None)
    s, step = get()
    assert step["state"] == "todo" and step["summary"] == (
        "At the last check (today) left and right were off by 0.42 px in height, and the lasers were not checked: "
        "turn the lasers on, hold the board so each laser line crosses the white margin around the pattern, and run "
        "the check again"), step
    assert "fine" not in step["summary"]


def test_nothing_new_in_a_check_without_the_key():
    """A last check without ``rows_mended_px`` is read as before."""
    when = datetime(2026, 11, 18, 11, 0, tzinfo=timezone.utc).isoformat()
    assert _status({"when": when, "ok": False, "verdict": "x", "parts": ["cameras"]})["state"] == "recalibrate"


def test_the_raw_last_check_agrees_with_the_status(server):
    """``/api/setup``'s ``last_check`` is the check as the status reads it now: with the setting off, failed."""
    st, get = server["st"], server["get"]
    st.cfg.process.self_calibrate = True
    _record_usable(st)
    last = get()[0]["last_check"]
    assert last["ok"] is True and last["parts"] == [] and last["verdict"] == "x"
    st.cfg.process.self_calibrate = False
    last = get()[0]["last_check"]
    assert last["ok"] is False and last["parts"] == ["cameras"] and last["verdict"] == _old_words(0.4237), last
    assert last["rows_mended_px"] == pytest.approx(0.4237) and last["verdict_unmended"] == _old_words(0.4237)


def test_the_laser_sheets_are_judged_once_per_calibration(server, monkeypatch):
    """``/api/setup`` is polled: whether the sheets can correct the height (a full-resolution rectifier) is worked out
    once per calibration, and again when the calibration changes."""
    from ohs.track import curve_ba
    from ohs.vision.laser import plane_family

    calls = []
    real = curve_ba._curve_lasers
    monkeypatch.setattr(curve_ba, "_curve_lasers", lambda c: calls.append(1) or real(c))
    st, get, cal = server["st"], server["get"], server["cal"]
    st.cfg.process.self_calibrate = True
    _record_usable(st)
    for _ in range(5):
        assert get()[0]["calibration_health"]["state"] == "check"
    assert len(calls) == 1, calls
    upright = {n: p for n, p in cal.lasers.items() if plane_family(p) == "vertical"}
    dataclasses.replace(cal, lasers=upright).save(server["root"] / "device" / "calibration.json")  # same id
    for _ in range(3):
        assert get()[0]["calibration_health"]["state"] == "recalibrate"
    assert len(calls) == 2, calls
