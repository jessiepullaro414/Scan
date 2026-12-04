"""Round retro-reflective targets: stereo points, matching to the map, the pose, the map and the joint solve
(ENGINE_PLAN X23, task 3; ``ohs/track/dot_targets.py``).

Most tests run on synthetic detections (:func:`ohs.track.dot_targets.simulate_detections`: the exact ellipse of
each circle through the rectified pair, the detector's measured noise); one small rendered case (slow) runs the
real detector on the simulator's pictures. Fixed seeds everywhere."""
from __future__ import annotations

import math

import numpy as np
import pytest

from ohs.geometry import invert_se3, make_se3, so3_exp
from ohs.sim.targets import scatter_xy
from ohs.track.dot_targets import (
    DotParams,
    DotTracker,
    ScaleBar,
    bundle_adjust,
    detect_near,
    ellipse_normals,
    match_to_map,
    pose_delta,
    pose_from_points,
    refine_pose,
    simulate_detections,
    triangulate_dots,
)
from ohs.vision.targets import TargetDetections, ellipse_centre_bias

K = np.array([[720.0, 0.0, 639.5], [0.0, 720.0, 399.5], [0.0, 0.0, 1.0]])
B = 60.0
SIG = 0.015  # the detector's centre sigma on a saturated 6 mm dot at 250 mm (ohs/vision/targets.py)


def look_at(eye, at, up=(0.0, 1.0, 0.0)) -> np.ndarray:
    z = np.asarray(at, float) - np.asarray(eye, float)
    z /= np.linalg.norm(z)
    x = np.cross(up, z)
    x /= np.linalg.norm(x)
    return make_se3(np.column_stack([x, np.cross(z, x), z]), np.asarray(eye, float))


def table(seed: int = 3, half=(400.0, 300.0), spacing: float = 50.0) -> tuple[np.ndarray, np.ndarray]:
    xy = scatter_xy((-half[0], half[0], -half[1], half[1]), seed=seed, min_spacing=spacing)
    C = np.c_[xy, np.zeros(len(xy))]
    return C, np.tile([0.0, 0.0, 1.0], (len(C), 1))


def sweep(n: int = 40, x0: float = -250.0, x1: float = 250.0) -> list[np.ndarray]:
    out = []
    for k in range(n):
        s = k / max(n - 1, 1)
        eye = [x0 + (x1 - x0) * s, -60.0 + 40.0 * math.sin(6 * s), 240.0 + 20.0 * math.cos(5 * s)]
        at = [0.8 * (x0 + (x1 - x0) * s), 10.0 * math.sin(3 * s), 0.0]
        out.append(look_at(eye, at))
    return out


def in_cam(T_wc, Pw):
    return (np.asarray(Pw) - T_wc[:3, 3]) @ T_wc[:3, :3]


# --------------------------------------------------------------------------- 1. stereo points
def test_ellipse_normals_hold_the_circles_plane():
    """One of the two normals of the cone through a circle's exact image is the circle's normal (to 1e-6); for
    a circle facing the camera the two coincide."""
    rng = np.random.default_rng(0)
    from ohs.track.dot_targets import _circle_images

    C = np.c_[rng.uniform(-80, 80, 20), rng.uniform(-60, 60, 20), rng.uniform(150, 400, 20)]
    n = np.c_[rng.uniform(-0.8, 0.8, 20), rng.uniform(-0.8, 0.8, 20), -np.ones(20)]
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    c, ax, ang = _circle_images(C, n, np.full(20, 3.0), K)
    # the exact ellipse's centre less the centre's image is the detector module's bias formula
    proj = np.c_[K[0, 0] * C[:, 0] / C[:, 2] + K[0, 2], K[1, 1] * C[:, 1] / C[:, 2] + K[1, 2]]
    assert np.allclose(c - proj, ellipse_centre_bias(C, n, 3.0, K), atol=1e-9)
    nn = ellipse_normals(c, ax, ang, K)
    best = np.max(np.einsum("nkj,nj->nk", nn, n), axis=1)
    assert np.all(best > 1 - 1e-9)
    face = ellipse_normals(*[a[:1] for a in _circle_images(np.array([[0.0, 0.0, 250.0]]), np.array([[0.0, 0.0, -1.0]]), np.array([3.0]), K)], K)
    assert np.allclose(face[0, 0], face[0, 1], atol=1e-6)


def test_triangulation_and_its_covariance_are_honest():
    """Many noisy views of targets 150-450 mm away: the points' errors against their covariances (3 dof) fall
    within the 95 % bound about 95 % of the time, and the depth sigma is ``sqrt(2) z^2 sigma / (f B)`` (0.07 mm
    at 250 mm for 0.015 px)."""
    rng = np.random.default_rng(1)
    C, N = table(5)
    T = look_at([30.0, -120.0, 230.0], [0.0, 0.0, 0.0])
    m2, n_all, sz = [], 0, []
    for _ in range(60):
        dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        st = triangulate_dots(dl, dr, K, B)
        assert st.n_ambiguous == 0 and len(st) == len(np.intersect1d(il, ir))
        assert np.all(il[st.il] == ir[st.ir])
        e = st.X - in_cam(T, C[il[st.il]])
        m2 += [float(v @ np.linalg.solve(S, v)) for v, S in zip(e, st.cov)]
        z = st.X[:, 2]
        sz += list(np.sqrt(st.cov[:, 2, 2]) / (math.sqrt(2) * z * z * SIG / (K[0, 0] * B)))
        n_all += len(e)
    share = np.mean(np.array(m2) < 7.815)
    assert 0.92 < share < 0.98, share
    assert 0.95 < np.median(sz) < 1.05


def test_the_perspective_bias_is_removed_per_eye():
    """Targets tilted 45-60 degrees at 150 mm: ellipse centres carry 0.1-0.25 px of bias, which puts the points
    off along the view; corrected in each eye (normals from the ellipses), they are within their noise."""
    rng = np.random.default_rng(2)
    xy = np.array([[-40.0, -20.0], [30.0, 25.0], [0.0, 40.0], [45.0, -30.0], [-35.0, 30.0]])
    C = np.c_[xy, np.zeros(5)]
    N = np.tile([0.0, 0.0, 1.0], (5, 1))
    T = look_at([0.0, -120.0, 90.0], [0.0, 0.0, 0.0])  # 53 deg off the normal, 150 mm
    errs = {True: [], False: []}
    for corr in (True, False):
        p = DotParams(bias_correction=corr)
        for _ in range(40):
            dl, dr, il, _ = simulate_detections(C, N, 6.0, T, K, B, sigma_px=0.005, rng=rng, max_entrance_deg=70)
            st = triangulate_dots(dl, dr, K, B, p)
            errs[corr].append(st.X - in_cam(T, C[il[st.il]]))
    mean_c = np.abs(np.mean(np.concatenate(errs[True]), axis=0))
    mean_u = np.abs(np.mean(np.concatenate(errs[False]), axis=0))
    assert np.linalg.norm(mean_u) > 0.02  # a bias of tens of micrometres ...
    assert np.linalg.norm(mean_c) < 0.25 * np.linalg.norm(mean_u)  # ... removed


def _dets(uv, a=8.0):
    uv = np.asarray(uv, float)
    n = len(uv)
    return TargetDetections(uv, np.full((n, 2), a), np.zeros(n), np.full(n, SIG), np.full(n, 200.0), np.zeros(n, bool))


def test_two_dots_on_one_row_are_dropped_and_counted():
    """Two left and two right dots on the same row and of the same size: each could be either: dropped, counted;
    a third, on its own row, is kept."""
    left = _dets([[600.0, 300.0], [700.0, 300.0], [650.0, 500.0]])
    right = _dets([[440.0, 300.0], [520.0, 300.0], [480.0, 500.0]])
    st = triangulate_dots(left, right, K, B)
    assert len(st) == 1 and st.il[0] == 2 and st.ir[0] == 2
    assert st.n_ambiguous == 2


# --------------------------------------------------------------------------- 2. matching to the map
def _frame_points(C, N, T, rng, sigma=SIG):
    dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=sigma, rng=rng)
    st = triangulate_dots(dl, dr, K, B)
    return st, il[st.il], (dl, dr, il, ir)


def test_matching_without_codes_with_missing_and_extra_points():
    """A frame's points matched to a map of 120 alike targets by their distances: every match right, with a
    third of the frame's targets missing from the map and with three points that are no map target."""
    rng = np.random.default_rng(4)
    C, N = table(3)
    T = look_at([80.0, -60.0, 245.0], [60.0, 0.0, 0.0])
    st, truth, _ = _frame_points(C, N, T, rng)
    keep = np.ones(len(C), bool)
    keep[truth[::3]] = False  # missing from the map
    Mi = np.flatnonzero(keep)
    P = np.vstack([st.X, in_cam(T, [[30.0, 25.0, 0.0], [-40.0, 70.0, 0.0], [10.0, -35.0, 0.0]])])  # extra points
    cov = np.concatenate([st.cov, np.repeat(st.cov[:1], 3, axis=0)])
    mm = match_to_map(P, cov, C[Mi], None)
    assert mm.ok and mm.method == "search"
    k = mm.pairs[:, 0] < len(st)
    assert np.all(Mi[mm.pairs[k, 1]] == truth[mm.pairs[k, 0]])
    assert (~k).sum() == 0
    assert k.sum() == np.isin(truth, Mi).sum()
    rot, dt_mm = (lambda d: (np.degrees(np.linalg.norm(d[:3])), np.linalg.norm(d[3:])))(pose_delta(mm.T_wc, T))
    assert rot < 0.05 and dt_mm < 0.2
    # with a predicted pose: the same answer, by the short way
    T_pred = T @ make_se3(so3_exp([0.01, -0.005, 0.0]), [4.0, -3.0, 2.0])
    mp = match_to_map(P, cov, C[Mi], T_pred)
    assert mp.ok and mp.method == "predicted"
    assert sorted(map(tuple, mp.pairs)) == sorted(map(tuple, mm.pairs))


def test_a_regular_pattern_is_ambiguous_without_a_prediction():
    """A square grid of targets 60 mm apart matches itself in many ways: without a predicted pose the answer is
    'ambiguous' (no pose); with one, the hypothesis next to it is taken and it is right."""
    rng = np.random.default_rng(6)
    g = np.arange(-4, 5) * 60.0
    C = np.array([[x, y, 0.0] for x in g for y in g])
    N = np.tile([0.0, 0.0, 1.0], (len(C), 1))
    T = look_at([10.0, -40.0, 250.0], [0.0, 0.0, 0.0])
    st, truth, _ = _frame_points(C, N, T, rng)
    mm = match_to_map(st.X, st.cov, C, None)
    assert not mm.ok and mm.reason == "ambiguous"
    mp = match_to_map(st.X, st.cov, C, T @ make_se3(so3_exp([0.0, 0.0, 0.02]), [5.0, 5.0, 0.0]))
    assert mp.ok and np.all(mp.pairs[:, 1] == truth[mp.pairs[:, 0]])


def test_fewer_than_three_targets_give_no_pose():
    """Two targets, or three in a line: a clear 'no' with the reason, never a guessed pose. Three targets of a map
    of five, without a prediction: 'not enough evidence' (a map of five holds a triangle like it by chance about
    one time in two); with a prediction next to the truth, the pose."""
    C = np.array([[0.0, 0.0, 0.0], [70.0, 10.0, 0.0], [140.0, 20.0, 0.0], [20.0, 90.0, 0.0], [-80.0, 60.0, 0.0]])
    T = look_at([30.0, 20.0, 250.0], [30.0, 30.0, 0.0])
    P = in_cam(T, C)
    cov = np.repeat(np.diag([0.01, 0.01, 0.1])[None], 5, axis=0)
    mm = match_to_map(P[:2], cov[:2], C, None)
    assert not mm.ok and mm.reason == "not_enough_targets"
    mm = match_to_map(P[:3], cov[:3], C, None)  # 0, 70, 140 along one line
    assert not mm.ok and mm.reason == "targets_in_a_line"
    mm = match_to_map(P[[0, 1, 3]], cov[:3], C, None)
    assert not mm.ok and mm.reason == "not_enough_evidence" and mm.chance > 0.01
    mm = match_to_map(P[[0, 1, 3]], cov[:3], C, T @ make_se3(so3_exp([0.0, 0.01, 0.0]), [3.0, -2.0, 1.0]))
    assert mm.ok and np.all(mm.pairs[:, 1] == np.array([0, 1, 3])[mm.pairs[:, 0]])
    assert np.linalg.norm(pose_delta(mm.T_wc, T)[3:]) < 0.5
    tr = DotTracker(K, B)
    rng = np.random.default_rng(0)
    res = tr.track_detections(*simulate_detections(C[:2], np.tile([0, 0, 1.0], (2, 1)), 6.0, T, K, B, rng=rng)[:2])
    assert not res.ok and res.info["reason"] in ("not_initialized", "no_targets")
    assert np.allclose(res.T_wc, np.eye(4))


# --------------------------------------------------------------------------- 3. the pose
def _pose_trial(rng, C, N, T, p=None, sigma=SIG):
    p = p or DotParams()
    dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=sigma, rng=rng)
    st = triangulate_dots(dl, dr, K, B, p)
    mm = match_to_map(st.X, st.cov, C, None, p)
    assert mm.ok
    T0 = pose_from_points(st.X[mm.pairs[:, 0]], st.cov[mm.pairs[:, 0]], C[mm.pairs[:, 1]])
    tid = np.concatenate([il, ir])
    eye = np.r_[np.zeros(len(il), int), np.ones(len(ir), int)]
    fit = refine_pose(T0, C[tid], np.vstack([dl.uv, dr.uv]), np.r_[dl.sigma_px, dr.sigma_px], eye, tid, K, B, p,
                      None, N[tid], np.full(len(tid), 3.0))
    assert fit.ok
    return fit


def test_the_pose_against_the_truth_and_its_covariance():
    """Eight targets spread over the view at 250 mm, 60 mm spacing, the detector's noise and the perspective
    bias (corrected): the pose is within 0.05 mm at the scene and its 6 x 6 covariance is honest (each of the six
    within 2 sigma in 90-99 % of 150 frames; no mean error beyond 3 standard errors)."""
    rng = np.random.default_rng(7)
    C0, N0 = table(8, half=(200.0, 150.0), spacing=40.0)
    D, Z = [], []
    for k in range(150):
        T = look_at([rng.uniform(-30, 30), rng.uniform(-110, -90), 225.0], [rng.uniform(-20, 20), rng.uniform(-20, 20), 0.0])
        vis = np.flatnonzero((lambda P: (P[:, 2] > 0))(in_cam(T, C0)))
        Pc = in_cam(T, C0[vis])
        uv = np.c_[K[0, 0] * Pc[:, 0] / Pc[:, 2] + K[0, 2], K[1, 1] * Pc[:, 1] / Pc[:, 2] + K[1, 2]]
        inside = vis[(uv[:, 0] > 60) & (uv[:, 0] < 1160) & (uv[:, 1] > 40) & (uv[:, 1] < 760)]
        sel = rng.choice(inside, 8, replace=False)
        fit = _pose_trial(rng, C0[sel], N0[sel], T)
        d = pose_delta(fit.T_wc, T)
        D.append(d)
        Z.append(d / np.sqrt(np.diag(fit.cov)))
        Pg = in_cam(T, C0[sel])
        e = (Pg @ fit.T_wc[:3, :3].T + fit.T_wc[:3, 3]) - C0[sel]
        assert np.sqrt(np.mean(np.sum(e * e, 1))) < 0.05
    Z = np.abs(np.array(Z))
    share = np.mean(Z < 2.0, axis=0)
    assert np.all((share > 0.88) & (share < 0.995)), share
    D = np.array(D)
    sem = D.std(0) / math.sqrt(len(D))
    assert np.all(np.abs(D.mean(0)) < 3.5 * sem), (D.mean(0), sem)


def test_an_outlier_detection_is_left_out_and_counted():
    rng = np.random.default_rng(8)
    C, N = table(9, half=(200.0, 150.0), spacing=45.0)
    T = look_at([0.0, -100.0, 225.0], [0.0, 0.0, 0.0])
    dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
    tid = np.concatenate([il, ir])
    eye = np.r_[np.zeros(len(il), int), np.ones(len(ir), int)]
    uv = np.vstack([dl.uv, dr.uv])
    uv[0] += [0.8, -0.5]  # one target's left centre is off by a pixel (a laser line on it, say)
    T0 = T @ make_se3(so3_exp([0.002, 0.0, -0.001]), [0.5, -0.3, 0.4])
    fit = refine_pose(T0, C[tid], uv, np.full(len(tid), SIG), eye, tid, K, B, None, None, N[tid], np.full(len(tid), 3.0))
    assert fit.ok and list(fit.outliers) == [il[0]]
    d = pose_delta(fit.T_wc, T)
    assert np.linalg.norm(d[3:]) < 0.05


# --------------------------------------------------------------------------- 4. the map
def test_the_map_grows_and_the_tracker_follows_a_sweep():
    """A sweep over a table of 123 targets (5 % of a frame's width a step): every frame tracked, new targets
    enter after three frames, the map's targets within 0.05 mm of the truth (world = the first camera)."""
    rng = np.random.default_rng(10)
    C, N = table(3)
    poses = sweep(40)
    tr = DotTracker(K, B)
    for k, T in enumerate(poses):
        dl, dr, _, _ = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        res = tr.track_detections(dl, dr, float(k))
        assert res.ok, (k, res.info)
        assert res.info["method"] == ("init" if k == 0 else "predicted")
        assert res.info["n_targets"] >= 8
        if k:
            assert res.info["cov"].shape == (6, 6)
            assert res.info["reproj_px"] < 0.05
    W = invert_se3(poses[0])
    Ct = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    errs = [np.min(np.linalg.norm(Ct - X, axis=1)) for X in tr.map.values()]
    assert len(tr.map) > 40 and np.median(errs) < 0.02 and np.max(errs) < 0.1
    for (_, Tw, ok), T in zip(tr.trajectory, poses):
        d = pose_delta(Tw, W @ T)
        assert ok and np.linalg.norm(d[3:]) < 0.1 and np.degrees(np.linalg.norm(d[:3])) < 0.02


def test_a_duplicate_is_merged_and_a_moved_target_is_noticed():
    """A target knocked 1.5 mm during the scan: left out of the pose, marked moved after three frames, its new
    place enters as a new target and its old place is not averaged with it. A target entered twice is merged."""
    rng = np.random.default_rng(11)
    C, N = table(3)
    poses = sweep(30, -150.0, 150.0)
    tr = DotTracker(K, B)
    C2 = C.copy()
    Ct0 = None
    victim = None
    for k, T in enumerate(poses):
        if k == 10:
            # the target nearest the middle of this frame's view is knocked 1.5 mm
            Pc = in_cam(T, C)
            victim = int(np.argmin(np.hypot(Pc[:, 0] / Pc[:, 2], Pc[:, 1] / Pc[:, 2])))
            C2[victim] += [1.5, 0.0, 0.0]
        dl, dr, _, _ = simulate_detections(C2, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        res = tr.track_detections(dl, dr, float(k))
        assert res.ok
        if k == 0:
            Ct0 = (C - T[:3, 3]) @ T[:3, :3]
    assert len(tr.moved) == 1
    old = tr.moved[0]
    assert np.linalg.norm(tr._X[old] - Ct0[victim]) < 0.05  # the old place, not a blend
    moved_to = Ct0[victim] + poses[0][:3, :3].T @ np.array([1.5, 0.0, 0.0])
    near_new = [i for i, X in tr.map.items() if np.linalg.norm(X - moved_to) < 0.1]
    assert len(near_new) == 1
    # a duplicate: enter one target a second time, a solve merges them
    i0 = next(iter(tr.map))
    dup = tr._new_target(tr._X[i0] + [0.3, 0.0, 0.0], tr._cov1[i0], tr._nsum[i0], 6.0)
    tr._merge_duplicates()
    assert tr._state[dup] == "merged" or tr._state[i0] == "merged"
    assert (dup, i0) in tr.merged or (i0, dup) in tr.merged


# --------------------------------------------------------------------------- 5. the joint solve
def _scan(rng, C, N, poses, baseline_true=B, sigma=SIG):
    tr = DotTracker(K, B)
    for k, T in enumerate(poses):
        dl, dr, _, _ = simulate_detections(C, N, 6.0, T, K, baseline_true, sigma_px=sigma, rng=rng)
        assert tr.track_detections(dl, dr, float(k)).ok
    return tr


def test_the_joint_solve_recovers_a_perturbed_map_and_poses():
    """Truth perturbed by 0.5 mm per target and 0.3 mm / 0.1 degree per pose: the solve brings both back to the
    noise level, the targets' errors honest against their covariances."""
    rng = np.random.default_rng(12)
    C, N = table(3)
    poses = sweep(16)
    W = invert_se3(poses[0])
    Cw = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    Nw = N @ poses[0][:3, :3]
    of, ot, oe, ouv, osg = [], [], [], [], []
    for k, T in enumerate(poses):
        dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        for e, (d, ids) in enumerate(((dl, il), (dr, ir))):
            of += [k] * len(ids)
            ot += list(ids)
            oe += [e] * len(ids)
            ouv.append(d.uv)
            osg += list(d.sigma_px)
    ot = np.array(ot)
    n_obs = np.bincount(ot, minlength=len(C))
    seen = np.flatnonzero(n_obs >= 4)  # seen in two frames in stereo at least
    keep = np.isin(ot, seen)
    remap = -np.ones(len(C), int)
    remap[seen] = np.arange(len(seen))
    ot = remap[ot[keep]]
    of, oe, osg = np.array(of)[keep], np.array(oe)[keep], np.array(osg)[keep]
    ouv = [np.vstack(ouv)[keep]]
    Ttrue = np.array([W @ T for T in poses])
    T0 = np.array([Ttrue[0]] + [Tk @ make_se3(so3_exp(rng.normal(0, 0.0017, 3)), rng.normal(0, 0.3, 3)) for Tk in Ttrue[1:]])
    X0 = Cw[seen] + rng.normal(0, 0.5, (len(seen), 3))
    res = bundle_adjust(T0, X0, np.array(of), ot, np.array(oe), np.vstack(ouv), np.array(osg), K, B, Nw[seen],
                        np.full(len(seen), 3.0))
    e = res.X - Cw[seen]
    assert np.sqrt(np.mean(np.sum(e * e, 1))) < 0.03
    m2 = np.array([v @ np.linalg.solve(S, v) for v, S in zip(e, res.cov_X)])
    assert 0.85 < np.mean(m2 < 7.815) <= 1.0
    for k in range(1, len(poses)):
        d = pose_delta(res.T_wc[k], Ttrue[k])
        assert np.linalg.norm(d[3:]) < 0.05
    assert 0.5 < res.chi2_red < 1.5 and res.outliers.sum() == 0


def test_the_solve_says_how_it_placed_each_frame():
    """``frames[k]["placed_by_solve"]``: "solved" for the solve's keyframes, "refit" for a frame placed again on the
    solved map, None for one left at its pose from before (here: one whose views were taken away); nothing before a
    solve, and a frame not tracked is never marked placed."""
    rng = np.random.default_rng(14)
    C, N = table(3)
    tr = _scan(rng, C, N, sweep(30, -60.0, 60.0))  # 4 mm a step: frames between keyframes
    assert all("placed_by_solve" not in f for f in tr.frames)
    k_bare = next(k for k, f in enumerate(tr.frames) if not f["keyframe"])
    tr.frames[k_bare]["obs"] = tr.frames[k_bare]["obs"][:1]  # too few views to be placed again
    T_before = tr.frames[k_bare]["T_wc"].copy()
    res = tr.solve()
    how = [f["placed_by_solve"] for f in tr.frames]
    assert {how[k] for k in res.frames} == {"solved"}
    assert how[k_bare] is None and np.array_equal(tr.frames[k_bare]["T_wc"], T_before)
    others = [k for k in range(len(how)) if k not in res.frames and k != k_bare]
    assert others and all(how[k] == "refit" for k in others)


def _far_pair(tr, Ct):
    """Map ids of the two map targets farthest apart, and their true distance."""
    ids = list(tr.map)
    X = np.array([tr.map[i] for i in ids])
    truth = np.array([Ct[np.argmin(np.linalg.norm(Ct - x, axis=1))] for x in X])
    D = np.linalg.norm(truth[:, None] - truth[None], axis=2)
    a, b = np.unravel_index(np.argmax(D), D.shape)
    return ids, truth, D, int(a), int(b)


def test_a_scale_bar_pulls_the_scale_and_warns_when_it_disagrees():
    """The cameras' spacing 0.3 % off in each direction (calibration): every length comes out 0.3 % long or short.
    A bar of known length between the two farthest targets (never seen in one frame together) pulls the whole
    scale back (another length follows), the spacing found is off by the same share with the right sign, and the
    solve warns; with a right calibration it does not warn. The cameras' own length (a solve without the bar)
    is 0.3 % off."""
    C, N = table(3)
    poses = sweep(20)
    Ct = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    for k, (true_B, warn, sign) in enumerate(((B / 1.003, True, 1.0), (B * 1.003, True, -1.0), (B, False, 0.0))):
        tr = _scan(np.random.default_rng(13 + k), C, N, poses, baseline_true=true_B)
        ids, truth, D, a, b = _far_pair(tr, Ct)
        frames_a = {n for n, f in enumerate(tr.frames) if any(o[0] == ids[a] for o in f["obs"])}
        frames_b = {n for n, f in enumerate(tr.frames) if any(o[0] == ids[b] for o in f["obs"])}
        assert not frames_a & frames_b  # the bar's two targets are never in one frame
        free = tr.solve()
        Xf = np.array([tr.map[i] for i in ids])
        assert abs(np.linalg.norm(Xf[a] - Xf[b]) / D[a, b] - (1.0 + sign * 0.003)) < 0.0005  # the cameras' scale
        tr2 = _scan(np.random.default_rng(13 + k), C, N, poses, baseline_true=true_B)
        res = tr2.solve([ScaleBar(ids[a], ids[b], float(D[a, b]), 0.005)])
        Xb = np.array([tr2.map[i] for i in ids])
        assert len(res.bars) == 1 and res.bars[0]["warning"] is warn and free.bars == []
        assert abs(np.linalg.norm(Xb[a] - Xb[b]) / D[a, b] - 1.0) < 0.0002  # the bar's length
        c = int(np.argsort(D[a])[len(ids) // 2])
        assert abs(np.linalg.norm(Xb[a] - Xb[c]) / D[a, c] - 1.0) < 0.0005  # another length follows
        assert abs(res.baseline_scale - true_B / B) < 0.0004
        if warn:
            assert res.warnings and "calibration" in res.warnings[0]
            assert 2500 < -sign * res.bars[0]["scale_change_ppm"] < 3500
        else:
            assert not res.warnings and abs(res.bars[0]["scale_change_ppm"]) < 400


def test_the_scale_bars_warning_threshold():
    """The warning comes when the bar and the cameras disagree by more than ``scale_warn_sigma`` (3) combined
    sigmas, not below: a bar 2 sigmas off the cameras' length does not warn, one 5 sigmas off does."""
    C, N = table(3)
    poses = sweep(16)
    Ct = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    tr = _scan(np.random.default_rng(20), C, N, poses)
    ids, truth, D, a, b = _far_pair(tr, Ct)
    free = tr.solve()
    L, s = free.distance(free.targets.index(ids[a]), free.targets.index(ids[b]))
    for z, warn in ((2.0, False), (5.0, True)):
        trz = _scan(np.random.default_rng(20), C, N, poses)
        sb = 0.003
        res = trz.solve([ScaleBar(ids[a], ids[b], L + z * math.sqrt(s * s + sb * sb), sb)])
        assert res.bars[0]["warning"] is warn
        assert abs(res.bars[0]["disagreement_sigma"] + z) < 0.3


def test_reset_restores_the_calibrations_camera_spacing():
    """A solve with a bar changes the spacing in use (and every result says which spacing its pose used);
    ``reset`` goes back to the calibration's."""
    C, N = table(3)
    poses = sweep(12)
    Ct = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    tr = _scan(np.random.default_rng(21), C, N, poses, baseline_true=B / 1.002)
    assert tr.last_result.info["baseline_mm"] == B
    ids, truth, D, a, b = _far_pair(tr, Ct)
    tr.solve([ScaleBar(ids[a], ids[b], float(D[a, b]), 0.005)])
    assert abs(tr.baseline / (B / 1.002) - 1.0) < 0.0005 and tr.baseline_calibration == B
    dl, dr, _, _ = simulate_detections(C, N, 6.0, poses[-1], K, B / 1.002, rng=np.random.default_rng(0))
    r = tr.track_detections(dl, dr, 99.0)
    assert r.ok and r.info["baseline_mm"] == tr.baseline
    tr.reset()
    assert tr.baseline == B and tr.map == {}


# --------------------------------------------------------------------------- an independent projection
def _fit_ellipse(pts):
    """A conic fitted to points of an ellipse by SVD (the reviewer's, independent of the module)."""
    x, y = pts[:, 0], pts[:, 1]
    xm, ym = x.mean(), y.mean()
    x, y = x - xm, y - ym
    D = np.c_[x * x, x * y, y * y, x, y, np.ones_like(x)]
    a, b, c, d, e, f = np.linalg.svd(D)[2][-1]
    Mq = np.array([[a, b / 2], [b / 2, c]])
    cen = np.linalg.solve(2 * Mq, -np.array([d, e]))
    fc = a * cen[0] ** 2 + b * cen[0] * cen[1] + c * cen[1] ** 2 + d * cen[0] + e * cen[1] + f
    lam, V = np.linalg.eigh(Mq)
    ax = np.sqrt(np.abs(fc / lam))
    o = np.argsort(-ax)  # major first, whatever the sign the SVD gave the conic
    ax = ax[o]
    ang = math.atan2(V[1, o[0]], V[0, o[0]])
    ang = ang + math.pi if ang <= -math.pi / 2 else ang - math.pi if ang > math.pi / 2 else ang
    return cen + [xm, ym], ax, ang


def ind_detect(Cw, Nw, diam, T_wc, rng, sigma):
    """Detections by an independent projection: points of each circle projected one by one through the
    rectified pair and an ellipse fitted to them (``x_right = x_left - B``), Gaussian noise of ``sigma``."""
    R, t = T_wc[:3, :3], T_wc[:3, 3]
    outs = []
    for e in (0, 1):
        uv, ax, an, ids = [], [], [], []
        for i, (Cc, Nn) in enumerate(zip(Cw, Nw)):
            c_c = R.T @ (Cc - t) - np.array([e * B, 0.0, 0.0])
            n_c = R.T @ Nn
            n_c = n_c / np.linalg.norm(n_c)
            a0 = np.array([1.0, 0, 0]) if abs(n_c[0]) < 0.9 else np.array([0, 1.0, 0])
            u = np.cross(n_c, a0)
            u /= np.linalg.norm(u)
            v = np.cross(n_c, u)
            th = np.linspace(0, 2 * math.pi, 180, endpoint=False)
            Pp = c_c + diam / 2 * (np.outer(np.cos(th), u) + np.outer(np.sin(th), v))
            if (Pp[:, 2] < 10).any():
                continue
            q = np.c_[K[0, 0] * Pp[:, 0] / Pp[:, 2] + K[0, 2], K[1, 1] * Pp[:, 1] / Pp[:, 2] + K[1, 2]]
            c, a, g = _fit_ellipse(q)
            if not (12 <= c[0] <= 1267 and 12 <= c[1] <= 787):
                continue
            uv.append(c + rng.normal(0, sigma, 2))
            ax.append(a)
            an.append(g)
            ids.append(i)
        n = len(uv)
        outs.append((TargetDetections(np.array(uv).reshape(-1, 2), np.array(ax).reshape(-1, 2), np.array(an),
                                      np.full(n, sigma), np.full(n, 200.0), np.zeros(n, bool)), np.array(ids, int)))
    return outs[0][0], outs[1][0], outs[0][1], outs[1][1]


def test_the_geometry_against_an_independent_projection():
    """Noise-free detections from an independent projection: the module's own simulated centres agree to 1e-6 px,
    and the tracker recovers the second frame's pose to 1e-4 mm and 1e-5 degrees."""
    rng = np.random.default_rng(22)
    C = np.c_[rng.uniform(-150, 150, 10), rng.uniform(-90, 90, 10), rng.uniform(-3, 3, 10)]
    N = np.c_[rng.normal(0, 0.15, (10, 2)), np.ones(10)]
    N /= np.linalg.norm(N, axis=1, keepdims=True)
    T1 = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])
    T2 = look_at([12.0, -8.0, 240.0], [5.0, 0.0, 0.0])
    a, b, ia, ib = ind_detect(C, N, 6.0, T2, rng, 0.0)
    s, t, sa, sb = simulate_detections(C, N, 6.0, T2, K, B, sigma_px=0.0, rng=rng, axes_sigma_px=0.0, max_entrance_deg=89)
    common = np.intersect1d(ia, sa)
    assert len(common) >= 8
    ka, ks = np.searchsorted(ia, common), np.searchsorted(sa, common)
    assert np.max(np.abs(a.uv[ka] - s.uv[ks])) < 1e-6
    assert np.max(np.abs(a.axes[ka] - s.axes[ks])) < 1e-6
    tr = DotTracker(K, B)
    for T in (T1, T2):
        dl, dr, _, _ = ind_detect(C, N, 6.0, T, rng, 0.0)
        r = tr.track_detections(dl, dr)
        assert r.ok
    d = pose_delta(r.T_wc, invert_se3(T1) @ T2)
    assert np.linalg.norm(d[3:]) < 1e-4 and np.degrees(np.linalg.norm(d[:3])) < 1e-5


# --------------------------------------------------------------------------- what must never give a wrong pose
def test_a_moved_map_target_never_gives_a_wrong_pose():
    """Eight targets (the reviewer's layouts), one of them knocked 0.2 to 3 mm between two frames: no frame is
    given a pose more than 0.1 mm wrong, none is lost, and the knocked target's pair is left out (counted)."""
    T1 = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])
    T2 = look_at([2.0, 1.0, 249.0], [0.0, 0.0, 0.0])
    true = invert_se3(T1) @ T2
    lost = wrong = n = 0
    for shift in (0.2, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        for seed in range(8):
            rg = np.random.default_rng(100 + seed)
            C = np.c_[rg.uniform(-150, 150, 8), rg.uniform(-90, 90, 8), rg.uniform(-3, 3, 8)]
            N = np.tile([0.0, 0.1, 1.0], (8, 1))
            rng = np.random.default_rng(seed)
            tr = DotTracker(K, B)
            dl, dr, _, _ = ind_detect(C, N, 6.0, T1, rng, SIG)
            assert tr.track_detections(dl, dr, 0.0).ok
            C2 = C.copy()
            C2[seed % 8] += [shift, 0.0, 0.0]
            dl, dr, _, _ = ind_detect(C2, N, 6.0, T2, rng, SIG)
            r = tr.track_detections(dl, dr, 1.0)
            n += 1
            if not r.ok:
                lost += 1
                continue
            if np.linalg.norm(pose_delta(r.T_wc, true)[3:]) > 0.1:
                wrong += 1
            if shift >= 0.5:
                assert seed % 8 in r.info["off_place"]
    assert wrong == 0 and lost == 0, (wrong, lost, n)


def test_a_moved_target_is_noticed_and_never_averaged_in():
    """A target knocked 0.2 to 2.8 mm and then seen in 15 frames: marked moved by the third frame after the knock,
    its new place in the map within 0.05 mm, the old place never merged into, every pose within 0.1 mm."""
    rng0 = np.random.default_rng(3)
    C = np.c_[rng0.uniform(-150, 150, 8), rng0.uniform(-90, 90, 8), rng0.uniform(-3, 3, 8)]
    N = np.tile([0.0, 0.1, 1.0], (8, 1))
    T1 = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])

    def pc(P):
        return T1[:3, :3].T @ (P - T1[:3, 3])

    for shift in (0.2, 0.5, 1.0, 2.0, 2.8):
        rng = np.random.default_rng(1)
        tr = DotTracker(K, B)
        dl, dr, _, _ = ind_detect(C, N, 6.0, T1, rng, SIG)
        tr.track_detections(dl, dr, 0.0)
        C2 = C.copy()
        C2[3] += [shift, 0.0, 0.0]
        for k in range(1, 16):
            T = look_at([2.0 * k, 1.0 * k, 250.0 - k], [0.0, 0.0, 0.0])
            dl, dr, _, _ = ind_detect(C2, N, 6.0, T, rng, SIG)
            r = tr.track_detections(dl, dr, float(k))
            assert r.ok and np.linalg.norm(pose_delta(r.T_wc, invert_se3(T1) @ T)[3:]) < 0.1
            if k == 3:
                assert tr.moved == [3], shift
        assert not any(i == 3 for _, i in tr.merged)
        new = [i for i, X in tr.map.items() if np.linalg.norm(X - pc(C2[3])) < 0.05]
        assert len(new) == 1 and new[0] != 3


def test_a_laser_line_across_the_target_is_distrusted():
    """The laser extractor finds no line on the film or the black ring: a line across a target shows only as its two
    pieces ending at the ring. Such a detection is distrusted (its centre was 0.1 to 0.2 px off in 19 % of 2989 such
    cases on the walls and panel recordings, against 0.7 % elsewhere: x23e NOTES); a line well beyond the ring is not."""
    from ohs.track.dot_targets import distrust

    det = TargetDetections(np.array([[640.0, 400.0]]), np.array([[8.5, 7.5]]), np.zeros(1), np.full(1, 0.02),
                           np.full(1, 150.0), np.zeros(1, bool), np.zeros(1), np.zeros(1))
    u = np.r_[np.arange(560.0, 626.0), np.arange(655.0, 720.0)]  # the gap: the ring's 14.2 px radius and a little
    across = np.c_[u, np.full(len(u), 406.0)]  # crosses the disc 6 px below its centre, near its edge
    assert distrust(det, K, None, across)[0]
    beyond = np.c_[np.arange(560.0, 720.0), np.full(160, 400.0 + 25.0)]  # 25 px away: beyond the ring
    assert not distrust(det, K, None, beyond)[0]
    assert not distrust(det, K, None, None)[0]


def test_a_target_cut_in_one_eye_is_not_marked_moved():
    """A wall cutting a target in the left eye only (its left centre 0.3 to 1.1 px off for six frames in a row, the
    right one exact; walls recordings at 50 mm, x23e NOTES): the target did not move, so it is not marked moved and
    its place is not changed; the views are left out and counted (``one_eye_off``); every pose within 0.1 mm."""
    rng = np.random.default_rng(21)
    C, N = table(3)
    poses = sweep(30, -150.0, 150.0)
    tr = DotTracker(K, B)
    victim = None
    n_one = 0
    for k, T in enumerate(poses):
        dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        if k == 10:
            Pc = in_cam(T, C)
            victim = int(np.argmin(np.hypot(Pc[:, 0] / Pc[:, 2], Pc[:, 1] / Pc[:, 2])))
        if victim is not None and 10 <= k < 16:
            dl.uv[il == victim] += [0.3 + 0.15 * (k - 10), 0.05]
        res = tr.track_detections(dl, dr, float(k))
        assert res.ok
        n_one += len(res.info.get("one_eye_off", []))
        assert np.linalg.norm(pose_delta(res.T_wc, invert_se3(poses[0]) @ T)[3:]) < 0.1
    assert tr.moved == [], tr.moved
    assert n_one >= 3 and len(tr.one_eye_off) == n_one
    Ct0 = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    near = [i for i, X in tr.map.items() if np.linalg.norm(X - Ct0[victim]) < 3.0]
    assert len(near) == 1 and np.linalg.norm(tr.map[near[0]] - Ct0[victim]) < 0.05


def test_a_place_taken_from_views_cut_in_one_eye_is_replaced():
    """A target first seen cut by a wall in the left eye (its left centre 0.55, 0.26, 0.18, 0.12 px off in its first
    four frames, as on the walls recording s2 at 50 mm, x23e NOTES), then whole: it enters the map at the place those
    views give (along the right eye's rays, so the later, good views look cut in the left eye). Three such frames in a
    row that agree on one place show the place was wrong: it is replaced (``replaced``, not ``moved``), the good
    views are called cut in one eye at most twice, and the new place is within 0.05 mm. Every pose within 0.1 mm."""
    rng = np.random.default_rng(22)
    C, N = table(3)
    poses = sweep(30, -150.0, 150.0)
    seen = np.zeros((len(poses), len(C)), bool)
    for k, T in enumerate(poses):
        _, _, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=0.0)
        seen[k, np.intersect1d(il, ir)] = True
    first = np.where(seen.any(0), seen.argmax(0), 10 ** 6)
    span = seen.sum(0)
    victim = int(np.flatnonzero((first >= 8) & (first <= 14) & (span >= 12))[0])
    shifts = [0.55, 0.26, 0.18, 0.12]
    tr = DotTracker(K, B)
    n_cut = 0
    bad_calls = 0
    for k, T in enumerate(poses):
        dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        cut = seen[k, victim] and n_cut < len(shifts)
        if cut:
            dl.uv[il == victim] += [shifts[n_cut], 0.0]
            n_cut += 1
        res = tr.track_detections(dl, dr, float(k))
        assert res.ok
        assert np.linalg.norm(pose_delta(res.T_wc, invert_se3(poses[0]) @ T)[3:]) < 0.1
        if not cut and n_cut == len(shifts):  # a good view called cut in one eye: the map's place is wrong
            Ct = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
            bad_calls += sum(1 for i, _ in res.info.get("one_eye_off", []) if np.linalg.norm(tr._X[i] - Ct[victim]) < 3)
    assert tr.moved == [] and bad_calls <= 2, (tr.moved, bad_calls)
    Ct0 = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    assert any(np.linalg.norm(tr._X[i] - Ct0[victim]) < 3.0 for i in tr.replaced), tr.replaced
    near = [i for i, X in tr.map.items() if np.linalg.norm(X - Ct0[victim]) < 3.0]
    assert len(near) == 1 and np.linalg.norm(tr.map[near[0]] - Ct0[victim]) < 0.05, near


def test_a_target_moved_along_one_eyes_line_of_sight_is_still_caught():
    """A target knocked 0.5 to 2 mm straight along the left eye's line of sight, the camera moving 2 mm a frame: the
    left image barely changes, so each frame looks like a view cut in the right eye. Six frames in a row (twice
    ``moved_frames``) that agree on one new place show it is not: it is marked moved by the sixth frame after the
    knock (an ordinary move: by the third), its new place enters within 0.05 mm, every pose within 0.1 mm (the
    target is left out of the poses meanwhile)."""
    rng0 = np.random.default_rng(3)
    C = np.c_[rng0.uniform(-150, 150, 8), rng0.uniform(-90, 90, 8), rng0.uniform(-3, 3, 8)]
    N = np.tile([0.0, 0.1, 1.0], (8, 1))
    T1 = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])

    def pc(P):
        return T1[:3, :3].T @ (P - T1[:3, 3])

    for shift in (0.5, 1.0, 2.0):
        rng = np.random.default_rng(1)
        tr = DotTracker(K, B)
        dl, dr, _, _ = ind_detect(C, N, 6.0, T1, rng, SIG)
        tr.track_detections(dl, dr, 0.0)
        T_first = look_at([2.0, 1.0, 249.0], [0.0, 0.0, 0.0])
        ray = C[3] - T_first[:3, 3]
        C2 = C.copy()
        C2[3] += shift * ray / np.linalg.norm(ray)
        for k in range(1, 16):
            T = look_at([2.0 * k, 1.0 * k, 250.0 - k], [0.0, 0.0, 0.0])
            dl, dr, _, _ = ind_detect(C2, N, 6.0, T, rng, SIG)
            r = tr.track_detections(dl, dr, float(k))
            assert r.ok and np.linalg.norm(pose_delta(r.T_wc, invert_se3(T1) @ T)[3:]) < 0.1
            if k == 6:
                assert tr.moved == [3] and tr.replaced == [], (shift, tr.moved, tr.replaced)
        new = [i for i, X in tr.map.items() if np.linalg.norm(X - pc(C2[3])) < 0.05]
        assert len(new) == 1 and new[0] != 3


def test_two_map_segments_sharing_targets_are_joined():
    """Two trackers on two stretches of one sweep that overlap by five frames (each its own world): the join finds the
    shared targets by their distances with the search's evidence, the transform between the worlds within 0.02 mm and
    0.005 degree; absorbed and solved, every frame of both within 0.05 mm of the truth in the first one's world. A
    stretch over another part of the table shares no target: no join."""
    rng = np.random.default_rng(23)
    C, N = table(3)
    poses = sweep(30, -150.0, 150.0)
    a, b = DotTracker(K, B), DotTracker(K, B)
    for k, T in enumerate(poses):
        dl, dr, _, _ = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        if k < 15:
            assert a.track_detections(dl, dr, float(k)).ok
        if k >= 10:
            assert b.track_detections(dl, dr, float(k)).ok
    a.solve()
    b.solve()
    mm, shared = a.join_match(b)
    assert mm.ok and not mm.ambiguous and len(shared) >= 6, (mm.reason, len(shared))
    d = pose_delta(mm.T_wc, invert_se3(poses[0]) @ poses[10])
    assert np.linalg.norm(d[3:]) < 0.02 and np.degrees(np.linalg.norm(d[:3])) < 0.005, d
    idx = a.absorb(b, mm.T_wc, shared)
    assert len(idx) == 20 and all(i is not None for i in idx)
    assert a.solve() is not None
    W = invert_se3(poses[0])
    for k in range(15):
        assert np.linalg.norm(pose_delta(a.frames[k]["T_wc"], W @ poses[k])[3:]) < 0.05
    for j, k in enumerate(range(10, 30)):
        assert np.linalg.norm(pose_delta(a.frames[idx[j]]["T_wc"], W @ poses[k])[3:]) < 0.05
    # another table (another layout): nothing shared
    far = DotTracker(K, B)
    Cf, Nf = table(7)
    for k in range(5):
        T = look_at([8.0 * k, -60.0, 240.0], [8.0 * k, 0.0, 0.0])
        dl, dr, _, _ = simulate_detections(Cf, Nf, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        far.track_detections(dl, dr, float(k))
    mm, shared = a.join_match(far)
    assert not mm.ok and shared == {}, mm.reason


def test_views_that_cannot_be_judged_are_not_fatal(monkeypatch):
    """The review's M2: a singular covariance in the agreement of views (``_agree``) or in the eye-by-eye test
    (``_eye_m2``) does not raise: the views cannot be judged, so they do not agree, and the eye test says nothing
    (the target counts as off its place, as before the one-eye test)."""
    from ohs.track.dot_targets import _agree

    X = np.zeros(3)
    assert _agree([(X, np.zeros((3, 3))), (X, np.zeros((3, 3)))], 16.0) is False
    assert _agree([(X, np.full((3, 3), np.nan)), (X, np.eye(3))], 16.0) is False
    tr = DotTracker(K, B)
    i = tr._new_target(np.array([0.0, 0.0, 250.0]), 0.01 * np.eye(3), np.array([0.0, 0.0, -1.0]), 6.0)

    def bad(*a, **k):
        raise np.linalg.LinAlgError("singular (injected)")

    monkeypatch.setattr(np.linalg, "solve", bad)
    m2 = tr._eye_m2(i, np.eye(4), None, (np.array([640.0, 400.0]), np.array([467.0, 400.0])), (0.02, 0.02))
    assert m2.shape == (2,) and not np.isfinite(m2).any()


def test_a_slowly_seen_place_from_cut_views_is_replaced_within_three_frames():
    """The review's M3 (a mutant survived): the camera moving 3.3 mm a frame, a target first seen cut in the left eye
    (four frames, 0.55 to 0.12 px) enters the map along the right eye's rays, so its later good views can look cut in
    the left eye. Its place's own views disagree, so frames in a row that agree on one other place replace it by the
    third good frame (measured: the second or third on these four targets; without that rule the fourth, on the
    second of them)."""
    rng = np.random.default_rng(24)
    C, N = table(3)
    poses = sweep(90, -150.0, 150.0)
    seen = np.zeros((len(poses), len(C)), bool)
    for k, T in enumerate(poses):
        _, _, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=0.0)
        seen[k, np.intersect1d(il, ir)] = True
    first = np.where(seen.any(0), seen.argmax(0), 10 ** 6)
    victims = np.flatnonzero((first >= 10) & (first <= 60) & (seen.sum(0) >= 15))[:4]
    shifts = [0.55, 0.26, 0.18, 0.12]
    Ct = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    for victim in victims:
        tr = DotTracker(K, B)
        n_cut, first_good, when = 0, None, None
        for k, T in enumerate(poses):
            dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
            cut = seen[k, victim] and n_cut < len(shifts)
            if cut:
                dl.uv[il == victim] += [shifts[n_cut], 0.0]
                n_cut += 1
            elif n_cut == len(shifts) and first_good is None and seen[k, victim]:
                first_good = k
            n_rep = len(tr.replaced)
            assert tr.track_detections(dl, dr, float(k)).ok
            if len(tr.replaced) > n_rep and when is None:
                when = k
        assert tr.moved == [] and any(np.linalg.norm(tr._X[i] - Ct[victim]) < 3.0 for i in tr.replaced), victim
        assert when is not None and when - first_good <= 2, (victim, first_good, when)


def test_lit_unexplained_tells_something_in_front_from_a_laser_line():
    """A view whose ring something lights (the detector's ``lit_px``) along more than 2 px and 10 % of the disc's
    perimeter, with no laser point within the ring zone, is something in front of the target in that eye (x23h, the ball
    bar: 104 such views, every one more than 0.1 px off): left out. A laser point near explains the arc (kept: a line
    across the ring is harmless); shorter arcs, and detections without ``lit_px``, are kept."""
    from ohs.track.dot_targets import lit_unexplained

    def det(axes, lit):
        n = len(lit)
        return TargetDetections(np.tile([640.0, 400.0], (n, 1)), np.tile(axes, (n, 1)), np.zeros(n), np.full(n, 0.02),
                                np.full(n, 100.0), np.zeros(n, bool), lit_px=np.asarray(lit, float))

    big = det([5.0, 3.0], [3.0, 2.4])  # perimeter 25.5 px: the limit 2.55 px
    assert lit_unexplained(big, DotParams()).tolist() == [True, False]
    near = np.array([[648.0, 400.0]])  # 8 px from the centre, inside the ring zone (5/3 x 5 + 3 = 11.3 px)
    far = np.array([[655.0, 400.0]])
    assert lit_unexplained(big, DotParams(), near).tolist() == [False, False]
    assert lit_unexplained(big, DotParams(), far).tolist() == [True, False]
    tiny = det([3.0, 2.0], [2.3, 1.8])  # perimeter 15.9 px: the floor of 2 px decides
    assert lit_unexplained(tiny, DotParams()).tolist() == [True, False]
    plain = TargetDetections(np.array([[640.0, 400.0]]), np.array([[5.0, 3.0]]), np.zeros(1), np.full(1, 0.02),
                             np.full(1, 100.0), np.zeros(1, bool))
    assert lit_unexplained(plain, DotParams()).tolist() == [False]
    assert not lit_unexplained(big, DotParams(lit_frac=0.0)).any()


def test_a_target_coming_out_from_behind_something_in_one_eye_moves_nothing():
    """x23h, the ball bar at 60 mm: a far target came out from behind a ball in the right eye over six frames, its
    right centre 2.4, 1.8, 1.4, 0.8, 0.56 and 0.26 px off, its ring lit along 0.2 of its perimeter (0.08 in the last
    frame), no laser line near; its place was taken from those views and it was said to have moved. The views lit with
    no laser line to explain it are left out (counted), the last one is kept: nothing is marked moved or replaced, and
    every pose is within 0.1 mm."""
    rng = np.random.default_rng(25)
    C, N = table(3)
    poses = sweep(90, -150.0, 150.0)
    seen = np.zeros((len(poses), len(C)), bool)
    for k, T in enumerate(poses):
        _, _, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=0.0)
        seen[k, np.intersect1d(il, ir)] = True
    first = np.where(seen.any(0), seen.argmax(0), 10 ** 6)
    victim = int(np.flatnonzero((first >= 10) & (first <= 60) & (seen.sum(0) >= 15))[0])
    shifts, lit_share = [2.4, 1.8, 1.4, 0.8, 0.56, 0.26], [0.2, 0.2, 0.2, 0.2, 0.2, 0.08]
    tr = DotTracker(K, B)
    n_cut = n_out = 0
    for k, T in enumerate(poses):
        dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        dr.lit_px = np.zeros(len(dr))
        if seen[k, victim] and n_cut < len(shifts):
            j = int(np.flatnonzero(ir == victim)[0])
            a, b = dr.axes[j]
            h = ((a - b) / (a + b)) ** 2
            dr.uv[j] += [shifts[n_cut], 0.0]
            dr.lit_px[j] = lit_share[n_cut] * math.pi * (a + b) * (1 + 3 * h / (10 + math.sqrt(4 - 3 * h)))
            n_cut += 1
        res = tr.track_detections(dl, dr, float(k))
        n_out += res.info["lit_no_laser"]
        assert res.ok
        assert np.linalg.norm(pose_delta(res.T_wc, invert_se3(poses[0]) @ T)[3:]) < 0.1
    assert n_cut == 6 and n_out == 5
    assert tr.moved == [] and tr.replaced == [], (tr.moved, tr.replaced)


def _film_line_view(seed: int):
    """What the real detector makes of a rendered dot with a laser line on its film as the camera beside the laser
    sees it (``tests/test_vision_targets.py``, :func:`film_line`: 1000 DN on the film, clipped over a dot of 100 DN, a
    chord 0.7 of the dot's radius from its centre): the centre's error (px) and its sigma, or None when the detector
    does not take it."""
    from test_vision_targets import film_line

    from ohs.vision.targets import detect_targets

    img, true = film_line(0.7, 10.0, seed=seed)
    det = detect_targets(img)
    d = np.linalg.norm(det.uv - true, axis=1) if len(det) else np.zeros(0)
    if len(d) == 0 or d.min() > 3.0:
        return None
    q = int(np.argmin(d))
    return det.uv[q] - true, float(det.sigma_px[q])


def test_a_line_on_the_film_in_one_eye_moves_nothing():
    """x23h, the ball bar at 150 mm camera spacing: a laser line lay across one target's dot near its edge for many
    frames in a row, clipped in the right eye only (the film sends the laser back to the camera beside it). The
    detector's right centres were 0.7 to 0.85 px off, all the same way, the left ones right; the runs of such frames
    agreed on one other place, and the target was said to have moved, or its place was replaced, though nothing
    moved. Here, on a slow sweep (3.4 mm a frame), the right eye's view of one target in frames 20 to 79 is what the
    real detector makes of such a rendered dot (0.40 px off before x23h: one target marked moved and two to six
    places replaced, x23h exp_trk.py). Nothing is marked moved or replaced, and every pose is within 0.1 mm."""
    rng = np.random.default_rng(31)
    C, N = table(3)
    poses = sweep(90, -150.0, 150.0)
    tr = DotTracker(K, B)
    victim = None
    n_line = 0
    for k, T in enumerate(poses):
        dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        if k == 20:
            Pc = in_cam(T, C)
            victim = int(np.argmin(np.hypot(Pc[:, 0] / Pc[:, 2], Pc[:, 1] / Pc[:, 2])))
        if victim is not None and 20 <= k < 80 and (ir == victim).any():
            n_line += 1
            j = int(np.flatnonzero(ir == victim)[0])
            view = _film_line_view(seed=100 + k)
            if view is None:  # not taken: that eye has no view of the target in this frame
                keep = np.arange(len(dr)) != j
                dr = TargetDetections(dr.uv[keep], dr.axes[keep], dr.angle[keep], dr.sigma_px[keep], dr.peak[keep],
                                      dr.saturated[keep])
            else:
                dr.uv[j] += view[0]
                dr.sigma_px[j] = view[1]
        res = tr.track_detections(dl, dr, float(k))
        assert res.ok
        assert np.linalg.norm(pose_delta(res.T_wc, invert_se3(poses[0]) @ T)[3:]) < 0.1
    assert n_line >= 40
    assert tr.moved == [] and tr.replaced == [], (tr.moved, tr.replaced)

def test_absorb_carries_the_segments_counts():
    """The review's M4: a segment's moved and replaced targets and its views cut in one eye are carried into the map it
    is joined to (counted there), not dropped."""
    a, s = DotTracker(K, B), DotTracker(K, B)
    for tr in (a, s):
        for x in (0.0, 60.0, 0.0):
            tr._new_target(np.array([x, 30.0 + x, 250.0]), 0.01 * np.eye(3), np.array([0.0, 0.0, -1.0]), 6.0)
    s._state[1], s._state[2] = "moved", "replaced"
    s.moved, s.replaced, s.one_eye_off = [1], [2], [(0, 0, 1)]
    n_moved, n_repl, n_one = len(a.moved), len(a.replaced), len(a.one_eye_off)
    a.absorb(s, np.eye(4), {0: 0})
    assert len(a.moved) == n_moved + 1 and len(a.replaced) == n_repl + 1 and len(a.one_eye_off) == n_one + 1


def test_a_join_on_a_regular_grid_is_refused():
    """Two map segments of a regular grid (50 mm): a turn by half a circle or a shift by two pitches lays one on the
    other with more shared targets than the true placing (measured before the mend: joined 75 mm and 180 degrees
    wrong, or 100 mm wrong, with no rival). Nothing in the targets can tell: the join is refused."""
    g = np.arange(-400.0, 401.0, 50.0)
    gx, gy = np.meshgrid(g, np.arange(-300.0, 301.0, 50.0))
    C = np.c_[gx.ravel(), gy.ravel(), np.zeros(gx.size)]
    N = np.tile([0.0, 0.0, 1.0], (len(C), 1))
    for ov in (5, 2, 1):
        rng = np.random.default_rng(4)
        poses = sweep(30, -150.0, 150.0)
        a, b = DotTracker(K, B), DotTracker(K, B)
        for k, T in enumerate(poses):
            dl, dr, _, _ = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
            if k < 15:
                a.track_detections(dl, dr, float(k))
            if k >= 15 - ov:
                b.track_detections(dl, dr, float(k))
        a.solve()
        b.solve()
        mm, shared = a.join_match(b)
        assert not mm.ok and shared == {}, (ov, mm.reason)


def _cov(n, s):
    return np.repeat((np.diag([s, s, 2.5 * s]) ** 2)[None], n, 0)


def test_a_small_overlap_with_a_large_map_is_refused_not_guessed():
    """A frame that sees 3, 4 or 5 targets of a map of 200 and 5, 4 or 3 points that are not in it, no prediction
    (the reviewer's case): never a wrong pairing in 40 frames each. Three shared targets are always
    refused ('not enough evidence' or 'ambiguous'); five are found in at least 90 % of the frames."""
    T = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])
    Tc = invert_se3(T)
    for nover, nextra, need in ((3, 5, None), (4, 4, 0.5), (5, 3, 0.9)):
        right = wrong = 0
        for t in range(40):
            rng = np.random.default_rng(t * 7 + 200)
            M = np.c_[rng.uniform(-300, 300, 200), rng.uniform(-200, 200, 200), rng.uniform(-3, 3, 200)]
            cen = M[rng.integers(200)]
            near = np.argsort(np.linalg.norm(M[:, :2] - cen[:2], axis=1))[:nover]
            Pw = np.vstack([M[near], np.c_[cen[0] + rng.uniform(-100, 100, nextra), cen[1] + rng.uniform(-70, 70, nextra),
                                           rng.uniform(-3, 3, nextra)]])
            P = Pw @ Tc[:3, :3].T + Tc[:3, 3] + rng.normal(0, 0.03, (len(Pw), 3))
            mm = match_to_map(P, _cov(len(P), 0.03), M, None, cov_M=_cov(200, 0.03))
            if mm.ok:
                # right: every pair is a true one (frame point k < nover is map target near[k]); the camera's
                # place may still be off by a millimetre when the shared targets lie close together
                if np.all(mm.pairs[:, 0] < nover) and np.all(near[mm.pairs[:, 0]] == mm.pairs[:, 1]):
                    right += 1
                else:
                    wrong += 1
            else:
                assert mm.reason in ("not_enough_evidence", "ambiguous", "no_match", "targets_in_a_line")
        assert wrong == 0, (nover, wrong)
        if need is None:
            assert right == 0
        else:
            assert right >= need * 40, (nover, right)


def test_regular_layouts_with_a_prediction_never_give_an_unflagged_wrong_pose():
    """A jittered 5 x 5 grid of 20 mm pitch with the camera stepping 12 mm (the nearest neighbour under the last
    pose is the wrong one), a step of exactly one pitch, a 90 degree roll, and an equilateral triangle turned 120
    degrees, each WITH a prediction (the last pose): a pose more than 0.1 mm or 0.01 degree wrong is never given
    unless the answer says the prediction chose among poses that fit as well (``ambiguous_resolved``). The 12 mm
    steps were tracked right before x23g; since x23g the grid (exact, turned, the 'jitter' is its turn) is a layout that
    repeats, and its frames after the first are refused ("ambiguous": the prediction alone chose them): the whole grid is in
    view there, but what certified them ("most pairs wins") is the rule that gave poses a pitch off when the pattern
    runs past the map's edge (x23g, ``dot_targets`` docstring 2)."""
    def run(Cg, Ng, poses, params=None):
        rng = np.random.default_rng(0)
        tr = DotTracker(K, B, params)
        out = []
        for k, T in enumerate(poses):
            dl, dr, _, _ = ind_detect(Cg, Ng, 6.0, T, rng, SIG)
            r = tr.track_detections(dl, dr, float(k))
            if r.ok and k:
                d = pose_delta(r.T_wc, invert_se3(poses[0]) @ T)
                bad = np.linalg.norm(d[3:]) > 0.1 or np.degrees(np.linalg.norm(d[:3])) > 0.01
                assert not bad or r.info["ambiguous_resolved"], (k, d)
            out.append(r)
        return out

    R0 = np.array([[math.cos(0.037), -math.sin(0.037), 0], [math.sin(0.037), math.cos(0.037), 0], [0, 0, 1.0]])
    g = np.array([R0 @ [x, y, 0.0] for x in range(-40, 41, 20) for y in range(-40, 41, 20)])
    Ng = np.tile([0.0, 0.0, 1.0], (len(g), 1))
    rs = run(g, Ng, [look_at([12.0 * k, 0.0, 250.0], [12.0 * k, 0.0, 0.0]) for k in range(5)])
    # x23g: was all(r.ok). The grid, fully in view, is a pattern with no target off it: what it gives now, pinned
    assert rs[0].ok and [r.info.get("reason") for r in rs[1:]] == ["ambiguous"] * 4, [r.info for r in rs]
    run(g, Ng, [look_at([20.0 * k, 0.0, 250.0], [20.0 * k, 0.0, 0.0]) for k in range(3)])
    T1 = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])
    T2 = T1.copy()
    T2[:3, :3] = T1[:3, :3] @ np.array([[0, -1.0, 0], [1.0, 0, 0], [0, 0, 1.0]])
    run(g, Ng, [T1, T2])
    tri = np.array([[0.3, 40, 0], [34.64, -20.2, 0], [-34.64, -20, 0.0]])
    c, s = math.cos(2 * math.pi / 3), math.sin(2 * math.pi / 3)
    T3 = T1.copy()
    T3[:3, :3] = T1[:3, :3] @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])
    run(tri, np.tile([0.0, 0.0, 1.0], (3, 1)), [T1, T3], DotParams(min_init_targets=3))


def _exact_grid(scatter=0.0, seed=0, pitch=50.0, hx=400.0, hy=300.0):
    gx, gy = np.meshgrid(np.arange(-hx, hx + 1.0, pitch), np.arange(-hy, hy + 1.0, pitch))
    xy = np.c_[gx.ravel(), gy.ravel()]
    if scatter > 0:
        xy = xy + np.random.default_rng(100 + seed).normal(0.0, scatter, xy.shape)
    C = np.c_[xy, np.zeros(len(xy))]
    return C, np.tile([0.0, 0.0, 1.0], (len(C), 1))


@pytest.mark.parametrize("scatter", [0.0, 0.05])
@pytest.mark.parametrize("seed", [0, 1])
def test_a_view_past_the_mapped_part_of_an_exact_grid_is_not_laid_back_onto_it(scatter, seed):
    """The cause of x23g. The map holds the targets of an exact 50 mm grid that the sweep's first frame saw (50); frames
    170 to 290 mm on look past the map's edge. Laid back by a pitch or two, such a view covers more map targets than
    where it is (44 to 49 pairs), and before x23g that placing was taken as unique: a rival had to hold as many pairs,
    and the evidence (made for targets placed at random) said 1e-170 (frames 17, 20, 21, 23, 25, 26 and 29, with no
    prediction, the last frame's pose or one five frames old). Now a pose more than 0.1 mm or 0.02 degree off is never
    given unless it says the prediction chose it (which the tracker refuses); measured: none given at all."""
    rng = np.random.default_rng(seed)
    C, N = _exact_grid(scatter, seed)
    poses = sweep(30, -150.0, 150.0)
    _, _, il, ir = simulate_detections(C, N, 6.0, poses[0], K, B, sigma_px=0.0)
    M = C[np.intersect1d(il, ir)]
    for k in (17, 20, 21, 23, 25, 26, 29):
        st, _, _ = _frame_points(C, N, poses[k], rng)
        cov_M = np.repeat(np.median(st.cov, axis=0)[None], len(M), axis=0)
        for T_pred in (None, poses[k - 1], poses[k - 5]):
            mm = match_to_map(st.X, st.cov, M, T_pred, cov_M=cov_M, K=K, baseline_mm=B, image_size=(1280, 800))
            if mm.ok:
                d = pose_delta(mm.T_wc, poses[k])
                bad = np.linalg.norm(d[3:]) > 0.1 or np.degrees(np.linalg.norm(d[:3])) > 0.02
                assert not bad or mm.resolved_by_prediction, (scatter, seed, k, T_pred is None, d)

def test_the_tracker_never_carries_an_exact_grid_into_another_world():
    """The tracker over the sweep of an exact 50 mm grid, five frames in the middle without targets (the prediction after
    them several frames old): every pose it accepts is within 0.1 mm and 0.02 degree of the truth in the world of its
    first frame, and a frame it refuses adds no target to the map and moves the prediction on neither way (``_T_last``,
    ``_T_prev``). Nothing off the pattern is in view, so every frame after the first is refused by the repeat rule."""
    rng = np.random.default_rng(3)
    C, N = _exact_grid()
    poses = sweep(30, -150.0, 150.0)
    tr = DotTracker(K, B, image_size=(1280, 800))
    k0, why = None, []
    for k, T in enumerate(poses):
        dl, dr, _, _ = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
        if 10 <= k < 15:
            dl, dr = TargetDetections.empty(), TargetDetections.empty()
        n_map, T_last = len(tr.map), tr._T_last.copy()
        T_prev = None if tr._T_prev is None else tr._T_prev.copy()
        r = tr.track_detections(dl, dr, k / 30.0)
        if r.ok:
            k0 = k if k0 is None else k0
            d = pose_delta(r.T_wc, invert_se3(poses[k0]) @ T)
            assert np.linalg.norm(d[3:]) < 0.1 and np.degrees(np.linalg.norm(d[:3])) < 0.02, (k, d)
        else:
            why.append(r.info["reason"])
            assert len(tr.map) == n_map and np.array_equal(tr._T_last, T_last), k
            assert (T_prev is None and tr._T_prev is None) or np.array_equal(tr._T_prev, T_prev), k
    assert k0 == 0 and len(why) == 29 and why.count("no_targets") == 5, why
    assert set(why) <= {"repeating_layout", "ambiguous", "no_targets"} and why.count("repeating_layout") >= 10, why


def test_a_pose_only_the_prediction_chose_moves_nothing_on():
    """An equilateral triangle of targets (no pattern to find: three targets) seen again from where the map began: its
    three placings turned by 120 degrees fit as well and only the prediction tells them apart. The tracker refuses the
    frame ("ambiguous", ``ambiguous_resolved`` in its info): no target enters the map and neither ``_T_last`` nor
    ``_T_prev`` moves (before x23g the frame was taken, grew the map and moved the prediction on). With
    ``prediction_breaks_ties`` on, as before x23g, it is taken."""
    tri = np.array([[0.3, 40, 0], [34.64, -20.2, 0], [-34.64, -20, 0.0]])
    Nt = np.tile([0.0, 0.0, 1.0], (3, 1))
    T1 = look_at([0.0, 0.0, 250.0], [0.0, 0.0, 0.0])
    for breaks, want_ok in ((False, False), (True, True)):
        rng = np.random.default_rng(1)
        tr = DotTracker(K, B, DotParams(min_init_targets=3, prediction_breaks_ties=breaks))
        dl, dr, _, _ = ind_detect(tri, Nt, 6.0, T1, rng, SIG)
        assert tr.track_detections(dl, dr, 0.0).ok
        for k in (1, 2):
            T = look_at([0.5 * k, 0.3 * k, 250.0], [0.5 * k, 0.3 * k, 0.0])
            dl, dr, _, _ = ind_detect(tri, Nt, 6.0, T, rng, SIG)
            n_map, T_last = len(tr.map), tr._T_last.copy()
            T_prev = None if tr._T_prev is None else tr._T_prev.copy()
            r = tr.track_detections(dl, dr, float(k))
            assert r.info["ambiguous_resolved"] and r.ok == want_ok, (breaks, k, r.info)
            if not want_ok:
                assert r.info["reason"] == "ambiguous" and len(tr.map) == n_map
                assert np.array_equal(tr._T_last, T_last)
                assert (T_prev is None and tr._T_prev is None) or np.array_equal(tr._T_prev, T_prev)


def test_a_search_has_a_bound_on_its_work():
    """An exact 20 mm grid, the map what the sweep's first frame saw (201 targets), frame 25 searched without a
    prediction: with ``max_search_hypotheses`` 50 the search stops at 50 placings tested and gives no pose
    ("search_limit"), never a pose."""
    C, N = _exact_grid(pitch=20.0, hx=200.0, hy=140.0)
    poses = sweep(30, -150.0, 150.0)
    _, _, il, ir = simulate_detections(C, N, 6.0, poses[0], K, B, sigma_px=0.0)
    M = C[np.intersect1d(il, ir)]
    st, _, _ = _frame_points(C, N, poses[25], np.random.default_rng(0))
    kw = dict(cov_M=np.repeat(np.median(st.cov, 0)[None], len(M), 0), K=K, baseline_mm=B, image_size=(1280, 800))
    mm = match_to_map(st.X, st.cov, M, None, DotParams(max_search_hypotheses=50), **kw)
    assert not mm.ok and mm.reason == "search_limit" and mm.n_hypotheses == 50, (mm.reason, mm.n_hypotheses)
    # with a prediction too: a search cut short never lets the predicted placing stand
    mm = match_to_map(st.X, st.cov, M, poses[24], DotParams(max_search_hypotheses=50), **kw)
    assert not mm.ok and mm.reason == "search_limit", mm.reason


def test_a_placing_the_targets_off_the_pattern_place_elsewhere_is_refused(monkeypatch):
    """When the match on the targets off the pattern alone gives another pose than the whole frame's placing (1 mm
    apart), the placing is refused ("repeating_layout", ``cert_reason`` "disagrees"): it leans on the pattern and what
    the pattern cannot imitate says it is elsewhere."""
    from ohs.track import dot_targets as dtm

    C, N = _exact_grid(hx=150.0, hy=100.0)
    off = np.array([[17.0, 21.0, 0.0], [-88.0, 63.0, 0.0], [113.0, -59.0, 0.0], [-61.0, -86.0, 0.0]])
    Cx = np.vstack([C, off])
    Nx = np.tile([0.0, 0.0, 1.0], (len(Cx), 1))
    T = look_at([0.0, -20.0, 250.0], [0.0, 0.0, 0.0], up=(0.35, 1.0, 0.0))  # turned: rows off the epipolar lines
    st, _, _ = _frame_points(Cx, Nx, T, np.random.default_rng(2))
    real, calls = dtm._match, []

    def shifted(*a, **k):
        r = real(*a, **k)
        calls.append(r)
        if len(calls) == 2 and r.ok:  # the match on the targets off the pattern
            r.T_wc = r.T_wc @ make_se3(np.eye(3), [1.0, 0.0, 0.0])
        return r

    monkeypatch.setattr(dtm, "_match", shifted)
    full = real(st.X, st.cov, Cx, T, DotParams(), None, 0, None, K, B, (1280, 800))
    assert full.ok and dtm.find_pattern(Cx).on[full.pairs[:, 1]].sum() >= 3, full.reason
    mm = match_to_map(st.X, st.cov, Cx, T, K=K, baseline_mm=B, image_size=(1280, 800))
    assert not full.resolved_by_prediction and len(calls) == 2 and calls[1].ok and not mm.ok and mm.cert_reason == "disagrees", (mm.reason, mm.cert_reason)



def test_find_pattern():
    """``find_pattern``: an exact grid, one 0.05 or 0.1 mm off, a ring, a random patch printed twice 400 mm apart have
    repeats and every target on them; on a grid with targets stuck 15 mm or more off its nodes those are off it and
    the nodes beside them on it; targets stuck by hand (dart-thrown 50 to 100 mm apart; a grid with 0.3 or 1 mm of
    scatter) have no repeat."""
    from ohs.track.dot_targets import find_pattern

    for s in (0.0, 0.05, 0.1):
        C, _ = _exact_grid(s)
        pat = find_pattern(C)
        assert pat.repeats and pat.on.all(), (s, len(pat.repeats), pat.on.mean())
        assert max(pat.rms) < {0.0: 0.05, 0.05: 0.15, 0.1: 0.3}[s], (s, pat.rms)  # each repeat fitted to all it carries
        # (measured 0.10 to 0.11 mm at 0.05 mm of scatter; one triangle's motion gave up to 0.23)
    th = np.arange(12) * 2 * np.pi / 12
    ring = np.c_[150 * np.cos(th), 150 * np.sin(th), np.zeros(12)]
    assert find_pattern(ring).on.all()
    patch, _ = table(5, half=(150.0, 120.0))
    assert find_pattern(np.vstack([patch, patch + [400.0, 0.0, 0.0]])).on.all()
    C, _ = _exact_grid()
    off = np.array([[17.0, 21.0, 0.0], [-128.0, 72.0, 0.0], [233.0, -109.0, 0.0], [-311.0, -186.0, 0.0]])
    pat = find_pattern(np.vstack([C, off]))
    assert pat.on[:len(C)].all() and not pat.on[len(C):].any(), pat.on[len(C):]
    for s in (3, 4, 5):
        Ct, _ = table(s)
        assert not find_pattern(Ct).repeats, s
    for s in (0.3, 1.0):
        C, _ = _exact_grid(s)
        assert not find_pattern(C).repeats, s


def test_targets_off_an_exact_grid_settle_a_frame_and_too_few_do_not():
    """An exact 50 mm grid (7 x 5) with targets stuck by hand 15 mm or more off its nodes, the whole map known: a frame whose
    view holds four of them is placed right, the placing certified by them alone (``certified_by``); one whose view
    holds one of them gets no pose ("repeating_layout"). With the last pose as the prediction (where it alone chooses,
    the answer says so and the tracker refuses it); without one, the search
    over the whole known grid is refused for want of evidence or placed right, never wrong."""
    C, N = _exact_grid(hx=150.0, hy=100.0)  # the whole sheet in view
    T = look_at([0.0, -20.0, 250.0], [0.0, 0.0, 0.0], up=(0.35, 1.0, 0.0))  # turned: rows off the epipolar lines
    for xs, want in (([[17.0, 21.0], [-88.0, 63.0], [113.0, -59.0], [-61.0, -86.0]], True), ([[17.0, 21.0]], False)):
        Cx = np.vstack([C, np.c_[np.array(xs), np.zeros(len(xs))]])
        Nx = np.tile([0.0, 0.0, 1.0], (len(Cx), 1))
        st, _, _ = _frame_points(Cx, Nx, T, np.random.default_rng(2))
        for T_pred in (None, T):
            mm = match_to_map(st.X, st.cov, Cx, T_pred, cov_M=np.repeat(np.median(st.cov, 0)[None], len(Cx), 0), K=K,
                              baseline_mm=B, image_size=(1280, 800))
            if T_pred is None:
                assert not mm.ok or np.linalg.norm(pose_delta(mm.T_wc, T)[3:]) < 0.2, (len(xs), mm.reason)
                continue
            if mm.ok and mm.resolved_by_prediction:
                continue  # the prediction alone chose (the whole grid known, a shift fits as well): the tracker refuses
            assert mm.ok == want, (len(xs), mm.reason, mm.cert_reason)
            if want:
                d = pose_delta(mm.T_wc, T)
                assert np.linalg.norm(d[3:]) < 0.2 and (mm.n_pattern < 3 or mm.certified_by >= 4), (d, mm.certified_by)
            else:
                assert mm.reason in ("repeating_layout", "not_enough_targets"), mm.reason  # (the predicted fit kept
                # too few of the frame's points on a grid known everywhere: refused either way)


def test_a_ring_sliding_off_its_map_is_never_placed_wrong():
    """The review's match-level case: three exact rings of 12 targets (150 mm radius, 300 mm apart), the map the 12
    targets the first frame saw, frames sliding off it in 8 mm steps, matched without a prediction, with the last
    frame's pose and with one five frames old. Before the repeat rule frame 19 was placed 587 mm off on 4 pairs and frame
    28 491 mm off on 7, by the search, with no rival. Now no frame is placed more than 0.3 mm or 0.05 degree off unless
    it says the prediction chose it (which the tracker refuses)."""
    th = np.arange(12) * 2 * np.pi / 12
    C = np.vstack([np.c_[150 * np.cos(th) + x0, 150 * np.sin(th), np.zeros(12)] for x0 in (-300.0, 0.0, 300.0)])
    N = np.tile([0.0, 0.0, 1.0], (len(C), 1))
    poses = sweep(76, -150.0, 450.0)
    _, _, il, ir = simulate_detections(C, N, 6.0, poses[0], K, B, sigma_px=0.0)
    M = C[np.intersect1d(il, ir)]
    rng = np.random.default_rng(0)
    for k in range(1, 76):
        st, _, _ = _frame_points(C, N, poses[k], rng)
        if len(st) < 4:
            continue
        for T_pred in (None, poses[k - 1], poses[max(k - 5, 0)]):
            mm = match_to_map(st.X, st.cov, M, T_pred, cov_M=np.repeat(np.median(st.cov, 0)[None], len(M), 0), K=K,
                              baseline_mm=B, image_size=(1280, 800))
            if mm.ok and not mm.resolved_by_prediction:
                d = pose_delta(mm.T_wc, poses[k])
                assert np.linalg.norm(d[3:]) < 0.3 and np.degrees(np.linalg.norm(d[:3])) < 0.05, (k, d, len(mm.pairs))

def test_degenerate_inputs_are_flagged_not_propagated():
    """A detection claiming a sigma of 0 gives a finite pose and covariance; a target seen in one eye of one frame
    in the joint solve is flagged weak (its covariance is not to be used), the others are not."""
    rng = np.random.default_rng(23)
    C, N = table(9, half=(200.0, 150.0), spacing=45.0)
    T = look_at([0.0, -100.0, 225.0], [0.0, 0.0, 0.0])
    dl, dr, il, ir = simulate_detections(C, N, 6.0, T, K, B, sigma_px=SIG, rng=rng)
    tid = np.concatenate([il, ir])
    eye = np.r_[np.zeros(len(il), int), np.ones(len(ir), int)]
    fit = refine_pose(T @ make_se3(np.eye(3), [0.3, 0.0, 0.0]), C[tid], np.vstack([dl.uv, dr.uv]), np.zeros(len(tid)),
                      eye, tid, K, B, None, None, N[tid], np.full(len(tid), 3.0))
    assert np.isfinite(fit.T_wc).all() and np.isfinite(fit.cov).all()
    st = triangulate_dots(TargetDetections(dl.uv, dl.axes, dl.angle, np.zeros(len(dl)), dl.peak, dl.saturated),
                          TargetDetections(dr.uv, dr.axes, dr.angle, np.zeros(len(dr)), dr.peak, dr.saturated), K, B)
    assert np.isfinite(st.cov).all() and len(st) > 5
    poses = sweep(6)
    W = invert_se3(poses[0])
    Cw = (C - poses[0][:3, 3]) @ poses[0][:3, :3]
    of, ot, oe, ouv, osg = [], [], [], [], []
    for k, Tk in enumerate(poses):
        a, b, ia, ib = simulate_detections(C, N, 6.0, Tk, K, B, sigma_px=SIG, rng=rng)
        for e, (d, ii) in enumerate(((a, ia), (b, ib))):
            of += [k] * len(ii)
            ot += list(ii)
            oe += [e] * len(ii)
            ouv.append(d.uv)
            osg += list(d.sigma_px)
    ot = np.array(ot)
    seen = np.flatnonzero(np.bincount(ot, minlength=len(C)) >= 4)
    keep = np.isin(ot, seen)
    lone = len(C)  # one more target, seen once by the left eye of frame 2
    Pl = (np.array([[5.0, 5.0, 0.0]]) - poses[2][:3, 3]) @ poses[2][:3, :3]
    uvl = np.c_[K[0, 0] * Pl[:, 0] / Pl[:, 2] + K[0, 2], K[1, 1] * Pl[:, 1] / Pl[:, 2] + K[1, 2]]
    remap = -np.ones(len(C) + 1, int)
    remap[seen] = np.arange(len(seen))
    remap[lone] = len(seen)
    of2 = np.r_[np.array(of)[keep], 2]
    ot2 = remap[np.r_[ot[keep], lone]]
    oe2 = np.r_[np.array(oe)[keep], 0]
    ouv2 = np.vstack([np.vstack(ouv)[keep], uvl])
    osg2 = np.r_[np.array(osg)[keep], SIG]
    X0 = np.vstack([Cw[seen], [[5.0, 5.0, 0.0]]])
    X0[-1] = (np.array([5.0, 5.0, 0.0]) - poses[0][:3, 3]) @ poses[0][:3, :3] + [0.5, 0.0, 0.0]
    Nw = np.vstack([N[seen], [[0, 0, 1.0]]]) @ poses[0][:3, :3]
    res = bundle_adjust(np.array([W @ T_ for T_ in poses]), X0, of2, ot2, oe2, ouv2, osg2, K, B, Nw,
                        np.full(len(X0), 3.0))
    assert res.weak[-1] and not res.weak[:-1].any() and res.warnings


# --------------------------------------------------------------------------- 6. the tracker's answers
def test_the_trackers_public_answers():
    rng = np.random.default_rng(15)
    C, N = table(3)
    poses = sweep(6)
    tr = DotTracker(K, B)
    empty = TargetDetections.empty()
    r = tr.track_detections(empty, empty, 0.0)
    assert not r.ok and r.info["reason"] == "no_targets" and r.info["n_targets"] == 0
    for k, T in enumerate(poses):
        r = tr.track_detections(*simulate_detections(C, N, 6.0, T, K, B, rng=rng)[:2], float(k + 1))
        assert r.ok
        for key in ("T_wc",):
            assert getattr(r, key).shape == (4, 4)
        for key in ("n_left", "n_right", "n_stereo", "n_targets", "method", "map_size", "keyframe"):
            assert key in r.info
    # lost: a frame that sees none of the map's targets fails with a reason, the last pose is kept
    far = look_at([3000.0, 3000.0, 250.0], [3000.0, 3000.0, 0.0])
    dl, dr, _, _ = simulate_detections(C + [3000.0, 3000.0, 0.0], N, 6.0, far, K, B, rng=rng)
    dl2, dr2, _, _ = simulate_detections(np.r_[C[:3] + [3000.0, 3000.0, 0.0]], N[:3], 6.0, far, K, B, rng=rng)
    r = tr.track_detections(dl2, dr2, 99.0)
    assert not r.ok and r.info["reason"] in ("no_match", "targets_in_a_line", "not_enough_targets")
    assert np.allclose(r.T_wc, tr.trajectory[-2][1])
    assert len(tr.trajectory) == 8
    tr.reset()
    assert not tr.initialized and tr.map == {}
    assert len(dl) and len(dr)


def test_the_search_in_windows_finds_what_the_whole_image_finds():
    """Discs drawn on a grey image (16x supersampled, blurred): the detector run only in windows round predicted
    places gives the same centres as on the whole image for the targets inside the windows, and nothing else."""
    import cv2

    from ohs.vision.targets import detect_targets

    rng = np.random.default_rng(16)
    ss = 8
    h, w = 400, 640
    big = np.full((h * ss, w * ss), 60.0, np.float32)
    centres = np.array([[100.3, 90.7], [300.6, 120.2], [520.1, 300.9], [210.4, 320.5], [430.8, 60.4]])
    for u, v in centres:
        c = (int((u + 0.5) * ss), int((v + 0.5) * ss))
        cv2.circle(big, c, int(14 * ss), 8.0, -1)
        cv2.circle(big, c, int(8 * ss), 240.0, -1)
    img = cv2.resize(big, (w, h), interpolation=cv2.INTER_AREA)
    img = cv2.GaussianBlur(img, (0, 0), 0.6) + rng.normal(0, 2.0, (h, w)).astype(np.float32)
    img = np.clip(np.rint(img), 0, 255).astype(np.uint8)
    full = detect_targets(img)
    assert len(full) == 5
    pred = centres[[0, 2, 3]] + rng.normal(0, 3.0, (3, 2))
    near = detect_near(img, pred, 35.0)
    assert len(near) == 3
    D = np.linalg.norm(near.uv[:, None] - full.uv[None], axis=2)
    assert np.max(D.min(axis=1)) < 1e-6
    assert len(detect_near(img, np.zeros((0, 2)), 30.0)) == 0


# --------------------------------------------------------------------------- rendered, with the real detector
@pytest.mark.slow
def test_rendered_frames_with_the_real_detector(tmp_path):
    """Two laser frames of the sphere on the plane with targets (640 x 400, ideal cameras): the real detector, the
    tracker's map from the first and the second's pose against the truth (within 0.15 mm and 0.05 degrees);
    the search in windows round the predicted places finds the same centres as the whole image."""
    from ohs.sim.nominal import nominal_calibration
    from ohs.sim.render import Renderer, RenderParams
    from ohs.sim.targets import sphere_on_plane_targets
    from ohs.vision.targets import TargetParams, detect_targets

    size = (640, 400)
    calib = nominal_calibration(size)
    st = calib.stereo
    Kr = st.K_rect
    sc = sphere_on_plane_targets(seed=0)
    T0 = look_at([-30.0, -120.0, 210.0], [-20.0, -10.0, 0.0])
    T1 = T0 @ make_se3(so3_exp([0.01, 0.02, 0.005]), [8.0, -4.0, 3.0])
    tp = TargetParams(min_diameter_px=4.0)
    # a laser frame: the projector off, the lasers and the ring on (ENGINE_PLAN X23, "The light")
    with Renderer(calib, None, sc, RenderParams(seed=3, dots_on=False)) as r:
        frames = [r.render(T, rectified=True)[:2] for T in (T0, T1)]
    tr = DotTracker(Kr, st.baseline, target_params=tp)
    res0 = tr.track(*frames[0], 0.0)
    assert res0.ok and res0.info["n_targets"] >= 6, res0.info
    res1 = tr.track(*frames[1], 0.1)
    assert res1.ok, res1.info
    d = pose_delta(res1.T_wc, invert_se3(T0) @ T1)
    assert np.linalg.norm(d[3:]) < 0.15 and np.degrees(np.linalg.norm(d[:3])) < 0.05, d
    full = detect_targets(frames[1][0], tp)
    T_cw = invert_se3(res1.T_wc)
    X = np.array(list(tr.map.values()))
    Pc = X @ T_cw[:3, :3].T + T_cw[:3, 3]
    pred = np.c_[Kr[0, 0] * Pc[:, 0] / Pc[:, 2] + Kr[0, 2], Kr[1, 1] * Pc[:, 1] / Pc[:, 2] + Kr[1, 2]]
    near = detect_near(frames[1][0], pred, 20.0, tp)
    D = np.linalg.norm(near.uv[:, None] - full.uv[None], axis=2)
    j = np.argmin(D, axis=1)
    assert len(near) >= res1.info["n_targets"] - 2
    assert np.max(D[np.arange(len(near)), j]) < 1e-6
