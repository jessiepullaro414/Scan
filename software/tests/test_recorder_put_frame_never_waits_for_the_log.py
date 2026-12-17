"""``Recorder.put_frame`` runs in the camera's thread and never waits for the log (rec_holes, 2026-12-17).

The owner's scans of 16 December lost 0.43 s and 0.92 s of camera frames at the very moment the recorder logged "121
frames are waiting to be written" from the camera's thread: the drive was held, so the write into studio.log waited,
and the camera (which keeps only its newest frame) dropped every frame meanwhile. Here a log handler that is held
stands in for the drive: put_frame must return all the same, and the line is still said once the log takes it.
Made-up frames; the bound below is a guard against "blocked until released", not a speed limit.
"""
from __future__ import annotations

import logging
import threading

import cv2
import numpy as np
import pytest

from ohs.app import live
from ohs.types import StereoFrame

BLOCKED = 20.0  # s: put_frame waits until the held log is released; a free one returns in microseconds


class HeldHandler(logging.Handler):
    """A log that takes nothing until ``gate`` is set (as a log file on a held drive)."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.gate = threading.Event()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.gate.wait(60)
        self.lines.append(record.getMessage())


@pytest.fixture
def held_log():
    h = HeldHandler()
    lg = logging.getLogger(live.log.name)
    old_level = lg.level
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    yield h
    h.gate.set()
    lg.removeHandler(h)
    lg.setLevel(old_level)


@pytest.fixture
def held_disk(monkeypatch):
    release = threading.Event()
    real = cv2.imwrite

    def held(*a, **k):
        release.wait(60)
        return real(*a, **k)

    monkeypatch.setattr(cv2, "imwrite", held)
    yield release
    release.set()


def _put_all(rec: live.Recorder, n: int) -> tuple[threading.Thread, list[bool]]:
    img = np.zeros((8, 8), np.uint8)
    taken: list[bool] = []

    def camera() -> None:
        for i in range(n):
            taken.append(rec.put_frame(StereoFrame(i, 10.0 + i / 60, img, img)))

    th = threading.Thread(target=camera, name="test-camera", daemon=True)
    th.start()
    th.join(BLOCKED)
    return th, taken


def test_the_backlog_warning_does_not_hold_the_camera(tmp_path, monkeypatch, held_log, held_disk):
    monkeypatch.setattr(live.Recorder, "BACKLOG_WARN", 10)
    rec = live.Recorder(tmp_path / "r")
    try:
        th, taken = _put_all(rec, 40)
        assert not th.is_alive(), f"put_frame waited for the log: {len(taken)} of 40 frames put"
        assert taken == [True] * 40
    finally:
        held_log.gate.set()
        held_disk.set()
        s = rec.close()
    assert s["n_frames"] == 40 and s["error"] is None
    th.join(5)
    _wait_for_line(held_log, "frames are waiting to be written")


def test_the_stop_at_the_budget_does_not_hold_the_camera(tmp_path, held_log, held_disk):
    rec = live.Recorder(tmp_path / "r", max_bytes=64 * 2 * 8 * 8)  # 64 frames of 8x8 pairs
    try:
        th, taken = _put_all(rec, 100)
        assert not th.is_alive(), f"put_frame waited for the log: {len(taken)} of 100 frames put"
        k = taken.count(True)  # the 64 the budget holds, and those the held writer took before it waited
        assert rec.stopped is not None and 64 <= k < 100 and taken == [True] * k + [False] * (100 - k)
    finally:
        held_log.gate.set()
        held_disk.set()
        s = rec.close()
    assert s["n_frames"] == k and s["n_refused"] == 100 - k
    _wait_for_line(held_log, "Recording stopped: the disk could not keep up")


def _wait_for_line(h: HeldHandler, text: str) -> None:
    """The line is said all the same, once the log takes it (it is written from a thread of its own)."""
    for _ in range(500):
        if any(text in m for m in h.lines):
            break
        threading.Event().wait(0.01)
    assert sum(text in m for m in h.lines) == 1
