"""Probation of a re-lock nobody confirmed (``PipelineParams.relock_probation``; ohs.app.pipeline, "A re-lock on
probation").

In Make mesh a re-lock after a tracking loss that the IMU judge did not confirm ("agrees") does not count for the mesh
until it has lasted ``RELOCK_PROBATION_S`` of recording time without a new loss: its frames and their laser points are
held out of the mesh model and the laser cloud, then fused in order (proven) or left out and counted (lost again first,
or the scan ended). Live tracking is unchanged (the switch is off in a FramePipeline unless set).

The pipeline-level tests run FramePipeline.process on made-up frames with a scripted tracker (the tracking model's
results), a recording mesh model and a recording laser cloud: they check what reaches the mesh model and the cloud,
frame by frame. The last test runs process_recording on a small simulated recording whose tracker results are rewritten
at chosen frames (a loss, an unconfirmed re-lock) and checks the report, the trajectory and the per-frame rows.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs.app import pipeline as P  # noqa: E402
from ohs.app.pipeline import FramePipeline, PipelineParams  # noqa: E402
from ohs.sim.nominal import nominal_calibration  # noqa: E402
from ohs.types import StereoFrame, TrackResult  # noqa: E402

FPS = 30.0  # Make mesh at Standard: every 2nd frame of 60 fps


def _T(k: int) -> np.ndarray:
    T = np.eye(4)
    T[0, 3] = float(k)  # the frame's number, to tell the frames apart in what was fused
    return T


class _Script:
    """Stands in for the tracking model: each call returns the next scripted result.

    ``"ok"`` an ordinary tracked frame, ``"lost"`` a lost frame, ``"refused"`` a frame the judge refused (lost, reason
    ``imu_disagrees``), ``("relock", vote)`` a frame registered after lost frames with the IMU judge's ``vote``
    ("agrees", None; "nojudge": no judge entry at all) and ``("relock", "agrees", miss)`` an "agrees" whose miss
    (``mismatch_mm``) is ``miss`` (None: the verdict carries none). An "agrees" without a miss given misses by 1.0 mm
    (the good re-locks of the real scans missed by 0.5-1.7 mm)."""

    model_status = "scripted"
    model_backend = "open3d"
    model_device = "CPU:0"

    def __init__(self, script):
        self.script = list(script)
        self.detail_mode, self.detail_frame = False, None
        self.last_result = None
        self.imu_judge = None
        self.k = 0
        self.lost = 0

    def track(self, depth, intensity, t, R_prior, alt_depth=None):
        s = self.script[self.k]
        k = self.k
        self.k += 1
        if s in ("lost", "refused"):
            self.lost += 1
            res = TrackResult(_T(k), False, {"reason": "few_inliers" if s == "lost" else "imu_disagrees",
                                             "lost_frames": self.lost})
        elif s == "first":
            res = TrackResult(_T(k), True, {"first_frame": True})
        else:
            info = {"lost_frames": self.lost, "fitness": 0.3}
            if isinstance(s, tuple):
                assert self.lost > 0, "a re-lock follows lost frames"
                if s[1] == "agrees":
                    miss = s[2] if len(s) > 2 else 1.0
                    info["imu_judge"] = {"vote": "agrees", "limit_mm": 15.0, "gap_s": 0.07,
                                         **({} if miss is None else {"mismatch_mm": float(miss)})}
                elif s[1] != "nojudge":
                    info["imu_judge"] = {"vote": s[1], **({"why": "no base pose"} if s[1] is None else {})}
            else:
                assert self.lost == 0, "an ordinary frame follows a tracked one"
            self.lost = 0
            res = TrackResult(_T(k), True, info)
        self.last_result = res
        return res

    def close(self):
        pass

    def reset(self):
        pass


class _Model:
    """Stands in for the mesh model: records what is fused (the frame's time, its pose's mark and its depth's mark:
    a proof must fuse each frame's own depth, not only at its own time and pose)."""

    def __init__(self):
        self.fused: list[tuple[float, int, int]] = []

    @property
    def n_integrated(self) -> int:
        return len(self.fused)

    def integrate(self, depth, sigma, T_wc, t=None, **kw):
        h, w = depth.shape
        self.fused.append((round(float(t), 6), int(round(T_wc[0, 3])), int(round(float(depth[h // 2, w // 2])))))

    def close(self):
        pass

    def reset(self):
        self.fused = []


class _Cloud:
    """Stands in for the laser cloud: records each frame's points and pose."""

    def __init__(self):
        self.frames: list[tuple[float, int, int]] = []

    def add_frame(self, pts, T_wc, t=None):
        mark = int(round(float(next(iter(pts.values()))[0, 0]))) if pts else -1
        self.frames.append((round(float(t), 6), int(round(T_wc[0, 3])), mark))
        return sum(len(v) for v in pts.values())

    def clear(self):
        self.frames = []


def _pipe(monkeypatch, script, **kw) -> tuple[FramePipeline, _Model, _Cloud]:
    pipe = FramePipeline(nominal_calibration(), PipelineParams(scale=0.5, use_imu=False, near_depth="off", **kw))
    assert pipe.dual_model and pipe.lasers_enabled
    pipe.tracker.close()
    pipe.markerless.close()
    pipe.tracker = _Script(script)
    model, cloud = _Model(), _Cloud()
    pipe.markerless = model
    pipe.cloud = cloud
    pipe._probe_left = 0  # no detail probe: the scripted tracker is the scan's tracker from the first frame
    w, h = pipe.image_size
    # each frame's own depth: 300 mm plus its grey level (the depth's mark in what the model fused)
    monkeypatch.setattr(pipe, "_match", lambda est, mine, left_r, right_r: (
        np.full((h, w), 300.0 + float(left_r[h // 2, w // 2]), np.float32), None))
    monkeypatch.setattr(P, "extract_laser_lines", lambda img, params: None)

    def points(left_r, right_r, *a, **k):  # one point per frame, marked with the frame's grey level
        return {"vertical": np.array([[float(left_r[h // 2, w // 2]), 0.0, 300.0]])}

    monkeypatch.setattr(P, "laser_points", points)
    return pipe, model, cloud


def _frame(k: int) -> StereoFrame:
    img = np.full((800, 1280), 20 + k, np.uint8)  # the grey level names the frame (the laser point's mark)
    return StereoFrame(k, k / FPS, img, img.copy())


def _run(pipe: FramePipeline, n: int, upto: int | None = None, start: int = 0):
    return [pipe.process(_frame(k)) for k in range(start, n if upto is None else upto)]


def _fused(frames) -> list[tuple[float, int, int]]:
    return [(round(k / FPS, 6), k, 320 + k) for k in frames]


def _laser(frames) -> list[tuple[float, int, int]]:
    return [(round(k / FPS, 6), k, 20 + k) for k in frames]


def _script(n: int, lost=(), relock=None):
    """``n`` frames: the first, ordinary frames, ``lost`` frames lost, ``relock`` {frame: vote}."""
    relock = relock or {}
    out = []
    for k in range(n):
        out.append("first" if k == 0 else "lost" if k in lost else ("relock", relock[k]) if k in relock else "ok")
    return out


def test_the_switch_is_off_in_a_pipeline_unless_set():
    """None (the default) is off in FramePipeline: live tracking and every other user stay as they were."""
    assert PipelineParams().relock_probation is None
    with pytest.raises(ValueError):
        PipelineParams(relock_probation="yes")


def test_an_unconfirmed_relock_lost_again_within_the_time_is_left_out_and_counted(monkeypatch):
    # frames 0-4 tracked, 5 lost, 6 re-locks without a vote ("no base pose"), 7-15 tracked (0.5 s), 16-19 lost
    n = 20
    pipe, model, cloud = _pipe(monkeypatch, _script(n, lost={5, 16, 17, 18, 19}, relock={6: None}),
                               relock_probation=True)
    with pipe:
        res = _run(pipe, n)
        assert all(r.track.ok for r in res[6:16])  # the tracker's own results are as they were
        assert model.fused == _fused(range(5))  # the re-lock's run never reached the mesh model
        assert cloud.frames == _laser(range(5))  # ... nor the laser cloud
        assert pipe.relock_probation["dropped"] == 0  # lost 0.13 s: still held, for a re-lock that could join it
        pipe.finish_probation()  # the scan ends with it lost: left out
        assert pipe.n_tracked == 5
        traj = pipe.trajectory()
        assert [ok for _, _, ok in traj] == [k < 5 for k in range(n)]
        assert pipe.probation_dropped == list(range(6, 16))
        rep = pipe.relock_probation
        assert rep["on"] and rep["seconds"] == P.RELOCK_PROBATION_S
        assert (rep["put_on"], rep["proven"], rep["dropped"], rep["ended_on"]) == (1, 0, 1, 0)
        assert rep["frames_left_out"] == 10 and rep["frames_kept"] == 0


def test_an_unconfirmed_relock_that_lasts_is_fused_in_order_as_today(monkeypatch):
    # frames 0-4 tracked, 5 lost, 6 re-locks without any judge, 7-49 tracked: proven 1.0 s after frame 6 (frame 36)
    n = 50
    script = _script(n, lost={5}, relock={6: "nojudge"})
    pipe, model, cloud = _pipe(monkeypatch, script, relock_probation=True)
    with pipe:
        _run(pipe, n, upto=36)
        assert model.fused == _fused(range(5))  # held while on probation
        assert cloud.frames == _laser(range(5))
        _run(pipe, n, start=36)
        on = (model.fused, cloud.frames, pipe.n_tracked, [(t, T.tolist(), ok) for t, T, ok in pipe.trajectory()])
        rep = pipe.relock_probation
    assert (rep["put_on"], rep["proven"], rep["dropped"], rep["ended_on"], rep["frames_left_out"]) == (1, 1, 0, 0, 0)
    assert rep["frames_kept"] == 31  # frames 6-36, fused when frame 36 (1.0 s after frame 6) proved the re-lock
    pipe, model, cloud = _pipe(monkeypatch, script, relock_probation=False)
    with pipe:
        _run(pipe, n)
        off = (model.fused, cloud.frames, pipe.n_tracked, [(t, T.tolist(), ok) for t, T, ok in pipe.trajectory()])
        assert pipe.relock_probation["on"] is False and pipe.probation_dropped == []
    assert on == off  # the same frames, in the same order, at the same poses: today's result
    assert on[0] == _fused([k for k in range(n) if k != 5])


def test_a_confirmed_relock_is_never_on_probation(monkeypatch):
    n = 12
    pipe, model, cloud = _pipe(monkeypatch, _script(n, lost={5, 9, 10, 11}, relock={6: "agrees"}),
                               relock_probation=True)
    with pipe:
        _run(pipe, 7)
        assert model.fused == _fused([0, 1, 2, 3, 4, 6])  # fused at once
        _run(pipe, n, start=7)
        pipe.finish_probation()
        assert model.fused == _fused([0, 1, 2, 3, 4, 6, 7, 8])
        assert cloud.frames == _laser([0, 1, 2, 3, 4, 6, 7, 8])
        assert pipe.relock_probation["put_on"] == 0 and pipe.n_tracked == 8


def test_an_agreeing_relock_joins_the_held_run_and_the_chain_is_left_out_when_it_never_lasts(monkeypatch):
    """A run on probation lost again is held until the next re-lock: the judge agreeing with that one (its base is
    the held run) ties the two together; the chain, lost again and never re-found, is left out as one place."""
    n = 16
    pipe, model, cloud = _pipe(monkeypatch, _script(n, lost={5, 9, 13, 14, 15}, relock={6: None, 10: "agrees"}),
                               relock_probation=True)
    with pipe:
        _run(pipe, 13)
        assert model.fused == _fused(range(5)) and pipe.relock_probation["dropped"] == 0  # 6-8 held across the loss
        _run(pipe, n, start=13)
        pipe.finish_probation()
        assert model.fused == _fused(range(5)) and cloud.frames == _laser(range(5))
        rep = pipe.relock_probation
        assert (rep["put_on"], rep["joined"], rep["proven"], rep["dropped"], rep["ended_on"]) == (1, 1, 0, 1, 0)
        assert rep["frames_left_out"] == 6
        assert pipe.probation_dropped == [6, 7, 8, 10, 11, 12]


def test_agreeing_runs_after_a_short_unconfirmed_run_are_kept(monkeypatch):
    """The review's M1 sequence: one unconfirmed run of 4 frames, then 5 re-locks the judge agrees with, each 24
    frames (0.77 s) before a one-frame loss. The agreeing runs add up with the first: every frame is kept."""
    seq = ["first"] + ["ok"] * 4 + ["lost", ("relock", None)] + ["ok"] * 3 + ["lost"]
    for _ in range(5):
        seq += [("relock", "agrees")] + ["ok"] * 23 + ["lost"]
    n = len(seq)
    out = {}
    for on in (True, False):
        pipe, model, cloud = _pipe(monkeypatch, list(seq), relock_probation=on)
        with pipe:
            _run(pipe, n)
            pipe.finish_probation()
            out[on] = (model.fused, cloud.frames, pipe.n_tracked, [ok for _, _, ok in pipe.trajectory()])
            rep = pipe.relock_probation
    assert out[True] == out[False] and len(out[True][0]) == 5 + 4 + 5 * 24
    pipe, model, cloud = _pipe(monkeypatch, list(seq), relock_probation=True)
    with pipe:
        _run(pipe, n)
        rep = pipe.relock_probation
    # 3 + 23 intervals of the first two runs, 4 more of the third prove the chain; later agreeing re-locks are not held
    assert (rep["put_on"], rep["joined"], rep["proven"], rep["dropped"], rep["frames_left_out"]) == (1, 2, 1, 0, 0)
    assert rep["frames_kept"] == 4 + 24 + 5


def test_a_chain_broken_by_a_relock_without_a_vote_is_left_out_and_the_new_one_stands_alone(monkeypatch):
    n = 52
    seq = _script(n, lost={5, 10, 15}, relock={6: None, 11: "agrees", 16: None})
    pipe, model, cloud = _pipe(monkeypatch, seq, relock_probation=True)
    with pipe:
        _run(pipe, n)
        pipe.finish_probation()
        rep = pipe.relock_probation
        assert (rep["put_on"], rep["joined"], rep["proven"], rep["dropped"], rep["ended_on"]) == (2, 1, 1, 1, 0)
        assert rep["frames_left_out"] == 8 and pipe.probation_dropped == [6, 7, 8, 9, 11, 12, 13, 14]
        kept = list(range(5)) + list(range(16, n))  # the new probation (16) lasted: proven at frame 46
        assert model.fused == _fused(kept) and cloud.frames == _laser(kept) and pipe.n_tracked == len(kept)


def test_a_loss_longer_than_the_judge_can_vote_across_lets_the_held_run_go(monkeypatch):
    """Nothing is held past what the judge could tie to it: lost longer than its max_gap_s (1 s), the run is left
    out at once (an "agrees" after that leans on a left-out run: on probation of its own)."""
    n = 60
    seq = _script(n, lost={5} | set(range(10, 45)), relock={6: None, 45: "agrees"})
    pipe, model, cloud = _pipe(monkeypatch, seq, relock_probation=True)
    with pipe:
        _run(pipe, 39)  # frame 38 is 1.0 s after frame 9, the run's last: still held
        assert pipe.relock_probation["dropped"] == 0
        _run(pipe, 41, start=39)  # frame 40: lost 1.03 s
        assert pipe.relock_probation["dropped"] == 1 and pipe.probation_dropped == [6, 7, 8, 9]
        _run(pipe, n, start=41)
        pipe.finish_probation()
        rep = pipe.relock_probation
        assert (rep["put_on"], rep["joined"], rep["dropped"], rep["ended_on"]) == (2, 0, 1, 1)
        assert model.fused == _fused(range(5))


def test_a_pause_does_not_prove_a_relock(monkeypatch):
    """Only continuous tracking proves a re-lock: an interval longer than the judge's break (0.75 s) does not count.
    A re-lock at frame 6, frame 7 tracked, a 2 s pause, frame 8 tracked, then lost: 3 frames prove nothing."""
    n = 12
    pipe, model, cloud = _pipe(monkeypatch, _script(n, lost={5, 9, 10, 11}, relock={6: None}), relock_probation=True)
    times = [k / FPS for k in range(8)] + [8 / FPS + 2.0 + (k - 8) / FPS for k in range(8, n)]
    with pipe:
        for k in range(n):
            img = np.full((800, 1280), 20 + k, np.uint8)
            pipe.process(StereoFrame(k, times[k], img, img.copy()))
        pipe.finish_probation()
        rep = pipe.relock_probation
        assert (rep["proven"], rep["dropped"], rep["frames_left_out"]) == (0, 1, 3)
        assert [k for _, k, _ in model.fused] == [0, 1, 2, 3, 4]


def test_frames_without_laser_lines_on_probation_are_fused_without_points(monkeypatch):
    n = 40
    pipe, model, cloud = _pipe(monkeypatch, _script(n, lost={5}, relock={6: None}), relock_probation=True)
    with pipe:
        for k in range(n):
            pipe.process(_frame(k), lasers=k < 6 or k % 2 == 0)  # odd frames of the run hold no laser lines
        assert pipe.relock_probation["proven"] == 1
        ok = [k for k in range(n) if k != 5]
        assert model.fused == _fused(ok)
        assert cloud.frames == _laser([k for k in ok if k < 6 or k % 2 == 0])


def test_close_or_reset_during_probation_leaves_no_frame_tracked_that_is_not_in_the_model(monkeypatch):
    n = 12
    pipe, model, cloud = _pipe(monkeypatch, _script(n, lost={5}, relock={6: None}), relock_probation=True)
    _run(pipe, n)
    pipe.close()
    traj = pipe.trajectory()
    assert [ok for _, _, ok in traj] == [k < 5 for k in range(n)] and pipe.n_tracked == 5 == len(model.fused)
    assert pipe.relock_probation["ended_on"] == 1
    pipe, model, cloud = _pipe(monkeypatch, _script(2 * n, lost={5}, relock={6: None}), relock_probation=True)
    with pipe:
        _run(pipe, n)
        pipe.reset()
        assert pipe.trajectory() == [] and pipe.n_tracked == 0 and pipe.relock_probation["put_on"] == 0
        pipe._probe_left = 0
        model.fused = []
        pipe.tracker.lost = 0
        pipe.tracker.script[n] = "first"
        _run(pipe, 2 * n, start=n)  # a new scan: nothing of the old probation comes back
        assert pipe.n_tracked == n == len(model.fused)


def test_the_warning_says_what_was_left_out_in_plain_words():
    from ohs.app.process import probation_warning

    assert probation_warning({"on": True, "places": []}) is None
    assert probation_warning({"on": False}) is None
    lost = {"t_s": 80.9, "frames": 16, "at_end": False, "kind": "lost"}
    one = probation_warning({"on": True, "places": [lost]})
    two = probation_warning({"on": True, "places": [lost, {"t_s": 83.4, "frames": 5, "at_end": True, "kind": "end"}]})
    end = probation_warning({"on": True, "places": [{"t_s": 83.4, "frames": 5, "at_end": True, "kind": "end"}]})
    three = probation_warning({"on": True, "places": [lost, {**lost, "t_s": 81.5}, {**lost, "t_s": 82.0}]})
    assert "16 frames" in one and "one place" in one and "80.9 s" in one and "lost again" in one
    assert "21 frames" in two and "one place" in two and "end of the scan" in two and "(16 frames)" in two
    assert "5 frames" in end and "at the end of the scan" in end
    assert "3 places" in three and "80.9, 81.5 and 82.0 s" in three
    # R2-N2: a chain at the end may have begun well before it (the time between its runs is not tracking)
    for s in (two, end):
        assert "less than a second before" not in s
    for s in (one, two, end, three):
        low = s.lower()
        assert "scan that area again" in low
        for word in ("probation", "re-lock", "relock", "imu", "judge", "—"):
            assert word not in low, (word, s)


def test_with_the_switch_off_every_relock_counts_as_today(monkeypatch):
    n = 20
    for kw in ({"relock_probation": False}, {}):  # off, and the pipeline's default (live)
        pipe, model, cloud = _pipe(monkeypatch, _script(n, lost={5, 16, 17, 18, 19}, relock={6: None}), **kw)
        with pipe:
            res = _run(pipe, n)
            ok = [k for k in range(n) if res[k].track.ok]
            assert model.fused == _fused(ok) and cloud.frames == _laser(ok)  # each fused as it was tracked
            assert pipe.n_tracked == len(ok) == 15
            assert pipe.relock_probation == {"on": False}
            assert pipe.probation_dropped == []


def test_a_scan_that_ends_on_probation_leaves_the_run_out(monkeypatch):
    """The scan ends 0.4 s after an unconfirmed re-lock: the run is left out (on 161108 the last such run, at
    83.35 s, was wrong), counted as ended on probation."""
    n = 19
    pipe, model, cloud = _pipe(monkeypatch, _script(n, lost={5}, relock={6: None}), relock_probation=True)
    with pipe:
        _run(pipe, n)
        assert model.fused == _fused(range(5))
        traj = pipe.trajectory()  # reading the whole scan ends the probation, as it ends the scan's start
        assert [ok for _, _, ok in traj] == [k < 5 for k in range(n)]
        assert cloud.frames == _laser(range(5)) and pipe.n_tracked == 5
        rep = pipe.relock_probation
        assert (rep["put_on"], rep["proven"], rep["dropped"], rep["ended_on"], rep["frames_left_out"]) == (1, 0, 0, 1,
                                                                                                           13)
        pipe.finish_probation()  # a second call changes nothing
        assert pipe.relock_probation == rep


def _short_run_then_agrees(miss) -> list:
    """Frames 0-4 tracked, 5 lost, 6 a re-lock without a vote, 7-14 tracked (8 intervals, 0.27 s), 15 lost, 16 a
    re-lock the judge agrees with missing by ``miss`` mm, then tracking goes on to frame 59 (1.4 s)."""
    seq = _script(60, lost={5, 15}, relock={6: None})
    seq[16] = ("relock", "agrees", miss)
    return seq


@pytest.mark.parametrize("miss", [1.2, 3.0])
def test_an_agreeing_relock_that_lasts_vouches_for_the_short_run_before_it_when_it_misses_by_little(monkeypatch,
                                                                                                    miss):
    """R2-M1, within RELOCK_JOIN_MAX_MISS_MM (3 mm): the agreeing re-lock joins the held run, the chain lasts and
    every frame is kept, as without the rule; the join and its miss are in the block."""
    seq = _short_run_then_agrees(miss)
    out = {}
    for on in (True, False):
        pipe, model, cloud = _pipe(monkeypatch, list(seq), relock_probation=on)
        with pipe:
            _run(pipe, len(seq))
            pipe.finish_probation()
            out[on] = (model.fused, cloud.frames, pipe.n_tracked)
            rep = pipe.relock_probation
    assert out[True] == out[False] and out[True][0] == _fused([k for k in range(60) if k not in (5, 15)])
    pipe, model, cloud = _pipe(monkeypatch, list(seq), relock_probation=True)
    with pipe:
        _run(pipe, len(seq))
        rep = pipe.relock_probation
    assert P.RELOCK_JOIN_MAX_MISS_MM == 3.0 and rep["join_max_miss_mm"] == 3.0
    assert (rep["put_on"], rep["joined"], rep["proven"], rep["dropped"], rep["not_joined"]) == (1, 1, 1, 0, 0)
    assert rep["frames_left_out"] == 0 and rep["places"] == []
    assert rep["joins"] == [{"t_s": round(16 / FPS, 2), "miss_mm": miss}] and rep["joins_max_miss_mm"] == miss


def test_an_agreeing_relock_that_misses_by_more_leaves_the_run_before_out_and_counts_at_once(monkeypatch):
    """R2-M1, above RELOCK_JOIN_MAX_MISS_MM: the judge's 15 mm cannot vouch for the run before at mesh accuracy. That
    run is left out; the agreeing re-lock is an ordinary confirmed one: fused at once, not held."""
    seq = _short_run_then_agrees(3.5)
    pipe, model, cloud = _pipe(monkeypatch, seq, relock_probation=True)
    with pipe:
        _run(pipe, 17)
        assert model.fused == _fused(list(range(5)) + [16])  # frame 16 at once
        _run(pipe, 60, start=17)
        pipe.finish_probation()
        rep = pipe.relock_probation
        kept = list(range(5)) + list(range(16, 60))
        assert model.fused == _fused(kept) and cloud.frames == _laser(kept) and pipe.n_tracked == len(kept)
        assert pipe.probation_dropped == list(range(6, 15))
    assert (rep["put_on"], rep["joined"], rep["proven"], rep["dropped"], rep["not_joined"]) == (1, 0, 0, 1, 1)
    assert rep["joins"] == [] and rep["joins_max_miss_mm"] is None and rep["frames_left_out"] == 9
    assert rep["places"] == [{"t_s": 0.2, "frames": 9, "at_end": False, "kind": "lost"}]


def test_an_agreeing_relock_whose_verdict_has_no_miss_does_not_join(monkeypatch):
    """R2-M1: without a miss nothing vouches for the run before: it is left out, and the re-lock (its base was that
    run) is on probation of its own; here it lasts."""
    seq = _short_run_then_agrees(None)
    pipe, model, cloud = _pipe(monkeypatch, seq, relock_probation=True)
    with pipe:
        _run(pipe, 17)
        assert model.fused == _fused(range(5))  # frame 16 held
        _run(pipe, 60, start=17)
        rep = pipe.relock_probation
        assert model.fused == _fused(list(range(5)) + list(range(16, 60)))
    assert (rep["put_on"], rep["joined"], rep["proven"], rep["dropped"], rep["not_joined"]) == (2, 0, 1, 1, 1)
    assert rep["joins"] == []


def test_a_refusal_while_a_chain_is_held_leaves_it_out_at_once(monkeypatch):
    """R2-S2: the judge refusing the next re-lock (a lost frame, ``imu_disagrees``) lets the held run go at once; an
    "agrees" after it leans on the run left out: on probation of its own."""
    seq = _script(50, lost={5}, relock={6: None})
    seq[10], seq[11] = "refused", ("relock", "agrees")
    pipe, model, cloud = _pipe(monkeypatch, seq, relock_probation=True)
    with pipe:
        _run(pipe, 11)
        rep = pipe.relock_probation
        assert rep["dropped"] == 1 and pipe.probation_dropped == [6, 7, 8, 9]  # at the refusal, not later
        _run(pipe, 12, start=11)
        assert model.fused == _fused(range(5))  # 11 held
        _run(pipe, 50, start=12)
        rep = pipe.relock_probation
        assert (rep["put_on"], rep["joined"], rep["proven"], rep["dropped"]) == (2, 0, 1, 1)
        assert model.fused == _fused(list(range(5)) + list(range(11, 50)))


def test_flicker_at_the_bound_is_one_stretch_counted_and_said_as_it_is(monkeypatch):
    """R2-S1: one-frame runs, each re-found with an "agrees", never have an interval of tracking: the chain reaches
    RELOCK_PROBATION_MAX_FRAMES (90; 30 here, to keep the frames' grey marks apart) and goes on held from its next
    frame. Each restart counts in ``put_on`` (and ``capped``), so the counts add up; the report has one place for the
    whole stretch (kind "cap"), and the warning says that tracking kept breaking up, not that it was lost again in
    several places."""
    from ohs.app.process import probation_warning

    monkeypatch.setattr(P, "RELOCK_PROBATION_MAX_FRAMES", 30)
    seq = ["first"] + ["ok"] * 4 + ["lost", ("relock", None)]
    for j in range(69):  # the misses grow: the largest is the last join's, past the ones listed
        seq += ["lost", ("relock", "agrees", round(1.0 + 0.02 * j, 2))]
    pipe, model, cloud = _pipe(monkeypatch, seq, relock_probation=True)
    with pipe:
        _run(pipe, len(seq))
        pipe.finish_probation()
        rep = pipe.relock_probation
        assert model.fused == _fused(range(5)) and pipe.n_tracked == 5
    assert (rep["put_on"], rep["capped"], rep["proven"], rep["dropped"], rep["ended_on"]) == (3, 2, 0, 0, 1)
    assert rep["put_on"] == rep["proven"] + rep["dropped"] + rep["ended_on"] + rep["capped"]
    assert rep["joined"] == 69 and rep["frames_left_out"] == 70
    # N1: the list does not grow without limit; the count and the largest miss cover every join
    assert P.RELOCK_JOINS_LISTED == 20 and len(rep["joins"]) == 20
    assert rep["joins"][0] == {"t_s": round(8 / FPS, 2), "miss_mm": 1.0} and rep["joins"][-1]["miss_mm"] == 1.38
    assert rep["joins_max_miss_mm"] == 2.36
    assert rep["places"] == [{"t_s": 0.2, "frames": 70, "at_end": True, "kind": "cap"}]
    w = probation_warning(rep)
    assert "70 frames" in w and "kept breaking up" in w and "0.2 s" in w
    for word in ("lost again", "places", "less than a second before"):
        assert word not in w, (word, w)


def test_a_capped_stretch_that_lasts_after_the_bound_keeps_its_last_part(monkeypatch):
    """R2-S1, the cap's behaviour kept: the held frames at the bound are left out, the run goes on held from its next
    frame and is proven there once it has a second of tracking (30 intervals: the last 5 flicker frames and 30 of
    the 40 steady ones; the other 10 are fused as they come). The bound is 40 here, to keep the frames' grey marks
    apart (a proof after a join needs 31 frames)."""
    monkeypatch.setattr(P, "RELOCK_PROBATION_MAX_FRAMES", 40)
    seq = ["first"] + ["ok"] * 4 + ["lost", ("relock", None)]
    for _ in range(44):
        seq += ["lost", ("relock", "agrees")]
    seq += ["ok"] * 40
    pipe, model, cloud = _pipe(monkeypatch, seq, relock_probation=True)
    with pipe:
        _run(pipe, len(seq))
        pipe.finish_probation()
        rep = pipe.relock_probation
        tracked = [k for k, s in enumerate(seq) if s != "lost"]
        assert model.fused == _fused(tracked[:5] + tracked[-45:])  # in order
    assert (rep["put_on"], rep["capped"], rep["proven"], rep["dropped"], rep["ended_on"]) == (2, 1, 1, 0, 0)
    assert rep["frames_left_out"] == 40 and rep["frames_kept"] == 5 + 30
    assert rep["places"] == [{"t_s": 0.2, "frames": 40, "at_end": False, "kind": "cap"}]


def test_a_fuse_at_given_poses_carries_the_tracked_passs_probation():
    """The laptop's finding: a pass fused at given poses (Straighten, Build the surface) tracks nothing, so its own
    report has no probation; the stage's report (the base's result report) takes the tracked pass's."""
    from ohs.app.process import carry_probation, probation_warning

    block = {"on": True, "seconds": 1.0, "put_on": 1, "dropped": 1, "frames_left_out": 16,
             "places": [{"t_s": 80.9, "frames": 16, "at_end": False, "kind": "lost"}]}
    w = probation_warning(block)
    track = {"imu": {"samples": 9, "relock_probation": block}, "failures": {"lost": 3, "relock_unproven": 16},
             "params": {"pipeline": {"mode": "markerless", "relock_probation": True}}, "warnings": [w]}
    fuse = {"imu": {"samples": 9}, "failures": {}, "params": {"pipeline": {"mode": "markerless"}}, "warnings": []}
    assert carry_probation(fuse, track) is True
    assert fuse["imu"]["relock_probation"] == block and fuse["imu"]["relock_probation"] is not block
    assert fuse["failures"] == {"relock_unproven": 16}
    assert fuse["params"]["pipeline"]["relock_probation"] is True and fuse["warnings"] == [w]
    assert carry_probation(fuse, track) is True and fuse["warnings"] == [w]  # never said twice
    # nothing when the tracked pass had the rule off, or no report
    for t in ({"imu": {}}, {"imu": {"relock_probation": {"on": False}}}, None):
        r = {"imu": {}, "failures": {}, "params": {"pipeline": {}}, "warnings": []}
        assert carry_probation(r, t) is False and r == {"imu": {}, "failures": {}, "params": {"pipeline": {}},
                                                        "warnings": []}
    # a block with nothing left out: the block and the switch, no failure, no warning
    quiet = {"imu": {"relock_probation": {"on": True, "put_on": 0, "places": []}}, "failures": {}}
    r = {"imu": {}, "failures": {}, "params": {"pipeline": {}}, "warnings": []}
    assert carry_probation(r, quiet) is True
    assert r["failures"] == {} and r["warnings"] == [] and r["params"]["pipeline"]["relock_probation"] is True


# --------------------------------------------------------------------------- process_recording (Make mesh)
N_REC = 12


@pytest.fixture(scope="module")
def rec(tmp_path_factory):
    from recordings import scan_recording

    return scan_recording(tmp_path_factory.mktemp("probation") / "rec", n_frames=N_REC, image_size=(640, 400),
                          realistic=True, seed=4, depth_every=0)


def _rewrite(monkeypatch, times, lost, relock):
    """The tracker's results at chosen frames (by time) rewritten: ``lost`` frames lost, ``relock`` frames re-locks
    without a vote. Only what the pipeline reads is changed (the tracker's model is not)."""
    from ohs.track.markerless import MarkerlessTracker

    orig = MarkerlessTracker.track
    lost_t = {round(float(times[k]), 6) for k in lost}
    relock_t = {round(float(times[k]), 6) for k in relock}

    def track(self, depth_mm, intensity=None, t=None, R_prior=None, alt_depth=None):
        res = orig(self, depth_mm, intensity, t, R_prior, alt_depth)
        key = round(float(t), 6)
        if key in lost_t:
            res.ok = False
            res.info["reason"] = "few_inliers"
        elif key in relock_t and res.ok:
            res.info["lost_frames"] = 1
            res.info["imu_judge"] = {"vote": None, "why": "no base pose"}
        return res

    monkeypatch.setattr(MarkerlessTracker, "track", track)


def test_make_mesh_reports_and_marks_what_probation_left_out(rec, tmp_path, monkeypatch):
    from ohs.app.process import ProcessParams, process_recording
    from ohs.io.recording import RecordingReader
    from ohs.track.posegraph import read_trajectory

    times = RecordingReader(rec).times()
    dt = float(np.median(np.diff(times)))
    # frames 3 and 6 lost; 4 and 7 re-lock unconfirmed; 4-5 lost again (dropped), 7-11 last 2.5 intervals (proven)
    monkeypatch.setattr(P, "RELOCK_PROBATION_S", 2.5 * dt)
    _rewrite(monkeypatch, times, lost={3, 6}, relock={4, 7})
    base = ProcessParams(export=("ply",), health=False)
    rep_on = process_recording(rec, tmp_path / "on", params=base)
    assert rep_on["frames"]["processed"] == N_REC
    block = rep_on["imu"]["relock_probation"]
    assert (block["put_on"], block["proven"], block["dropped"], block["ended_on"]) == (2, 1, 1, 0)
    assert block["frames_left_out"] == 2 and block["frames_kept"] == 4  # 7-9 held until 10 proved it, 10 with them
    assert rep_on["frames"]["tracked"] == N_REC - 4  # 3 and 6 lost, 4 and 5 left out
    traj = read_trajectory(tmp_path / "on" / "trajectory.csv")
    assert [ok for _, _, ok, _ in traj] == [k not in (3, 4, 5, 6) for k in range(N_REC)]
    rows = {r["index"]: r for r in rep_on["per_frame"]}
    idx = RecordingReader(rec).indices
    for k in (4, 5):
        r = rows[int(idx[k])]
        assert r["ok"] is False and r["probation"] == "dropped" and r["reason"] == "relock_unproven"
    on_disk = json.loads((tmp_path / "on" / "report.json").read_text(encoding="utf-8"))
    assert on_disk["imu"]["relock_probation"] == block
    # the report adds up: the frames left out are counted with the failures
    assert rep_on["failures"].get("relock_unproven") == 2
    assert rep_on["frames"]["processed"] - rep_on["frames"]["tracked"] == sum(rep_on["failures"].values())
    assert rep_on["params"]["pipeline"]["relock_probation"] is True
    # ... and the user is told
    said = [w for w in rep_on["warnings"] if "left out of the mesh" in w]
    assert len(said) == 1 and "2 frames" in said[0] and "one place" in said[0]

    # a later stage fuses at the poses of trajectory.csv's tracked frames (ohs.server.processing, _current_poses):
    # the frames left out are not among them
    poses = {i: T for i, _, ok, T in read_trajectory(tmp_path / "on" / "trajectory.csv") if ok}
    rep_fuse = process_recording(rec, tmp_path / "fuse", params=ProcessParams(export=("ply",), health=False),
                                 poses=poses)
    fused = {r["index"] for r in rep_fuse["per_frame"]}
    assert fused == {int(idx[k]) for k in range(N_REC) if k not in (3, 4, 5, 6)}
    assert "relock_probation" not in rep_fuse["imu"] and not any("left out of the mesh" in w
                                                                 for w in rep_fuse["warnings"])

    rep_off = process_recording(rec, tmp_path / "off", params=ProcessParams(
        export=("ply",), health=False, pipeline=PipelineParams(relock_probation=False)))
    assert "relock_probation" not in rep_off["imu"] and "relock_probation" not in rep_off["params"]["pipeline"]
    assert "relock_unproven" not in rep_off["failures"]
    assert not any("left out of the mesh" in w for w in rep_off["warnings"])
    assert rep_off["frames"]["tracked"] == N_REC - 2
    traj = read_trajectory(tmp_path / "off" / "trajectory.csv")
    assert [ok for _, _, ok, _ in traj] == [k not in (3, 6) for k in range(N_REC)]


def test_make_mesh_says_the_switch_was_on_when_nothing_was_left_out(rec, tmp_path):
    from ohs.app.process import ProcessParams, process_recording

    rep = process_recording(rec, tmp_path / "on", params=ProcessParams(export=("ply",), health=False))
    block = rep["imu"]["relock_probation"]
    assert block["on"] is True and block["put_on"] == block["frames_left_out"] == 0 and block["places"] == []
    assert rep["params"]["pipeline"]["relock_probation"] is True
    assert "relock_unproven" not in rep["failures"]
    assert not any("left out of the mesh" in w for w in rep["warnings"])


def test_the_warning_names_three_places_and_counts_the_rest():
    """With more than three places the seconds belong to the times, not to the count that follows."""
    from ohs.app.process import probation_warning

    places = [{"t_s": t, "frames": 1, "at_end": False, "kind": "lost"} for t in (81.0, 81.5, 81.7, 82.0, 82.6)]
    said = probation_warning({"on": True, "places": places})
    assert "in 5 places (at 81.0, 81.5 and 81.7 s into the scan, and 2 more) tracking" in said
    assert "more s into" not in said
