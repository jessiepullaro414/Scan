"""The place a second pass was asked from chooses between poses that fit about equally well (ENGINE_PLAN SR10;
``ohs.align.pairwise`` module docstring, 9.).

Made-up poses check the rule itself (:func:`ohs.align.pairwise._place_decision`): it chooses only when exactly one
pose agrees with the place and every other close pose misses it clearly; every other case stays a refusal. A
rectangular block (which fits two ways, turned half round; its first guesses held fixed, as a tie between two
equally good poses is otherwise ranked by chance) checks it through :func:`align_pair`, including the trade
the owner accepted: a pass of the mirror-image side, scanned from where the app asked, is placed the way the app
asked, which is wrong, and the verdict says that the place decided. Without a place the alignment is the one of the
code before the place existed (a stored result) and the rule is never run; the server builds the place from the
link and the pass's camera path, not when the first scan's mesh changed since, and says the place in its message.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs import geometry as G  # noqa: E402
from ohs.align import AlignParams, align_pair, scan_cloud  # noqa: E402
from ohs.align import pairwise as PW  # noqa: E402
from ohs.track.posegraph import write_trajectory  # noqa: E402

D = 254.0  # the nominal working distance
TARGET = np.array([0.0, 0.0, 10.0])
P_PART = np.random.default_rng(0).uniform(-20.0, 20.0, (500, 3)) + [0.0, 0.0, 10.0]
DECIDED = "the place the app asked the pass to be scanned from (for area 1) decided"
ELSEWHERE = "If you scanned the pass from somewhere else, this position is wrong: align it on the Align page with matching points."


def _rot_z(deg: float, about=TARGET) -> np.ndarray:
    R = G.so3_exp(np.radians(deg) * np.array([0.0, 0.0, 1.0]))
    return G.make_se3(R, np.asarray(about) - R @ np.asarray(about))


def _camera(direction) -> np.ndarray:
    """``T_wc`` of a camera at ``D`` from TARGET along ``direction``, looking at it (z forward)."""
    d = np.asarray(direction, dtype=float)
    d /= np.linalg.norm(d)
    z = -d
    x = np.cross(z, [0.0, 0.0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    return G.make_se3(np.stack([x, y, z], axis=1), TARGET + D * d)


ASKED = _camera([0.0, -1.0, 1.0])


def _asked(T_wc=ASKED, area=0) -> dict:
    return {"camera_mm": T_wc[:3, 3].tolist(), "look_dir": T_wc[:3, 2].tolist(), "distance_mm": D, "area": area}


def _frames(T_wc=ASKED, n=30, seed=1) -> np.ndarray:
    """A hand-held pass round ``T_wc`` (target world): about 20 mm and 5 degrees of jitter."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        J = G.make_se3(G.so3_exp(np.radians(5.0) * rng.normal(size=3) / np.sqrt(3)), rng.normal(0.0, 12.0, 3))
        out.append(J @ T_wc)
    return np.stack(out)


T_TRUE = G.make_se3(G.so3_exp(np.array([0.2, -0.4, 1.1])), np.array([40.0, -25.0, 70.0]))  # source world -> target


def _place(frames_target=None, poses=None, n=30, **kw) -> dict:
    """The pass's cameras in the source's world: where they were (target world) moved by the true motion's inverse."""
    F = _frames(n=n) if frames_target is None else frames_target
    return {"cams": np.einsum("ij,njk->nik", G.invert_se3(T_TRUE), F), "poses": [_asked()] if poses is None else poses,
            **kw}


def _group(T, pick, apart=50.0) -> dict:
    return {"T": T, "score": (pick, pick, 0.3, 0.3, 1000), "members": [0], "apart": apart}


RIGHT = _group(T_TRUE, 0.46, 0.0)
TURNED = _group(_rot_z(180.0) @ T_TRUE, 0.42)  # 0.91 of the best: about as well


def _decide(groups, place=None, same_setup=True, p=None):
    return PW._place_decision(groups, p or AlignParams(), _place() if place is None else place, same_setup, P_PART)


# --------------------------------------------------------------------------- the rule, on made-up poses
def test_the_one_pose_that_agrees_with_the_place_is_chosen_first_or_not():
    r = _decide([RIGHT, TURNED])
    assert r["decided"] and r["group"] == 0 and r["area"] == 0 and r["why"] is None, r
    rows = {x["group"]: x for x in r["poses"]}
    assert rows[0]["agrees"] and rows[0]["miss_mm"] < 0.5 * D and rows[1]["miss_mm"] > 2 * D
    assert DECIDED in r["words"] and ELSEWHERE in r["words"] and "—" not in r["words"]
    assert "(91 % as well as this one, " in r["words"]
    # the right pose second (the shapes ranked the turned one first): chosen all the same, and the share is said
    # from the chosen pose's side, never above 100 %
    r = _decide([_group(TURNED["T"], 0.46, 0.0), _group(T_TRUE, 0.43)])
    assert r["decided"] and r["group"] == 1
    assert "(slightly better there: this one fits 93 % as well, " in r["words"], r["words"]


def test_no_pose_agrees_with_the_place_the_pass_was_scanned_elsewhere():
    elsewhere = _frames(_camera([1.0, 0.0, 0.3]))  # the user scanned from the side, not from the asked place
    r = _decide([RIGHT, TURNED], place=_place(elsewhere))
    assert not r["decided"] and r["why"] == "none" and r["words"].startswith(PW._PLACE_NOT)


def test_both_poses_agree_when_the_place_lies_near_the_symmetry():
    r = _decide([RIGHT, _group(_rot_z(8.0) @ T_TRUE, 0.44)])
    assert not r["decided"] and r["why"] == "several", r


def test_one_agrees_and_another_lies_in_between():
    r = _decide([RIGHT, _group(_rot_z(25.0) @ T_TRUE, 0.44)])
    rows = {x["group"]: x for x in r["poses"]}
    assert not rows[1]["agrees"] and rows[1]["miss_mm"] < D  # not near, not clearly far
    assert not r["decided"] and r["why"] == "near", r


def test_three_close_poses_each_one_is_weighed():
    # one agrees, one is far, one lies in between: not settled
    r = _decide([RIGHT, TURNED, _group(_rot_z(25.0) @ T_TRUE, 0.43)])
    assert not r["decided"] and r["why"] == "near"
    # one agrees and both others are far: chosen
    r = _decide([RIGHT, TURNED, _group(_rot_z(90.0) @ T_TRUE, 0.43)])
    assert r["decided"] and r["group"] == 0 and len(r["poses"]) == 3


def test_a_miss_that_is_not_a_number_is_never_far():
    bad = np.full((4, 4), np.nan)
    r = _decide([RIGHT, _group(bad, 0.44)])
    assert not r["decided"] and r["why"] == "unknown" and "could not be worked out" in r["words"]


def test_too_few_frames_with_a_position():
    r = _decide([RIGHT, TURNED], place=_place(n=9))
    assert not r["decided"] and r["why"] == "frames" and "only 9 of the pass's frames" in r["words"]
    assert _decide([RIGHT, TURNED], place=_place(n=10))["decided"]


def test_a_moved_part_is_not_placed_by_the_place():
    r = _decide([RIGHT, TURNED], same_setup=False)
    assert not r["decided"] and r["why"] == "moved"


def test_a_place_of_a_mesh_that_changed_since_is_not_used():
    r = _decide([RIGHT, TURNED], place=_place(stale=True))
    assert not r["decided"] and r["why"] == "stale" and "mesh was changed after the place was worked out" in r["words"]


def test_places_of_several_areas_do_not_decide_those_of_one_area_do():
    # a wrong pose can agree with another area's place by chance: places of two areas decide nothing
    other_area = _asked(_rot_z(180.0) @ ASKED, area=3)
    r = _decide([RIGHT, TURNED], place=_place(poses=[_asked(), other_area]))
    assert not r["decided"] and r["why"] == "areas" and "more than one area" in r["words"]
    # two places for the same area (its own and a next-best direction): the place may decide, and names the area
    more = _asked(_camera([0.7, -0.7, 0.6]), area=0)
    r = _decide([RIGHT, TURNED], place=_place(poses=[more, _asked()]))
    assert r["decided"] and r["group"] == 0 and r["area"] == 0 and "(for area 1)" in r["words"]
    # places that say no area: one is a place; two cannot be told apart
    r = _decide([RIGHT, TURNED], place=_place(poses=[_asked(area=None)]))
    assert r["decided"] and r["area"] is None and "scanned from decided" in r["words"] and "(for area" not in r["words"]
    r = _decide([RIGHT, TURNED], place=_place(poses=[_asked(area=None), _asked(_camera([0.7, -0.7, 0.6]), area=None)]))
    assert not r["decided"] and r["why"] == "areas"


def test_no_asked_pose_or_no_close_rival_changes_nothing():
    assert _decide([RIGHT, TURNED], place=_place(poses=[])) is None
    assert _decide([RIGHT, _group(TURNED["T"], 0.40)]) is None  # 0.87 of the best: no doubt to settle
    assert _decide([RIGHT]) is None


def test_the_limits_are_parameters():
    p = AlignParams(place_agree_share=0.05)  # a place no hand-held pass meets
    r = _decide([RIGHT, TURNED], p=p)
    assert not r["decided"] and r["why"] == "none"


def test_place_miss_is_zero_at_the_place_itself():
    m, mm, deg = PW.place_miss(np.eye(4), ASKED[None], ASKED[:3, 3], ASKED[:3, 2], D)
    assert m == pytest.approx(0.0, abs=1e-6) and mm == pytest.approx(0.0, abs=1e-6) and deg == pytest.approx(0.0, abs=1e-4)
    m, mm, deg = PW.place_miss(_rot_z(180.0), ASKED[None], ASKED[:3, 3], ASKED[:3, 2], D)
    assert deg == pytest.approx(180.0 - 2 * 45.0, abs=1e-6) and mm == pytest.approx(2 * D * np.sqrt(0.5), abs=1e-6)


# --------------------------------------------------------------------------- through align_pair: a rectangular block
BLOCK = ((-40.0, -20.0, 0.0), (40.0, 20.0, 20.0))  # 80 x 40 x 20 mm: the same turned half round about its vertical axis
MIRROR = _rot_z(180.0, about=(0.0, 0.0, 10.0))  # that symmetry, in the target's world


def _box(rng, lo, hi, step=1.0, faces="xXyYZ"):
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    P, N = [], []
    for f in faces:
        ax = "xyz".index(f.lower())
        u, v = [k for k in range(3) if k != ax]
        gu, gv = np.meshgrid(np.arange(lo[u], hi[u] + 1e-9, step), np.arange(lo[v], hi[v] + 1e-9, step))
        X = np.zeros((gu.size, 3))
        X[:, u], X[:, v] = gu.ravel(), gv.ravel()
        X[:, ax] = hi[ax] if f.isupper() else lo[ax]
        n = np.zeros(3)
        n[ax] = 1.0 if f.isupper() else -1.0
        P.append(X + rng.normal(0.0, 0.03, X.shape))
        N.append(np.tile(n, (len(X), 1)))
    return np.vstack(P), np.vstack(N)


def _block(seed):
    """The block on its table."""
    rng = np.random.default_rng(seed)
    P, N = _box(rng, *BLOCK)
    g = np.arange(-150.0, 210.0, 1.0)
    gx, gy = np.meshgrid(g, g)
    T = np.stack([gx.ravel(), gy.ravel(), np.zeros(gx.size)], axis=1) + rng.normal(0.0, 0.03, (gx.size, 3))
    return np.vstack([P, T]), np.vstack([N, np.tile([0.0, 0.0, 1.0], (len(T), 1))])


@pytest.fixture(scope="module")
def block():
    T_true = G.make_se3(G.so3_exp(np.radians(40.0) * np.array([0.0, 0.0, 1.0])), np.array([30.0, 10.0, 0.0]))
    P, N = _block(4)
    Ps, Ns = _block(5)
    Ti = G.invert_se3(T_true)
    src = scan_cloud(Ps @ Ti[:3, :3].T + Ti[:3, 3], Ns @ Ti[:3, :3].T)
    return {"src": src, "dst": scan_cloud(P, N), "T": T_true}


def _block_place(block, scanned_from_target, asked=ASKED, **kw):
    """The pass's cameras (scanned from ``scanned_from_target``, target world) in the source's world."""
    return {"cams": np.einsum("ij,njk->nik", G.invert_se3(block["T"]), _frames(scanned_from_target)),
            "poses": [_asked(asked)], **kw}


def _err(T, T_true):
    e = G.pose_error(T_true, T)
    return e[1], e[0]


def _near(T, k):
    """``T`` moved by a small, fixed amount (start ``k``)."""
    a = np.radians(2.0 + k) * np.array([0.3, -0.2, 1.0]) / np.linalg.norm([0.3, -0.2, 1.0])
    return T @ G.make_se3(G.so3_exp(a), np.array([1.5 - k, 1.0 + 0.5 * k, -0.5 * k]))


def _fix_guesses(monkeypatch, starts):
    """The first guesses held fixed: Open3D's feature matching runs on threads that share one random generator, so
    two full alignments of a part that fits two ways equally well can rank the two tied poses (and count the starts
    that reached them) differently from run to run. Everything after the guesses (the refinement, the turned starts,
    the grouping, the place) is the engine's own and repeats exactly from the same starts."""
    monkeypatch.setattr(PW, "_first_guesses", lambda a, b, sp, p: [np.array(T, dtype=np.float64) for T in starts])


@pytest.fixture
def block_guesses(monkeypatch, block):
    """Three starts near the true pose and three near the block turned half round (the tie)."""
    _fix_guesses(monkeypatch, [_near(block["T"], k) for k in range(3)] + [_near(MIRROR @ block["T"], k) for k in range(3)])


def test_a_block_is_refused_without_the_place_and_placed_with_it(block, block_guesses):
    base = align_pair(block["src"], block["dst"], same_setup=True)
    assert not base.accepted and base.doubt in ("rival", "turned") and "place" not in base.as_dict(), base.verdict
    res = align_pair(block["src"], block["dst"], same_setup=True, place=_block_place(block, ASKED))
    assert res.accepted, res.verdict
    mm, deg = _err(res.T, block["T"])
    assert mm < 0.15 and deg < 0.1, (mm, deg)  # the pose the place chose is the true one
    assert res.place["decided"] and DECIDED in res.verdict and res.as_dict()["place"]["decided"] is True
    chosen = next(r for r in res.place["poses"] if r["group"] == res.place["group"])
    assert chosen["agrees"] and sum(r["agrees"] for r in res.place["poses"]) == 1
    # what counts is said: the starts that reached the position, never "0 of 9 starting guesses agree"
    assert f"{res.reached} of the {res.candidates + res.turned} starts reached this position" in res.verdict
    assert "starting guesses agree" not in res.verdict
    # the part moved: the place does not decide; the refusal says why
    moved = align_pair(block["src"], block["dst"], same_setup=False, place=_block_place(block, ASKED))
    assert not moved.accepted and moved.place["why"] == "moved" and PW._PLACE_NOT in moved.verdict
    # the pass scanned from elsewhere: refused, and said
    away = align_pair(block["src"], block["dst"], same_setup=True,
                      place=_block_place(block, ASKED, asked=_camera([1.0, 1.0, 0.2])))
    assert not away.accepted and away.place["why"] in ("none", "near"), away.verdict


def test_a_later_check_that_refuses_the_chosen_pose_leaves_the_place_undecided(block, block_guesses):
    p = AlignParams(max_fit_mm=0.001)  # no fit is this tight: the chosen pose is refused after the place chose it
    res = align_pair(block["src"], block["dst"], p, same_setup=True, place=_block_place(block, ASKED))
    assert not res.accepted and res.doubt == "fit", res.verdict
    assert res.place["decided"] is False and res.place["why"] == "not_accepted" and res.place["words"] is None
    assert res.as_dict()["place"]["decided"] is False and "decided" not in res.verdict


def test_the_mirror_image_side_scanned_from_the_asked_place_is_placed_wrong_and_said_so(block, block_guesses):
    """The worry: the user scanned the other side of a symmetric part (the block turned half round looks the same),
    standing where the app asked relative to what they saw. The true pose does not agree with the asked place; the
    wrong one does, and the rule chooses it. This is the accepted trade: the verdict says the place decided and what
    to do if the pass was scanned from somewhere else."""
    really = MIRROR @ ASKED  # where the user stood, in the target's world: the mirror image of the asked place
    res = align_pair(block["src"], block["dst"], same_setup=True, place=_block_place(block, really))
    assert res.accepted and res.place["decided"], res.verdict
    mm, deg = _err(res.T, block["T"])
    assert deg > 170.0  # placed the way the app asked: turned half round, wrong
    assert DECIDED in res.verdict and ELSEWHERE in res.verdict


def test_a_start_from_picked_points_or_tags_is_not_weighed_by_the_place(block, block_guesses):
    near = block["T"] @ G.make_se3(G.so3_exp(np.radians(3.0) * np.array([0.0, 0.0, 1.0])), np.array([2.0, 1.0, 0.0]))
    for start in ("given", "tags"):
        without = align_pair(block["src"], block["dst"], init=near, same_setup=True, init_from=start)
        wrong_place = _block_place(block, MIRROR @ ASKED)
        res = align_pair(block["src"], block["dst"], init=near, same_setup=True, init_from=start, place=wrong_place)
        assert res.place is None and res.accepted == without.accepted and res.verdict == without.verdict
        assert np.allclose(res.T, without.T, atol=1e-9)


# --------------------------------------------------------------------------- without a place: as before
def _same(a: dict, b: dict) -> None:
    """Two as_dict results the same apart from the time taken and the last bits of their numbers (Open3D's threads add
    in their own order: about 1e-15 between two runs, on the old code as on the new)."""
    a, b = dict(a), dict(b)
    for d in (a, b):
        d.pop("ms")
    Ta, Tb = np.asarray(a.pop("T")), np.asarray(b.pop("T"))
    assert np.allclose(Ta, Tb, atol=1e-9)
    pa, pb = a.pop("poses"), b.pop("poses")
    assert [{k: v for k, v in x.items() if k != "T"} for x in pa] == [{k: v for k, v in x.items() if k != "T"} for x in pb]
    assert all(np.allclose(x["T"], y["T"], atol=1e-9) for x, y in zip(pa, pb))
    assert a.keys() == b.keys()
    for k in a:
        if isinstance(a[k], float) and isinstance(b[k], float):
            assert a[k] == pytest.approx(b[k], rel=1e-9, abs=1e-12), k
        else:
            assert a[k] == b[k], k


@pytest.fixture(scope="module")
def fixed_pair():
    """test_align's L-shaped part, moved by a known motion (the pair of its first test), and that motion."""
    import test_align as ta

    P, N = ta._part(np.random.default_rng(0))
    T_true = ta._motion(100.0, (0.3, 0.2, 1.0), (180.0, -40.0, 60.0))
    Ps, Ns = ta._moved(*ta._part(np.random.default_rng(1)), G.invert_se3(T_true))
    return scan_cloud(Ps, Ns), scan_cloud(P, N), T_true


def _pair_guesses(monkeypatch, T_true):
    """Three starts near the true pose and one turned a quarter round (a poorer pose, for a second group)."""
    _fix_guesses(monkeypatch, [_near(T_true, k) for k in range(3)] + [T_true @ _rot_z(90.0, about=(30.0, 15.0, 10.0))])


#: align_pair(src, dst, same_setup=True) of the fixed pair by the code before the place existed (run on the processor
#: path from a copy of the engine with the four files as they were, 2026-12-04; three runs agreed to 1e-15). It rests on
#: no tie: all 9 first guesses end at one pose that fits 0.9996, and the next pose fits 0.334, so which pose is chosen,
#: agree and reached cannot change from run to run (the next poses' picks are listed in falling order whatever their
#: order of discovery)
OLD_T = [[-0.080163, -0.864112, 0.496874, 179.99882], [0.988747, -0.132097, -0.07021, -40.002219],
         [0.126304, 0.485654, 0.864978, 59.998544], [0.0, 0.0, 0.0, 1.0]]
OLD_VERDICT = ("Aligned: 100 % of the smaller scan's part lies within 1 mm of the other scan, typically 0.05 mm; "
               "9 of 9 starting guesses agree.")


def test_without_a_place_the_result_is_the_one_before_the_place_existed(fixed_pair, monkeypatch):
    src, dst, T_true = fixed_pair
    res = align_pair(src, dst, same_setup=True)
    assert np.allclose(res.T, OLD_T, atol=2e-6) and res.verdict == OLD_VERDICT and res.agree == 9 and res.reached == 9
    assert [p["pick"] for p in res.poses] == [0.9996, 0.3339, 0.3327, 0.2823] and "place" not in res.as_dict()

    def boom(*a, **k):
        raise AssertionError("the place was weighed without a place")

    # the rule is never run without a place: from the same starts, the same result to the last bit
    _pair_guesses(monkeypatch, T_true)
    first = align_pair(src, dst, same_setup=True)
    monkeypatch.setattr(PW, "_place_decision", boom)
    _same(align_pair(src, dst, same_setup=True).as_dict(), first.as_dict())


def test_a_place_with_no_doubt_to_settle_changes_nothing(fixed_pair, monkeypatch):
    src, dst, T_true = fixed_pair
    _pair_guesses(monkeypatch, T_true)
    without = align_pair(src, dst, same_setup=True)
    cams = np.stack([np.eye(4)] * 20)
    with_place = align_pair(src, dst, same_setup=True, place={"cams": cams, "poses": [_asked()]})
    assert with_place.place is None
    _same(with_place.as_dict(), without.as_dict())


def test_a_place_that_cannot_decide_changes_only_its_sentence(block, block_guesses):
    without = align_pair(block["src"], block["dst"], same_setup=True)
    res = align_pair(block["src"], block["dst"], same_setup=True, place=_block_place(block, ASKED, stale=True))
    assert res.place["why"] == "stale" and res.verdict == f"{without.verdict} {res.place['words']}"
    a, b = res.as_dict(), without.as_dict()
    a.pop("place")
    a["verdict"] = b["verdict"]
    _same(a, b)


# --------------------------------------------------------------------------- the server
def _manager(tmp_path, version=3):
    from ohs.server.passes import PassManager

    st = SimpleNamespace(projects=SimpleNamespace(result_dir=lambda pid, sid: tmp_path),
                         processing=SimpleNamespace(mesh_arrays=lambda pid, sid: (version, None, None, None, None)))
    return PassManager(st)


POSE = {"T_wc": ASKED.tolist(), "look_dir": ASKED[:3, 2].tolist(), "target_mm": TARGET.tolist(), "distance_mm": D}


def test_the_pass_manager_builds_the_place_from_the_link_and_the_camera_path(tmp_path):
    rows = [(i, 0.1 * i, i % 7 != 3, _frames(n=1, seed=i)[0]) for i in range(12)]
    write_trajectory(tmp_path / "trajectory.csv", rows)
    pm = _manager(tmp_path)
    link = {"scan_id": "f", "version": 3, "poses": [{"area": 4, "kind": "area", "text": None, "pose": POSE}]}
    pl = pm._place("p", "s", link)
    assert np.allclose(pl["poses"][0]["camera_mm"], ASKED[:3, 3]) and pl["poses"][0]["distance_mm"] == D
    assert pl["poses"][0]["area"] == 4 and pl["stale"] is False
    assert pl["cams"].shape == (10, 4, 4)  # the frames with a position only
    assert pm._place("p", "s", {"scan_id": "f", "version": 3, "poses": []}) is None and pm._place("p", "s", {}) is None
    (tmp_path / "trajectory.csv").unlink()
    assert pm._place("p", "s", link)["cams"].shape == (0, 4, 4)


def test_the_place_of_a_first_scan_changed_since_is_stale(tmp_path):
    link = {"scan_id": "f", "version": 3, "poses": [{"area": 0, "pose": POSE}]}
    assert _manager(tmp_path, version=4)._place("p", "s", link)["stale"] is True  # edited, straightened or made again
    assert _manager(tmp_path, version=3)._place("p", "s", {**link, "version": None})["stale"] is True  # not known


def _chain_manager(place):
    from ohs.server.passes import PassManager

    entry = {"continues": {"scan_id": "f", "scan_name": "First", "same_setup": True, "chain": {"state": "aligning"}}}

    def update_scan(pid, sid, continues):
        entry["continues"] = continues

    st = SimpleNamespace(projects=SimpleNamespace(scan_entry=lambda pid, sid: entry, update_scan=update_scan),
                         notify=lambda *a, **k: None)
    pm = PassManager(st)
    started = []
    pm.merge_problem = lambda *a, **k: None
    pm._start_step = lambda pid, sid, step, T=None: started.append(step)
    return pm, entry, started


def test_the_chain_says_the_place_decided_with_the_merge():
    words = "The shapes alone fit about as well another way (91 % as well as this one, 73 mm away), so ..."
    place = {"decided": True, "group": 0, "area": 0, "why": None, "words": words, "poses": []}
    pm, entry, started = _chain_manager(place)
    res = {"accepted": True, "verdict": f"Aligned: ... {words}", "T": np.eye(4).tolist(), "place": place}
    pm._finished({"state": "done", "result": res}, "p", "s", "align")
    assert started == ["merge"] and entry["continues"]["chain"]["align"]["place"]["decided"] is True
    pm._finished({"state": "done", "result": {"scan_id": "m", "scan": {"name": "First + Pass"}}}, "p", "s", "merge")
    msg = entry["continues"]["chain"]["message"]
    assert msg == f"Merged with \"First\" into \"First + Pass\". \"First\" itself is unchanged. {words}", msg
    # not decided: the merge's message is as before
    pm, entry, _ = _chain_manager(None)
    pm._finished({"state": "done", "result": {"accepted": True, "verdict": "Aligned.", "T": np.eye(4).tolist()}}, "p", "s",
                 "align")
    pm._finished({"state": "done", "result": {"scan_id": "m", "scan": {"name": "First + Pass"}}}, "p", "s", "merge")
    assert entry["continues"]["chain"]["message"] == "Merged with \"First\" into \"First + Pass\". \"First\" itself is unchanged."
