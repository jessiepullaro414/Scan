"""calkeep: a new camera calibration carries the laser and motion sensor calibration over (ohs.server.calib_carry).

The owner, 2026-12-17: "please do not make me redo lasers if i redo cameras". The planes and ``R_ci`` live in frame
C (the rectified left camera, ``C = R1 * raw left``), so the tests compare in the raw left camera frame, the
physical camera every calibration describes (as ``tests/test_e2e_calibration.py``).

* units (no pictures): moving over by ``M = R1_new R1_old^T`` keeps the planes and ``R_ci`` where they are on the
  scanner; a changed left camera refuses the planes and says to do the laser step again; the record survives the
  calibration file; the recording search finds the recording the saved planes came from and nothing else; the
  words are plain.
* worked out again (simulated laser views, 2 and 4 lasers): the old recording solved with the new cameras gives the
  true planes, graded by the laser step's own grading.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest

from ohs import geometry as G
from ohs.server import calib_carry as cc
from ohs.sim.nominal import nominal_calibration
from ohs.types import ScannerCalibration, StereoCalibration


def _moved_right(st: StereoCalibration, deg: float = 0.5, axis=(1.0, 0.0, 0.0)) -> StereoCalibration:
    """The same left camera, the right one turned by ``deg``: frame C turns with it (R1 changes)."""
    a = np.asarray(axis, np.float64)
    R = G.so3_exp(np.radians(deg) * a / np.linalg.norm(a)) @ st.R
    return StereoCalibration.build(st.image_size, st.K1, st.D1, st.K2, st.D2, R, st.T, st.rms)


def _raw_normal(st: StereoCalibration, n: np.ndarray) -> np.ndarray:
    return np.asarray(st.R1).T @ np.asarray(n)


def _angle(a, b) -> float:
    return float(np.degrees(np.arccos(np.clip(abs(float(np.dot(a, b))), 0.0, 1.0))))


@pytest.mark.parametrize("lasers", [2, 4])
def test_moved_over_keeps_the_planes_on_the_scanner(lasers, tmp_path):
    old = nominal_calibration((1280, 800), realistic=True, lasers=lasers)
    new = _moved_right(old.stereo, 1.0, axis=(0.6, 0.6, 0.53))
    M = cc.frame_change(old.stereo, new)
    assert G.rotation_angle_deg(M) > 0.1  # frame C did move: keeping the planes as they are would be stale
    out = cc.carry(old, new, base=tmp_path / "none", spec=None, lines=tuple(old.lasers))
    p = out["lasers"]
    assert p["how"] == "transformed" and p["value"] is not None and set(p["value"]) == set(old.lasers)
    assert p["point_shift"]["max_mm"] < 1e-6  # the left camera is the same: no laser point moves
    for name, plane in old.lasers.items():
        q = p["value"][name]
        assert _angle(_raw_normal(new, q.normal), _raw_normal(old.stereo, plane.normal)) < 1e-6
        assert q.d == pytest.approx(plane.d, abs=1e-9)
    # and the numbers in frame C did change: kept as they were, the planes would be off by this much
    assert max(_angle(p["value"][n].normal, pl.normal) for n, pl in old.lasers.items()) > 0.1
    imu = out["imu"]
    assert imu["how"] == "transformed" and imu["value"] is not None
    raw_new = np.asarray(new.R1).T @ imu["value"].R_ci
    raw_old = np.asarray(old.stereo.R1).T @ old.imu.R_ci
    assert G.rotation_angle_deg(raw_new.T @ raw_old) < 1e-6
    assert imu["value"].time_offset == old.imu.time_offset
    for part in (p, imu):
        assert part["carried"]["how"] == "transformed" and part["carried"]["when"]
        assert part["words"].startswith(f"The {cc.PART_WORDS[part['kind']]} was carried over")


def test_a_changed_left_camera_refuses_the_planes_and_says_so(tmp_path):
    old = nominal_calibration((1280, 800), realistic=True)
    st = old.stereo
    K1 = st.K1.copy()
    K1[0, 0] *= 1.02  # the left lens is no longer what it was (focus turned): 2 % in focal length
    K1[1, 1] *= 1.02
    new = StereoCalibration.build(st.image_size, K1, st.D1, st.K2, st.D2, st.R, st.T, st.rms)
    p = cc.carry_part("lasers", old, new, base=tmp_path, spec=None, lines=tuple(old.lasers))
    assert p["value"] is None and p["carried"] is None and p["point_shift"]["p95_mm"] > cc.TRANSFORM_OK_MM
    assert "could not be carried over" in p["words"] and "step 5" in p["words"], p["words"]
    # the motion sensor is still carried (turned), with no recording to solve again, and the sentence says it may be off
    m = cc.carry_part("imu", old, new, base=tmp_path, spec=None)
    assert m["how"] == "transformed" and m["value"] is not None
    assert "may be off by up to about " in m["words"] and "°" in m["words"] and "step 6" in m["words"], m["words"]


def _left_focal(st: StereoCalibration, factor: float) -> StereoCalibration:
    K1 = st.K1.copy()
    K1[0, 0] *= factor
    K1[1, 1] *= factor
    return StereoCalibration.build(st.image_size, K1, st.D1, st.K2, st.D2, st.R, st.T, st.rms)


def test_a_small_focal_change_that_moves_the_laser_points_refuses_the_planes(tmp_path):
    """Review 2026-12-18: the left focal length +0.2 % turns the left camera's rays by only 0.30 mm at 300 mm (p95),
    but a laser point is where a ray meets the laser's sheet, which it meets at a shallow angle: the points move
    0.8 mm over the working depth. The decision is on where the points go, so the planes are refused."""
    old = nominal_calibration((1280, 800))
    new = _left_focal(old.stereo, 1.002)
    p = cc.carry_part("lasers", old, new, base=tmp_path / "none", spec=None, lines=tuple(old.lasers))
    assert p["value"] is None and p["carried"] is None, p["words"]
    shift = cc.laser_point_shift(old.stereo, new, old.lasers)
    assert shift["p95_mm"] > cc.TRANSFORM_OK_MM and shift["worst"] in old.lasers, shift
    assert "step 5" in p["words"] and f"{shift['p95_mm']:.2f} mm" in p["words"], p["words"]


def test_a_laser_whose_points_cannot_be_measured_is_not_carried(tmp_path):
    """Re-check 2026-12-18: a laser whose sheet meets no grid pixel's ray within the scan's depths cannot be
    measured; it must refuse the carry (the left camera changed), never count as no shift."""
    from ohs.types import LaserPlane

    old = nominal_calibration((1280, 800))
    far = LaserPlane("vertical", np.array([0.0, 0.0, 1.0]), -1000.0)  # 1 m away: no point within 150 to 450 mm
    for planes, factor in (({"vertical": far}, 1.05), ({**old.lasers, "vertical": far}, 1.0002)):
        calib = ScannerCalibration(old.stereo, planes, old.imu)
        p = cc.carry_part("lasers", calib, _left_focal(old.stereo, factor), base=tmp_path / "none", spec=None,
                          lines=tuple(planes))
        assert p["value"] is None and p["carried"] is None, p["words"]
        assert "step 5" in p["words"] and "stay where they were" not in p["words"], p["words"]
    # the left camera described as before: moving over is exact, measured or not
    same = cc.carry_part("lasers", ScannerCalibration(old.stereo, {"vertical": far}, old.imu), _moved_right(old.stereo),
                         base=tmp_path / "none", spec=None, lines=("vertical",))
    assert same["value"] is not None, same["words"]


def test_moved_over_carries_add_up(tmp_path):
    """Review 2026-12-18: each carry compares only the last calibration with the new one, so small moves would add
    up unseen. The record keeps the running total; it is what meets the limit; solving the step again resets it."""
    old = nominal_calibration((1280, 800))
    new = _left_focal(old.stereo, 1.0002)
    one = cc.laser_point_shift(old.stereo, new, old.lasers)["p95_mm"]
    assert 0.02 < one < cc.TRANSFORM_OK_MM / 2, one
    lines = tuple(old.lasers)
    p = cc.carry_part("lasers", old, new, base=tmp_path / "none", spec=None, lines=lines)
    assert p["value"] is not None and p["carried"]["shift_mm_total"] == pytest.approx(one, abs=1e-4), p["carried"]

    def carried_before(how: str) -> ScannerCalibration:
        total = cc.TRANSFORM_OK_MM - one / 2
        rec = {"how": how, "when": "2026-12-18T04:31:00+00:00", "recording": None, "recorded": None,
               "grade_before": "good", "grade_after": "usable", "shift_mm": total, "shift_mm_total": total}
        return ScannerCalibration(old.stereo, old.lasers, old.imu, "x1",
                                  steps={"lasers": {"created": None, "carried": rec}})

    q = cc.carry_part("lasers", carried_before("transformed"), new, base=tmp_path / "none", spec=None, lines=lines)
    assert q["value"] is None and "step 5" in q["words"], q["words"]
    r = cc.carry_part("lasers", carried_before("resolved"), new, base=tmp_path / "none", spec=None, lines=lines)
    assert r["value"] is not None and r["carried"]["shift_mm_total"] == pytest.approx(one, abs=1e-4)


def test_planes_of_lasers_no_longer_in_the_settings_are_left_out(tmp_path):
    old = nominal_calibration((1280, 800), realistic=True, lasers=4)
    keep = ("horizontal", "vertical")
    p = cc.carry_part("lasers", old, _moved_right(old.stereo), base=tmp_path / "none", spec=None, lines=keep)
    assert set(p["value"]) == set(keep) and set(p["carried"]["left_out"]) == {"horizontal_2", "vertical_2"}
    assert "no longer in the laser settings" in p["words"], p["words"]
    none = cc.carry_part("lasers", old, _moved_right(old.stereo), base=tmp_path / "none", spec=None, lines=("other",))
    assert none["value"] is None and "step 5" in none["words"], none["words"]


def test_a_broken_record_in_the_file_does_not_stop_a_carry(tmp_path):
    """A ``carried`` record with a wrong type (a hand edited file) loads cleaned up, and carrying still works."""
    old = nominal_calibration((1280, 800), realistic=True)
    d = old.to_dict()
    d["steps"] = {"lasers": {"created": None, "carried": {"how": "transformed", "recording": 5, "shift_mm_total": "x",
                                                          "grade_after": ["usable"]}},
                  "imu": {"created": None, "carried": "not a record"}}
    back = ScannerCalibration.from_dict(d)
    rec = back.steps["lasers"]["carried"]
    assert rec["how"] == "transformed" and "recording" not in rec and "shift_mm_total" not in rec
    assert "grade_after" not in rec and "carried" not in back.steps["imu"]
    out = cc.carry(back, _moved_right(back.stereo), base=tmp_path / "none", spec=None, lines=tuple(back.lasers))
    assert out["lasers"]["value"] is not None and out["imu"]["value"] is not None


def test_the_record_stays_in_the_calibration_file(tmp_path):
    old = nominal_calibration((1280, 800), realistic=True)
    old = ScannerCalibration(old.stereo, old.lasers, old.imu, "abc", "2026-12-18T04:26:50+00:00", 19.7,
                             {"stereo": {"created": "2026-12-18T04:22:14+00:00", "temperature_c": 18.6},
                              "lasers": {"created": "2026-12-18T04:24:52+00:00", "temperature_c": 19.5},
                              "imu": {"created": "2026-12-18T04:26:50+00:00", "temperature_c": 19.8}})
    new_st = _moved_right(old.stereo)
    fresh = ScannerCalibration(new_st, {}, None, "def", "2026-12-18T04:31:00+00:00", 20.0,
                               {"stereo": {"created": "2026-12-18T04:31:00+00:00", "temperature_c": 20.0}})
    carried = cc.carry(old, new_st, base=tmp_path, spec=None, lines=tuple(old.lasers))
    merged = cc.apply(fresh, old, carried)
    merged.save(tmp_path / "calibration.json")
    back = ScannerCalibration.load(tmp_path / "calibration.json")
    assert set(back.lasers) == set(old.lasers) and back.imu is not None
    assert list(back.steps) == ["stereo", "lasers", "imu"]
    assert back.steps["lasers"]["created"] == "2026-12-18T04:24:52+00:00"  # when the lasers were measured
    assert back.steps["lasers"]["temperature_c"] == pytest.approx(19.5)
    assert back.steps["lasers"]["carried"]["how"] == "transformed"
    assert back.steps["imu"]["carried"]["how"] == "transformed"


def _fake_recording(base: Path, name: str, made_with: ScannerCalibration, planes: dict, grade: str = "usable",
                    created: str = "2026-12-18T04:22:31+00:00") -> Path:
    rec = base / name
    rec.mkdir(parents=True)
    ScannerCalibration(made_with.stereo).save(rec / "calibration.json")
    (rec / "meta.json").write_text(json.dumps({"created": created, "lasers": list(planes)}), encoding="utf-8")
    report = {"lasers": {n: {"normal": p.normal.tolist(), "d": p.d} for n, p in planes.items()},
              "studio": {"kind": "lasers", "grade": grade}}
    (rec / "calib_report_lasers.json").write_text(json.dumps(report), encoding="utf-8")
    return rec


def test_the_recording_is_the_one_the_saved_planes_came_from(tmp_path):
    old = nominal_calibration((1280, 800), realistic=True, lasers=4)
    other_cams = _moved_right(old.stereo, 0.2)
    moved = {n: type(p)(n, G.so3_exp([0.0, np.radians(0.5), 0.0]) @ p.normal, p.d) for n, p in old.lasers.items()}
    _fake_recording(tmp_path, "lasers-20261217-232231", old, old.lasers)  # the one
    _fake_recording(tmp_path, "lasers-20261217-235959", old, moved)  # newer, other planes (not saved)
    _fake_recording(tmp_path, "lasers-20261218-000100", ScannerCalibration(other_cams), old.lasers)  # other cameras
    (tmp_path / "lasers-20261218-000200").mkdir()  # a folder without a report
    assert cc.find_recording(tmp_path, "lasers", old).name == "lasers-20261217-232231"
    assert cc.find_recording(tmp_path / "nothing", "lasers", old) is None
    assert cc.find_recording(tmp_path, "imu", old) is None


def test_words_are_plain(tmp_path):
    old = nominal_calibration((1280, 800), realistic=True)
    out = cc.carry(old, _moved_right(old.stereo), base=tmp_path, spec=None, lines=tuple(old.lasers))
    resolved = {"kind": "lasers", "how": "resolved", "value": {}, "recorded": "2026-12-18T04:22:31+00:00",
                "grade_before": "usable", "grade_after": "good"}
    texts = [out["lasers"]["words"], out["imu"]["words"], cc.words(resolved), cc.words(resolved, saved=False),
             cc.summary(resolved), cc.summary(out["lasers"])]
    assert "of " in cc.words(resolved) and "came out good (it was usable)" in cc.words(resolved)
    instant = cc.carry(old, _left_focal(old.stereo, 1.02), base=tmp_path, spec=None, lines=tuple(old.lasers),
                       resolve=False)  # nothing looked for: no claim about what is or is not kept
    texts += [instant["lasers"]["words"], instant["imu"]["words"]]
    for t in texts:
        assert t and "—" not in t and " - " not in t and "R_ci" not in t and "frame C" not in t, t
        assert not re.search(r"\b(plane|rectif|transform|None)\b", t), t
        # review 2026-12-18: say only what was checked
        assert "no longer kept" not in t and "exact" not in t and "no longer matches" not in t, t


# --------------------------------------------------------------------------- worked out again from the pictures
def _laser_recording(base: Path, lasers: int) -> tuple[Path, ScannerCalibration, object]:
    from test_e2e_calibration import write_pairs

    from ohs.calib.board import CharucoSpec
    from ohs.sim.datasets import make_laser_calib_set
    from recordings import cached_result

    pairs, true, _poses, spec = cached_result(make_laser_calib_set, n_views=6, realistic=False, seed=1, lasers=lasers)
    rec = write_pairs(base / "lasers-20261217-232231", pairs, purpose="calib_lasers")
    return rec, true, CharucoSpec(**spec)


@pytest.mark.parametrize("lasers", [2, 4])
def test_worked_out_again_from_the_kept_views(lasers, tmp_path):
    """The old cameras' convergence was a little off (0.05 deg); the laser step was done with them. The new camera
    calibration is right: the old views solved again with it give the true planes, in the new frame C."""
    from ohs.app.calib_flow import lasers_from_recording
    from ohs.server import calib_results

    rec, true, spec = _laser_recording(tmp_path, lasers)
    names = tuple(true.lasers)
    old_st = _moved_right(true.stereo, 0.05, axis=(0.0, 1.0, 0.0))
    planes, rep = lasers_from_recording(rec, ScannerCalibration(old_st), spec, names=names)
    grade = calib_results.build_result("lasers", planes, rep, lines=names)["grade"]
    assert set(planes) == set(names)
    old = ScannerCalibration(old_st, planes, None, "old1")
    ScannerCalibration(old_st).save(rec / "calibration.json")
    meta = json.loads((rec / "meta.json").read_text(encoding="utf-8"))
    meta.update(lasers=list(names), board={"squares_x": spec.squares_x, "squares_y": spec.squares_y,
                                           "square_mm": spec.square_mm, "marker_mm": spec.marker_mm,
                                           "dictionary": spec.dictionary}, paper="letter")
    (rec / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    rep["studio"] = {"kind": "lasers", "grade": grade}
    from ohs.app.capture import write_report

    assert write_report(rep, rec / "calib_report_lasers.json") is not None  # as the app writes it

    p = cc.carry_part("lasers", old, true.stereo, base=tmp_path, spec=spec, lines=names)
    assert p["how"] == "resolved" and p["recording"] == str(rec) and p["grade_before"] == grade, p["words"]
    assert p["grade_after"] in cc.GOOD_ENOUGH and set(p["value"]) == set(names)
    for n in names:  # the true planes, in the new (true) frame C
        assert _angle(p["value"][n].normal, true.lasers[n].normal) < 0.03, n
        assert p["value"][n].d == pytest.approx(true.lasers[n].d, abs=0.15), n
    assert "worked out again from your laser views of" in p["words"], p["words"]
    # a second camera calibration finds the same views through the record, though the saved planes changed
    carried = ScannerCalibration(true.stereo, p["value"], None, "new1", steps={"lasers": {"created": None,
                                                                                         "carried": p["carried"]}})
    q = cc.carry_part("lasers", carried, _moved_right(true.stereo, 0.05), base=tmp_path / "elsewhere", spec=spec,
                      lines=names)
    assert q["how"] == "resolved" and q["recording"] == str(rec)


def test_the_turned_motion_sensor_equals_a_fresh_solve(tmp_path):
    """The motion sensor is only turned with the change of frame C (``R_ci' = R1_new R1_old^T R_ci``; the time offset
    and the gyro's rest reading do not depend on the cameras). Pinned against the motion sensor step solved afresh
    with the new cameras on the same (simulated) recording. The two solves differ by the solver's own scatter (it
    lands 0.12 deg from the truth even with the true cameras), so the turned value is measured 0.07 to 0.28 deg from
    the fresh solve over three turn axes, against 0.57 to 1.10 deg kept as it was and 1.04 to 2.09 deg turned the
    wrong way (exp/imu_turn_diag.py)."""
    from test_e2e_calibration import make_imu_recording

    from ohs.app.calib_flow import imu_from_recording
    from ohs.calib.board import CharucoSpec

    spec = CharucoSpec(7, 5, 30.0, 22.0)  # coarser board: decodable at 640x400
    rec, true = make_imu_recording(tmp_path / "imu", image_size=(640, 400), spec=spec, seconds=4.5, fps=20.0,
                                   distance=300.0, realistic=False)
    new_st = _moved_right(true.stereo, 1.0)  # the right camera turned by 1 deg: frame C turns by about half of it
    M = cc.frame_change(true.stereo, new_st)
    assert G.rotation_angle_deg(M) > 0.3
    est_old, _ = imu_from_recording(rec, ScannerCalibration(true.stereo), spec)
    est_new, _ = imu_from_recording(rec, ScannerCalibration(new_st), spec)
    old = ScannerCalibration(true.stereo, {}, est_old)
    p = cc.carry_part("imu", old, new_st, base=tmp_path / "none", spec=spec)
    assert p["how"] == "transformed" and p["value"] is not None
    turned = p["value"]
    off_turned = G.rotation_angle_deg(turned.R_ci.T @ est_new.R_ci)
    off_kept = G.rotation_angle_deg(est_old.R_ci.T @ est_new.R_ci)
    off_wrong_way = G.rotation_angle_deg((M.T @ est_old.R_ci).T @ est_new.R_ci)
    assert off_turned < 0.35  # within the solver's own scatter
    assert off_kept > 0.3 and off_turned < 0.6 * off_kept  # keeping it as it was would be off
    assert off_wrong_way > 2.0 * off_turned  # the turn goes the right way
    assert abs(turned.time_offset - est_new.time_offset) < 1e-3
    assert np.linalg.norm(turned.gyro_bias - est_new.gyro_bias) < 1e-3


def test_what_a_scan_lacks_is_said_before_it_starts():
    """The device state's ``calibration.missing`` (the Scan page's box before Start and the warning at the start)."""
    from ohs.server.devices import calib_missing

    full = nominal_calibration((640, 400), lasers=4)
    names = tuple(full.lasers)
    assert calib_missing(full, names, True, "camera") == []
    bare = ScannerCalibration(full.stereo)
    lacks = calib_missing(bare, names, True, "camera")
    assert [m["part"] for m in lacks] == ["lasers", "imu"] and [m["step"] for m in lacks] == ["lasers", "imu"]
    assert lacks[0]["text"].startswith("The lasers are not calibrated, so this scan gets no laser points")
    assert lacks[1]["text"].startswith("The motion sensor is not calibrated")
    assert [m["part"] for m in calib_missing(bare, names, False, "camera")] == ["lasers"]  # no motion sensor data
    assert calib_missing(bare, names, True, "replay") == []  # a replay scans with its recording's calibration
    assert calib_missing(None, names, True, "camera") == []  # no calibration at all is said elsewhere
    some = ScannerCalibration(full.stereo, {n: p for n, p in full.lasers.items() if not n.endswith("_2")}, full.imu)
    (m,) = calib_missing(some, names, True, "sim")
    assert m["text"] == ("The second vertical and the second horizontal lasers are not calibrated, so their lines give "
                         "no points in this scan."), m["text"]
    two = nominal_calibration((640, 400), lasers=2)
    (m,) = calib_missing(ScannerCalibration(two.stereo, {"vertical": two.lasers["vertical"]}, two.imu), None, True,
                         "camera")
    assert m["text"] == "The horizontal laser is not calibrated, so its line gives no points in this scan.", m["text"]
