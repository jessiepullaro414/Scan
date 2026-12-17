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
    # the 4 PNGs made (written, flushed, verified) are listed; every pgm file stays until the next run
    assert _files(rec) == [f"{i:06d}.png" for i in range(4)] + [f"{i:06d}.pgm" for i in range(4, 9)]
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
            # the line comes after meta.json says so: wait for it inside the log level's block
            _wait(lambda: any("GB saved" in r.getMessage() for r in caplog.records))
    finally:
        c.close()
    assert _files(rec) == [f"{i:06d}.png" for i in range(6)]
    _same(rec, frames)
    assert _files(old) == [f"{i:06d}.png" for i in range(6)] and "compacted" not in _meta(old)
    msgs = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("compacting the recording") for m in msgs)
    assert any("compacted" in m and "GB saved" in m for m in msgs)


def test_the_compactor_stops_within_a_frame_when_a_scan_or_job_starts(tmp_path, monkeypatch):
    """Event-driven (no time window): once the app is busy, no frame starts that was not already in hand."""
    frames = _frames(40)
    rec = _project_recording(tmp_path, frames)
    started: list[str] = []
    gate = threading.Event()
    real = rmod._convert_one

    def gated(src):
        started.append(src.name)
        if len(started) >= 3:
            gate.wait(20)
        return real(src)

    monkeypatch.setattr(rmod, "_convert_one", gated)
    idle = {"v": True}
    c = rmod.RecordingCompactor(lambda: rmod.find_uncompressed(tmp_path), lambda: idle["v"], poll_s=0.05).start()
    try:
        assert _wait(lambda: len(started) >= 3)
        idle["v"] = False
        n_busy = len(started)
        gate.set()
        assert _wait(lambda: bool(c.results) and c.results[-1]["stopped"])
        assert len(started) <= n_busy + rmod.COMPACT_WORKERS  # at most the frames already in hand
        assert rmod.needs_compaction(rec)
        _same(rec, frames)
        idle["v"] = True
        c.kick()
        assert _wait(lambda: not rmod.needs_compaction(rec), 30.0)
    finally:
        gate.set()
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
            listed_in = _files(rec)  # the PNGs made before the pause are listed; nothing changes inside it
            time.sleep(0.4)
            assert len(started) == n_in and _files(rec) == listed_in and listed_in[-1].endswith(".pgm")
            _same(rec, frames)
        assert all(t < t_in for t in started[:n_in])
        assert _wait(lambda: not rmod.needs_compaction(rec), 30.0)
    finally:
        c.close()
    _same(rec, frames)


# --------------------------------------------------------------------------- review mends (X4q-2 B)
def _steps(monkeypatch, crash_at: str | None = None, nth: int = 1, then=None) -> list[tuple]:
    """Record every step compact_recording reports (``_compact_step``); raise at the ``nth`` ``crash_at``."""
    seen: list[tuple] = []
    count = {"n": 0}

    def step(point: str, rec: Path) -> None:
        pgm = sum(1 for p in (rec / "frames").iterdir() if p.suffix == ".pgm")
        png = sum(1 for p in (rec / "frames").iterdir() if p.suffix == ".png")
        seen.append((point, pgm, png))
        if point == crash_at:
            count["n"] += 1
            if count["n"] == nth:
                if then is not None:
                    then(rec)
                raise KeyboardInterrupt(f"power cut at {point}")

    monkeypatch.setattr(rmod, "_compact_step", step)
    return seen


def test_compaction_goes_chunk_by_chunk_and_frees_each_chunk_before_the_next(tmp_path, monkeypatch):
    frames = _frames(10)
    rec = _write(tmp_path / "r", frames)
    seen = _steps(monkeypatch)
    res = rmod.compact_recording(rec, chunk=4)
    assert res["done"] and res["frames"] == 10
    # never more than one chunk of PNG files beside the pgm files it replaces
    assert all(png - (10 - pgm) <= 4 for _, pgm, png in seen)
    assert [p for p, *_ in seen].count("csv_replaced") == 3  # 4 + 4 + 2
    _same(rec, frames)


POINTS = ["png_written", "csv_replaced", "pgm_deleted", "chunk_done", "meta_written"]


def _count_points(tmp_path, monkeypatch) -> dict[str, int]:
    """How often each point comes in an uninterrupted run (9 frames, chunks of 4)."""
    rec = _write(tmp_path / "count", _frames(9))
    seen = _steps(monkeypatch)
    rmod.compact_recording(rec, chunk=4)
    return {p: [q for q, *_ in seen].count(p) for p in POINTS}


@pytest.mark.parametrize("point", POINTS)
@pytest.mark.parametrize("nth", [1, 2, "last"])
def test_a_crash_at_any_point_leaves_a_recording_that_reads_the_same(tmp_path, monkeypatch, point, nth):
    counts = _count_points(tmp_path, monkeypatch)
    n = counts[point] if nth == "last" else nth
    assert 1 <= n <= counts[point]
    frames = _frames(9)
    rec = _write(tmp_path / "r", frames)
    _steps(monkeypatch, crash_at=point, nth=n)
    with pytest.raises(KeyboardInterrupt):
        rmod.compact_recording(rec, chunk=4)
    _same(rec, frames)
    final_meta = point == "meta_written" and n == counts[point]  # cut after the last meta.json write: all done
    assert rmod.needs_compaction(rec) != final_meta
    monkeypatch.setattr(rmod, "_compact_step", lambda point, rec: None)
    res = rmod.compact_recording(rec, chunk=4)
    assert not rmod.needs_compaction(rec)
    assert _files(rec) == [f"{i:06d}.png" for i in range(9)] == _on_disk(rec)
    assert _meta(rec)["compacted"]["frames"] == 9  # counted right after a resumed run
    if final_meta:  # nothing left to do: the resumed run does nothing
        assert not res["done"] and res["error"] is None and res["frames"] == 0
    else:
        assert res["done"] and res["frames"] == 9 and res["error"] is None
    _same(rec, frames)


def test_too_little_free_space_starts_no_chunk(tmp_path, monkeypatch):
    frames = _frames(6)
    rec = _write(tmp_path / "r", frames)
    monkeypatch.setattr(rmod, "_disk_free", lambda path: rmod.COMPACT_MIN_FREE_BYTES - 1)
    res = rmod.compact_recording(rec)
    assert not res["done"] and "free" in res["error"] and res["retry"] == "later"
    assert _on_disk(rec) == [f"{i:06d}.pgm" for i in range(6)]
    _same(rec, frames)


def test_an_unreadable_meta_is_never_written_from_nothing(tmp_path, monkeypatch):
    frames = _frames(6)
    rec = _write(tmp_path / "r", frames)

    def spoil(r: Path) -> None:
        (r / "meta.json").write_bytes(b"{ cut short")

    _steps(monkeypatch, crash_at="chunk_done", nth=1, then=spoil)
    monkeypatch.setattr(rmod, "_compact_step", _wrap_no_raise(rmod._compact_step))
    res = rmod.compact_recording(rec, chunk=3)
    assert not res["done"] and "meta.json" in res["error"]
    assert (rec / "meta.json").read_bytes() == b"{ cut short"
    _same(rec, frames)


def _wrap_no_raise(fn):
    def step(point, rec):
        try:
            fn(point, rec)
        except KeyboardInterrupt:
            pass
    return step


def test_a_reader_opened_before_reads_the_png_of_a_frame_whose_pgm_went(tmp_path, caplog):
    frames = _frames(5)
    rec = _write(tmp_path / "r", frames)
    r = RecordingReader(rec)  # holds the .pgm names (as the replay device and the cached readings do)
    assert rmod.compact_recording(rec)["done"]
    with caplog.at_level("INFO", logger="ohs.io.recording"):
        for k, f in enumerate(frames):
            g = r.frame(k)
            assert np.array_equal(g.left, f.left) and np.array_equal(g.right, f.right)
    assert sum("its PNG" in m.getMessage() for m in caplog.records) == 1  # said once


def test_a_frame_whose_file_is_gone_with_no_png_still_fails_to_read(tmp_path):
    rec = _write(tmp_path / "r", _frames(2))
    (rec / "frames" / "000001.pgm").unlink()
    with pytest.raises(IOError):
        RecordingReader(rec).frame(1)


@pytest.mark.parametrize("damage", ["empty", "missing"])
def test_an_unreadable_frame_keeps_its_row_and_the_others_are_compacted(tmp_path, damage):
    frames = _frames(6)
    rec = _write(tmp_path / "r", frames)
    bad = rec / "frames" / "000002.pgm"
    if damage == "empty":
        bad.write_bytes(b"")
    else:
        bad.unlink()
    res = rmod.compact_recording(rec, chunk=4)
    assert res["unconverted"] == ["000002.pgm"]
    names = _files(rec)
    assert len(names) == 6 and names[2] == "000002.pgm"  # never a row dropped
    assert [n for k, n in enumerate(names) if k != 2] == [f"{i:06d}.png" for i in range(6) if i != 2]
    m = _meta(rec)
    assert m["frame_format"] == "mixed" and m["compacted"]["unconverted"] == ["000002.pgm"]
    assert not rmod.needs_compaction(rec)  # not tried again and again
    r = RecordingReader(rec)
    for k in (0, 1, 3, 4, 5):
        assert np.array_equal(r.frame(k).left, frames[k].left)


def test_deleting_stops_when_the_app_gets_busy_and_the_rest_goes_next_time(tmp_path, monkeypatch):
    frames = _frames(160)
    rec = _write(tmp_path / "r", frames)
    state = {"busy": False}

    deleted = {"n": 0}

    def step(point, r):  # busy again while the pgm files are being deleted
        if point == "pgm_deleted":
            deleted["n"] += 1
            if deleted["n"] == 10:
                state["busy"] = True

    monkeypatch.setattr(rmod, "_compact_step", step)
    res = rmod.compact_recording(rec, should_stop=lambda: state["busy"], chunk=1000)
    assert res["stopped"]
    assert _files(rec) == [f"{i:06d}.png" for i in range(160)]  # the list names the PNGs already
    left = sum(1 for n in _on_disk(rec) if n.endswith(".pgm"))
    assert 100 <= left < 160  # it stopped at the next check (every 50 deletions), not at the end
    _same(rec, frames)
    monkeypatch.setattr(rmod, "_compact_step", lambda point, r: None)
    res = rmod.compact_recording(rec)
    assert res["done"] and _on_disk(rec) == [f"{i:06d}.png" for i in range(160)]
    assert _meta(rec)["compacted"]["frames"] == 160


def test_a_leftover_frames_csv_tmp_is_cleaned(tmp_path):
    rec = _write(tmp_path / "r", _frames(3))
    (rec / "frames.csv.tmp").write_text("index,t_host,file\r\n", encoding="utf-8")
    assert rmod.compact_recording(rec)["done"]
    assert not (rec / "frames.csv.tmp").exists()


def test_skip_and_on_compacted(tmp_path):
    frames = _frames(4)
    a = _project_recording(tmp_path, frames, "a")
    b = _project_recording(tmp_path, frames, "b")
    told: list[Path] = []
    c = rmod.RecordingCompactor(lambda: rmod.find_uncompressed(tmp_path), lambda: True, poll_s=0.05,
                                skip=lambda p: Path(p) == a, on_compacted=lambda p: told.append(Path(p))).start()
    try:
        c.kick()
        assert _wait(lambda: not rmod.needs_compaction(b))
        time.sleep(0.3)
        assert rmod.needs_compaction(a) and _files(a)[0].endswith(".pgm")
    finally:
        c.close()
    assert b in told and a not in told


def test_a_failing_recording_backs_off_and_logs_once_a_run(tmp_path, monkeypatch, caplog):
    rec = _project_recording(tmp_path, _frames(4))
    calls: list[float] = []

    def failing(path, should_stop=lambda: False, workers=2, chunk=rmod.COMPACT_CHUNK):
        calls.append(time.monotonic())
        return {"path": str(path), "done": False, "stopped": False, "frames": 0, "bytes_before": 0,
                "bytes_after": 0, "error": "3 frame(s) could not be converted", "retry": "later",
                "unconverted": [], "failed": 3}

    monkeypatch.setattr(rmod, "compact_recording", failing)
    c = rmod.RecordingCompactor(lambda: [rec], lambda: True, poll_s=0.02, backoff_s=60.0).start()
    try:
        with caplog.at_level("INFO", logger="ohs.io.recording"):
            c.kick()
            assert _wait(lambda: len(calls) >= 1)
            time.sleep(0.4)  # 20 polls: none may try it again
    finally:
        c.close()
    assert len(calls) == 1
    warn = [r for r in caplog.records if r.levelname == "WARNING" and str(rec) in r.getMessage()]
    assert len(warn) == 1 and "3" in warn[0].getMessage()


def test_a_hard_error_waits_until_the_app_starts_again(tmp_path, monkeypatch):
    rec = _project_recording(tmp_path, _frames(2))
    calls: list[int] = []

    def hard(path, should_stop=lambda: False, workers=2, chunk=rmod.COMPACT_CHUNK):
        calls.append(1)
        return {"path": str(path), "done": False, "stopped": False, "frames": 0, "bytes_before": 0, "bytes_after": 0,
                "error": "meta.json cannot be read", "retry": "restart", "unconverted": [], "failed": 0}

    monkeypatch.setattr(rmod, "compact_recording", hard)
    c = rmod.RecordingCompactor(lambda: [rec], lambda: True, poll_s=0.02, backoff_s=0.01).start()
    try:
        c.kick()
        assert _wait(lambda: len(calls) >= 1)
        time.sleep(0.3)
    finally:
        c.close()
    assert len(calls) == 1


# --------------------------------------------------------------------------- second review (X4q-2 B)
def _csv_names_pngs_pgm_still_there(tmp_path, monkeypatch, n: int = 6) -> tuple[Path, list]:
    """A run cut right after frames.csv named the PNGs: every pgm file is still there."""
    frames = _frames(n)
    rec = _write(tmp_path / "r", frames)
    _steps(monkeypatch, crash_at="csv_replaced", nth=1)
    with pytest.raises(KeyboardInterrupt):
        rmod.compact_recording(rec)
    monkeypatch.setattr(rmod, "_compact_step", lambda point, rec: None)
    assert _files(rec) == [f"{i:06d}.png" for i in range(n)]
    assert sum(1 for x in _on_disk(rec) if x.endswith(".pgm")) == n
    return rec, frames


def test_no_pgm_goes_before_frames_csv_is_flushed_to_the_disk(tmp_path, monkeypatch):
    rec, frames = _csv_names_pngs_pgm_still_there(tmp_path, monkeypatch)
    real = rmod._fsync_path

    def held(path):
        if Path(path).name == "frames.csv":
            raise PermissionError("held by a virus scanner")
        real(path)

    monkeypatch.setattr(rmod, "_fsync_path", held)
    res = rmod.compact_recording(rec)
    assert not res["done"] and res["retry"] == "later"
    assert sum(1 for x in _on_disk(rec) if x.endswith(".pgm")) == 6  # nothing deleted
    _same(rec, frames)


def test_a_png_from_an_earlier_run_is_flushed_before_it_is_used(tmp_path, monkeypatch):
    frames = _frames(6)
    rec = _write(tmp_path / "r", frames)
    _steps(monkeypatch, crash_at="png_written", nth=1)
    with pytest.raises(KeyboardInterrupt):
        rmod.compact_recording(rec)
    monkeypatch.setattr(rmod, "_compact_step", lambda point, rec: None)
    flushed: list[str] = []
    real = rmod._fsync_path
    monkeypatch.setattr(rmod, "_fsync_path", lambda path: (flushed.append(Path(path).name), real(path)))
    class Written(Exception):
        pass

    def no_write(dst, data):
        raise Written(dst.name)

    monkeypatch.setattr(rmod, "_write_atomic", no_write)
    with pytest.raises(Written) as e:  # the first write is frames.csv's, after every PNG was taken as it is
        rmod.compact_recording(rec)
    assert str(e.value) == "frames.csv"
    assert {f"{i:06d}.png" for i in range(6)} <= set(flushed)


def test_a_png_that_does_not_read_back_the_same_keeps_its_pgm(tmp_path, monkeypatch):
    frames = _frames(5)
    rec = _write(tmp_path / "r", frames)
    real = rmod._write_atomic

    def bad_disk(dst, data):
        if dst.suffix == ".png":
            data = data[:-1] + bytes([data[-1] ^ 0xFF])  # what reaches the disk differs from what was encoded
        real(dst, data)

    monkeypatch.setattr(rmod, "_write_atomic", bad_disk)
    res = rmod.compact_recording(rec)
    assert not res["done"] and res["retry"] == "later" and res["failed"] == 5
    assert _files(rec) == [f"{i:06d}.pgm" for i in range(5)]
    assert all((rec / "frames" / f"{i:06d}.pgm").exists() for i in range(5))
    _same(rec, frames)
    monkeypatch.setattr(rmod, "_write_atomic", real)
    assert rmod.compact_recording(rec)["done"]
    _same(rec, frames)


@pytest.mark.parametrize("damage", ["missing", "empty"])
def test_a_pgm_whose_listed_png_is_missing_or_empty_is_not_deleted(tmp_path, monkeypatch, caplog, damage):
    rec, frames = _csv_names_pngs_pgm_still_there(tmp_path, monkeypatch)
    for k in (1, 2):
        png = rec / "frames" / f"{k:06d}.png"
        png.unlink() if damage == "missing" else png.write_bytes(b"")
    with caplog.at_level("INFO", logger="ohs.io.recording"):
        res = rmod.compact_recording(rec)
    assert not res["done"] and res["retry"] == "later"
    assert (rec / "frames" / "000001.pgm").exists() and (rec / "frames" / "000002.pgm").exists()
    assert sum("listed PNG" in r.getMessage() for r in caplog.records) == 1  # once a run
    _same(rec, frames)
    res = rmod.compact_recording(rec)  # the next run: their PNGs were made again, the pgm files go
    assert res["done"] and _on_disk(rec) == [f"{i:06d}.png" for i in range(6)]
    _same(rec, frames)


def test_a_reader_reads_the_pgm_when_the_listed_png_is_gone(tmp_path, monkeypatch, caplog):
    rec, frames = _csv_names_pngs_pgm_still_there(tmp_path, monkeypatch)
    (rec / "frames" / "000001.png").unlink()
    (rec / "frames" / "000003.png").write_bytes(b"")
    with caplog.at_level("INFO", logger="ohs.io.recording"):
        _same(rec, frames)
    assert sum("its pgm file" in r.getMessage() for r in caplog.records) == 1  # said once


@pytest.mark.parametrize("decoder", ["opencv", "lenient"])
def test_a_pgm_cut_short_is_unreadable_and_kept(tmp_path, monkeypatch, decoder):
    frames = _frames(4)
    rec = _write(tmp_path / "r", frames)
    cut = rec / "frames" / "000001.pgm"
    data = cut.read_bytes()
    cut.write_bytes(data[: len(data) // 2])
    # OpenCV 5.0.0 (2026-12-15): cv2.imdecode of a pgm cut to half returns None ("Unexpected end of input stream").
    # "lenient": a decoder that fills what is missing (as some versions and readers do) must not let it through.
    if decoder == "lenient":
        real = cv2.imdecode

        def lenient(buf, flags):
            img = real(buf, flags)
            if img is None and bytes(buf[:2]) == b"P5":
                return np.zeros((40, 192), np.uint8)
            return img

        monkeypatch.setattr(rmod.cv2, "imdecode", lenient)
    res = rmod.compact_recording(rec)
    assert res["unconverted"] == ["000001.pgm"]
    assert _files(rec)[1] == "000001.pgm" and cut.read_bytes() == data[: len(data) // 2]
    assert _meta(rec)["frame_format"] == "mixed"


def test_a_stop_lists_the_pngs_already_made(tmp_path, monkeypatch):
    frames = _frames(10)
    rec = _write(tmp_path / "r", frames)
    n = {"v": 0}

    def stop():
        n["v"] += 1
        return n["v"] > 4  # stops after a few frames of the first chunk

    res = rmod.compact_recording(rec, should_stop=stop, workers=1)
    assert res["stopped"]
    names = _files(rec)
    made = [x for x in names if x.endswith(".png")]
    assert made and made == [f"{i:06d}.png" for i in range(len(made))] and len(made) < 10
    _same(rec, frames)
    assert rmod.compact_recording(rec)["done"]
    _same(rec, frames)


@pytest.mark.parametrize("name", ["frames.csv", "meta.json"])
def test_a_file_held_for_a_moment_is_read_a_moment_later(tmp_path, monkeypatch, name):
    """Windows refuses to open a file just while the compactor puts the new one in its place: Make mesh pressed at that
    moment failed with "Permission denied" (seen in a test run, 2026-12-17). The reader waits for it."""
    rec = _write(tmp_path / "rec", _frames(4))
    real, refused = open, []

    def held(path, *a, **k):
        if Path(path).name == name and len(refused) < 3:
            refused.append(name)
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *a, **k)

    monkeypatch.setattr(rmod, "open", held, raising=False)
    monkeypatch.setattr(rmod.time, "sleep", lambda s: None)
    r = RecordingReader(rec)
    assert refused == [name] * 3, "the file was opened another way: this test holds nothing"
    assert len(r) == 4 and r.meta["purpose"] == "scan" and not r.meta_damaged


def test_a_file_that_stays_held_is_still_an_error(tmp_path, monkeypatch):
    rec = _write(tmp_path / "rec", _frames(2))
    real, naps = open, []

    def held(path, *a, **k):
        if Path(path).name == "frames.csv":
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *a, **k)

    monkeypatch.setattr(rmod, "open", held, raising=False)
    monkeypatch.setattr(rmod.time, "sleep", naps.append)
    with pytest.raises(PermissionError):
        RecordingReader(rec)
    assert 0.5 <= sum(naps) <= 3.0  # waited a moment, not for ever


def test_reading_while_the_file_is_replaced_over_and_over(tmp_path):
    """The real thing: one thread replaces frames.csv again and again as the compactor does, another reads it."""
    rec = _write(tmp_path / "rec", _frames(4))
    data = (rec / "frames.csv").read_bytes()
    stop, errors = threading.Event(), []

    def replace():
        try:
            while not stop.is_set():
                rmod._write_atomic(rec / "frames.csv", data)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=replace)
    t.start()
    try:
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            assert len(RecordingReader(rec)) == 4
    finally:
        stop.set()
        t.join(10)
    assert not errors
