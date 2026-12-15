"""ohs.app.live.Recorder: closing never hangs on a disk that stopped answering, and nothing it refuses goes uncounted.

* ``close()`` gives up when the writing makes no progress for ``RECORDER_CLOSE_TIMEOUT_S`` (made short here): the
  summary's ``error`` says the recording is not finished, ``meta.json`` says so (``incomplete``,
  ``writer_unfinished``, with the real counts), :func:`live.recording_unfinished` says so to the app, and when the
  disk answers again the recording is finished after all and the note goes.
* A ``write_calibration`` that fails after the writer opened its files closes the writer; so does a failure of the
  close's own bookkeeping.
* IMU samples and events refused after the stop at the budget are counted in ``meta.json`` beside the frames; the
  control board's lost IMU samples given to ``close(imu_link=...)`` go to ``meta.json`` ``imu_link``.
* The preview's exposure key says when the camera was too busy to take the exposure.

A fake disk (``cv2.imwrite`` held, or a writer call held) and made-up frames; no camera, no board."""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ohs.app import live
from ohs.io import recording
from ohs.io.recording import RecordingReader, RecordingWriter
from ohs.types import Event, ImuSample, StereoFrame

IMG = np.full((32, 32), 7, np.uint8)
FRAME_BYTES = 2 * IMG.nbytes
STUDIO_SCAN = {"purpose": "scan", "app": "OpenHandScan Studio"}


def _frame(i: int) -> StereoFrame:
    return StereoFrame(i, 10.0 + i / 60.0, IMG.copy(), IMG.copy())


def _imu(t: float) -> ImuSample:
    return ImuSample(t, t, np.zeros(3), np.array([0.0, 0.0, 9.81]))


def _close_within(rec, seconds: float, **meta) -> dict:
    out: dict = {}
    th = threading.Thread(target=lambda: out.update(rec.close(**meta)), daemon=True)
    th.start()
    th.join(seconds)
    assert not th.is_alive(), f"close() did not return within {seconds} s"
    return out


def _meta(path) -> dict:
    return json.loads((path / "meta.json").read_text(encoding="utf-8"))


def _wait_for(cond, seconds: float = 10.0) -> bool:
    """Poll ``cond`` (a background thread's result) for at most ``seconds``. A meta.json read while another thread
    replaces it can fail on Windows (in use, gone for a moment, half read): that counts as not yet."""
    def ok() -> bool:
        try:
            return bool(cond())
        except (OSError, ValueError):
            return False

    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        if ok():
            return True
        time.sleep(0.02)
    return ok()


def _meta_now(path) -> dict:
    """meta.json, read while another thread may be replacing it."""
    out: dict = {}
    assert _wait_for(lambda: out.update(_meta(path)) is None)
    return out


@pytest.fixture
def held_disk(monkeypatch):
    """Frame files are not written until released (``release.set()``)."""
    release = threading.Event()
    real = cv2.imwrite

    def held(*a, **k):
        release.wait(30)
        return real(*a, **k)

    monkeypatch.setattr(cv2, "imwrite", held)
    yield release
    release.set()


@pytest.fixture
def release():
    """Set at the end of the test whatever happens: no thread is left waiting with the folder's files open."""
    ev = threading.Event()
    yield ev
    ev.set()


@pytest.fixture
def plenty_of_disk(monkeypatch):
    monkeypatch.setattr(live, "_free_bytes", lambda path: 10 * live.UNCOMPRESSED_MIN_FREE_BYTES)


# ----------------------------------------------------------------------------------- close is bounded
def test_close_returns_when_the_frame_files_stop_being_written(tmp_path, held_disk, monkeypatch, plenty_of_disk):
    monkeypatch.setattr(live, "RECORDER_CLOSE_TIMEOUT_S", 0.3, raising=False)
    path = tmp_path / "r"
    rec = live.Recorder(path, meta=dict(STUDIO_SCAN))
    # no more frames than the writer takes in flight (twice its workers; 2 on a one-core PC) while the disk is held
    n = min(5, rec.writer._max_in_flight)
    for i in range(n):
        assert rec.put_frame(_frame(i))
    rec.put_imu([_imu(10.0), _imu(10.01)])
    assert _wait_for(lambda: rec.writer.n_handed == n and rec.n_imu == 2)  # all with the writer before the close
    s = _close_within(rec, 10.0, mode="test")
    assert s["error"] is not None and s["error"].startswith("Recording not finished:")
    assert s["unfinished"] == s["error"]
    assert "Check that the drive is plugged in and awake" in s["error"]
    assert live.recording_unfinished(path) and live.recording_unfinished(str(path) + os.sep)
    assert _wait_for(lambda: "writer_unfinished" in _meta(path))  # written beside, the writer is stuck
    m = _meta_now(path)
    assert m["incomplete"] is True and m["writer_unfinished"]["text"] == s["error"]
    assert m["writer_unfinished"]["frames_handed"] == n and m["writer_unfinished"]["pid"] == os.getpid()
    assert m["n_frames"] == n and m["n_imu"] == 2 and m["mode"] == "test"  # the real counts, not the start's 0
    assert not recording.needs_compaction(path)  # the compactor leaves it alone while its writer is alive
    # the disk answers again: the recording is finished after all, and meta.json no longer says it is not
    held_disk.set()
    assert _wait_for(lambda: _meta(path).get("n_frames") == n and "writer_unfinished" not in _meta(path))
    assert _wait_for(lambda: not live.recording_unfinished(path))
    m = _meta_now(path)
    assert "incomplete" not in m and m["mode"] == "test" and m["purpose"] == "scan"
    assert recording.needs_compaction(path)  # a finished pgm recording: compacted as usual
    r = RecordingReader(path)
    assert len(r) == n and np.array_equal(r.frame(n - 1).left, IMG)
    assert rec.close() == rec.summary()  # a second close returns at once


def test_close_returns_when_the_recorder_thread_is_stuck_in_a_write(tmp_path, monkeypatch, release):
    monkeypatch.setattr(live, "RECORDER_CLOSE_TIMEOUT_S", 0.3, raising=False)
    rec = live.Recorder(tmp_path / "r")
    real = rec.writer.write_imu

    def stuck(samples):  # a CSV write that the drive does not answer (a USB drive pulled or asleep)
        release.wait(30)
        real(samples)

    rec.writer.write_imu = stuck
    rec.put_frame(_frame(0))
    rec.put_imu([_imu(10.0)])
    rec.put_frame(_frame(1))
    t0 = time.perf_counter()
    s = _close_within(rec, 10.0)
    assert time.perf_counter() - t0 < 5.0
    assert s["error"].startswith("Recording not finished:")
    assert _wait_for(lambda: _meta(tmp_path / "r").get("incomplete") is True)
    release.set()
    assert _wait_for(lambda: _meta(tmp_path / "r").get("n_frames") == 2)
    assert _wait_for(lambda: "writer_unfinished" not in _meta(tmp_path / "r"))
    assert len(RecordingReader(tmp_path / "r")) == 2


def test_a_slow_disk_that_keeps_writing_is_waited_for(tmp_path, monkeypatch):
    """The bound is on progress, not on the whole close: a queue that takes longer than the bound to write, a frame
    at a time, is written whole and the summary has no error."""
    monkeypatch.setattr(live, "RECORDER_CLOSE_TIMEOUT_S", 1.0, raising=False)
    lock = threading.Lock()
    real = cv2.imwrite

    def slow(*a, **k):
        with lock:
            time.sleep(0.05)
            return real(*a, **k)

    monkeypatch.setattr(cv2, "imwrite", slow)
    rec = live.Recorder(tmp_path / "r")
    for i in range(40):  # about 2 s of writing: twice the bound, a step 20 times shorter than it
        assert rec.put_frame(_frame(i))
    s = _close_within(rec, 60.0)
    assert s["error"] is None and s["n_frames"] == 40 and s.get("unfinished") is None
    m = _meta(tmp_path / "r")
    assert m["n_frames"] == 40 and "writer_unfinished" not in m and "incomplete" not in m


def test_slow_steps_of_the_writers_own_close_count_as_progress(tmp_path, monkeypatch):
    """The writer's close has steps of its own (the PNG pool, the frame rows, meta.json flushed to the disk and
    renamed): each one done is progress, so a busy drive whose close takes longer than the bound, a step at a time, is
    waited for. Four steps of 0.8 s (3.2 s in all) against a 2 s bound: without the steps counted it gives up after
    2 s; with them no wait between two steps comes near the bound."""
    monkeypatch.setattr(live, "RECORDER_CLOSE_TIMEOUT_S", 2.0, raising=False)
    step_s = 0.8
    real_rows, real_fsync, real_replace = RecordingWriter._write_done_rows, os.fsync, os.replace

    def slow_rows(self):
        if self._closed:
            time.sleep(step_s)
        return real_rows(self)

    def slow_fsync(fd):
        time.sleep(step_s)
        return real_fsync(fd)

    def slow_replace(src, dst, *a, **k):
        if os.path.basename(os.fspath(dst)) == "meta.json":
            time.sleep(step_s)
        return real_replace(src, dst, *a, **k)

    rec = live.Recorder(tmp_path / "r")
    for i in range(3):
        rec.put_frame(_frame(i))
    assert _wait_for(lambda: rec.writer.n_writes_done == 3)
    pool = rec.writer._pool
    real_shutdown = pool.shutdown

    def slow_shutdown(*a, **k):
        time.sleep(step_s)
        return real_shutdown(*a, **k)

    pool.shutdown = slow_shutdown
    monkeypatch.setattr(RecordingWriter, "_write_done_rows", slow_rows)
    monkeypatch.setattr(os, "fsync", slow_fsync)
    monkeypatch.setattr(os, "replace", slow_replace)
    t0 = time.perf_counter()
    s = _close_within(rec, 60.0)
    assert time.perf_counter() - t0 > 2.0  # the close took longer than the bound, and was waited for
    assert s["error"] is None and s["unfinished"] is None
    assert _meta(tmp_path / "r")["n_frames"] == 3


def test_a_failed_calibration_write_closes_the_writer(tmp_path, monkeypatch):
    made: list[RecordingWriter] = []

    class Spy(RecordingWriter):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

    class BadCalib:
        def save(self, path):
            raise OSError("the drive is full")

    monkeypatch.setattr(live, "RecordingWriter", Spy)
    with pytest.raises(OSError, match="the drive is full"):
        live.Recorder(tmp_path / "r", calib=BadCalib())
    assert len(made) == 1 and made[0]._closed
    assert made[0]._frames.closed and made[0]._imu.closed and made[0]._events.closed
    shutil.rmtree(tmp_path / "r")  # no file of the folder is held open (Windows refuses otherwise)


def test_a_failure_in_the_close_bookkeeping_still_closes_the_writer(tmp_path):
    rec = live.Recorder(tmp_path / "r")
    rec.put_frame(_frame(0))

    def broken(**kw):
        raise RuntimeError("the metadata could not be updated")

    rec.writer.update_meta = broken
    s = _close_within(rec, 30.0)
    assert s["error"] is not None and "the metadata could not be updated" in s["error"]
    assert rec.writer._closed and rec.writer._frames.closed
    shutil.rmtree(tmp_path / "r")  # no file of the folder is held open


# ----------------------------------------------------------------------------------- what is refused is counted
def test_imu_and_events_refused_after_the_stop_are_counted(tmp_path, held_disk):
    rec = live.Recorder(tmp_path / "r", max_bytes=5 * FRAME_BYTES, max_seconds=1e9)
    took = [rec.put_frame(_frame(i)) for i in range(20)]
    assert rec.stopped is not None and not all(took)
    for k in range(4):
        rec.put_imu([_imu(11.0 + k), _imu(11.0 + k + 0.5)])
    rec.put_event(Event(11.0, "button", "down"))
    rec.put_event(Event(11.5, "button", "up"))
    rec.put_imu([])  # nothing offered, nothing refused
    held_disk.set()
    s = _close_within(rec, 30.0, imu_link={"imu_dropped": 3, "imu_gaps": 2})
    assert s["n_imu_refused"] == 8 and s["n_events_refused"] == 2
    st = _meta(tmp_path / "r")["recording_stopped"]
    assert st["frames_refused"] == took.count(False)
    assert st["imu_refused"] == 8 and st["events_refused"] == 2
    assert _meta(tmp_path / "r")["imu_link"] == {"imu_dropped": 3, "imu_gaps": 2}


def test_imu_link_counts_are_kept_cleanly(tmp_path):
    rec = live.Recorder(tmp_path / "a")
    _close_within(rec, 30.0, imu_link=None)  # no control board: nothing written
    assert "imu_link" not in _meta(tmp_path / "a")
    rec = live.Recorder(tmp_path / "b")
    _close_within(rec, 30.0, imu_link={"imu_dropped": 4.0, "imu_gaps": "x", "other": 1})
    assert _meta(tmp_path / "b")["imu_link"] == {"imu_dropped": 4, "imu_gaps": None}  # "x": not known
    assert live.imu_link_delta({"imu_dropped": 10, "imu_gaps": 1, "lines": 5},
                               {"imu_dropped": 13, "imu_gaps": 1, "lines": 9}) == {"imu_dropped": 3, "imu_gaps": 0}
    assert live.imu_link_delta(None, {"imu_dropped": 2, "imu_gaps": 1}) == {"imu_dropped": 2, "imu_gaps": 1}
    assert live.imu_link_delta({"imu_dropped": 2}, None) is None
    # a count the board does not report is not known (None), never "none lost" (0)
    assert live.imu_link_delta({"imu_dropped": 1}, {"imu_dropped": 4}) == {"imu_dropped": 3, "imu_gaps": None}
    # a board opened again since the start (its counts start at 0): the counts since then
    assert live.imu_link_delta({"imu_dropped": 9, "imu_gaps": 9}, {"imu_dropped": 1, "imu_gaps": 0}) == \
        {"imu_dropped": 1, "imu_gaps": 0}


# ----------------------------------------------------------------------------------- the preview's exposure key
def _exposure_session(sent):
    said: list[str] = []
    cam = SimpleNamespace(set_exposure=lambda v: sent)
    s = SimpleNamespace(camera_info={"backend": "MSMF"}, exposure=-7.0, camera=cam, replay=False, flash=said.append)
    return s, said


def test_an_exposure_the_busy_camera_did_not_take_is_said_and_not_kept():
    s, said = _exposure_session(False)
    live.LiveSession.change_exposure(s, 1)
    assert s.exposure == -7.0
    assert said == ["exposure not sent: the camera is busy. Try again in a moment"]
    for sent in (True, None):  # taken (a real camera) or no answer (a replay, a stand-in): as before
        s, said = _exposure_session(sent)
        live.LiveSession.change_exposure(s, 1)
        assert s.exposure == -6.0 and said[0].startswith("exposure -6 = ")
