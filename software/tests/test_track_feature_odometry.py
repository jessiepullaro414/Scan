"""Feature odometry (ohs.track.feature_odometry): a synthetic textured stereo scene seen along a known path.

The scene is a textured floor 300 mm in front of the first camera with a textured box top 50 mm above it, rendered
into a rectified stereo pair (320 x 200, the real camera's focal length scaled, 59.8 mm baseline) along a closed
loop. The camera moves about 4 mm and turns about 0.2 deg a frame (the hand-held scans move 1 to 5 mm a frame at
60 frames a second). The gyro increments are the true ones.
"""
from __future__ import annotations

import cv2
import numpy as np
import pytest

from ohs import geometry as G
from ohs.track.feature_odometry import FeatureOdometry, OdometryParams

W, H = 320, 200
FX = 1095.0 * W / 1280.0
K = np.array([[FX, 0.0, W / 2.0], [0.0, FX, H / 2.0], [0.0, 0.0, 1.0]])
BASELINE = 59.8
FPS = 30.0
N = 60
FLOOR_Z, BOX_Z = 300.0, 250.0
BOX = (-40.0, 60.0, -30.0, 40.0)  # x0, x1, y0, y1 of the box top (world mm)

# error bounds against the true path (measured 2026-12-14 with the defaults, worst frame of each test: 0.35 mm and
# 0.05 deg, median 0.1 mm; about 3x margin)
MAX_MM, MAX_DEG = 1.0, 0.15


def camera(w: int, h: int) -> np.ndarray:
    f = 1095.0 * w / 1280.0
    return np.array([[f, 0.0, w / 2.0], [0.0, f, h / 2.0], [0.0, 0.0, 1.0]])


def _texture(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    # blobs of about 2 to 4 px in the picture, 40 to 160 DN (the odometry's bright-ridge mask leaves ~80 % of it)
    t = cv2.GaussianBlur(rng.random((1024, 1024)).astype(np.float32), (0, 0), 4.0)
    t = (t - t.min()) / (t.max() - t.min())
    return (40.0 + 120.0 * t).astype(np.float32)


TEX = _texture(1)
TEX_OTHER = _texture(2)


def path(n: int = N) -> list[np.ndarray]:
    """A closed loop starting at the identity: 80 mm wide, 50 mm high, a few degrees of turn."""
    out = []
    for k in range(n):
        a = 2.0 * np.pi * k / n
        t = np.array([40.0 * np.sin(a), 25.0 * (1.0 - np.cos(a)), 10.0 * np.sin(2.0 * a)])
        w = np.array([0.06 * np.sin(a), 0.05 * np.sin(2.0 * a), 0.04 * (1.0 - np.cos(a))])
        out.append(G.make_se3(G.so3_exp(w), t))
    return out


def render(T_wc: np.ndarray, right: bool = False, tex: np.ndarray = TEX, size: tuple[int, int] = (W, H)) -> np.ndarray:
    w, h = size
    k = camera(w, h)
    T = T_wc @ G.make_se3(t=(BASELINE, 0.0, 0.0)) if right else T_wc
    v, u = np.mgrid[0:h, 0:w].astype(np.float64)
    rays = np.stack([(u - k[0, 2]) / k[0, 0], (v - k[1, 2]) / k[1, 1], np.ones_like(u)], axis=-1)
    d = rays @ T[:3, :3].T
    c = T[:3, 3]
    tf = (FLOOR_Z - c[2]) / d[..., 2]
    tb = (BOX_Z - c[2]) / d[..., 2]
    pb = c + tb[..., None] * d
    inside = (pb[..., 0] > BOX[0]) & (pb[..., 0] < BOX[1]) & (pb[..., 1] > BOX[2]) & (pb[..., 1] < BOX[3]) & (tb > 0)
    p = np.where(inside[..., None], pb, c + tf[..., None] * d)
    off = np.where(inside, 300.0, 0.0)
    mx = (2.0 * p[..., 0] + 512.0 + off).astype(np.float32)
    my = (2.0 * p[..., 1] + 512.0 + off).astype(np.float32)
    img = cv2.remap(tex, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    return np.clip(img, 0, 255).astype(np.uint8)


def gyro(poses: list[np.ndarray], k: int) -> np.ndarray | None:
    """The rotation since the previous frame, ``v_prev = R @ v_cur`` (MarkerlessTracker's ``R_prior``)."""
    return None if k == 0 else poses[k - 1][:3, :3].T @ poses[k][:3, :3]


def draw_lasers(img: np.ndarray, right: bool) -> np.ndarray:
    """Two vertical and one horizontal bright line fixed to the camera (in the right picture moved by a disparity)."""
    out = img.copy()
    dx = -55 if right else 0
    for u in (110, 210):
        cv2.line(out, (u + dx, 0), (u + dx + 6, H - 1), 250, 2)
    cv2.line(out, (0, 120), (W - 1, 112), 250, 2)
    return out


LASER_LEFT = np.zeros((H, W), np.uint8)
for _u in (110, 210):
    cv2.line(LASER_LEFT, (_u, 0), (_u + 6, H - 1), 255, 2)
cv2.line(LASER_LEFT, (0, 120), (W - 1, 112), 255, 2)


@pytest.fixture(scope="module")
def scene():
    poses = path()
    return poses, [render(T) for T in poses], [render(T, right=True) for T in poses]


def run(scene, *, with_gyro=True, lasers=False, blank=(), other=(), params=None, start=None, gyro_fn=None,
        frames=None):
    """``gyro_fn(k)`` replaces the true gyro; ``frames[k] = (L, R)`` replaces a frame's pictures."""
    poses, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H), params)
    if start is not None:
        fo.start(start)
    out = []
    for k in range(N):
        L, R = lefts[k], rights[k]
        if frames is not None and k in frames:
            L, R = frames[k]
        elif k in blank:
            L = np.full_like(L, 40)
            R = np.full_like(R, 40)
        elif k in other:
            L, R = render(poses[k], tex=TEX_OTHER), render(poses[k], right=True, tex=TEX_OTHER)
        if lasers:
            L, R = draw_lasers(L, False), draw_lasers(R, True)
        g = gyro_fn(k) if gyro_fn is not None else (gyro(poses, k) if with_gyro else None)
        out.append(fo.process(L, R, t=k / FPS, R_gyro=g))
    return fo, out


def errors(results, poses, ref=np.eye(4)):
    e = []
    for r, T in zip(results, poses):
        if r.ok:
            e.append(G.pose_error(ref @ T, r.T_wc))
    return np.array(e).reshape(-1, 2)


def test_follows_the_path_with_gyro(scene):
    poses = scene[0]
    _, res = run(scene)
    assert all(r.ok for r in res)
    assert res[0].status == "first_frame"
    e = errors(res, poses)
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)
    assert min(r.n_inliers for r in res[1:]) >= 30
    assert all(0.0 < r.quality <= 1.0 for r in res[1:])
    assert res[0].quality == 0.0  # the first frame is the given pose: nothing proven
    assert all(abs(r.info["gyro_dev_deg"]) < 0.5 for r in res[1:])


def test_follows_the_path_without_gyro(scene):
    poses = scene[0]
    _, res = run(scene, with_gyro=False)
    assert all(r.ok for r in res)
    e = errors(res, poses)
    assert e[:, 0].max() < 2 * MAX_DEG and e[:, 1].max() < 2 * MAX_MM, e.max(axis=0)


def test_no_feature_on_laser_light(scene):
    """Bright lines that move with the camera: no tracked feature has them in its tracking window (the odometry's
    own ridge mask; no laser mask is passed), and the pose is as good as without them."""
    poses, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H))
    r_win = fo._px["klt_win"] // 2  # half the KLT window
    near = cv2.dilate(LASER_LEFT, np.ones((2 * r_win + 1, 2 * r_win + 1), np.uint8)) > 0
    res = []
    for k in range(N):
        r = fo.process(draw_lasers(lefts[k], False), draw_lasers(rights[k], True), t=k / FPS, R_gyro=gyro(poses, k))
        res.append(r)
        uv = np.round(fo.track_uv).astype(int)
        assert len(uv) > 0
        assert not near[uv[:, 1], uv[:, 0]].any(), f"frame {k}: a feature on laser light"
    assert all(r.ok for r in res)
    e = errors(res, poses)
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_laser_mask_from_the_caller_is_kept(scene):
    poses, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H))
    wide = cv2.dilate(LASER_LEFT, np.ones((3, 3), np.uint8))
    block = np.zeros((H, W), bool)
    block[:, 140:180] = True  # a band the caller says is laser light (no line drawn there)
    for k in range(10):
        fo.process(lefts[k], rights[k], t=k / FPS, R_gyro=gyro(poses, k), laser_mask=block | (wide > 0))
        uv = np.round(fo.track_uv).astype(int)
        assert not block[uv[:, 1], uv[:, 0]].any()


def test_blank_stretch_is_lost_then_relocalised(scene):
    """Frames 30 to 37 show nothing: lost, no pose. Back at a seen place it proves its pose against a keyframe."""
    poses = scene[0]
    blank = range(30, 38)
    _, res = run(scene, blank=blank)
    for k in blank:
        assert not res[k].ok and res[k].T_wc is None and res[k].status == "lost"
    assert res[30].reason == "no_tracks" and res[30].info["failed"] == "no_tracks"
    assert all(res[k].reason == "not_relocalised" for k in range(31, 38))
    after = [k for k in range(38, N) if res[k].ok]
    assert after, "never relocalised"
    assert res[after[0]].status == "relocalised"
    assert after[0] <= 42  # measured: frame 40
    e = errors(res, poses)
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_unseen_place_stays_lost(scene):
    """After the blank stretch the camera sees another scene: no keyframe holds it, so every frame stays lost (and
    keeps no pose) until the known scene comes back."""
    poses = scene[0]
    _, res = run(scene, blank=range(30, 34), other=range(34, 44))
    for k in range(30, 44):
        assert not res[k].ok and res[k].T_wc is None, k
        assert res[k].reason == ("no_tracks" if k == 30 else "not_relocalised"), (k, res[k].reason)
    e = errors(res, poses)
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_start_at_a_given_pose(scene):
    poses = scene[0]
    S = G.make_se3(G.so3_exp([0.3, -0.2, 1.0]), [100.0, -50.0, 20.0])
    _, res = run(scene, start=S)
    assert all(r.ok for r in res)
    assert np.allclose(res[0].T_wc, S)
    e = errors(res, poses, ref=S)
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_pose_told_from_outside(scene):
    """At frame 20 the caller says where the camera is (in a world moved by S): from then on the poses, and the
    landmarks they come from, are in that world."""
    poses, lefts, rights = scene
    S = G.make_se3(G.so3_exp([0.0, 0.1, -0.2]), [-30.0, 10.0, 5.0])
    fo = FeatureOdometry(K, BASELINE, (W, H))
    res = []
    for k in range(N):
        r = fo.process(lefts[k], rights[k], t=k / FPS, R_gyro=gyro(poses, k))
        res.append(r)
        if k == 20:
            fo.set_pose(S @ poses[k])
    e = errors(res[21:], poses[21:], ref=S)
    assert all(r.ok for r in res[21:])
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_pose_told_while_lost_seeds_there(scene):
    """Lost in a scene no keyframe holds; the caller (ICP) says where the last frame was: the odometry seeds its
    landmarks there and follows from that pose."""
    poses, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H))
    for k in range(10):
        fo.process(lefts[k], rights[k], t=k / FPS, R_gyro=gyro(poses, k))
    other = [(render(T, tex=TEX_OTHER), render(T, right=True, tex=TEX_OTHER)) for T in poses]
    for k in (10, 11):
        r = fo.process(*other[k], t=k / FPS, R_gyro=gyro(poses, k))
        assert not r.ok and r.T_wc is None
    fo.set_pose(poses[11])
    for k in range(12, 20):
        r = fo.process(*other[k], t=k / FPS, R_gyro=gyro(poses, k))
        assert r.ok
        rot, tr = G.pose_error(poses[k], r.T_wc)
        assert rot < MAX_DEG and tr < MAX_MM


def test_pose_told_while_lost_drops_the_old_world(scene):
    """The caller's pose while lost defines a new world (moved by S): keyframes of the old world must not be used
    after that. Lost again, back at the place the old keyframes saw: a pose is either in the new world or none."""
    poses, lefts, rights = scene
    S = G.make_se3(G.so3_exp([0.05, -0.1, 0.3]), [40.0, -25.0, 10.0])
    fo = FeatureOdometry(K, BASELINE, (W, H))
    # where the camera is at each step (path indices): out along the path, then back to where frames 9..5 were
    seq = list(range(16)) + [15, 15, 15, 15] + [9, 8, 7, 6, 5, 5, 5]
    blank = np.full_like(lefts[0], 40)
    for k, j in enumerate(seq):
        # no gyro from the blank stretch on (an old keyframe is then followed from where it was seen)
        Rg = None if (k == 0 or k >= 16) else poses[seq[k - 1]][:3, :3].T @ poses[j][:3, :3]
        if 10 <= k < 16:
            L, R = render(poses[j], tex=TEX_OTHER), render(poses[j], right=True, tex=TEX_OTHER)
        elif 16 <= k < 20:
            L, R = blank, blank
        else:
            L, R = lefts[j], rights[j]  # from k = 20 on: the old world's place, which no new-world keyframe saw
        r = fo.process(L, R, t=k / FPS, R_gyro=Rg)
        if k < 10:
            assert r.ok
        if k in (10, 11):
            assert not r.ok
        if k == 11:
            fo.set_pose(S @ poses[j])
        if k > 11 and r.ok:
            rot, tr = G.pose_error(S @ poses[j], r.T_wc)
            assert rot < MAX_DEG and tr < MAX_MM, (k, rot, tr)


def test_nonfinite_gyro_is_ignored(scene):
    """A gyro sample with NaN or inf, or not a rotation, is treated as no gyro: every pose stays finite and right."""
    poses = scene[0]
    bad = {5: np.full((3, 3), np.nan), 6: np.where(np.eye(3) > 0, np.inf, 0.0), 7: 2.0 * np.eye(3)}
    _, res = run(scene, gyro_fn=lambda k: bad[k] if k in bad else gyro(poses, k))
    assert all(r.ok and np.isfinite(r.T_wc).all() for r in res)
    assert all(res[k].info["gyro_rejected"] for k in bad)
    e = errors(res, poses)
    assert e[:, 0].max() < 2 * MAX_DEG and e[:, 1].max() < 2 * MAX_MM, e.max(axis=0)


def test_gyro_that_disagrees_is_named(scene):
    """A gyro increment 4.5 deg off at frame 20 (the gate is 3 deg): the frame fails as gyro_disagrees (the
    PnP-versus-gyro angle in info), and no pose off by the gyro error comes out."""
    poses = scene[0]
    wrong = G.so3_exp([0.0, np.radians(4.5), 0.0])
    _, res = run(scene, gyro_fn=lambda k: gyro(poses, k) @ wrong if k == 20 else gyro(poses, k))
    assert res[20].info["failed"] == "gyro_disagrees"
    assert 3.5 < res[20].info["gyro_dev_deg"] < 5.5
    e = errors(res, poses)
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_repeated_texture_is_not_a_place(scene):
    """No gyro. After a blank stretch the left third of the picture shows the known texture as it looks from 30 mm
    to the side (a repeated copy), the rest an unknown texture: relocalising there would put the camera 30 mm off, so
    those frames must stay lost (or be right)."""
    poses = scene[0]
    shift = G.make_se3(t=(30.0, 0.0, 0.0))
    frames = {}
    for k in range(34, 44):
        a, b = render(poses[k] @ shift), render(poses[k] @ shift, right=True)
        c, d = render(poses[k], tex=TEX_OTHER), render(poses[k], right=True, tex=TEX_OTHER)
        L, R = c.copy(), d.copy()
        L[:, : W // 3], R[:, : W // 3] = a[:, : W // 3], b[:, : W // 3]
        frames[k] = (L, R)
    _, res = run(scene, with_gyro=False, blank=range(30, 34), frames=frames)
    e = errors(res, poses)
    assert e[:, 0].max() < 2 * MAX_DEG and e[:, 1].max() < 2 * MAX_MM, e.max(axis=0)


def test_gyro_gap_while_lost_keeps_the_gyro_chain(scene):
    """One frame without a gyro during a loss does not drop the gyro check of relocalisation: the result says it was
    relocalised with a gyro check (and is right)."""
    poses = scene[0]
    _, res = run(scene, blank=range(30, 38), gyro_fn=lambda k: None if k == 33 else gyro(poses, k))
    after = [k for k in range(38, N) if res[k].ok]
    assert after and res[after[0]].status == "relocalised"
    assert "gyro_deg" in res[after[0]].info["reloc"][-1]
    assert res[33].info.get("gyro_gap") == 1
    e = errors(res, poses)
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_failing_first_frame_seeds_on_the_next(scene):
    """A blank first frame: lost (no_landmarks); the next good frame becomes the first (the world is its camera)."""
    poses, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H))
    blank = np.full_like(lefts[0], 40)
    r0 = fo.process(blank, blank, t=0.0)
    assert not r0.ok and r0.reason == "no_landmarks"
    res = [fo.process(lefts[k], rights[k], t=k / FPS, R_gyro=gyro(poses, k) if k > 1 else None) for k in range(1, 20)]
    assert res[0].status == "first_frame" and np.allclose(res[0].T_wc, np.eye(4))
    assert all(r.ok for r in res)
    e = errors(res, poses[1:20], ref=G.invert_se3(poses[1]))
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_reset_forgets_the_start_pose(scene):
    poses, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H))
    fo.start(G.make_se3(t=(10.0, 0.0, 0.0)))
    fo.reset()
    r = fo.process(lefts[0], rights[0], t=0.0)
    assert np.allclose(r.T_wc, np.eye(4))


def test_bad_input_is_refused_and_leaves_the_state(scene):
    poses, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H))
    for k in range(5):
        fo.process(lefts[k], rights[k], t=k / FPS, R_gyro=gyro(poses, k))
    with pytest.raises(ValueError):
        fo.process(np.dstack([lefts[5]] * 3), np.dstack([rights[5]] * 3), t=5 / FPS)
    for k in range(5, 10):  # goes on as if the bad frame had not come
        r = fo.process(lefts[k], rights[k], t=k / FPS, R_gyro=gyro(poses, k))
        assert r.ok and r.status == "tracked"
        rot, tr = G.pose_error(poses[k], r.T_wc)
        assert rot < MAX_DEG and tr < MAX_MM


def test_degenerate_points_are_a_failure_not_an_error():
    """PnP on points that are all the same (OpenCV may raise): a normal failure (None)."""
    fo = FeatureOdometry(K, BASELINE, (W, H))
    X = np.tile([[0.0, 0.0, 300.0]], (30, 1))
    uv = np.tile([[W / 2, H / 2]], (30, 1))
    assert fo._pnp(X, uv, np.eye(4), None) is None
    X2 = np.full((30, 3), np.nan)
    assert fo._pnp(X2, uv, np.eye(4), None) is None


def test_stereo_depth_of_a_subpixel_corner(scene):
    """The depth of a corner given at a sub-pixel position: the disparity is taken at the pixel the template was
    cut at (floor at 300 mm in the first frame)."""
    _, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H))
    A, B = fo._clahe.apply(lefts[0]), fo._clahe.apply(rights[0])
    c = cv2.goodFeaturesToTrack(A, 200, 0.01, 5).reshape(-1, 2)
    c = c[(c[:, 1] > 150) & (c[:, 0] > 30) & (c[:, 0] < W - 30)]  # floor only, below the box
    Z0, ok0 = fo._stereo_depth(A, B, c)
    Z1, ok1 = fo._stereo_depth(A, B, c + np.array([0.45, 0.0]))
    m = ok0 & ok1
    assert m.sum() >= 10
    assert np.median(np.abs(Z1[m] - FLOOR_Z)) < 1.0, np.median(np.abs(Z1[m] - FLOOR_Z))


def test_stereo_depth_refuses_nan_correlation(scene, monkeypatch):
    _, lefts, rights = scene
    fo = FeatureOdometry(K, BASELINE, (W, H))
    A, B = fo._clahe.apply(lefts[0]), fo._clahe.apply(rights[0])
    c = cv2.goodFeaturesToTrack(A, 100, 0.01, 5).reshape(-1, 2)
    real = cv2.matchTemplate

    def nan_in_middle(img, tpl, method):
        r = real(img, tpl, method).copy()
        r[0, r.shape[1] // 2] = np.nan
        return r

    monkeypatch.setattr(cv2, "matchTemplate", nan_in_middle)
    _, ok = fo._stereo_depth(A, B, c)
    assert not ok.any()


def test_second_size():
    """480 x 300 (pixel settings scale with the width): the path is followed as at 320 x 200."""
    size = (480, 300)
    poses = path(30)
    fo = FeatureOdometry(camera(*size), BASELINE, size)
    res = [fo.process(render(T, size=size), render(T, right=True, size=size), t=k / FPS, R_gyro=gyro(poses, k))
           for k, T in enumerate(poses)]
    assert all(r.ok for r in res)
    e = errors(res, poses)
    assert e[:, 0].max() < MAX_DEG and e[:, 1].max() < MAX_MM, e.max(axis=0)


def test_deterministic(scene):
    _, a = run(scene, blank=range(30, 34))
    _, b = run(scene, blank=range(30, 34))
    for ra, rb in zip(a, b):
        assert ra.ok == rb.ok and ra.n_inliers == rb.n_inliers
        if ra.ok:
            assert np.array_equal(ra.T_wc, rb.T_wc)


def test_params_are_checked():
    with pytest.raises(ValueError):
        OdometryParams(rot_alpha=1.5)
    with pytest.raises(ValueError):
        FeatureOdometry(K, BASELINE, (W, H)).process(np.zeros((10, 10), np.uint8), np.zeros((10, 10), np.uint8))
