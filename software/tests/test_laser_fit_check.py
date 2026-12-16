"""X4r-11 3b: the Lasers step recommends a check for a laser whose fit is clearly worse than a good one's
(:func:`ohs.calib.laser_planes.fit_checks`), and says how far a plane really moves between views (the spread between
views, not the points' scatter treated as independent)."""
from __future__ import annotations

import numpy as np

from ohs import geometry as G
from ohs.calib import laser_planes as lp
from ohs.calib.board import CharucoSpec, board_outline_uv
from ohs.server.calib_results import build_result
from test_calib_laser_planes_naming import K, _pixels, _sheet
from test_server_error_words import problems, program_words, retired_names

VIEWS = [(250, 15, -15), (300, -15, 10), (350, 20, 20), (400, -20, -10), (450, 10, 15), (280, 0, -25), (330, 12, -8)]


def _obs(shift_mm: dict[int, float] | None = None, noise_px: float = 0.1, seed: int = 0):
    """Views of one vertical sheet; ``shift_mm``: view index -> how far that view's line is off the sheet."""
    rng = np.random.default_rng(seed)
    spec = CharucoSpec()
    W, H = spec.size_mm
    out = []
    for k, (z, rx, ry) in enumerate(VIEWS):
        R = G.so3_exp([np.radians(rx), 0, 0]) @ G.so3_exp([0, np.radians(ry), 0])
        T = np.eye(4)
        T[:3, :3] = R
        T[:3, 3] = np.array([10.0, 0.0, float(z)]) - R @ np.array([W / 2, H / 2, 0.0])
        n, d = _sheet(30.0 + (shift_mm or {}).get(k, 0.0), -0.08)
        uv = _pixels(T, n, d, spec) + rng.normal(0.0, noise_px, (1, 2))
        out.append(lp.LaserBoardObservation(T, board_outline_uv(T, spec, K, 5.0), {"vertical": uv}, 40, 0.2, "board",
                                            None, 5.0))
    return out


def test_a_clean_fit_needs_no_check_and_its_spread_between_views_is_reported():
    planes, rep = lp.fit_laser_planes(_obs(), K, names=("vertical",))
    e = rep["lasers"]["vertical"]
    assert e["check"] == {"recommended": False, "why": []}
    assert e["normal_spread_deg"] is not None and e["normal_spread_deg"] < 0.2 and e["offset_spread_mm"] < 0.2
    assert e["views_rejected"] == []


def test_one_view_off_by_a_millimetre_is_rejected_and_named_and_the_spread_shows_it():
    planes, rep = lp.fit_laser_planes(_obs({3: 1.5}), K, names=("vertical",))
    e = rep["lasers"]["vertical"]
    assert e["check"]["recommended"] and "views_rejected" in e["check"]["why"], e["check"]
    assert e["views_rejected"] == [3]


def test_the_spread_between_views_is_the_real_uncertainty():
    """Each view's line a little off at random (0.3 mm, as a board held at an angle error would give): the spread
    between views is many times the points' scatter treated as independent, and near the angle's real scatter."""
    _, ref = lp.fit_laser_planes(_obs(), K, names=("vertical",))
    n0 = np.asarray(ref["lasers"]["vertical"]["normal"])
    angles, spreads, olds = [], [], []
    for seed in range(12):
        rng = np.random.default_rng(100 + seed)
        sh = {k: float(rng.normal(0.0, 0.3)) for k in range(len(VIEWS))}
        _, rep = lp.fit_laser_planes(_obs(sh, seed=seed), K, names=("vertical",))
        e = rep["lasers"]["vertical"]
        angles.append(np.degrees(np.arccos(min(1.0, abs(float(np.dot(e["normal"], n0)))))))
        spreads.append(e["normal_spread_deg"])
        olds.append(e["normal_std_deg"])
    true = float(np.sqrt(np.mean(np.square(angles))))
    assert np.median(spreads) > 3 * np.median(olds)
    assert 0.5 * true < np.median(spreads) < 2.0 * true, (true, np.median(spreads))


def _report(rms: dict[str, float], inl: dict[str, float] | None = None) -> dict:
    return {"lasers": {n: {"ok": True, "rms_mm": r, "inlier_fraction": (inl or {}).get(n, 1.0), "views_rejected": [],
                           "normal_spread_deg": 0.05} for n, r in rms.items()}}


def test_the_absolute_limit_works_with_two_lasers_and_with_two_bad_of_four():
    rep = _report({"vertical": 0.06, "horizontal": 0.25})
    assert lp.fit_checks(rep) == ["horizontal"]
    rep = _report({"vertical": 0.25, "horizontal": 0.06, "vertical_2": 0.22, "horizontal_2": 0.05})
    assert lp.fit_checks(rep) == ["vertical", "vertical_2"]


def test_the_relative_limit_and_good_fits():
    rep = _report({"vertical": 0.05, "horizontal": 0.05, "vertical_2": 0.06, "horizontal_2": 0.18})
    assert lp.fit_checks(rep) == ["horizontal_2"]  # 0.18 > 3 x 0.05
    rep = _report({"vertical": 0.09, "horizontal": 0.06, "vertical_2": 0.06, "horizontal_2": 0.16})
    assert lp.fit_checks(rep) == []  # 0.16 < 3 x 0.06 and < 0.20: good stays possible
    rep = _report({"vertical": 0.05, "horizontal": 0.05}, inl={"horizontal": 0.89})
    assert lp.fit_checks(rep) == ["horizontal"]


def test_the_step_says_it_once_in_plain_words_with_the_name_the_page_shows():
    planes, rep = lp.fit_laser_planes(_obs({3: 1.5}), K, names=("vertical",))
    rep["names"] = ["vertical"]
    r = build_result("lasers", planes, rep)
    words = [a["text"] for a in r["advice"] if "Check recommended" in a["text"]]
    assert len(words) == 1, r["advice"]
    w = words[0]
    assert w.startswith("Check recommended for the vertical laser: ") and "1 view did not fit it at all" in w
    assert w.endswith("Make sure its pinch screw is tight and the board was held still in every view, then do this "
                      "step again.")
    assert r["grade"] not in ("excellent", "good")
    src = f"X_HINT = {w!r}"
    assert not (problems(src) + retired_names(src) + program_words(src))
