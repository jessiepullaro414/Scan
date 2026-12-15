"""An uncompressed recording (``.pgm`` frame files) is compacted to PNG files afterwards, safely at every moment.

``ohs.io.recording.compact_recording`` and ``RecordingCompactor`` (module docstring, "Frame files"): each frame's PNG
(level 1) is written to a temporary name and renamed; ``frames.csv`` is replaced whole only when every listed frame
has its PNG; then the pgm files go and ``meta.json`` says ``frame_format`` "png" and what was saved. An interrupted
run leaves a recording that reads bit for bit the same and goes on next time. Recordings without ``frame_format``
(every one made before) are never touched. The background compactor works only while the app is idle and stops
within a frame when it is not.
"""
from __future__ import annotations

import csv
import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from ohs.io import recording as rmod
from ohs.io.recording import RecordingReader, RecordingWriter
from ohs.types import StereoFrame


def _frames(n: int, w: int = 96, h: int = 40, seed: int = 0) -> list[StereoFrame]:
    rng = np.random.default_rng(seed)
    # smooth images, so the PNG files are much smaller than the pgm files (as camera frames are)
    base = np.add.outer(np.arange(h), np.arange(w)).astype(np.uint8)
    return [StereoFrame(i, 100.0 + i / 60.0, base + np.uint8(i), (base // 2 + rng.integers(0, 2, (h, w))).astype(np.uint8))
            for i in range(n)]


def _write(path: Path, frames, fmt: str | None = "pgm", switch_at: int | None = None) -> Path:
    with RecordingWriter(path, frame_format=fmt, purpose="scan", app="OpenHandScan Studio") as w:
        for k, f in enumerate(frames):
            if switch_at is not None and k == switch_at:
                w.use_png("test")
            w.write_frame(f)
    return path


def _files(rec: Path) -> list[str]:
    with open(rec / "frames.csv", newline="", encoding="utf-8") as fh:
        return [row["file"] for row in csv.DictReader(fh)]


def _meta(rec: Path) -> dict:
    return json.loads((rec / "meta.json").read_text(encoding="utf-8"))


def _same(rec: Path, frames) -> None:
    r = RecordingReader(rec)
    assert len(r) == len(frames)
    for k, f in enumerate(frames):
        g = r.frame(k)
        assert g.index == f.index and np.array_equal(g.left, f.left) and np.array_equal(g.right, f.right)


def _on_disk(rec: Path) -> list[str]:
    return sorted(p.name for p in (rec / "frames").iterdir())


# --------------------------------------------------------------------------- compact_recording
def test_a_pgm_recording_becomes_png_files_with_the_same_pixels(tmp_path):
    frames = _frames(7)
    rec = _write(tmp_path / "r", frames)
    rows_before = (rec / "frames.csv").read_text(encoding="utf-8")
    assert rmod.needs_compaction(rec)
    res = rmod.compact_recording(rec)
    assert res["done"] and res["frames"] == 7 and res["bytes_after"] < res["bytes_before"]
    assert _files(rec) == [f"{i:06d}.png" for i in range(7)]
    assert _on_disk(rec) == [f"{i:06d}.png" for i in range(7)]
    # the rows are the same but the file name (index, time stamp, line ends)
    assert (rec / "frames.csv").read_text(encoding="utf-8") == rows_before.replace(".pgm", ".png")
    m = _meta(rec)
    assert m["frame_format"] == "png" and m["compacted"]["frames"] == 7 and m["n_frames"] == 7
    assert not rmod.needs_compaction(rec)
    _same(rec, frames)
    # level 1, as a scan's PNG files are written today
    ok, ref = cv2.imencode(".png", frames[0].to_sbs(), [cv2.IMWRITE_PNG_COMPRESSION, 1])
    assert ok and (rec / "frames" / "000000.png").read_bytes() == ref.tobytes()


def test_a_recording_made_before_is_never_touched(tmp_path):
    frames = _frames(3)
    rec = _write(tmp_path / "r", frames, fmt=None)
    before = {p.name: p.read_bytes() for p in rec.rglob("*") if p.is_file()}
    assert not rmod.needs_compaction(rec)
    assert rmod.compact_recording(rec)["done"] is False
    assert rmod.find_uncompressed(tmp_path) == []
    assert {p.name: p.read_bytes() for p in rec.rglob("*") if p.is_file()} == before


def test_a_mixed_recording_converts_its_pgm_frames_only(tmp_path):
    frames = _frames(6)
    rec = _write(tmp_path / "r", frames, switch_at=3)
    png_before = (rec / "frames" / "000004.png").read_bytes()
    res = rmod.compact_recording(rec)
    assert res["done"] and res["frames"] == 3
    assert _files(rec) == [f"{i:06d}.png" for i in range(6)] == _on_disk(rec)
    assert (rec / "frames" / "000004.png").read_bytes() == png_before
    _same(rec, frames)


def test_stopped_part_way_the_recording_reads_the_same_and_goes_on_later(tmp_path):
    frames = _frames(9)
    rec = _write(tmp_path / "r", frames)
    asked = {"n": 0}

    def stop_after_four() -> bool:
        asked["n"] += 1
        return asked["n"] > 4

    res = rmod.compact_recording(rec, should_stop=stop_after_four, workers=1)
    assert res["stopped"] and not res["done"]
    assert _files(rec) == [f"{i:06d}.pgm" for i in range(9)]  # frames.csv untouched
    assert all((rec / "frames" / f"{i:06d}.pgm").exists() for i in range(9))
    assert rmod.needs_compaction(rec)
    _same(rec, frames)
    res = rmod.compact_recording(rec)
    assert res["done"] and _files(rec) == [f"{i:06d}.png" for i in range(9)] == _on_disk(rec)
    _same(rec, frames)


def test_a_power_cut_mid_way_leaves_a_readable_recording_and_bad_pngs_are_made_again(tmp_path):
    """What a cut can leave: a temporary file, a PNG that is cut short, a PNG of other pixels. None is listed."""
    frames = _frames(5)
    rec = _write(tmp_path / "r", frames)
    (rec / "frames" / "000000.png.tmp").write_bytes(b"\x89PNG half")
    (rec / "frames" / "000001.png").write_bytes(b"\x89PNG cut short")
    cv2.imwrite(str(rec / "frames" / "000002.png"), np.zeros_like(frames[2].to_sbs()))
    _same(rec, frames)  # the reader reads the pgm files frames.csv lists
    res = rmod.compact_recording(rec)
    assert res["done"]
    assert _on_disk(rec) == [f"{i:06d}.png" for i in range(5)]
    _same(rec, frames)


def test_busy_again_after_the_list_was_replaced_the_pgm_files_stay_until_the_next_run(tmp_path):
    frames = _frames(4)
    rec = _write(tmp_path / "r", frames)
    calls = {"n": 0}

    def busy_at_the_end() -> bool:  # 4 frames, then the check after frames.csv is replaced
        calls["n"] += 1
        return calls["n"] > 4

    res = rmod.compact_recording(rec, should_stop=busy_at_the_end)
    assert res["stopped"] and _files(rec) == [f"{i:06d}.png" for i in range(4)]
    assert all((rec / "frames" / f"{i:06d}.pgm").exists() for i in range(4))  # a reader that listed them has them
    _same(rec, frames)
    assert rmod.needs_compaction(rec)
    res = rmod.compact_recording(rec)
    assert res["done"] and res["frames"] == 4 and _on_disk(rec) == [f"{i:06d}.png" for i in range(4)]


def test_a_recording_whose_frames_were_freed_is_left_alone(tmp_path):
    rec = _write(tmp_path / "r", _frames(2))
    (rec / "frames.csv").unlink()  # "keep the result only": the recording's frames.csv goes first
    assert not rmod.needs_compaction(rec)
    assert rmod.compact_recording(rec)["done"] is False


def test_at_most_two_threads_at_a_low_priority(tmp_path, monkeypatch):
    names: set[str] = set()
    lowered: list[str] = []
    real = rmod._convert_one

    def spy(src):
        names.add(threading.current_thread().name)
        return real(src)

    monkeypatch.setattr(rmod, "_convert_one", spy)
    monkeypatch.setattr(rmod, "_lower_priority", lambda: lowered.append(threading.current_thread().name))
    rec = _write(tmp_path / "r", _frames(12))
    assert rmod.compact_recording(rec, workers=8)["done"]
    assert 1 <= len(names) <= 2 and all(n.startswith("rec-compact") for n in names)
    assert set(lowered) >= names


# --------------------------------------------------------------------------- the background compactor
def _project_recording(root: Path, frames, name: str = "s1") -> Path:
    return _write(root / "p1" / "scans" / name / "recording", frames)


def _wait(cond, timeout: float = 20.0) -> bool:
    t_end = time.monotonic() + timeout
    while time.monotonic() < t_end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_the_compactor_waits_while_the_app_is_busy_and_works_when_idle(tmp_path, caplog):
    frames = _frames(6)
    rec = _project_recording(tmp_path, frames)
    old = _write(tmp_path / "p1" / "scans" / "s0" / "recording", frames, fmt=None)
    idle = {"v": False}
    c = rmod.RecordingCompactor(lambda: rmod.find_uncompressed(tmp_path), lambda: idle["v"], poll_s=0.05).start()
    try:
        time.sleep(0.5)
        assert _files(rec)[0].endswith(".pgm") and not (rec / "frames" / "000000.png").exists()
        with caplog.at_level("INFO", logger="ohs.io.recording"):
            idle["v"] = True
            c.kick()
            assert _wait(lambda: not rmod.needs_compaction(rec))
    finally:
        c.close()
    assert _files(rec) == [f"{i:06d}.png" for i in range(6)]
    _same(rec, frames)
    assert _files(old) == [f"{i:06d}.png" for i in range(6)] and "compacted" not in _meta(old)
    msgs = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("compacting the recording") for m in msgs)
    assert any("compacted" in m and "GB saved" in m for m in msgs)


def test_the_compactor_stops_within_a_frame_when_a_scan_or_job_starts(tmp_path, monkeypatch):
    frames = _frames(40)
    rec = _project_recording(tmp_path, frames)
    done: list[float] = []
    real = rmod._convert_one

    def slow(src):
        r = real(src)
        done.append(time.monotonic())
        time.sleep(0.05)
        return r

    monkeypatch.setattr(rmod, "_convert_one", slow)
    idle = {"v": True}
    c = rmod.RecordingCompactor(lambda: rmod.find_uncompressed(tmp_path), lambda: idle["v"], poll_s=0.05).start()
    try:
        assert _wait(lambda: len(done) >= 3)
        idle["v"] = False
        t_busy = time.monotonic()
        time.sleep(0.6)
        late = [t for t in done if t > t_busy + 0.15]  # at most the frames already in hand finish
        assert late == []
        assert len(done) < 40 and _files(rec)[0].endswith(".pgm")
        _same(rec, frames)
        idle["v"] = True
        c.kick()
        assert _wait(lambda: not rmod.needs_compaction(rec), 30.0)
    finally:
        c.close()
    _same(rec, frames)


def test_close_stops_the_thread(tmp_path):
    c = rmod.RecordingCompactor(lambda: [], lambda: True, poll_s=0.05).start()
    c.close(timeout=5)
    assert c._thread is not None and not c._thread.is_alive()


@pytest.mark.parametrize("bad", ["idle", "find"])
def test_a_failing_callback_does_not_stop_the_thread(tmp_path, bad):
    def boom():
        raise RuntimeError("x")

    c = rmod.RecordingCompactor(boom if bad == "find" else (lambda: []), boom if bad == "idle" else (lambda: True),
                                poll_s=0.02).start()
    try:
        time.sleep(0.2)
        assert c._thread.is_alive()
    finally:
        c.close()


def test_paused_holds_the_work_off_and_waits_for_the_frame_in_hand(tmp_path, monkeypatch):
    """What changes a recording (thinning, freeing) runs inside ``paused()``: no frame is converted meanwhile."""
    frames = _frames(30)
    rec = _project_recording(tmp_path, frames)
    started: list[float] = []
    real = rmod._convert_one

    def slow(src):
        started.append(time.monotonic())
        time.sleep(0.05)
        return real(src)

    monkeypatch.setattr(rmod, "_convert_one", slow)
    c = rmod.RecordingCompactor(lambda: rmod.find_uncompressed(tmp_path), lambda: True, poll_s=0.05).start()
    try:
        assert _wait(lambda: len(started) >= 2)
        with c.paused():
            t_in = time.monotonic()
            n_in = len(started)
            time.sleep(0.4)
            assert len(started) == n_in and _files(rec)[0].endswith(".pgm")
            _same(rec, frames)
        assert all(t < t_in for t in started[:n_in])
        assert _wait(lambda: not rmod.needs_compaction(rec), 30.0)
    finally:
        c.close()
    _same(rec, frames)
