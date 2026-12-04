"""The app's scan session (ohs.server.session.ScanSession) and its recording, without the server or a device.

Review 1 (2026-12-03): F1, frames that can not be written (a full or unplugged disk) are said to the user at once,
once, and the scan goes on; the Stop summary does not count them as recorded. F3, frames the camera skipped while
recording are counted, in the live numbers and the Stop summary, as the command line does.

The live pipeline is the stub of tests/test_app_live.py (only its parameters are made here: the processing thread
is not started, the recording is opened as ``start()`` opens it).
"""
from __future__ import annotations

import time

import cv2
import numpy as np
import pytest

from ohs.app.config import Config
from ohs.io.recording import RecordingReader
from ohs.sim.nominal import nominal_calibration
from ohs.types import StereoFrame
from test_app_live import make_stub_pipeline, stub_modules


class _Hub:
    def publish_binary(self, *a, **k) -> None:
        pass

    def publish_json(self, *a, **k) -> None:
        pass

    def wants(self, *a, **k) -> bool:
        return False


@pytest.fixture(params=["camera"])
def session(tmp_path, request):
    from ohs.server.session import ScanSession

    notes: list[tuple[str, str, str]] = []
    # the studio's meta: "device" the source, "replay_of" for a recording read from disk (replay, simulator)
    meta = {"device": request.param}
    if request.param != "camera":
        meta["replay_of"] = str(tmp_path / "some-recording")
    with stub_modules(pipeline=make_stub_pipeline()):
        s = ScanSession(calib=nominal_calibration((160, 100)), mode="markerless", rec_dir=tmp_path / "scan" / "rec",
                        project_id="p", scan_id="s", cfg=Config(), hub=_Hub(), use_imu=False, use_lasers=False,
                        meta=meta, notify=lambda level, msg: notes.append((level, msg, s.state)))
        s._start_recording()  # as start() does once the live processing is up
        s.notes = notes
        try:
            yield s
        finally:
            s.stop()


_IMG = np.random.default_rng(0).integers(0, 255, (100, 160), dtype=np.uint8)


def _frame(i: int) -> StereoFrame:
    return StereoFrame(i, 10.0 + i / 60, _IMG, _IMG)


def test_frames_that_can_not_be_written_are_said_at_once_and_once(session, monkeypatch, tmp_path):
    monkeypatch.setattr(cv2, "imwrite", lambda *a, **k: False)
    i = 0
    t0 = time.perf_counter()
    while not session.notes and time.perf_counter() - t0 < 10.0:
        session.on_frame(_frame(i), time.perf_counter())
        i += 1
        time.sleep(0.02)
    assert session.notes, "no word while recording"
    for _ in range(10):  # more failures: no second notice
        session.on_frame(_frame(i), time.perf_counter())
        i += 1
        time.sleep(0.02)
    assert len(session.notes) == 1
    level, msg, state = session.notes[0]
    assert level == "error" and state == "scanning" and "disk" in msg  # said while scanning; the scan goes on
    assert session.state == "scanning"
    summary = session.stop()
    assert summary["n_frames"] == 0 and summary["frames_not_written"] == i and summary["error"]
    meta = RecordingReader(tmp_path / "scan" / "rec").meta
    assert meta["n_frames_failed"] == i


def test_a_complete_scan_says_nothing_and_counts_every_frame(session):
    for i in range(5):
        session.on_frame(_frame(i), time.perf_counter())
    summary = session.stop()
    assert session.notes == [] and summary["n_frames"] == 5 and summary["frames_not_written"] == 0
    assert summary["error"] is None


def test_frames_the_camera_skipped_while_recording_are_counted(session):
    for i in (0, 1, 5, 6):  # 2, 3, 4 skipped
        session.on_frame(_frame(i), time.perf_counter())
    assert session.live_stats()["camera_skipped"] == 3
    session.pause()
    session.on_frame(_frame(10), time.perf_counter())  # not recorded: the gaps around it are not the recording's
    session.resume()
    for i in (20, 21, 23):  # 22 skipped
        session.on_frame(_frame(i), time.perf_counter())
    assert session.live_stats()["camera_skipped"] == 4
    assert session.stop()["camera_skipped"] == 4


def test_frames_not_written_is_left_out_when_the_close_gave_no_count(session, monkeypatch):
    """ENGINE_PLAN SR7 review: closing the recording failed, so how many frames could not be saved is not known: the
    summary leaves the count out (absent: not known), never a 0 that says none were lost."""
    for i in range(3):
        session.on_frame(_frame(i), time.perf_counter())

    def broken(**_meta):
        raise OSError("the disk went away")

    monkeypatch.setattr(session._recorder, "close", broken)
    summary = session.stop()
    assert "frames_not_written" not in summary, summary


def test_frames_not_written_is_left_out_without_a_recording(session):
    rec, session._recorder = session._recorder, None  # as if the recording never opened
    summary = session.stop()
    rec.close()
    assert "frames_not_written" not in summary, summary


@pytest.mark.parametrize("session", ["replay", "sim"], indirect=True)
def test_a_replay_re_emits_its_indices_and_skips_nothing(session):
    """Second review: a replayed recording (or the simulator's) gives the indices it was recorded with; their gaps
    are not the camera's."""
    for i in (0, 1, 5, 6):
        session.on_frame(_frame(i), time.perf_counter())
    assert session.live_stats()["camera_skipped"] == 0
    summary = session.stop()
    assert summary["camera_skipped"] == 0 and summary["n_frames"] == 4
