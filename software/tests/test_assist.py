"""The assistant (docs/AI_PLAN.md): settings, keys, the client's two paths, the scan doctor's number check, and the
server routes. No network: a local OpenAI-style server runs in a thread, and Claude is a fake client."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from ohs.assist import doctor
from ohs.assist.client import AssistError, Reply, chat
from ohs.assist.keys import KeyStore
from ohs.assist.settings import AssistSettings, load, save

# a report shaped like a real one (scan-20261215-102258), cut down
REPORT = {
    "frames": {"in_recording": 10815, "processed": 5062, "tracked_fraction": 1.0, "recorded_fps": 59.9988,
               "max_frame_rate": 30.0, "weak": {"slide": 0.0, "turn": 0.0}},
    "cuts": [], "failures": {},
    "imu": {"samples": 76589, "gyro_prior": False},
    "path_check": {"state": "warn", "jump_mm": 28.12, "window_s": 0.8, "limit_mm": 4.0, "frame": 60912,
                   "warning": "The camera path jumps by 28 mm near frame 60912."},
    "warnings": ["The camera path jumps by 28 mm near frame 60912."],
    "lasers": {"n_points_raw": {"horizontal": 11301, "vertical": 897826},
               "n_rejected_by_depth": {"horizontal": 639692, "vertical": 12299}},
    "mesh": {"n_faces": 1376699, "voxel_mm": 1.0, "sigma_mm": {"median": 0.8396, "p95": 3.4404, "within_0_3": 0.031}},
    "health": {"temperature_c": {"change": {"min": 0.63, "max": 1.55}},
               "straighten": {"loops_accepted": 7, "loop_candidates": 48, "correction_mm": 2.2674}},
    "health_status": {
        "state": "recalibrate", "label": "Recalibration required",
        "reasons": [{"state": "recalibrate", "label": "Recalibration required",
                     "reason": "This scan shows the two cameras out of line: left/right height mismatch 0.55 px.",
                     "action": {"step": "stereo", "text": "Redo the camera calibration"}}],
        "signs": {"row_error": {"value": 0.5477, "unit": "px", "check": 0.15, "recalibrate": 0.3,
                                "state": "recalibrate"},
                  "laser:horizontal": {"value": 0.8275, "unit": "mm", "check": 0.05, "recalibrate": 0.1,
                                       "state": "recalibrate"},
                  "gyro_jump": {"value": None, "unit": "deg", "check": 0.015, "recalibrate": 0.03, "state": None}}},
    "refine": {"residual_before": {"median": 0.5785}, "residual_after": {"median": 0.4234}},
    "params": {"pipeline": {"use_imu": False, "use_lasers": True}, "compute": {"fallbacks": []}},
    "timings_ms": {"total": {"median": 177.03}}, "wall_time_s": 948.4,
}


def _ids(fs):
    return {f["id"]: f for f in fs}


# ---------------------------------------------------------------------------------------------- facts
def test_facts_from_a_report():
    fs = _ids(doctor.facts(REPORT))
    assert fs["length"]["value"].startswith("180 s")
    assert "28 mm" in fs["path_jump"]["value"]
    assert fs["calibration"]["action"]["step"] == "stereo"
    assert fs["sign_row_error"]["value"].startswith("0.55 px")
    assert "sign_gyro_jump" not in fs  # no value: not a fact
    assert fs["laser_points_horizontal"]["value"] == "11301 used, 639692 thrown out by the depth check"
    assert "used to help tracking: no" in fs["imu"]["value"]
    assert not any(k.startswith("warning_") for k in fs)  # the path check's warning is not repeated
    assert "fallbacks" not in fs


def test_facts_of_an_empty_or_odd_report():
    assert doctor.facts({}) == []
    assert doctor.facts({"frames": "x", "mesh": {"sigma_mm": {"median": "nan"}}, "warnings": [3, "ok"]}) == [
        {"id": "warning_1", "label": "Warning from processing", "value": "ok"}]


# ---------------------------------------------------------------------------------------------- the check
def test_check_keeps_numbers_from_cited_facts_only():
    fs = doctor.facts(REPORT)
    ans = {"points": [
        {"text": "The cameras have moved out of line (0.55 px, limit 0.15 px). Redo the camera calibration.",
         "facts": ["sign_row_error"]},
        {"text": "The camera path jumped 28 mm near frame 60912.", "facts": ["path_jump"]},
        {"text": "Your scan is accurate to 0.05 mm.", "facts": ["surface_noise"]},  # invented number
        {"text": "The cameras moved 0.55 px.", "facts": ["path_jump"]},  # number from a fact it does not cite
        {"text": "Something.", "facts": ["no_such_fact"]},
        {"text": "Sixth point is cut.", "facts": ["length"]},
    ], "next_time": {"text": "Move slowly and keep about 1 metre away.", "facts": ["length"]}}
    out = doctor.check_answer(ans, fs)
    assert [p["facts"] for p in out["points"]] == [["sign_row_error"], ["path_jump"]]
    assert out["next_time"] is None
    assert len(out["dropped"]) == 4  # three bad points (the sixth is past MAX_POINTS) and the next-time line
    assert "0.05" in out["dropped"][0]["why"]


def test_check_rounding_and_actions():
    fs = doctor.facts(REPORT)
    ans = {"points": [{"text": "Recalibrate: the rows are off by about 0.6 px, and the surface noise is near 0.8 mm.",
                       "facts": ["calibration", "sign_row_error", "surface_noise"]}],
           "next_time": {"text": "Scan for about 3 minutes at most.", "facts": ["length"]}}
    out = doctor.check_answer(ans, fs)
    assert len(out["points"]) == 1 and out["points"][0]["action"]["step"] == "stereo"
    assert out["next_time"] is None  # "3 minutes" is not one of its numbers (180 s)
    # a written whole number may round a value of 1 or more, never one under 1
    assert doctor._number_ok("2", [2.27]) and not doctor._number_ok("1", [0.55])
    assert not doctor._number_ok("0.5", [0.55])  # a wrong rounding is not kept
    assert doctor._number_ok("-0.28", [0.2834]) and not doctor._number_ok("0.3", [0.2])


def test_parse_answer_inside_a_fence():
    assert doctor.parse_answer('Here:\n```json\n{"points": []}\n```') == {"points": []}
    with pytest.raises(ValueError):
        doctor.parse_answer("no json here")


def test_run_off_and_on():
    s_off = AssistSettings()
    res = doctor.run(REPORT, s_off, None, chat_fn=lambda *a, **k: pytest.fail("no request when off"))
    assert res["source"] == "findings" and res["error"] is None
    assert res["points"][0]["facts"] == ["calibration"] and res["points"][1]["facts"] == ["path_jump"]

    s = AssistSettings(provider="local", model="tiny")
    good = json.dumps({"points": [{"text": "The cameras are out of line by 0.55 px.", "facts": ["sign_row_error"]}],
                       "next_time": {"text": "Recalibrate before the next scan.", "facts": ["calibration"]}})
    res = doctor.run(REPORT, s, None, scan="scan-1", chat_fn=lambda *a, **k: Reply(good, "local", "tiny", 12.0))
    assert res["source"] == "model" and res["next_time"]["action"]["step"] == "stereo" and res["ms"] == 12.0

    bad = json.dumps({"points": [{"text": "It is 99 % accurate.", "facts": ["length"]}]})
    res = doctor.run(REPORT, s, None, chat_fn=lambda *a, **k: Reply(bad, "local", "tiny", 1.0))
    assert res["source"] == "findings" and res["error"] and res["dropped"]

    def boom(*a, **k):
        raise AssistError("Studio could not reach the local model.", "Start Ollama.")
    res = doctor.run(REPORT, s, None, chat_fn=boom)
    assert res["source"] == "findings" and res["error"]["detail"].startswith("Studio could not reach")


# ---------------------------------------------------------------------------------------------- settings, keys
def test_settings_round_trip_and_checks(tmp_path):
    assert load(tmp_path).provider == "off"
    s = save(tmp_path, AssistSettings(provider="LOCAL", model="qwen3:8b", timeout_s=9999))
    assert (s.provider, s.timeout_s) == ("local", 600.0)
    assert load(tmp_path).url() == "http://127.0.0.1:11434/v1"
    assert AssistSettings(provider="claude").model_name() == "claude-opus-5-5"
    for bad in (AssistSettings(provider="gpt"), AssistSettings(provider="local", base_url="ftp://x"),
                AssistSettings(provider="local", model="a b")):
        with pytest.raises(ValueError):
            bad.checked()
    (tmp_path / "assist.json").write_text("{bad", encoding="utf-8")
    assert load(tmp_path).provider == "off"


def test_keys(tmp_path):
    ks = KeyStore(tmp_path, protect=lambda b: b[::-1], unprotect=lambda b: b[::-1], env={})
    assert ks.get("claude") is None and ks.source("claude") is None
    ks.set("claude", "  sk-ant-test  ")
    assert ks.get("claude") == "sk-ant-test" and ks.source("claude") == "stored"
    assert b"sk-ant" not in (tmp_path / "assist-key-claude.bin").read_bytes()  # not kept as plain text
    with pytest.raises(ValueError):
        ks.set("claude", "has space")
    env = KeyStore(tmp_path, protect=lambda b: b, unprotect=lambda b: b, env={"OHS_CLAUDE_KEY": "from-env"})
    assert env.get("claude") == "from-env" and env.source("claude") == "env"
    assert ks.clear("claude") and ks.get("claude") is None
    nowin = KeyStore(tmp_path, env={})
    if not nowin.can_store:
        with pytest.raises(ValueError):
            nowin.set("openai", "k")


@pytest.mark.skipif(not __import__("sys").platform.startswith("win"), reason="DPAPI is Windows only")
def test_keys_dpapi_round_trip(tmp_path):
    ks = KeyStore(tmp_path, env={})
    ks.set("openai", "sk-test-123")
    assert ks.get("openai") == "sk-test-123"
    assert b"sk-test" not in (tmp_path / "assist-key-openai.bin").read_bytes()


# ---------------------------------------------------------------------------------------------- the client
class _Fake(BaseHTTPRequestHandler):
    seen: list = []
    reply: object = None
    status = 200

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Fake.seen.append((self.path, dict(self.headers), body))
        data = json.dumps(_Fake.reply).encode()
        self.send_response(_Fake.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def local_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    _Fake.seen, _Fake.status = [], 200
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_local_model(local_server):
    s = AssistSettings(provider="local", base_url=local_server, model="qwen3:8b", timeout_s=10)
    _Fake.reply = {"choices": [{"message": {"content": "ready"}}]}
    r = chat(s, None, "sys", "hello")
    assert r.text == "ready" and r.model == "qwen3:8b"
    path, headers, body = _Fake.seen[-1]
    assert path == "/v1/chat/completions" and body["messages"][0] == {"role": "system", "content": "sys"}
    assert "Authorization" not in headers
    _Fake.status = 404
    with pytest.raises(AssistError) as e:
        chat(s, None, "sys", "hello")
    assert e.value.status == 404 and "ollama list" in e.value.hint
    _Fake.status, _Fake.reply = 200, {"nope": 1}
    with pytest.raises(AssistError) as e:
        chat(s, None, "sys", "hello")
    assert "/v1" in e.value.hint


def test_unreachable_local_model():
    s = AssistSettings(provider="local", base_url="http://127.0.0.1:9/v1", model="m", timeout_s=5)
    with pytest.raises(AssistError) as e:
        chat(s, None, "sys", "hi")
    assert e.value.status == 503 and "Ollama" in e.value.hint


def test_needs_key_and_model():
    with pytest.raises(AssistError):
        chat(AssistSettings(provider="claude"), None, "s", "u")
    with pytest.raises(AssistError):
        chat(AssistSettings(provider="local"), None, "s", "u")  # no model chosen
    with pytest.raises(AssistError):
        chat(AssistSettings(), "k", "s", "u")  # off


class _FakeClaude:
    def __init__(self, resp):
        self.calls = []
        self.messages = SimpleNamespace(create=self._create(False))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create(True)))
        self.resp = resp

    def _create(self, beta):
        def create(**kw):
            self.calls.append((beta, kw))
            return self.resp
        return create


def test_claude_path():
    ok = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="thinking", thinking=""),
                                                          SimpleNamespace(type="text", text="ready")])
    fake = _FakeClaude(ok)
    r = chat(AssistSettings(provider="claude"), "sk-ant-x", "sys", "hi", anthropic_client=fake)
    assert r.text == "ready" and r.model == "claude-opus-5-5"
    beta, kw = fake.calls[-1]
    assert beta and kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["system"] == "sys" and kw["messages"] == [{"role": "user", "content": "hi"}]
    assert "thinking" not in kw and "temperature" not in kw
    fake2 = _FakeClaude(ok)
    chat(AssistSettings(provider="claude", model="claude-haiku-5-5"), "k", "s", "u", anthropic_client=fake2)
    assert fake2.calls[-1][0] is False  # no fallback parameter on a model that does not take it
    refused = _FakeClaude(SimpleNamespace(stop_reason="refusal", content=[]))
    with pytest.raises(AssistError):
        chat(AssistSettings(provider="claude"), "k", "s", "u", anthropic_client=refused)


# ---------------------------------------------------------------------------------------------- the server
def test_manager(tmp_path):
    from ohs.server.assisting import AssistBody, AssistManager, KeyBody
    from ohs.server.protocol import ApiError

    res = tmp_path / "projects" / "p1" / "scans" / "s1" / "result"
    res.mkdir(parents=True)
    projects = SimpleNamespace(result_dir=lambda pid, sid: tmp_path / "projects" / pid / "scans" / sid / "result")
    st = SimpleNamespace(data_dir=tmp_path / "data", projects=projects)
    good = json.dumps({"points": [{"text": "The camera path jumped 28 mm.", "facts": ["path_jump"]}]})
    calls = []

    def fake_chat(s, key, system, user, **kw):
        calls.append((s.provider, key, user))
        return Reply(good, s.provider, s.model_name(), 5.0)

    m = AssistManager(st, keys=KeyStore(st.data_dir, protect=lambda b: b, unprotect=lambda b: b, env={}),
                      chat_fn=fake_chat)
    with pytest.raises(ApiError) as e:
        m.doctor_get("p1", "s1")
    assert e.value.status == 404  # no mesh yet
    (res / "report.json").write_text(json.dumps(REPORT), encoding="utf-8")

    assert m.doctor_get("p1", "s1")["doctor"] is None
    out = m.doctor_run("p1", "s1")["doctor"]
    assert out["source"] == "findings" and not calls  # off: no request
    assert m.doctor_get("p1", "s1")["doctor"]["source"] == "findings"  # saved and shown again

    st_ = m.set_settings(AssistBody(provider="claude"))
    assert st_["settings"]["model_used"] == "claude-opus-5-5" and st_["keys"]["claude"] is None
    assert m.doctor_get("p1", "s1")["doctor"] is None  # another provider: ask again
    m.set_key(KeyBody(provider="claude", key="sk-ant-abc"))
    assert "sk-ant-abc" not in json.dumps(m.state())
    out = m.doctor_run("p1", "s1")["doctor"]
    assert out["source"] == "model" and calls[-1][:2] == ("claude", "sk-ant-abc")
    assert json.loads((res / "doctor.json").read_text(encoding="utf-8"))["points"][0]["facts"] == ["path_jump"]
    assert m.test()["ok"]

    (res / "report.json").write_text(json.dumps({**REPORT, "warnings": []}), encoding="utf-8")
    assert m.doctor_get("p1", "s1")["doctor"] is None  # the report changed (Make mesh again)

    with pytest.raises(ApiError):
        m.set_settings(AssistBody(provider="nope"))
    assert m.clear_key("claude")["keys"]["claude"] is None


def test_routes(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("uvicorn")
    requests = pytest.importorskip("requests")
    from ohs.app.config import Config
    from ohs.server.app import create_app
    from ohs.server.testing import ServerThread

    cfg = Config()
    cfg.paths.calibration = str(tmp_path / "no-calibration.json")
    app = create_app(cfg, projects_dir=tmp_path / "projects", demo_dir=tmp_path / "demo",
                     static_dir=tmp_path / "static", data_dir=tmp_path / "data", config_path=tmp_path / "config.toml")
    with ServerThread(app) as srv:
        r = requests.get(srv.url + "/api/assist", timeout=10)
        assert r.status_code == 200 and r.json()["settings"]["provider"] == "off"
        r = requests.post(srv.url + "/api/assist", json={"provider": "local", "model": "m"}, timeout=10)
        assert r.json()["settings"]["url_used"] == "http://127.0.0.1:11434/v1"
        r = requests.post(srv.url + "/api/assist", json={"provider": "bad"}, timeout=10)
        assert r.status_code == 422 and r.json()["detail"]
        r = requests.get(srv.url + "/api/projects/nope/scans/s1/doctor", timeout=10)
        assert r.status_code == 404
