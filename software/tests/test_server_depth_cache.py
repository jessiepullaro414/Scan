"""FEATURE_PLAN X4q-6: a Make mesh keeps each frame's depth for its later passes in ``<projects>/.depth_cache.<job id>/``
(``[process] keep_depth``, on by default; ohs.server.processing DEPTH_CACHE_PREFIX). On a small simulated scan:

* while the job runs its folder holds the kept depth; it is gone when the job is done, cancelled or failed;
* a left-over folder (an app that stopped) is swept at the app's start and at a job's start, a running job's never;
* ``keep_depth = false``: no folder, the passes' reports as before, the same mesh;
* the mesh is byte for byte the one made without it.
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("open3d")
requests = pytest.importorskip("requests")

from ohs.app.config import Config  # noqa: E402
from ohs.io.recording import RecordingReader  # noqa: E402
from ohs.server.app import create_app  # noqa: E402
from ohs.server.processing import DEPTH_CACHE_PREFIX, ProcessManager  # noqa: E402
from ohs.server.testing import ServerThread  # noqa: E402
from recordings import scan_recording  # noqa: E402

T = 30


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    root = tmp_path_factory.mktemp("depth_cache")
    rec = scan_recording(root / "rec", n_frames=10, image_size=(640, 400), seed=3, depth_every=0)
    cfg = Config()
    cfg.paths.calibration = str(root / "no-calibration.json")
    app = create_app(cfg, projects_dir=root / "projects", demo_dir=root / "demo", static_dir=root / "static",
                     data_dir=root / "data", config_path=root / "config.toml")
    with ServerThread(app) as srv:
        st = app.state.studio
        pid = requests.post(srv.url + "/api/projects", json={"name": "Depth"}, timeout=T).json()["id"]
        scan, rec_dir = st.projects.add_scan(pid, "Sphere", "markerless")
        shutil.copytree(rec, rec_dir)
        n = len(RecordingReader(rec_dir))
        st.projects.update_scan(pid, scan["id"], status="recorded", n_frames=n, duration_s=n / 30.0)
        yield {"url": srv.url, "studio": st, "pid": pid, "sid": scan["id"], "root": Path(st.projects.root),
               "scan_dir": st.projects.scan_dir(pid, scan["id"])}


def _base(env):
    return f"{env['url']}/api/projects/{env['pid']}/scans/{env['sid']}"


def _wait(env, jid, timeout=300.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        j = requests.get(f"{env['url']}/api/jobs/{jid}", timeout=T).json()
        if j["state"] not in ("queued", "running"):
            return j
        time.sleep(0.05)
    raise AssertionError(f"job {jid} did not finish within {timeout:.0f} s")


def _caches(env):
    return sorted(p.name for p in env["root"].glob(DEPTH_CACHE_PREFIX + "*"))


def _make_mesh(env):
    return requests.post(_base(env) + "/process", json={"quality": "standard"}, timeout=T).json()


def _seen_in_refine(monkeypatch, then=None):
    """Record the kept-depth folders when Refine with lasers starts (Follow the camera and Straighten are done), then
    go on (``then`` None), or hold until cancelled ("cancel")."""
    seen: dict = {}
    reached = threading.Event()
    real = ProcessManager._do_refine

    def at_refine(self, ctx, sp, prog):
        root = Path(self.st.projects.root)
        seen["job"] = ctx.job.id
        seen["dirs"] = sorted(p.name for p in root.glob(DEPTH_CACHE_PREFIX + "*"))
        seen["files"] = sorted(p.name for p in root.glob(DEPTH_CACHE_PREFIX + "*/*.depth"))
        reached.set()
        if then == "cancel":
            deadline = time.monotonic() + 60
            while not ctx.cancelled and time.monotonic() < deadline:
                time.sleep(0.02)
            ctx.check()
            raise AssertionError("not cancelled")
        return real(self, ctx, sp, prog)

    monkeypatch.setattr(ProcessManager, "_do_refine", at_refine)
    return seen, reached


def _track_report(env):
    import json

    return json.loads((env["scan_dir"] / "process" / "track" / "report.json").read_text(encoding="utf-8"))


def test_a_finished_make_mesh_kept_depth_while_it_ran_and_leaves_none(env, monkeypatch):
    seen, _ = _seen_in_refine(monkeypatch)
    j = _wait(env, _make_mesh(env)["id"])
    assert j["state"] == "done", j
    assert seen["dirs"] == [f"{DEPTH_CACHE_PREFIX}{seen['job']}"] and seen["files"], "no depth was kept while it ran"
    assert _caches(env) == []
    rep = _track_report(env)["depth_cache"]
    assert rep["on"] is True and rep["kept"] > 0


def test_a_cancelled_make_mesh_leaves_no_kept_depth(env, monkeypatch):
    seen, reached = _seen_in_refine(monkeypatch, then="cancel")
    job = _make_mesh(env)
    assert reached.wait(240)
    assert seen["files"]
    requests.post(f"{env['url']}/api/jobs/{job['id']}/cancel", timeout=T)
    assert _wait(env, job["id"])["state"] == "cancelled"
    assert _caches(env) == []


def test_a_failed_make_mesh_leaves_no_kept_depth(env, monkeypatch):
    seen = {}

    def boom(self, ctx, sp, ops, prog):
        seen["files"] = sorted(p.name for p in Path(self.st.projects.root).glob(DEPTH_CACHE_PREFIX + "*/*.depth"))
        raise RuntimeError("an engine error after the stages")

    monkeypatch.setattr(ProcessManager, "_apply_ops", boom)
    j = _wait(env, _make_mesh(env)["id"])
    assert j["state"] == "failed" and seen["files"]
    assert _caches(env) == []


def test_left_over_kept_depth_is_swept_but_never_a_running_jobs(env, monkeypatch):
    pm = env["studio"].processing
    old = env["root"] / f"{DEPTH_CACHE_PREFIX}j-left-over"
    running = env["root"] / f"{DEPTH_CACHE_PREFIX}j-running"
    for d in (old, running):
        d.mkdir(parents=True, exist_ok=True)
        (d / "00000001-x.depth").write_bytes(b"x")
    monkeypatch.setitem(pm._depth_caches, "j-running", {"dir": running, "usable": True})
    pm.recover_remakes()  # what the app's start runs
    assert not old.exists() and running.exists()
    # and at the start of a Make mesh
    old.mkdir()
    seen, _ = _seen_in_refine(monkeypatch)
    assert _wait(env, _make_mesh(env)["id"])["state"] == "done"
    assert old.name not in seen["dirs"] and running.name in seen["dirs"]
    assert running.exists()
    pm._depth_caches.pop("j-running", None)
    shutil.rmtree(running)


def test_keep_depth_off_is_as_before_and_the_mesh_is_the_same(env, monkeypatch):
    assert _wait(env, _make_mesh(env)["id"])["state"] == "done"  # with kept depth (on, the default)
    on = (env["scan_dir"] / "result" / "mesh.ply").read_bytes()
    monkeypatch.setattr(env["studio"].cfg.process, "keep_depth", False)
    seen, _ = _seen_in_refine(monkeypatch)
    assert _wait(env, _make_mesh(env)["id"])["state"] == "done"
    assert seen["dirs"] == [] and _caches(env) == []
    assert "depth_cache" not in _track_report(env)
    assert (env["scan_dir"] / "result" / "mesh.ply").read_bytes() == on


# =============================================================================================== second review (2026-12-16)
def test_the_sweep_leaves_files_and_links_alone_without_waiting(env, tmp_path, caplog):
    """A: only real folders are swept; a file or a junction named like one is left as it is, at once, said once."""
    import os

    pm = env["studio"].processing
    f = env["root"] / f"{DEPTH_CACHE_PREFIX}a-file"
    f.write_bytes(b"x")
    made = [f]
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_bytes(b"keep")
    link = env["root"] / f"{DEPTH_CACHE_PREFIX}a-link"
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
        made.append(link)
    except OSError:
        pass
    try:
        t0 = time.monotonic()
        with caplog.at_level("INFO", logger="ohs.server.processing"):
            pm.sweep_depth_caches()
            pm.sweep_depth_caches()
        assert time.monotonic() - t0 < 1.0, "the sweep waited on something it cannot remove"
        assert all(p.exists() or p.is_symlink() for p in made) and (target / "keep.txt").exists()
        said = [r.getMessage() for r in caplog.records if "not a folder" in r.getMessage()]
        assert len(said) == len(made), said  # once each, not at every sweep
    finally:
        for p in made:
            if p == f:
                p.unlink()
            else:
                os.rmdir(p) if os.name == "nt" else p.unlink()


def test_a_failing_start_of_the_kept_depth_leaves_nothing_behind(env, monkeypatch):
    """B: the folder's start is inside the run's try: the run's own folder and the kept depth go too."""
    def boom(self, ctx):
        raise RuntimeError("the kept depth could not start")

    monkeypatch.setattr(ProcessManager, "_start_depth_cache", boom)
    j = _wait(env, _make_mesh(env)["id"])
    assert j["state"] == "failed"
    assert _caches(env) == []
    assert not [p for p in env["scan_dir"].iterdir() if p.name.startswith(".remake-")]


def test_another_apps_running_folder_is_spared(env):
    """C: each folder names the process that made it; a folder of a process that is alive is spared, one of a process
    that ended, of this process without the job running, or without the name is swept."""
    import json
    import os
    import subprocess
    import sys

    pm = env["studio"].processing
    gone_pid = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True,
                              text=True, check=True).stdout.strip()
    folders = {"other-alive": os.getppid(), "other-ended": int(gone_pid), "mine-not-running": os.getpid(),
               "no-owner": None}
    for name, pid in folders.items():
        d = env["root"] / f"{DEPTH_CACHE_PREFIX}{name}"
        d.mkdir()
        if pid is not None:
            (d / "owner.json").write_text(json.dumps({"pid": pid}), encoding="utf-8")
    pm.sweep_depth_caches()
    left = {n for n in folders if (env["root"] / f"{DEPTH_CACHE_PREFIX}{n}").exists()}
    assert left == {"other-alive"}
    shutil.rmtree(env["root"] / f"{DEPTH_CACHE_PREFIX}other-alive")


def test_a_running_jobs_folder_names_this_process(env, monkeypatch):
    """C: the owner file is there while the job runs."""
    import json
    import os

    seen = {}
    real = ProcessManager._do_refine

    def at_refine(self, ctx, sp, prog):
        p = Path(self.st.projects.root) / f"{DEPTH_CACHE_PREFIX}{ctx.job.id}" / "owner.json"
        seen["owner"] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        return real(self, ctx, sp, prog)

    monkeypatch.setattr(ProcessManager, "_do_refine", at_refine)
    assert _wait(env, _make_mesh(env)["id"])["state"] == "done"
    assert seen["owner"] is not None and seen["owner"]["pid"] == os.getpid()
    assert _caches(env) == []
