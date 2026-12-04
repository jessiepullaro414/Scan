"""ENGINE_PLAN SR7: the frames a scan lost reach the user after Stop.

A recording session counts the frames the camera skipped (``camera_skipped``) and the frames that could not be
saved (``frames_not_written``) in its stop summary. The studio keeps both on the saved scan's entry and returns them
with the stop answer, and the "Scan saved" notice says them (as a warning) when one is above zero. A scan saved
before the counts has neither field: absent means not known, not zero. The session is a stand-in here (the
studio's stop path is what is checked; the counting itself is tests/test_server_session_capture.py's)."""
from __future__ import annotations

import pytest

from ohs.app.config import Config
from ohs.server.studio import Studio


class StoppedSession:
    """What ``Studio._stop_scan_locked`` uses of a ``ScanSession``, with a given stop summary."""

    def __init__(self, pid: str, sid: str, summary: dict) -> None:
        self.project_id, self.scan_id, self.meta = pid, sid, {}
        self.active = True
        self._summary = summary

    def mark_stopping(self) -> None:
        self.active = False

    def stop(self) -> dict:
        return dict(self._summary)


@pytest.fixture
def studio(tmp_path):
    st = Studio(Config(), projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo", static_dir=tmp_path / "static",
                data_dir=tmp_path / "data", config_path=tmp_path / "config.toml")
    notices: list[tuple[str, str]] = []
    st.notify = lambda level, message: notices.append((level, message))  # type: ignore[method-assign]
    st.notices = notices  # type: ignore[attr-defined]
    return st


def _stop(studio, summary: dict) -> tuple[str, str, dict]:
    pid = studio.projects.create("Counts")["id"]
    scan, _rec = studio.projects.add_scan(pid, "Scan 1", "markerless")
    studio.session = StoppedSession(pid, scan["id"], summary)
    with studio._lock:
        out = studio._stop_scan_locked(None)
    return pid, scan["id"], out


def test_lost_frames_reach_the_saved_scan_and_the_stop_answer(studio):
    pid, sid, out = _stop(studio, {"n_frames": 120, "duration_s": 4.0, "error": None, "frames_not_written": 2,
                                   "camera_skipped": 7})
    entry = studio.projects.scan_entry(pid, sid)
    assert entry["camera_skipped"] == 7 and entry["frames_not_written"] == 2
    assert out["scan"]["camera_skipped"] == 7 and out["scan"]["frames_not_written"] == 2
    (level, msg), = [n for n in studio.notices if n[1].startswith("Scan saved")]
    assert level == "warn", studio.notices
    assert "2 frames could not be saved" in msg and "the camera skipped 7 frames" in msg, msg


def test_a_scan_that_lost_nothing_says_zero_and_nothing_more(studio):
    pid, sid, out = _stop(studio, {"n_frames": 120, "duration_s": 4.0, "error": None, "frames_not_written": 0,
                                   "camera_skipped": 0})
    entry = studio.projects.scan_entry(pid, sid)
    assert entry["camera_skipped"] == 0 and entry["frames_not_written"] == 0  # known: nothing lost
    assert out["scan"]["camera_skipped"] == 0 and out["scan"]["frames_not_written"] == 0
    (level, msg), = [n for n in studio.notices if n[1].startswith("Scan saved")]
    assert level == "info" and msg == "Scan saved: 120 frames, 4.0 s.", msg


def test_the_project_view_carries_the_counts(studio):
    """The scan as the project page reads it (GET /api/projects/{pid}) has the counts too; an older scan has neither."""
    pid, sid, _ = _stop(studio, {"n_frames": 120, "duration_s": 4.0, "error": None, "frames_not_written": 2,
                                 "camera_skipped": 7})
    view = studio.projects.get_scan(pid, sid)
    assert view["camera_skipped"] == 7 and view["frames_not_written"] == 2, view
    old, _rec = studio.projects.add_scan(pid, "Old scan", "markerless")
    studio.projects.update_scan(pid, old["id"], status="recorded", n_frames=10, duration_s=1.0)
    old_view = studio.projects.get_scan(pid, old["id"])
    assert "camera_skipped" not in old_view and "frames_not_written" not in old_view


def test_a_summary_without_the_counts_leaves_them_out(studio):
    """Not known (a stand-in session without the counts): the entry has no such field, never a zero."""
    pid, sid, out = _stop(studio, {"n_frames": 10, "duration_s": 1.0, "error": None})
    entry = studio.projects.scan_entry(pid, sid)
    assert "camera_skipped" not in entry and "frames_not_written" not in entry
    assert "camera_skipped" not in out["scan"] and "frames_not_written" not in out["scan"]
