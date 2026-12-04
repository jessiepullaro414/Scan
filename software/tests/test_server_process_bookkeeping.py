"""The processing studio's bookkeeping around cancels, failed writes and busy scans (review 1 of the server, F1, F2,
F5-F8), through the real server on a small simulated recording.

Each test holds a thread with events at the exact point in question (no sleeps as proof):

* F1: a cancel pressed after a mesh edit or a single stage on the scan has saved its work (past its point of no
  return) is too late: the job ends ``done``, as Make mesh already does, never ``cancelled`` with its work kept;
* F2: a cancelled Straighten leaves its folder and ``straighten.json`` byte for byte as they were;
* F5: a result file that cannot be written leaves the history (cursor, edits, version) as it was;
* F6: an align or merge job on the scan makes it busy for processing too;
* F7: a job whose completion handler still runs keeps its scan busy;
* F8: a second caller gets a scan's processing state only once it has been read.
"""
from __future__ import annotations

import threading

import numpy as np
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("open3d")
requests = pytest.importorskip("requests")

from ohs.app.config import Config  # noqa: E402
from ohs.server.app import create_app  # noqa: E402
from ohs.server.processing import ProcessManager, ScanProcess  # noqa: E402
from ohs.server.testing import ServerThread  # noqa: E402
from recordings import scan_recording  # noqa: E402
from test_server_process_studio import T, add_scan, base_url, err, faces_b64, get, post, run_job, wait_job  # noqa: E402


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    root = tmp_path_factory.mktemp("bookkeeping")
    rec = scan_recording(root / "rec", n_frames=10, image_size=(640, 400), seed=3, depth_every=0)
    cfg = Config()
    cfg.paths.calibration = str(root / "no-calibration.json")
    app = create_app(cfg, projects_dir=root / "projects", demo_dir=root / "demo", static_dir=root / "static",
                     data_dir=root / "data", config_path=root / "config.toml")
    with ServerThread(app) as srv:
        yield {"srv": srv, "url": srv.url, "root": root, "studio": app.state.studio, "rec": rec}


@pytest.fixture(scope="module")
def tracked(env):
    """A scan with its track stage done (the base) and one edit."""
    pid, sid = add_scan(env, "Tracked", env["rec"])
    b = base_url(env, pid, sid)
    run_job(env, post(b + "/process/track", {"quality": "preview"}), "process_track")
    run_job(env, post(b + "/process/edits", {"op": "delete_faces", "params": {"faces": faces_b64([0])}}), "mesh_edit")
    return pid, sid


def _tracked_scan(env, name: str) -> tuple[str, str, str]:
    pid, sid = add_scan(env, name, env["rec"])
    b = base_url(env, pid, sid)
    run_job(env, post(b + "/process/track", {"quality": "preview"}), "process_track")
    return pid, sid, b


def _hold(monkeypatch, cls, name: str) -> tuple[threading.Event, threading.Event]:
    """``cls.name`` stops at its start until released: ``(reached, release)``."""
    reached, release = threading.Event(), threading.Event()
    orig = getattr(cls, name)

    def held(self, *a, **kw):
        reached.set()
        assert release.wait(120)
        return orig(self, *a, **kw)

    monkeypatch.setattr(cls, name, held)
    return reached, release


def _cancel_in(env, monkeypatch, url: str, body: dict, kind: str, cls, name: str) -> dict:
    """Start a job, hold it at ``cls.name``, press Cancel there, let it go on; the job as it ended."""
    reached, release = _hold(monkeypatch, cls, name)
    r = post(url, body)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["kind"] == kind
    try:
        assert reached.wait(120), f"{name} was not reached"
        assert requests.post(f"{env['url']}/api/jobs/{job['id']}/cancel", timeout=T).status_code == 200
    finally:
        release.set()
    return wait_job(env, job["id"])


# --------------------------------------------------------------------------- F1: a cancel that comes too late
def test_a_cancel_after_the_edit_was_saved_ends_done(env, tracked, monkeypatch):
    pid, sid = tracked
    b = base_url(env, pid, sid)
    n = len(get(b + "/process").json()["edits"])
    done = _cancel_in(env, monkeypatch, b + "/process/edits", {"op": "delete_faces", "params": {"faces": faces_b64([1])}},
                      "mesh_edit", ProcessManager, "_commit_edit")
    s = get(b + "/process").json()
    assert len(s["edits"]) == n + 1 and s["edits"][-1]["job_id"] == done["id"]  # the edit is kept...
    assert done["state"] == "done", done  # ...so the job says done


def test_a_cancel_after_follow_the_camera_saved_ends_done(env, monkeypatch):
    pid, sid = add_scan(env, "Late cancel, track", env["rec"])
    b = base_url(env, pid, sid)
    done = _cancel_in(env, monkeypatch, b + "/process/track", {"quality": "preview"}, "process_track",
                      ProcessManager, "_new_base")
    s = get(b + "/process").json()
    assert s["stages"]["track"]["state"] == "done" and s["base"]["stage"] == "track"
    assert done["state"] == "done", done


def test_a_cancel_after_build_the_surface_saved_ends_done(env, monkeypatch):
    pid, sid, b = _tracked_scan(env, "Late cancel, fuse")
    done = _cancel_in(env, monkeypatch, b + "/process/fuse", {}, "process_fuse", ProcessManager, "_new_base")
    s = get(b + "/process").json()
    assert s["stages"]["fuse"]["state"] == "done" and s["base"]["stage"] == "fuse"
    assert done["state"] == "done", done


def test_a_cancel_after_refine_saved_ends_done(env, monkeypatch):
    import shutil

    import ohs.mesh as M

    pid, sid, b = _tracked_scan(env, "Late cancel, refine")
    track = env["root"] / "projects" / pid / "scans" / sid / "process" / "track"
    shutil.copy2(track / "mesh.ply", track / "laser_points.ply")  # laser points on the mesh

    def anchor(V, F, P, progress=None, **kw):
        return V + np.array([0.0, 0.0, 0.01]), F, {
            "used": int(len(P)), "outliers": 0, "moved_share": 0.5, "moved": {"p95": 0.01},
            "residual_before": {"median": 0.1}, "residual_after": {"median": 0.05}}

    monkeypatch.setattr(M, "anchor_to_points", anchor)
    done = _cancel_in(env, monkeypatch, b + "/process/refine", {}, "process_refine", ProcessManager, "_new_base")
    s = get(b + "/process").json()
    assert s["stages"]["refine"]["state"] == "done" and s["base"]["stage"] == "refine"
    assert done["state"] == "done", done


# --------------------------------------------------------------------------- F2: a cancelled Straighten
def test_a_cancelled_straighten_leaves_its_files_as_they_were(env, monkeypatch):
    import ohs.track.curve_ba as CB
    import ohs.track.posegraph as PG
    from ohs import geometry as G

    pid, sid, b = _tracked_scan(env, "Straighten cancelled")
    proc = env["root"] / "projects" / pid / "scans" / sid / "process"
    shift = {"x": 0.3}
    in_cross, go = threading.Event(), threading.Event()
    hold = {"on": False}

    def loops(rec_path, calib, trajectory, **kw):
        poses = {int(i): np.asarray(T_, float) @ G.make_se3(np.eye(3), [shift["x"], 0.0, 0.0])
                 for i, _, ok, T_ in trajectory if ok}
        return poses, {"reason": "closed", "changed": True, "loops_accepted": 1, "loops": [[0, 9]],
                       "correction_mm": shift["x"], "correction_deg": 0.0, "verdict": f"Closed 1 loop ({shift['x']})"}

    def crossings(rec_path, calib, trajectory, **kw):
        if hold["on"]:
            in_cross.set()
            assert go.wait(120)
        return {int(i): np.asarray(T_, float) for i, _, ok, T_ in trajectory if ok}, {
            "changed": False, "reason": "not_better", "verdict": "The laser crossings changed nothing"}

    monkeypatch.setattr(PG, "straighten_trajectory", loops)
    monkeypatch.setattr(CB, "laser_curve_adjustment", crossings)
    run_job(env, post(b + "/process/straighten", {}), "process_straighten")
    before_state = get(b + "/process").json()["stages"]["straighten"]
    assert before_state["state"] == "done", before_state
    files = [proc / "straighten.json", proc / "straighten" / "trajectory.csv", proc / "straighten" / "mesh.ply",
             proc / "straighten" / "report.json", proc / "straighten" / "straighten.json"]
    before = {p: p.read_bytes() for p in files}

    shift["x"], hold["on"] = 0.6, True  # run again with other poses; Cancel during the laser crossings
    r = post(b + "/process/straighten", {})
    assert r.status_code == 200, r.text
    job = r.json()
    try:
        assert in_cross.wait(120)
        requests.post(f"{env['url']}/api/jobs/{job['id']}/cancel", timeout=T)
    finally:
        go.set()
    assert wait_job(env, job["id"])["state"] == "cancelled"
    assert get(b + "/process").json()["stages"]["straighten"] == before_state
    changed = [p.relative_to(proc).as_posix() for p in files if (p.read_bytes() if p.is_file() else None) != before[p]]
    assert changed == [], f"changed by the cancelled run: {changed}"
    assert not (proc / "straighten.next").exists()


def test_a_cancel_after_straighten_started_replacing_its_folder_ends_done(env, monkeypatch):
    """Review 2, item 1: past Straighten's last check (its new folder about to go in), a cancel is too late."""
    import json

    import ohs.server.processing as P
    import ohs.track.curve_ba as CB
    import ohs.track.posegraph as PG
    from ohs import geometry as G

    pid, sid, b = _tracked_scan(env, "Straighten, late cancel")
    proc = env["root"] / "projects" / pid / "scans" / sid / "process"
    shift = {"x": 0.3}

    def loops(rec_path, calib, trajectory, **kw):
        poses = {int(i): np.asarray(T_, float) @ G.make_se3(np.eye(3), [shift["x"], 0.0, 0.0])
                 for i, _, ok, T_ in trajectory if ok}
        return poses, {"reason": "closed", "changed": True, "loops_accepted": 1, "loops": [[0, 9]],
                       "correction_mm": shift["x"], "correction_deg": 0.0, "verdict": f"Closed 1 loop ({shift['x']})"}

    def crossings(rec_path, calib, trajectory, **kw):
        return {int(i): np.asarray(T_, float) for i, _, ok, T_ in trajectory if ok}, {
            "changed": False, "reason": "not_better", "verdict": "The laser crossings changed nothing"}

    monkeypatch.setattr(PG, "straighten_trajectory", loops)
    monkeypatch.setattr(CB, "laser_curve_adjustment", crossings)
    run_job(env, post(b + "/process/straighten", {}), "process_straighten")
    old = (proc / "straighten" / "trajectory.csv").read_bytes()

    reached, release = threading.Event(), threading.Event()
    move = P._move_dir

    def held(src, dst):
        if dst.name == "straighten":  # the run's folder about to take the old one's place
            reached.set()
            assert release.wait(120)
        return move(src, dst)

    monkeypatch.setattr(P, "_move_dir", held)
    shift["x"] = 0.6
    r = post(b + "/process/straighten", {})
    assert r.status_code == 200, r.text
    job = r.json()
    try:
        assert reached.wait(120)
        requests.post(f"{env['url']}/api/jobs/{job['id']}/cancel", timeout=T)
    finally:
        release.set()
    done = wait_job(env, job["id"])
    assert (proc / "straighten" / "trajectory.csv").read_bytes() != old  # the new folder is in place
    assert json.loads((proc / "straighten.json").read_text(encoding="utf-8"))["correction_mm"] == 0.6
    assert get(b + "/process").json()["stages"]["straighten"]["state"] == "done"
    assert done["state"] == "done", done


def test_a_leftover_straighten_folder_goes_when_the_state_is_read(env):
    """Review 2, item 2: an app killed during Straighten leaves process/straighten.next (a whole fuse); it goes when
    the scan's processing state is read and no job runs on the scan."""
    pid, sid, b = _tracked_scan(env, "Leftover")
    nxt = env["root"] / "projects" / pid / "scans" / sid / "process" / "straighten.next"
    nxt.mkdir()
    (nxt / "mesh.ply").write_bytes(b"x" * 1000)
    env["studio"].processing.forget_scan(pid, sid)  # as after a restart: read again from disk
    assert get(b + "/process").status_code == 200
    assert not nxt.exists()


# --------------------------------------------------------------------------- F5: a result file that cannot be written
def test_a_failed_undo_leaves_the_history_as_it_was(env, tracked, monkeypatch):
    pid, sid = tracked
    b = base_url(env, pid, sid)
    s0 = get(b + "/process").json()
    assert s0["cursor"] >= 1

    def held(self, *a, **kw):
        raise PermissionError(13, "The file is open in another program")

    monkeypatch.setattr(ProcessManager, "_write_result", held)
    r = post(b + "/process/undo")
    assert r.status_code >= 400
    monkeypatch.undo()
    s1 = get(b + "/process").json()
    assert (s1["cursor"], s1["current"]["version"]) == (s0["cursor"], s0["current"]["version"])


def test_a_failed_edit_write_leaves_the_history_as_it_was(env, tracked, monkeypatch):
    pid, sid = tracked
    b = base_url(env, pid, sid)
    s0 = get(b + "/process").json()

    def held(self, *a, **kw):
        raise PermissionError(13, "The file is open in another program")

    monkeypatch.setattr(ProcessManager, "_write_result", held)
    r = post(b + "/process/edits", {"op": "delete_faces", "params": {"faces": faces_b64([2])}})
    assert r.status_code == 200, r.text
    assert wait_job(env, r.json()["id"])["state"] == "failed"
    monkeypatch.undo()
    s1 = get(b + "/process").json()
    assert [e["id"] for e in s1["edits"]] == [e["id"] for e in s0["edits"]]
    assert (s1["cursor"], s1["current"]["version"]) == (s0["cursor"], s0["current"]["version"])


# --------------------------------------------------------------------------- F6: align and merge jobs
def test_a_scan_being_merged_is_busy_for_processing(env, tracked):
    pid, sid = tracked
    b = base_url(env, pid, sid)
    jobs = env["studio"].jobs
    for meta in ({"project_id": pid, "target": sid, "source": "other"}, {"project_id": pid, "scans": ["other", sid]}):
        gate = threading.Event()
        merge = jobs.submit("merge", lambda ctx, g=gate: g.wait(60) and None, meta=meta)
        try:
            r = post(b + "/process/edits", {"op": "delete_faces", "params": {"faces": faces_b64([3])}})
            if r.status_code == 200:  # started anyway: stop it again
                requests.post(f"{env['url']}/api/jobs/{r.json()['id']}/cancel", timeout=T)
                wait_job(env, r.json()["id"])
            body = err(r, 409, "aligned or merged")
            assert body["detail"].startswith("This scan is busy")
            err(post(b + "/process/undo"), 409, "aligned or merged")
        finally:
            gate.set()
        jobs.wait(merge.id, 30)


# --------------------------------------------------------------------------- F7: a job still settling
def test_a_job_whose_completion_handler_runs_keeps_the_scan_busy(env, tracked, monkeypatch):
    pid, sid = tracked
    b = base_url(env, pid, sid)
    reached, release = _hold(monkeypatch, ProcessManager, "_edit_done")
    r = post(b + "/process/edits", {"op": "delete_faces", "params": {"faces": faces_b64([4])}})
    assert r.status_code == 200, r.text
    first = r.json()["id"]
    try:
        assert reached.wait(120)  # the edit has ended; its completion handler runs now
        r2 = post(b + "/process/edits", {"op": "delete_faces", "params": {"faces": faces_b64([5])}})
        if r2.status_code == 200:
            release.set()
            wait_job(env, r2.json()["id"])
        err(r2, 409, "busy")
    finally:
        release.set()
    assert wait_job(env, first)["state"] == "done"


# --------------------------------------------------------------------------- F8: a state still being read
def test_a_second_caller_gets_the_state_once_it_is_read(env, monkeypatch):
    pid, sid = add_scan(env, "Read twice", env["rec"])
    pm = env["studio"].processing
    reached, release = _hold(monkeypatch, ScanProcess, "load")
    t1 = threading.Thread(target=lambda: pm.scan(pid, sid), daemon=True)
    t1.start()
    seen: dict = {}

    def second() -> None:
        pm.scan(pid, sid)
        seen["read"] = release.is_set()  # the first caller's read had finished

    t2 = threading.Thread(target=second, daemon=True)
    try:
        assert reached.wait(30)  # the first caller is reading the state
        t2.start()
        t2.join(5)  # today it returns at once, with the state not read yet
    finally:
        release.set()
    t1.join(30)
    t2.join(30)
    assert seen.get("read") is True, seen
