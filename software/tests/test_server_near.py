"""The distance gauge when the part is nearer than the live depth can measure (ohs.server.near).

The live depth stops at live.depth_min_mm (150 mm): a nearer surface drops out of it, and the gauge read whatever was
behind it, possibly "Good distance". Synthetic scenes with known distances on both sides of the limit: a textured card
in front of a textured wall, seen by a rectified pair like the scanner's at the live size (640 x 400, f 553 px,
baseline 60 mm).
"""
from __future__ import annotations

from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ohs.types import TrackResult

W, H, F, B = 640, 400, 553.0, 60.0
CX, CY = (W - 1) / 2.0, (H - 1) / 2.0
K = np.array([[F, 0.0, CX], [0.0, F, CY], [0.0, 0.0, 1.0]])
MM_PX = 0.5  # texture: mm per texel
_rng = np.random.default_rng(7)
TEX = cv2.GaussianBlur(_rng.uniform(0, 255, (1800, 2600)).astype(np.float32), (0, 0), 1.6)
TEX = cv2.normalize(TEX, None, 20, 235, cv2.NORM_MINMAX)


def render(surfaces: list[tuple[float, float, float, float, float]], flat: float | None = None) -> tuple:
    """Left and right rectified pictures (uint8) and the left camera's true depth (mm) of front-to-back sorted
    rectangles ``(z, x0, x1, y0, y1)`` (mm, frame of the left camera, facing it); ``flat``: every surface that grey."""
    u, v = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
    out = []
    for cam_x in (0.0, B):
        img = np.zeros((H, W), np.float32)
        zbuf = np.full((H, W), np.inf, np.float32)
        for k, (z, x0, x1, y0, y1) in enumerate(surfaces):
            X = (u - CX) * z / F + cam_x
            Y = (v - CY) * z / F
            hit = (X >= x0) & (X < x1) & (Y >= y0) & (Y < y1) & (z < zbuf)
            mx = (X + 150.0 * k) / MM_PX + TEX.shape[1] / 2  # each surface its own part of the texture
            my = Y / MM_PX + TEX.shape[0] / 2
            val = (np.full_like(mx, flat) if flat is not None
                   else cv2.remap(TEX, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT))
            img[hit] = val[hit]
            zbuf[hit] = z
        out.append((np.clip(img, 0, 255).astype(np.uint8), zbuf))
    (left, zl), (right, _) = out
    return left, right, np.where(np.isfinite(zl), zl, 0.0).astype(np.float32)


def live_depth(true_depth: np.ndarray, near: float = 150.0, far: float = 450.0) -> np.ndarray:
    """What the live depth keeps: the true depth inside [near, far], else 0 (invalid)."""
    return np.where((true_depth >= near) & (true_depth <= far), true_depth, 0.0).astype(np.float32)


def wall(z: float = 250.0) -> tuple:
    return (z, -1e4, 1e4, -1e4, 1e4)


def card(z: float, half_w: float = 60.0, half_h: float = 45.0, x_mid: float = 30.0) -> tuple:
    """A card in front of the scanner, centred between the cameras (x 30 mm) unless told otherwise."""
    return (z, x_mid - half_w, x_mid + half_w, -half_h, half_h)


# ------------------------------------------------------------------ guards: the gauge's number in a live scan
def _session(tmp_path):
    from ohs.app.config import Config
    from ohs.server.session import ScanSession
    from ohs.sim.nominal import nominal_calibration

    class Hub:
        def publish_json(self, msg):
            pass

        def publish_binary(self, *a):
            pass

        def preview_hz(self):
            return 0.0

    return ScanSession(calib=nominal_calibration((W, H)), mode="markerless", rec_dir=tmp_path / "rec", project_id="p",
                       scan_id="s", cfg=Config(), hub=Hub(), use_imu=False, use_lasers=False)


def _scanned(s, left, right, depth, t):
    """One processed scan frame through the session (tracking lost: no fusion, as in the owner's scan at 65 s)."""
    pipe = SimpleNamespace(K=K, baseline=B, gpu_fallbacks={})
    res = SimpleNamespace(track=TrackResult(np.eye(4), False, {"reason": "few_inliers"}), depth=depth, t=t,
                          laser_points={}, timings_ms={"total": 10.0}, left_r=left, right_r=right, lines=None)
    s._after(pipe, res, 0.0)
    return s._stats["distance_mm"]


def test_gauge_in_a_scan_is_under_the_limit_when_a_card_is_nearer_than_the_depth_can_measure(tmp_path):
    """The guard: a card 50 mm wide at 120 mm in front of a wall at 250 mm. The live depth has only the wall (the card is under
    150 mm), so the median of the valid depth said 250 mm, "Good distance"."""
    left, right, true_d = render([card(120.0, half_w=25.0), wall(250.0)])
    s = _session(tmp_path)
    d = _scanned(s, left, right, live_depth(true_d), 0.0)
    assert d is not None and d < 150.0, f"the gauge said {d} mm with a card at 120 mm"
    assert d == pytest.approx(120.0, abs=8.0)


def test_gauge_before_the_scan_starts_is_under_the_limit_too(tmp_path):
    """The same through the preview-only path (before the start, paused): ViewTools' view of the frame."""
    left, right, true_d = render([card(125.0, half_w=25.0), wall(260.0)])
    s = _session(tmp_path)
    view = SimpleNamespace(left=left, right=right, depth=live_depth(true_d), lines=None, rectified=True)
    tools = SimpleNamespace(view=lambda frame: view, geometry=lambda: (K, B))
    s._view(tools, SimpleNamespace(index=1), 0.0)
    d = s._stats["distance_mm"]
    assert d is not None and d < 150.0, f"the gauge said {d} mm with a card at 125 mm"


def test_gauge_in_a_scan_is_the_live_depth_when_nothing_is_near(tmp_path):
    left, right, true_d = render([card(220.0), wall(300.0)])
    s = _session(tmp_path)
    assert _scanned(s, left, right, live_depth(true_d), 0.0) == pytest.approx(220.0, abs=1.0)


def test_a_test_double_without_the_pictures_keeps_the_old_number(tmp_path):
    s = _session(tmp_path)
    pipe = SimpleNamespace(K=np.eye(3), gpu_fallbacks={})
    res = SimpleNamespace(track=TrackResult(np.eye(4), False, {}), depth=np.full((40, 60), 200.0, np.float32), t=0.0,
                          laser_points={}, timings_ms={"total": 1.0}, left_r=None, lines=None)
    s._after(pipe, res, 0.0)
    assert s._stats["distance_mm"] == 200.0


# ------------------------------------------------------------------ the rule on synthetic scenes
def _reading(surfaces, flat=None, noise=0.0):
    from ohs.server.near import NearCheck

    left, right, _ = render(surfaces, flat)
    if noise:
        g = np.random.default_rng(3)
        left = np.clip(left + g.normal(0, noise, left.shape), 0, 255).astype(np.uint8)
        right = np.clip(right + g.normal(0, noise, right.shape), 0, 255).astype(np.uint8)
    return NearCheck(K, B, 150.0, 450.0).measure(left, right)


def _says_too_close(r) -> bool:
    from ohs.server.near import NearGauge

    g = NearGauge(None)
    g.feed(r, 0.0)
    return g.too_close


@pytest.mark.parametrize("z", [105.0, 120.0, 135.0, 144.0])
def test_a_card_nearer_than_the_limit_is_too_close(z):
    r = _reading([card(z, half_w=40.0), wall(260.0)])
    assert _says_too_close(r), r
    assert r.near_mm == pytest.approx(z, abs=max(4.0, 0.04 * z))


@pytest.mark.parametrize("z", [158.0, 175.0, 250.0, 400.0])
def test_a_card_at_or_beyond_the_limit_is_not_too_close(z):
    r = _reading([card(z, half_w=40.0), wall(440.0)])
    assert not _says_too_close(r), r
    assert r.near_share < 0.05


def test_dark_shiny_or_empty_middles_are_not_too_close():
    """Nothing to match (black, one flat grey as a mirror-like glare, sensor noise on black): no near pixels, so
    the gauge keeps saying what the live depth says (here: "No surface")."""
    for r in (_reading([wall(250.0)], flat=0.0), _reading([wall(250.0)], flat=230.0),
              _reading([wall(250.0)], flat=8.0, noise=2.0),
              _reading([wall(250.0)], flat=12.0, noise=4.0)):
        assert not _says_too_close(r), r
        assert r.near_share < 0.05


def test_a_finger_at_the_edge_or_a_thin_cable_is_not_too_close():
    finger = (90.0, -45.0, -30.0, -1e4, 1e4)  # 15 mm wide at 90 mm, near the left edge of the picture
    cable = (110.0, -1e4, 1e4, -2.0, 2.0)  # 4 mm thick across the whole middle at 110 mm
    for scene in ([finger, wall(250.0)], [cable, wall(250.0)]):
        r = _reading(scene)
        assert not _says_too_close(r), r


def test_too_close_holds_briefly_and_goes_soon_after_moving_back():
    from ohs.server.near import HOLD_S, NearGauge, NearReading

    g = NearGauge(None)
    near, gone, half = NearReading(0.5, 0.7, 120.0), NearReading(0.0, 0.8, None), NearReading(0.12, 0.3, 140.0)
    g.feed(near, 0.0)
    assert g.too_close and g.distance(260.0) == 120.0
    g.feed(gone, 0.2)  # one reading without it: no flicker
    assert g.too_close
    g.feed(half, 0.4)  # still partly near (between the two shares): stays
    assert g.too_close and g.distance(260.0) == 140.0
    g.feed(gone, 0.4 + HOLD_S - 0.05)
    assert g.too_close
    g.feed(gone, 0.4 + HOLD_S + 0.01)
    assert not g.too_close and g.distance(260.0) == 260.0
    g.feed(half, 2.0)  # a small share alone does not start it
    assert not g.too_close


def test_a_failing_check_leaves_the_gauge_as_before(caplog):
    from ohs.server.near import LiveDistance

    ld = LiveDistance(150.0, 450.0)
    depth = np.full((H, W), 230.0, np.float32)
    bad = np.zeros((H, W, 3), np.float32)  # the wrong kind of picture: measure() returns None, nothing breaks
    assert ld(depth, bad, bad, K, B) == 230.0

    class Boom:
        near_mm = 150.0

        def measure(self, left, right):
            raise RuntimeError("boom")

    ld = LiveDistance(150.0, 450.0)
    left, right, true_d = render([card(120.0, half_w=25.0), wall(250.0)])
    ld(live_depth(true_d), left, right, K, B)
    ld.gauge.check, ld.gauge._t_check = Boom(), -1e9
    assert ld(live_depth(true_d), left, right, K, B) == 250.0
    assert ld(live_depth(true_d), left, right, K, B) == 250.0  # off for this stream, logged once
    assert sum("too-close check failed" in m for m in caplog.messages) == 1


def test_the_small_check_is_cheap():
    """The cost the live view pays: a few milliseconds per check, a few checks a second."""
    import time

    from ohs.server.near import NearCheck

    left, right, _ = render([card(120.0, half_w=25.0), wall(250.0)])
    chk = NearCheck(K, B, 150.0, 450.0)
    chk.measure(left, right)
    t = []
    for _ in range(10):
        t0 = time.perf_counter()
        chk.measure(left, right)
        t.append(time.perf_counter() - t0)
    assert np.median(t) < 0.015, f"{1e3 * np.median(t):.1f} ms"


# ------------------------------------------------------------------ where "Too close" starts: the scan's near end + 10 mm
def _render_at(surfaces, s: float) -> tuple:
    """``render`` at ``s`` times the live size (1.0: 640 x 400, 2.0: the camera's 1280 x 800)."""
    global W, H, F, CX, CY, K
    keep = (W, H, F, CX, CY, K)
    try:
        W, H, F = int(640 * s), int(400 * s), 553.0 * s
        CX, CY = (W - 1) / 2.0, (H - 1) / 2.0
        K = np.array([[F, 0.0, CX], [0.0, F, CY], [0.0, 0.0, 1.0]])
        left, right, true_d = render(surfaces)
        return left, right, true_d, K
    finally:
        W, H, F, CX, CY, K = keep


def _zone(d, line) -> str:
    """The UI's rule (ui/src/lib/tracking.ts distanceZone) for the server's distance and its line."""
    if d is None:
        return "none"
    return "too-close" if d < line else "close" if d < 200.0 else "good"


def test_the_line_is_the_near_end_the_scan_reaches_plus_10_mm():
    from ohs.app.config import Config
    from ohs.app.live import PipelineProcessor
    from ohs.app.pipeline import FramePipeline
    from ohs.server.near import LiveDistance, scan_near_end_mm, too_close_line
    from ohs.sim.nominal import nominal_calibration

    calib, cfg = nominal_calibration(fx=1105.93, baseline=59.94), Config()
    for mode, near in (("markerless", True), ("markers", False)):
        with FramePipeline(calib, PipelineProcessor(calib, cfg, mode, use_imu=False, use_lasers=False).params()) as pipe:
            end = pipe.near_end_mm
            assert (pipe.near is not None) == near
            assert end == pytest.approx(pipe.near.z_min if near else 150.0)
            assert pipe.near_report()["near_limit_mm"] == pytest.approx(end, abs=0.01)
            assert scan_near_end_mm(calib, cfg, mode) == pytest.approx(end, abs=0.5)  # before recording: the same
            if near:
                pipe._no_wide("failed (test)")  # its matcher could not be had: the depth's own limit again
            assert pipe.near_end_mm == 150.0 and pipe.near_report()["near_limit_mm"] == 150.0
    assert too_close_line(103.6) == pytest.approx(113.6)
    ld = LiveDistance(150.0, 450.0)
    ld.set_near_end(103.6)
    assert ld.too_close_mm == pytest.approx(113.6)
    cfg.live.depth_min_mm = 200.0  # a near limit a person set: no closer search, "Too close" under 210 mm
    assert too_close_line(scan_near_end_mm(calib, cfg)) == 210.0


def test_the_status_sends_the_line_with_the_distance(tmp_path):
    from ohs.server.near import too_close_line
    from ohs.vision.near_depth import near_limit_mm

    s = _session(tmp_path)
    st = s.calib.stereo
    want = too_close_line(near_limit_mm(float(st.P1[0, 0]), float(np.linalg.norm(st.T)), int(st.image_size[0])))
    assert s._stats["too_close_mm"] == pytest.approx(want, abs=0.5)  # before the first frame: the scan's own
    left, right, true_d = render([card(220.0), wall(300.0)])
    pipe = SimpleNamespace(K=K, baseline=B, gpu_fallbacks={}, near_end_mm=150.0)  # e.g. its matcher failed
    res = SimpleNamespace(track=TrackResult(np.eye(4), True, {}), depth=live_depth(true_d), t=0.0, laser_points={},
                          timings_ms={"total": 1.0}, left_r=left, right_r=right, lines=None)
    s._after(pipe, res, 0.0)
    assert s._stats["too_close_mm"] == 160.0


@pytest.mark.parametrize("size", [1.0, 2.0])
def test_the_gauge_tells_105_from_125_mm_at_the_line_of_a_scan_that_reaches_104_mm(size):
    """The small check searches from 80 mm: with the line at 113.6 mm a card at 105 mm is "Too close" and one at 125 mm
    is "Move back a little" (it is measured there), at the live size and at the camera's."""
    from ohs.server.near import LiveDistance

    clock = iter(np.arange(0.0, 100.0, 1.0))
    for z, zone in ((105.0, "too-close"), (125.0, "close")):
        left, right, true_d, k = _render_at([card(z, half_w=40.0), wall(260.0)], size)
        ld = LiveDistance(150.0, 450.0, clock=lambda: next(clock))
        ld.set_near_end(103.6)
        d = ld(live_depth(true_d), left, right, k, B)
        assert d == pytest.approx(z, abs=max(4.0, 0.04 * z)), (z, d)
        assert _zone(d, ld.too_close_mm) == zone, (z, d, ld.too_close_mm)


def test_no_flicker_at_the_line():
    """A part held at the line (113 to 115 mm, the reading jittering): once "Too close" it stays so until the distance
    is GAUGE_HOLD_MM past the line; moving back past that it leaves once."""
    from ohs.server.near import GAUGE_HOLD_MM, LiveDistance

    ld = LiveDistance(150.0, 450.0)
    ld.set_near_end(103.6)
    seen = []
    for d in [118.0, 116.0, 113.0, 114.5, 113.4, 115.0, 114.0, 116.0, 115.2, 117.5, 118.0, 116.0, 115.0]:
        got = ld(np.full((40, 60), d, np.float32))
        seen.append(_zone(got, ld.too_close_mm))
    changes = sum(a != b for a, b in zip(seen, seen[1:]))
    assert changes == 2 and seen[2] == "too-close" and seen[-1] == "close", seen
    assert seen.index("close", 2) == 9  # 117.5 mm: past 113.6 + GAUGE_HOLD_MM
    assert 113.6 + GAUGE_HOLD_MM < 117.5
