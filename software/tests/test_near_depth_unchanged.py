"""Near depth "auto" changes nothing on a scan with nothing near (ohs.app.pipeline "Near depth"; near6, 2026-12-17).

On simulated scenes scanned at normal distance (nothing nearer than 150 mm) "auto" changed the tracked poses against
"off", and made some results worse. Guards: a short simulated scan with nothing nearer than 150 mm gives bit-identical
poses and depth with "auto" and "off" (tracked, and fused at given poses); repeating holes or stripes beyond 300 mm
never switch the quarter-size check on (they had no true match in its range, so they could only match falsely,
nearer)."""
from __future__ import annotations

import numpy as np
import pytest

from test_near_depth import Plane, Sphere, frame, make_pipe, pair, tex_random, tex_stripes, _noise

pytest.importorskip("open3d")


def _far_scan():
    """The sphere with four bumps of test_near_depth's approach, but the camera stays 190-250 mm off its front (its
    bumps 10 mm nearer): it comes 60 mm nearer, moves sideways there, and goes back part of the way."""
    R = 150.0
    C = np.array([0.0, 0.0, 250.0 + R])
    objs = [Sphere(C, R, tex_random)]
    for a, b in ((0.22, 0.12), (-0.18, 0.2), (0.05, -0.25), (-0.25, -0.1)):
        dv = np.array([a, b, -1.0])
        objs.append(Sphere(C + (R - 6.0) * dv / np.linalg.norm(dv), 16.0, tex_random))
    cams = [np.array([3 * np.sin(k / 3), 2 * np.cos(k / 4), 10.0 * k]) for k in range(7)]  # to z 60
    for k in range(1, 6):
        cams.append(cams[6] + np.array([3.0 * k, 0.0, 0.0]))
    for k in range(1, 4):
        cams.append(cams[11] - np.array([0.0, 0.0, 12.0 * k]))
    return objs, cams


def _run(frames, near, poses=None):
    out = []
    with make_pipe(near=near, tracking=poses is None) as pipe:
        for i, f in enumerate(frames):
            res = pipe.process(f) if poses is None else pipe.process(f, pose=poses[i])
            out.append((bool(res.track.ok), np.asarray(res.track.T_wc, float).copy(), res.depth,
                        bool((res.extra.get("near") or {}).get("wide"))))
        model = pipe.markerless.extract_points()[0] if hasattr(pipe.markerless, "extract_points") else None
    return out, model


def test_a_scan_with_nothing_near_is_bit_identical_with_auto_and_off():
    with make_pipe() as pipe:
        objs, cams = _far_scan()
        frames = [frame(*pair(pipe, objs, c, seed=30 + k)[:2], index=k, t=k / 30.0) for k, c in enumerate(cams)]
        _, _, Z = pair(pipe, objs, cams[6], seed=0)
        assert Z[Z > 0].min() > 175.0  # nothing nearer than 150 mm, at the nearest camera either
    off, m_off = _run(frames, "off")
    auto, m_auto = _run(frames, "auto")
    assert all(ok for ok, *_ in off), [ok for ok, *_ in off]
    assert not any(w for *_, w in auto)  # the check never switched a frame on
    assert all(np.array_equal(a[2], b[2]) for a, b in zip(off, auto))  # the same depth
    diff = [float(np.abs(a[1] - b[1]).max()) for a, b in zip(off, auto)]
    assert all(a[0] == b[0] for a, b in zip(off, auto)) and max(diff) == 0.0, diff  # the same poses, to the bit
    # and the pass at given poses fuses the same model
    poses = [T for _, T, _, _ in off]
    _, g_off = _run(frames, "off", poses)
    _, g_auto = _run(frames, "auto", poses)
    if g_off is not None:
        # the same points; Open3D's hash map hands its blocks out in another order from run to run
        a, b = (np.asarray(g)[np.lexsort(np.asarray(g).T)] for g in (g_off, g_auto))
        assert a.shape == b.shape and np.array_equal(a, b)


def test_the_tracking_models_ray_cast_starts_as_with_off_except_on_frames_searched_wide():
    """What the tracking model is given, frame by frame. On the processor (Open3D's model) the ray cast's start did not
    change this scan's poses (near6 diag_cause_base.log); our own GPU volume marches from that start with its own step
    and places its window by ``0.5 (depth_min + depth_max)``, so there it changes every frame. A stand-in for that
    volume (only its three numbers; it is never run here) shows what it would be given."""
    from types import SimpleNamespace

    from ohs.types import TrackResult
    from test_near_depth import _Scripted

    with make_pipe(near="off") as off:
        start = float(off.tracker.params.depth_min_mm)
        far = float(off.tracker.params.depth_max_mm)
    shares = [0.0, 0.0, 0.05, 0.02, 0.0, 0.0]
    with make_pipe() as pipe:
        z = float(pipe.near.z_min)
        L, R, _ = pair(pipe, [Plane(300.0, tex_random)], seed=13)
        pipe.near = _Scripted(pipe.near, shares)
        pipe._probe_left = 0  # the detail probe (a second tracker) stays out of this
        trk = pipe.tracker
        lo = float(trk.params.depth_min_mm)  # what our GPU volume is made with: the tracking model's settings
        trk._gpu = SimpleNamespace(depth_min_mm=lo, depth_max_mm=far, center_depth_mm=0.5 * (lo + far))
        seen = []

        def track(depth, intensity=None, t=None, *a, **k):
            seen.append((float(trk.params.depth_min_mm), trk._gpu.depth_min_mm, trk._gpu.center_depth_mm))
            return TrackResult(np.eye(4), True, {})

        trk.track = track
        try:
            wide = [bool((pipe.process(frame(L, R, i, i / 30.0)).extra.get("near") or {}).get("wide"))
                    for i in range(len(shares))]
        finally:
            trk._gpu = None
    assert wide == [False, False, True, True, False, False]
    want = [(z, z) if w else (start, start) for w in wide]
    assert [(s[0], s[1]) for s in seen] == want, seen  # the ray cast's start: the near limit on wide frames only
    assert all(s[2] == 0.5 * (start + far) for s in seen), seen  # the volume's window placed as with "off"


def test_the_detail_probes_ray_cast_starts_as_the_trackers_does(monkeypatch):
    """The detail probe (a second tracker made at the scan's first frame) is given the same start and window as the
    scan's tracker, from the frame it is made on (near7: a copy without that survived the test above). Both get the
    stand-in GPU volume of the test above; the probe is made through the pipeline's own ``MarkerlessTracker``."""
    from types import SimpleNamespace

    from ohs.app import pipeline as PL
    from ohs.types import TrackResult
    from test_near_depth import _Scripted

    with make_pipe(near="off") as off:
        start = float(off.tracker.params.depth_min_mm)
        far = float(off.tracker.params.depth_max_mm)
    shares = [0.0, 0.05, 0.02, 0.0, 0.05, 0.0]
    seen: dict[str, list] = {"tracker": [], "probe": []}
    made = []

    def stand_in(trk, who):
        lo = float(trk.params.depth_min_mm)  # what our GPU volume is made with: the tracking model's settings
        trk._gpu = SimpleNamespace(depth_min_mm=lo, depth_max_mm=far, center_depth_mm=0.5 * (lo + far),
                                   release=lambda: None, reset=lambda: None)

        def track(depth, intensity=None, t=None, *a, **k):
            seen[who].append((float(trk.params.depth_min_mm), trk._gpu.depth_min_mm, trk._gpu.center_depth_mm))
            return TrackResult(np.eye(4), True, {})

        trk.track = track

    class Probe(PL.MarkerlessTracker):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            stand_in(self, "probe")
            made.append(self)

    with make_pipe() as pipe:
        z = float(pipe.near.z_min)
        L, R, _ = pair(pipe, [Plane(300.0, tex_random)], seed=13)
        pipe.near = _Scripted(pipe.near, shares)
        assert pipe._probe_left >= len(shares)  # the probe tracks every frame of this test
        stand_in(pipe.tracker, "tracker")
        monkeypatch.setattr(PL, "MarkerlessTracker", Probe)  # after the pipeline's own models are made
        try:
            wide = [bool((pipe.process(frame(L, R, i, i / 30.0)).extra.get("near") or {}).get("wide"))
                    for i in range(len(shares))]
        finally:
            pipe.tracker._gpu = None
            for p in made:
                p._gpu = None
    assert wide == [False, True, True, False, True, False] and len(made) == 1
    want = [(z, z, 0.5 * (start + far)) if w else (start, start, 0.5 * (start + far)) for w in wide]
    assert seen["tracker"] == want, seen
    assert seen["probe"] == want, seen  # from its first frame on


def tex_holes(P, r):
    """A plate with a square grid of round holes (period ``P`` mm, radius ``r`` mm; dark) on a fine texture."""
    def f(X, Y, Z):
        dx = np.mod(X, P) - 0.5 * P
        dy = np.mod(Y, P) - 0.5 * P
        hole = (dx * dx + dy * dy) < r * r
        return np.where(hole, 15.0, 150.0 + 10.5 * _noise(X, Y)).astype(np.float32)
    return f


#: out to 800 mm (near7): beyond the matcher's far end (450 mm) a repeating background held the switch on after a
#: near part had left the view (stripes 3 mm and holes 4 mm apart at 600 mm, share 0.020 / 0.025)
SCENES = [("stripes", P, z) for P in (3, 6, 12, 25) for z in (320, 400, 440, 500, 600, 800)] + \
         [("holes", P, z) for P in (4, 8, 16) for z in (320, 400, 440, 500, 600, 800)]


@pytest.mark.parametrize("scale", [0.5, 1.0])
@pytest.mark.parametrize("kind,P,z", SCENES)
def test_repeating_holes_or_stripes_beyond_300_mm_never_switch_the_check_on(kind, P, z, scale):
    """Neither switched on from off, nor held on from on (the previous frame's switch)."""
    tex = tex_stripes(float(P)) if kind == "stripes" else tex_holes(float(P), 0.3 * P)
    with make_pipe(scale=scale) as pipe:
        L, R, Z = pair(pipe, [Plane(z, tex)], seed=40)
        nc = pipe.near.check(L, R, False)
        held = pipe.near.check(L, R, True)
    assert not nc.on and not held.on, (nc, held)
