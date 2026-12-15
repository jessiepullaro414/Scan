"""ProjectStore.recover_stale and a recording torn by a crash or a power loss (ohs.io.recording.trim_torn_tail).

At the app's start, a scan left "recording" (or "processing") by a crash is marked "recorded" and its recording's
torn end is trimmed (the rows whose frame files never reached the disk go to frames.torn.csv), so n_frames counts
the whole frames and the recording reads to its last one. A power loss in the minutes after Stop leaves a scan
already "recorded": the recordings written within 5 minutes of the newest one are checked the same way. Healthy
recordings, scans in ``active`` and older recordings are never touched. Made-up frames in a temporary folder."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np

from ohs.io.recording import RecordingReader, RecordingWriter
from ohs.server.projects import ProjectStore
from ohs.types import StereoFrame

N = 20


def _img(i: int) -> np.ndarray:
    return np.full((24, 32), 10 + i, np.uint8)


def _record(rec: Path) -> None:
    w = RecordingWriter(rec, frame_format="pgm", purpose="scan")
    for i in range(N):
        w.write_frame(StereoFrame(i, 1.0 + i / 30.0, _img(i), _img(i)))
    w.close()


def _names(rec: Path) -> list[str]:
    lines = (rec / "frames.csv").read_text(encoding="utf-8").splitlines()[1:]
    return [ln.split(",")[2] for ln in lines if ln.count(",") >= 2]


def _tear(rec: Path, n: int, partial_line: bool = False) -> None:
    """What a power loss leaves: the last ``n`` listed frame files missing or empty, maybe a cut last line."""
    for k, name in enumerate(_names(rec)[-n:]):
        f = rec / "frames" / name
        if k % 2:
            f.write_bytes(b"")
        else:
            f.unlink()
    if partial_line:
        with open(rec / "frames.csv", "ab") as fh:
            fh.write(b"20,1.66")


def _store(tmp_path: Path) -> tuple[ProjectStore, str]:
    store = ProjectStore(tmp_path / "projects")
    return store, store.create("Door bracket")["id"]


def _scan(store: ProjectStore, pid: str, status: str, torn: int = 0, partial_line: bool = False,
          record: bool = True) -> tuple[str, Path]:
    scan, rec = store.add_scan(pid, None, "markerless")  # status "recording", n_frames 0
    if record:
        _record(rec)
        if torn:
            _tear(rec, torn, partial_line)
    if status != "recording":
        store.update_scan(pid, scan["id"], status=status, n_frames=N, duration_s=1.0)
    return scan["id"], rec


def _files(path: Path) -> dict[str, tuple[bytes, int]]:
    return {str(p.relative_to(path)): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(path.rglob("*")) if p.is_file()}


def _reads_to_the_end(rec: Path, n: int) -> None:
    r = RecordingReader(rec)
    assert len(r) == n
    for i in range(n):
        r.frame(i)
    assert np.array_equal(r.frame(n - 1).left, _img(n - 1))


def test_a_scan_left_recording_by_a_crash_is_trimmed_to_its_whole_frames(tmp_path):
    store, pid = _store(tmp_path)
    sid, rec = _scan(store, pid, "recording", torn=7, partial_line=True)
    assert store.recover_stale() == 1
    e = store.scan_entry(pid, sid)
    assert e["status"] == "recorded" and e["n_frames"] == N - 7
    assert (rec / "frames.torn.csv").is_file()
    _reads_to_the_end(rec, N - 7)
    assert store.recover_stale() == 0  # once only


def test_a_scan_recorded_seconds_before_a_power_loss_is_mended_by_the_newest_check(tmp_path):
    store, pid = _store(tmp_path)
    sid, rec = _scan(store, pid, "recorded", torn=7)
    assert store.scan_entry(pid, sid)["n_frames"] == N
    assert store.recover_stale() == 1
    e = store.scan_entry(pid, sid)
    assert e["status"] == "recorded" and e["n_frames"] == N - 7
    assert (rec / "frames.torn.csv").is_file()
    _reads_to_the_end(rec, N - 7)


def test_an_older_recording_is_not_checked_by_the_newest_check(tmp_path):
    """Only the newest recordings can have been torn by a power loss (their files were still in the drive's cache).
    An older recording with missing files at its end is something else (files deleted or a damaged drive): it is
    left as it is and the reader reports it, nothing is trimmed silently."""
    store, pid = _store(tmp_path)
    old_sid, old = _scan(store, pid, "recorded", torn=3)
    new_sid, new = _scan(store, pid, "recorded")
    t = time.time()
    os.utime(new / "frames.csv", (t, t))
    os.utime(old / "frames.csv", (t - 600, t - 600))  # 10 minutes before the newest
    before = _files(old)
    assert store.recover_stale() == 0
    assert _files(old) == before and not (old / "frames.torn.csv").exists()
    assert store.scan_entry(pid, old_sid)["n_frames"] == N and store.scan_entry(pid, new_sid)["n_frames"] == N


def test_a_healthy_store_is_not_written(tmp_path):
    store, pid = _store(tmp_path)
    _, rec = _scan(store, pid, "recorded")
    _scan(store, pid, "processed")
    pj = store.project_dir(pid) / "project.json"
    before_pj = (pj.read_bytes(), pj.stat().st_mtime_ns)
    before_rec = _files(rec)
    assert store.recover_stale() == 0
    assert (pj.read_bytes(), pj.stat().st_mtime_ns) == before_pj
    assert _files(rec) == before_rec


def test_scans_in_active_are_skipped_by_both(tmp_path):
    store, pid = _store(tmp_path)
    rec_sid, rec_live = _scan(store, pid, "recording", torn=4)
    done_sid, rec_done = _scan(store, pid, "recorded", torn=4)
    before = {p: _files(p) for p in (rec_live, rec_done)}
    assert store.recover_stale(active={(pid, rec_sid), (pid, done_sid)}) == 0
    assert {p: _files(p) for p in (rec_live, rec_done)} == before
    assert store.scan_entry(pid, rec_sid)["status"] == "recording"
    assert store.scan_entry(pid, done_sid)["n_frames"] == N


def test_a_missing_folder_or_an_unreadable_meta_json_does_not_stop_the_start(tmp_path):
    store, pid = _store(tmp_path)
    gone_sid, _ = _scan(store, pid, "recording", record=False)  # its recording folder was never made
    bad_sid, bad = _scan(store, pid, "recorded", torn=2)
    (bad / "meta.json").write_text("{ cut short", encoding="utf-8")
    before = _files(bad)
    assert store.recover_stale() == 1  # the interrupted scan; the one with an unreadable meta.json is left alone
    e = store.scan_entry(pid, gone_sid)
    assert e["status"] == "recorded" and e["n_frames"] == 0
    assert _files(bad) == before and store.scan_entry(pid, bad_sid)["n_frames"] == N
    json.dumps(store.scan_entry(pid, bad_sid))  # the entry is still plain data
