# ruff: noqa: F811  (the orbit fixtures are imported from test_track_posegraph)
"""Straighten asks the depth pictures before its path is used (``ohs.track.posegraph``, the depth check).

Today's Straighten checks itself with its own loops, and that check is fooled where a part repeats or is mostly flat
(simulated holes-high plates: 1.1 -> 9.8 mm median error). The depth check compares, by each path, the depth of
keyframes far apart along the scan that look at the same place; the straightened path is used only when the depth fits
it clearly better, or as well with no pair against it. On the orbit fixtures of ``test_track_posegraph``:

* a straightening that lines the scan up (small random drift, 78 mm steady drift) is used, with its numbers;
* a straightened path bent away from the truth after the loops (the pose interpolation made wrong) is refused: the
  tracked path stays, said in one plain sentence, with the depth check's numbers in the report.
* the rule itself on hand-made counts (``_depth_decide``): each branch and each kind of pair against the straightened
  path is needed on its own, and one poor pair does not outvote a clear majority.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs.sim.trajectory import add_drift, add_steady_drift  # noqa: E402
from ohs.track import posegraph as pg  # noqa: E402
from test_track_posegraph import metrics, orbit, rows_from, summary, truth  # noqa: E402, F401

KEPT = "the depth pictures fit the scan as it was tracked better than the straightened one, so the scan is unchanged."


def _check(rep: dict) -> dict:
    dc = rep.get("depth_check")
    assert isinstance(dc, dict), "the report has no depth_check"
    return dc


def test_a_straightening_the_depth_confirms_is_used(orbit, truth):
    idx, T, times = truth
    rows = rows_from(add_drift(T, 0.1, 0.3, 2), idx, times)
    poses, rep = pg.straighten_trajectory(orbit, None, rows)
    m = summary(rep)
    dc = _check(rep)
    metrics("depth_check_mended_orbit", **m, depth_check=dc)
    assert rep["reason"] == "straightened" and rep["changed"] is True
    assert dc["used"] == "straightened" and dc["why"] == "fits_better" and dc["pairs"] >= 3
    assert dc["fit"][1] > dc["fit"][0] and dc["dfit"] >= 0.02
    assert m["traj_after"]["rms_mm"] < m["traj_before"]["rms_mm"]
    json.dumps(rep, allow_nan=False)


@pytest.mark.slow
def test_large_steady_drift_is_still_straightened(orbit, truth):
    idx, T, times = truth
    rows = rows_from(add_steady_drift(T, 0.8, 4.0, 0), idx, times)
    poses, rep = pg.straighten_trajectory(orbit, None, rows)
    m = summary(rep)
    dc = _check(rep)
    metrics("depth_check_orbit78", **m, depth_check=dc)
    assert rep["reason"] == "straightened" and rep["changed"] is True
    assert dc["used"] == "straightened" and dc["thru"][1] < dc["thru"][0]
    assert m["revisit_after"]["gap_rms_mm"] < 0.15 * m["revisit_before"]["gap_rms_mm"]


def test_a_straightened_path_the_depth_refutes_is_not_used(orbit, truth, monkeypatch):
    idx, T, times = truth
    rows = rows_from(add_drift(T, 0.1, 0.3, 2), idx, times)
    real = pg.interpolate_poses

    def bent(times_, T_in, kf_times, T_kf_in, T_kf_out):  # the loops' result, then bent away (1 deg, 4 mm a frame)
        out = real(times_, T_in, kf_times, T_kf_in, T_kf_out)
        return add_steady_drift(out, 1.0, 4.0, 0)

    monkeypatch.setattr(pg, "interpolate_poses", bent)
    poses, rep = pg.straighten_trajectory(orbit, None, rows)
    dc = _check(rep)
    metrics("depth_check_bent", reason=rep["reason"], depth_check=dc)
    assert dc["used"] == "tracked" and dc["why"] == "depth_against"
    assert rep["reason"] == "depth_disagrees" and rep["changed"] is False
    assert all(np.array_equal(poses[i], rows[k][3]) for k, i in enumerate(idx))
    assert rep["loops_accepted"] == 0 and rep["loops"] == [] and rep["correction_mm"] == 0.0
    assert rep["verdict"].startswith("Found ") and rep["verdict"].endswith(KEPT)
    assert dc["loops"] >= 3 and dc["fit"][0] > dc["fit"][1]
    json.dumps(rep, allow_nan=False)


def test_no_check_where_nothing_is_straightened(orbit, truth):
    """True poses: the loops find the passes lined up; the depth check is not run and the report has none."""
    idx, T, times = truth
    poses, rep = pg.straighten_trajectory(orbit, None, rows_from(T, idx, times))
    assert rep["reason"] == "already_straight" and "depth_check" not in rep


def test_a_refused_straightening_hands_no_loops_to_the_tags(orbit, truth, monkeypatch):
    idx, T, times = truth
    rows = rows_from(add_drift(T, 0.1, 0.3, 2), idx, times)
    real = pg.interpolate_poses
    monkeypatch.setattr(pg, "interpolate_poses", lambda *a: add_steady_drift(real(*a), 1.0, 4.0, 0))
    ctx: dict = {}
    poses, rep = pg._straighten_loops(orbit, None, rows, ctx=ctx)
    assert rep["reason"] == "depth_disagrees" and rep["depth_check"]["loops"] >= 3
    assert ctx["loops"] == []


# --------------------------------------------------------------------------- the rule on hand-made counts
def _c(hit: float, fit: float, thru: float = 0.0) -> np.ndarray:
    """(points, hit, fit, thru, front) for a pair with these shares."""
    return np.array([hit * 1.3, hit, round(fit * hit), round(thru * hit), 0.0])


# 24 pairs both paths bring together, fitting 0.46-0.93 like scan 10's (both paths equal)
_FITS = np.linspace(0.46, 0.93, 24)


def _base(dfit: float = 0.0, dthru: float = 0.0) -> list[tuple[np.ndarray, np.ndarray]]:
    return [(_c(20000, f, 0.04), _c(20000, f + dfit, 0.04 + dthru)) for f in _FITS]


def test_rule_equal_fits_use_the_straightened_path():
    d = pg._depth_decide(_base())
    assert d["used"] == "straightened" and d["why"] == "fits_as_well" and d["against"] == 0


def test_rule_an_only_straightened_pair_that_does_not_fit_refuses():
    d = pg._depth_decide(_base() + [(_c(0, 0.0), _c(20000, 0.10))])
    assert d["used"] == "tracked" and d["only_straightened"] == 1 and d["against"] == 1


def test_rule_only_tracked_pairs_that_fit_count_against_a_better_fit():
    d = pg._depth_decide(_base(dfit=0.03) + [(_c(12000, 0.9), _c(100, 0.1))] * 5)
    assert d["used"] == "tracked" and d["only_tracked"] == 5 and d["against"] == 5 and d["dfit"] >= 0.02


def test_rule_more_seen_through_refuses_a_better_fit():
    d = pg._depth_decide(_base(dfit=0.05, dthru=0.02))
    assert d["used"] == "tracked" and d["dfit"] >= 0.02 and d["dthru"] > 0.005


def test_rule_one_poor_pair_does_not_outvote_a_clear_majority():
    """A right correction (+0.05 on every pair) and one pair only it brings together, fitting like the scan's poorer
    pairs: used. One pair the tracked path alone lines up does not refuse it either."""
    d = pg._depth_decide(_base(dfit=0.05) + [(_c(300, 0.46), _c(12000, 0.46))])
    assert d["used"] == "straightened" and d["why"] == "fits_better"
    d = pg._depth_decide(_base(dfit=0.05) + [(_c(12000, 0.9), _c(0, 0.0))])
    assert d["used"] == "straightened" and d["against"] == 1


def test_rule_a_lone_borderline_pair_decides_nothing():
    d = pg._depth_decide([(_c(500, 0.7), _c(499, 0.9))])
    assert d["why"] == "cannot_tell" and d["used"] == "straightened"


def test_rule_a_poor_straightened_fit_counts_against_whatever_the_tracked_path_lands():
    """Sparse depth on bare metal: the straightened path lands 1500 points fitting 0.10, the tracked path 400 (more
    than a quarter, under 500). Such pairs alone, or beside equal two-sided pairs, refuse the straightened path."""
    sparse = [(_c(400, 0.7), _c(1500, 0.10))]
    d = pg._depth_decide(sparse * 24)
    assert d["used"] == "tracked" and d["against"] == 24
    d = pg._depth_decide(sparse * 6 + [(_c(20000, 0.7), _c(20000, 0.7))] * 4)
    assert d["used"] == "tracked" and d["against"] == 6


def test_rule_with_no_pair_compared_both_ways_the_report_says_so():
    """Only pairs the straightened path alone brings together, fitting at the scan's level: used, but not as "fits as
    well" with made-up shares: nothing was compared both ways."""
    d = pg._depth_decide([(_c(0, 0.0), _c(12000, 0.8))] * 10)
    assert d["used"] == "straightened" and d["why"] == "none_against" and d["pairs"] == 0
    assert d["fit"] is None and d["dfit"] is None
