"""Studio and a recording whose close gave up (the drive did not answer, ``live.recording_unfinished``): its folder is
still being written by the recorder's threads, so it is not compacted, moved to the trash or deleted until they end;
when the close finishes late, the scan's entry gets the real frame count and loses the "not finished" error.

The unfinished mark is set by hand here (``live._mark_unfinished``): the recorder side is tested in
test_recorder_close_bounded.py. A Studio on a free port, a made-up scan folder; no camera, no board."""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from ohs.app import live  # noqa: E402
from ohs.app.config import Config  # noqa: E402
from ohs.server.app import create_app  # noqa: E402
from ohs.server.protocol import ApiError  # noqa: E402
from ohs.server.testing import ServerThread  # noqa: E402


@pytest.fixture()
def env(tmp_path):
    cfg = Config()
    cfg.paths.calibration = str(tmp_path / "no-calibration.json")
    app = create_app(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                     data_dir=tmp_path / "data", config_path=tmp_path / "config.toml")
    with ServerThread(app):
        yield app.state.studio


def _scan(st, pid: str, **fields):
    scan, rec = st.projects.add_scan(pid, None, "markerless")
    rec.mkdir(parents=True)
    (rec / "frames.csv").write_text("index,t_host,file\n0,0.0,000000.png\n", encoding="utf-8")
    st.projects.update_scan(pid, scan["id"], status="recorded", n_frames=1, duration_s=0.1, **fields)
    return scan["id"], rec


def _plain(e: ApiError) -> None:
    assert e.status == 409
    for text in (e.detail, e.hint):
        assert text and text[0].isupper() and text.endswith(".") and "scan-" not in text


def test_an_unfinished_recording_is_not_moved_to_the_trash_or_deleted(env):
    st = env
    pid = st.projects.create("Door bracket")["id"]
    sid, rec = _scan(st, pid)
    live._mark_unfinished(rec, True)
    try:
        with pytest.raises(ApiError) as e:
            st.delete_scan(pid, sid)
        _plain(e.value)
        assert "still being written" in e.value.detail
        # true also when the drive stays stuck (the mark goes only when the writer ends, or with the app)
        assert e.value.hint == ("Try again in a moment. If the drive was unplugged, plug it back in; if it stays "
                                "stuck, close the app, start it again, then move the scan to the trash.")
        with pytest.raises(ApiError) as e:
            st.delete_project(pid)
        _plain(e.value)
        assert "still being written" in e.value.detail
        assert e.value.hint == ("Try again in a moment. If the drive was unplugged, plug it back in; if it stays "
                                "stuck, close the app, start it again, then delete the project.")
        assert st._compaction_skip(rec)
    finally:
        live._mark_unfinished(rec, False)
    assert not st._compaction_skip(rec)
    st.delete_scan(pid, sid)  # once its writer is done, as before


def test_a_late_finish_updates_the_scan_entry(env):
    st = env
    pid = st.projects.create("Door bracket")["id"]
    sid, rec = _scan(st, pid, error="recording problem: Recording not finished: the drive did not answer for 15 s.")
    summary = {"path": rec, "n_frames": 120, "n_written": 118, "n_failed": 2, "duration_s": 2.0, "error": None}
    live._tell_late_finish(rec, summary)
    e = st.projects.scan_entry(pid, sid)
    assert e["n_frames"] == 118 and e["duration_s"] == 2.0 and e["frames_not_written"] == 2
    assert "error" not in e
    live._tell_late_finish(rec, {**summary, "error": "could not write frame file 000003.png"})
    assert st.projects.scan_entry(pid, sid)["error"] == "recording problem: could not write frame file 000003.png"
