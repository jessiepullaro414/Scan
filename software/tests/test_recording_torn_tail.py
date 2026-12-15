"""A recording cut by a hard reset: the last rows of ``frames.csv`` can name frame files that never reached the disk
(missing or empty). ``trim_torn_tail`` (run once where an interrupted scan is repaired, ``ProjectStore.recover_stale``)
moves exactly that run of rows at the end to ``frames.torn.csv`` and says so in ``meta.json``; a hole in the middle,
a row whose file has bytes and a healthy recording are never touched. Made-up frames, a temporary folder."""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest

from ohs.io import recording
from ohs.io.recording import RecordingReader, RecordingWriter
from ohs.types import StereoFrame

N = 20


def _img(i: int) -> np.ndarray:
    return np.full((24, 32), 10 + i, np.uint8)


def _make(path: Path, frame_format: str | None = "pgm", kinds: bool = False, switch_at: int | None = None) -> Path:
    w = RecordingWriter(path, frame_format=frame_format, kinds=kinds, purpose="scan")
    for i in range(N):
        if switch_at is not None and i == switch_at:
            w.use_png("test")
        w.write_frame(StereoFrame(i, 1.0 + i / 30.0, _img(i), _img(i)), kind=("dots" if i % 2 else "lasers")
                      if kinds else None)
    w.close()
    return path


def _files(path: Path) -> dict[str, str]:
    return {str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(path.rglob("*")) if p.is_file()}


def _names(path: Path) -> list[str]:
    with open(path / "frames.csv", newline="", encoding="utf-8") as fh:
        return [r["file"] for r in csv.DictReader(fh)]


def _tear(path: Path, n: int, partial_line: bool = True) -> list[str]:
    """What a hard reset leaves: the last ``n`` listed files missing or empty (alternately), the row after them cut."""
    names = _names(path)[-n:]
    for k, name in enumerate(names):
        f = path / "frames" / name
        if k % 2:
            f.write_bytes(b"")
        else:
            f.unlink()
    if partial_line:
        with open(path / "frames.csv", "ab") as fh:
            fh.write(b"20,1.66")
    return names


def _recover(path: Path):
    """The repair, when the code has it (before the fix there is none: the recording stays as the reset left it)."""
    fn = getattr(recording, "trim_torn_tail", None)
    return None if fn is None else fn(path)


@pytest.mark.parametrize("fmt,kinds,switch_at", [("pgm", True, None), (None, False, None), ("pgm", False, 10)])
def test_a_torn_tail_is_trimmed_and_the_recording_reads_to_its_last_good_frame(tmp_path, fmt, kinds, switch_at):
    rec = _make(tmp_path / "r", frame_format=fmt, kinds=kinds, switch_at=switch_at)
    torn = _tear(rec, 7)
    _recover(rec)
    r = RecordingReader(rec)
    for i in range(len(r)):  # every listed frame reads: Make mesh goes to the end
        r.frame(i)
    assert len(r) == N - 7 and r.indices.tolist() == list(range(N - 7))
    assert np.array_equal(r.frame(N - 8).left, _img(N - 8))
    if kinds:
        assert r.has_kinds and r.kinds().tolist() == [("dots" if i % 2 else "lasers") for i in range(N - 7)]
    m = json.loads((rec / "meta.json").read_text(encoding="utf-8"))
    assert isinstance(m["torn_tail"], list) and len(m["torn_tail"]) == 1  # one note per repair, earlier ones kept
    t = m["torn_tail"][-1]
    assert t["rows"] == 7 and t["file"] == "frames.torn.csv" and t["first_index"] == N - 7 and t["last_index"] == N - 1
    assert "missing or empty" in t["why"]
    if kinds:
        assert t["kinds"] == {"dots": 4, "lasers": 3}
    with open(rec / "frames.torn.csv", newline="", encoding="utf-8") as fh:
        side = list(csv.reader(fh))
    head = ["index", "t_host", "file"] + (["kind"] if kinds else [])
    assert side[0] == head
    assert [row[2] for row in side[1:8]] == torn  # every removed row is kept, in order
    assert side[8] == ["20", "1.66"]  # and the row the reset cut short
    assert not (rec / "frames.csv.tmp").exists()
    # a second repair finds nothing more to do and changes nothing
    before = _files(rec)
    _recover(rec)
    assert _files(rec) == before


def test_zeros_a_reset_left_at_the_end_of_frames_csv(tmp_path):
    """A reset can leave the end of frames.csv as zeros (its size was written, its data was not)."""
    rec = _make(tmp_path / "r")
    _tear(rec, 2, partial_line=False)
    with open(rec / "frames.csv", "ab") as fh:
        fh.write(b"\x00" * 64)
    assert recording.trim_torn_tail(rec) == 2
    r = RecordingReader(rec)
    assert len(r) == N - 2 and np.array_equal(r.frame(N - 3).left, _img(N - 3))


def test_a_hole_in_the_middle_is_left_alone_and_still_an_error(tmp_path):
    rec = _make(tmp_path / "r")
    (rec / "frames" / _names(rec)[5]).unlink()
    before = _files(rec)
    _recover(rec)
    assert _files(rec) == before
    r = RecordingReader(rec)
    assert len(r) == N
    with pytest.raises(IOError):
        r.frame(5)


def test_only_the_run_at_the_end_goes_and_never_a_row_whose_file_has_bytes(tmp_path):
    rec = _make(tmp_path / "r")
    names = _names(rec)
    (rec / "frames" / names[3]).unlink()  # a hole in the middle: stays (and stays an error)
    _tear(rec, 4, partial_line=False)
    _recover(rec)
    assert _names(rec) == names[:N - 4]
    assert "torn_tail" in json.loads((rec / "meta.json").read_text(encoding="utf-8"))


def test_a_compacted_row_whose_other_file_has_the_frame_stays(tmp_path):
    """A row names 000019.pgm, gone, while 000019.png holds the frame (compacted): the reader reads it, so it stays."""
    rec = _make(tmp_path / "r")
    names = _names(rec)
    last = rec / "frames" / names[-1]
    cv2.imwrite(str(rec / "frames" / (names[-1][:-4] + ".png")), np.hstack([_img(N - 1), _img(N - 1)]))
    last.unlink()
    before = _files(rec)
    _recover(rec)
    assert _files(rec) == before
    assert np.array_equal(RecordingReader(rec).frame(N - 1).left, _img(N - 1))


def test_a_healthy_recording_is_untouched(tmp_path):
    rec = _make(tmp_path / "r", kinds=True)
    before = _files(rec)
    _recover(rec)
    assert _files(rec) == before
    assert not (rec / "frames.torn.csv").exists()


def test_a_recording_being_compacted_is_left_to_the_compactor(tmp_path):
    rec = _make(tmp_path / "r")
    m = json.loads((rec / "meta.json").read_text(encoding="utf-8"))
    m["compacting"] = {"pgm_frames": N, "deleted": 0, "bytes_before": 0, "bytes_after": 0}
    (rec / "meta.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
    _tear(rec, 3, partial_line=False)
    before = _files(rec)
    assert recording.trim_torn_tail(rec) == 0
    assert _files(rec) == before


def test_not_a_recording_or_no_frames_folder(tmp_path):
    assert recording.trim_torn_tail(tmp_path / "nothing") == 0
    rec = _make(tmp_path / "r")
    shutil.rmtree(rec / "frames")  # every file gone at once is not a torn tail: left as it is
    before = _files(rec)
    assert recording.trim_torn_tail(rec) == 0
    assert _files(rec) == before


# --------------------------------------------------------------------------- review mends (R1, S3)
def test_a_drive_error_while_checking_leaves_the_recording_alone(tmp_path, monkeypatch):
    """A drive that hiccups while the files are checked (not ready, a permission error, a dropped share) is not the
    same as missing files: nothing is moved."""
    rec = _make(tmp_path / "r")
    _tear(rec, 2, partial_line=False)
    before = _files(rec)
    real = Path.stat

    def stat(self, *a, **k):
        if self.parent.name == "frames" and self.name[:6].isdigit() and int(self.name[:6]) >= 10:
            raise PermissionError(13, "the drive is not ready", str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "stat", stat)
    assert recording.trim_torn_tail(rec) == 0
    monkeypatch.setattr(Path, "stat", real)
    assert _files(rec) == before


def test_a_recording_whose_every_file_is_missing_is_left_alone(tmp_path):
    rec = _make(tmp_path / "r")
    for p in (rec / "frames").iterdir():
        p.unlink()
    before = _files(rec)
    assert recording.trim_torn_tail(rec) == 0
    assert _files(rec) == before


def test_a_repair_cut_off_before_frames_csv_is_finished_by_the_next_run(tmp_path, monkeypatch):
    """The note goes to meta.json before frames.csv is replaced; a run cut off between them is finished by the next
    one, with one note, each removed row once and the cut line once."""
    rec = _make(tmp_path / "r")
    torn = _tear(rec, 3)
    real = recording._write_atomic
    cut = {"done": False}

    def write_atomic(dst, data):
        if Path(dst).name == "frames.csv" and not cut["done"]:
            cut["done"] = True
            raise OSError("the power went off here")
        return real(dst, data)

    monkeypatch.setattr(recording, "_write_atomic", write_atomic)
    assert recording.trim_torn_tail(rec) == 0
    m = json.loads((rec / "meta.json").read_text(encoding="utf-8"))
    assert m["torn_tail"][-1]["rows"] == 3  # the note is there although frames.csv is not replaced yet
    assert len(_names(rec)) == N + 1  # every row still listed, and the cut line
    assert recording.trim_torn_tail(rec) == 3
    m = json.loads((rec / "meta.json").read_text(encoding="utf-8"))
    assert len(m["torn_tail"]) == 1 and m["torn_tail"][0]["rows"] == 3
    assert len(_names(rec)) == N - 3 and len(RecordingReader(rec)) == N - 3
    with open(rec / "frames.torn.csv", newline="", encoding="utf-8") as fh:
        side = list(csv.reader(fh))
    assert [row[2] for row in side[1:] if len(row) > 2] == torn
    assert side.count(["20", "1.66"]) == 1


def test_earlier_notes_are_kept(tmp_path):
    rec = _make(tmp_path / "r")
    _tear(rec, 3, partial_line=False)
    assert recording.trim_torn_tail(rec) == 3
    _tear(rec, 2, partial_line=False)  # a second reset at the new end (the same folder repaired twice)
    assert recording.trim_torn_tail(rec) == 2
    m = json.loads((rec / "meta.json").read_text(encoding="utf-8"))
    assert [t["rows"] for t in m["torn_tail"]] == [3, 2]
    assert len(RecordingReader(rec)) == N - 5
