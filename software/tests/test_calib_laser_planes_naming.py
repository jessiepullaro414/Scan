"""One laser at a time: a family's planes are named by geometry, as with all lasers on.

``fit_laser_planes`` names the planes of a family with several lasers by where each sheet starts
(vertical: the x on the camera x axis, largest first; horizontal: the y on the y axis, smallest
first). A build whose channels are not in that order (the channel given as "vertical" drives the
left laser) must get the same plane names when the lasers take turns as when they are all on, and
as the live guide shows; a build in the usual order gets exactly what it got before.
"""
from __future__ import annotations

import numpy as np

from ohs import geometry as G
from ohs.calib import laser_planes as lp
from ohs.calib.board import CharucoSpec, board_outline_uv

NAMES = ("vertical", "vertical_2")
SHEETS = {30.0: -0.08, -10.0: 0.08}  # x where each vertical sheet meets the camera x axis -> its slope
K = np.array([[700.0, 0, 640.0], [0, 700.0, 400.0], [0, 0, 1]])


def _sheet(x0: float, slope: float) -> tuple[np.ndarray, float]:
    n = np.array([1.0, 0.0, -slope])
    return n / np.linalg.norm(n), -x0 / np.linalg.norm(n)


def _pixels(T_cb: np.ndarray, n: np.ndarray, d: float, spec: CharucoSpec) -> np.ndarray:
    R, t = T_cb[:3, :3], T_cb[:3, 3]
    W, H = spec.size_mm
    v = np.linspace(0.0, H, 120)
    u = -((R[:, 1] @ n) * v + n @ t + d) / (R[:, 0] @ n)
    keep = (u > 0) & (u < W)
    P = (R[:, :2] @ np.vstack([u[keep], v[keep]])).T + t
    uv = (K @ P.T).T
    return uv[:, :2] / uv[:, 2:3]


def _observations(channels: dict[str, float] | None):
    """Board views of the two vertical sheets. ``channels``: laser name -> the x0 of the sheet its
    channel lights, one observation per laser and view; None: one observation per view, both on."""
    spec = CharucoSpec()
    W, H = spec.size_mm
    obs = []
    for z, rx, ry in [(250, 15, -15), (300, -15, 10), (350, 20, 20), (400, -20, -10), (450, 10, 15), (280, 0, -25)]:
        R = G.so3_exp([np.radians(rx), 0, 0]) @ G.so3_exp([0, np.radians(ry), 0])
        T = np.eye(4)
        T[:3, :3] = R
        T[:3, 3] = np.array([10.0, 0.0, float(z)]) - R @ np.array([W / 2, H / 2, 0.0])
        poly = board_outline_uv(T, spec, K, 5.0)
        if channels is None:
            uv = np.vstack([_pixels(T, *_sheet(x0, s), spec) for x0, s in SHEETS.items()])
            obs.append(lp.LaserBoardObservation(T, poly, {"vertical": uv}, 40, 0.2, "board", None, 5.0))
            continue
        for name, x0 in channels.items():
            uv = _pixels(T, *_sheet(x0, SHEETS[x0]), spec)
            obs.append(lp.LaserBoardObservation(T, poly, {"vertical": uv}, 40, 0.2, "board", None, 5.0, lit=name))
    return obs


def _intercepts(planes) -> dict[str, float]:
    return {n: lp.plane_intercept(p, "vertical") for n, p in planes.items()}


def test_channels_out_of_geometric_order_get_the_geometric_names():
    """The channel given as "vertical" lights the left sheet (x0 = -10 mm): the planes come out named
    by geometry, "vertical" the right sheet, as the all-lasers-on solve names them."""
    swapped = _observations({"vertical": -10.0, "vertical_2": 30.0})
    planes, rep = lp.fit_laser_planes(swapped, K, names=NAMES, region="board")
    assert rep["ok"] and list(planes) == list(NAMES), {n: e.get("reason") for n, e in rep["lasers"].items()}
    x = _intercepts(planes)
    assert abs(x["vertical"] - 30.0) < 0.5 and abs(x["vertical_2"] + 10.0) < 0.5, x
    assert all(p.name == n for n, p in planes.items())
    # the all-lasers-on solve of the same sheets names them the same
    on, rep_on = lp.fit_laser_planes(_observations(None), K, names=NAMES, region="board")
    assert rep_on["ok"] and list(on) == list(NAMES)
    for n in NAMES:
        cos = abs(float(np.dot(on[n].normal, planes[n].normal)))
        assert np.degrees(np.arccos(min(cos, 1.0))) < 0.2, n
        assert abs(_intercepts(on)[n] - x[n]) < 0.5, (n, _intercepts(on), x)
    # the report follows the planes: each laser's entry is its plane's, and says which channel's frames
    fam = rep["families"]["vertical"]
    assert fam["one_at_a_time"] and fam["renamed"] == {"vertical": "vertical_2", "vertical_2": "vertical"}, fam
    for n in NAMES:
        e = rep["lasers"][n]
        assert e["ok"] and np.allclose(e["normal"], planes[n].normal) and abs(e["d"] - planes[n].d) < 1e-9
        assert abs(e["intercept_mm"] - x[n]) < 1e-9
        assert e["lit_as"] == ("vertical_2" if n == "vertical" else "vertical")
        # its per-observation statistics are those of the frames that lit that channel
        assert {swapped[o["index"]].lit for o in e["per_observation"]} == {e["lit_as"]}


def test_channels_in_geometric_order_are_unchanged():
    """The usual build: names, planes and report exactly as before (no renaming keys)."""
    planes, rep = lp.fit_laser_planes(_observations({"vertical": 30.0, "vertical_2": -10.0}), K, names=NAMES,
                                      region="board")
    assert rep["ok"] and list(planes) == list(NAMES)
    x = _intercepts(planes)
    assert abs(x["vertical"] - 30.0) < 0.5 and abs(x["vertical_2"] + 10.0) < 0.5, x
    assert "renamed" not in rep["families"]["vertical"]
    assert all("lit_as" not in e for e in rep["lasers"].values())


def _flow(monkeypatch, channels):
    """``lasers_from_recording`` on the synthetic views (one row per one-laser frame, as the
    recording reader makes them)."""
    from types import SimpleNamespace

    from ohs.app import calib_flow as cf

    obs = _observations(channels)
    rows = [{"index": 100000 + k, "board": True, "lit": o.lit, "view": k // 2, "points": {}} for k, o in enumerate(obs)]
    monkeypatch.setattr(cf, "laser_observations_from_recording", lambda *a, **kw: (obs, rows, K))
    return cf.lasers_from_recording("rec", SimpleNamespace(lasers={}), CharucoSpec(), region="board", names=NAMES)


def test_b6_1a_per_frame_rows_and_counts_use_the_plane_names(monkeypatch):
    """BRIEF6 1a: after the geometric renaming each one-laser row says the plane's name (``lit``, the
    channel's in ``lit_as``) and its points count for that plane only."""
    planes, rep = _flow(monkeypatch, {"vertical": -10.0, "vertical_2": 30.0})
    assert rep["families"]["vertical"]["renamed"] == {"vertical": "vertical_2", "vertical_2": "vertical"}
    for r in rep["per_frame"]:
        assert r["lit"] == {"vertical": "vertical_2", "vertical_2": "vertical"}[r["lit_as"]], r
        assert r["points"][r["lit"]]["board"] > 0, r
        assert all(c["board"] == 0 for n, c in r["points"].items() if n != r["lit"]), r
    # the usual order: rows as before (no lit_as)
    planes, rep = _flow(monkeypatch, {"vertical": 30.0, "vertical_2": -10.0})
    assert all("lit_as" not in r and r["points"][r["lit"]]["board"] > 0 for r in rep["per_frame"])


def test_b6_1b_a_refit_that_renamed_gives_the_whole_family(monkeypatch):
    """BRIEF6 1b: the margin-to-"both" refit of a one-at-a-time family renamed its planes by geometry:
    the whole family comes from the refit, so one sheet cannot get both names."""
    from types import SimpleNamespace

    from ohs.app import calib_flow as cf
    from ohs.types import LaserPlane

    right, left = lp.LaserPlane("x", *_sheet(30.0, -0.08)), LaserPlane("x", *_sheet(-10.0, 0.08))

    def fit(observations, K, names, ransac_thresh_mm=0.5, region=None):
        if region == "margin":  # the channel given as "vertical" lights the left sheet; "vertical_2" too few points
            return ({"vertical": left}, {"lasers": {"vertical": {"ok": True, "n_observations": 6},
                                                    "vertical_2": {"ok": False, "reason": "too few"}},
                                         "families": {"vertical": {"names": list(NAMES), "planes_found": 1,
                                                                   "one_at_a_time": True}}, "ok": False})
        return ({"vertical": right, "vertical_2": left},
                {"lasers": {"vertical": {"ok": True, "lit_as": "vertical_2", "both": 1},
                            "vertical_2": {"ok": True, "lit_as": "vertical", "both": 1}},
                 "families": {"vertical": {"names": list(NAMES), "planes_found": 2, "one_at_a_time": True,
                                           "renamed": {"vertical": "vertical_2", "vertical_2": "vertical"}}},
                 "ok": True})

    obs = [SimpleNamespace(page=object(), lit=n) for n in ("vertical", "vertical_2")]
    rows = [{"index": k, "board": True, "lit": o.lit, "view": 0, "points": {}} for k, o in enumerate(obs)]
    monkeypatch.setattr(cf, "laser_observations_from_recording", lambda *a, **kw: (obs, rows, K))
    monkeypatch.setattr(cf, "fit_laser_planes", fit)
    monkeypatch.setattr(cf, "check_laser_planes", lambda planes, o, K, region=None: {
        "lasers": {n: {"median_abs_mm": 0.1, "per_observation": []} for n in planes}})
    monkeypatch.setattr(cf, "_point_counts", lambda o, K, names, planes=None: {n: {"board": int(n == o.lit)} for n in names})
    planes, rep = cf.lasers_from_recording("rec", SimpleNamespace(lasers={}), CharucoSpec(), names=NAMES)
    assert planes["vertical"] is right and planes["vertical_2"] is left, planes
    assert rep["lasers"]["vertical"]["lit_as"] == "vertical_2" and rep["lasers"]["vertical"].get("both") == 1
    assert rep["region_used"] == {"vertical": "both", "vertical_2": "both"}
    assert rep["families"]["vertical"].get("renamed") and rep["ok"]
    assert [r["lit"] for r in rep["per_frame"]] == ["vertical_2", "vertical"]


def test_a_family_with_a_plane_missing_keeps_the_channel_names():
    """Which name a lone plane should have cannot be told: the given names stay (the family is not
    ok, so it is not saved)."""
    obs = [o for o in _observations({"vertical": -10.0, "vertical_2": 30.0}) if o.lit == "vertical"]
    planes, rep = lp.fit_laser_planes(obs, K, names=NAMES, region="board")
    assert list(planes) == ["vertical"] and abs(_intercepts(planes)["vertical"] + 10.0) < 0.5
    assert not rep["ok"] and "renamed" not in rep["families"]["vertical"]
    assert "lit_as" not in rep["lasers"]["vertical"]
