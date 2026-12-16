"""The assistant in Studio (docs/AI_PLAN.md): its settings, its keys, a connection test and the scan doctor.

Routes (:func:`add_routes`)::

    GET    /api/assist                                  settings, which keys are present (never the keys)
    POST   /api/assist                                  {provider, base_url, model, timeout_s}
    POST   /api/assist/key                              {provider, key}: kept with Windows' data protection
    DELETE /api/assist/key/{provider}
    POST   /api/assist/test                             one short request to the chosen model
    GET    /api/projects/{pid}/scans/{sid}/doctor       the saved answer for this scan's current report, or null
    POST   /api/projects/{pid}/scans/{sid}/doctor       ask (again); saved as result/doctor.json

The doctor reads ``result/report.json`` only and writes ``result/doctor.json`` only; it changes nothing else. A saved
answer is shown again while the report it was made from is the same file (same size and time) and the same provider
and model are chosen. One request at a time goes to a provider (409 for the next). With the assistant off the doctor still answers, from the app's own findings
(:func:`ohs.assist.doctor.fallback`), without any network request.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from pydantic import BaseModel

from ohs.assist import doctor
from ohs.assist.client import AssistError, anthropic_available, chat, packaged
from ohs.assist.keys import ENV, KeyStore
from ohs.assist.settings import DEFAULTS, PROVIDER_LABELS, PROVIDERS, AssistSettings, load, save
from ohs.server.protocol import ApiError, jsonable, now_iso

__all__ = ["AssistManager", "add_routes", "DOCTOR_FILE"]

log = logging.getLogger(__name__)

DOCTOR_FILE = "doctor.json"
MAX_REPORT_BYTES = 64 * 1024 * 1024


class AssistBody(BaseModel):
    provider: str
    base_url: str = ""
    model: str = ""
    timeout_s: float = 300.0


class KeyBody(BaseModel):
    provider: str
    key: str


class AssistManager:
    def __init__(self, st: Any, *, keys: KeyStore | None = None, chat_fn: Any = None) -> None:
        self.st = st
        self.dir = Path(st.data_dir)
        self.keys = keys or KeyStore(self.dir)
        self.chat_fn = chat_fn or chat
        self._lock = threading.Lock()
        self._busy: set[tuple[str, str]] = set()
        self._asking: set[str] = set()  # the providers with a request under way

    # ------------------------------------------------------------------ settings
    def settings(self) -> AssistSettings:
        return load(self.dir)

    def state(self) -> dict:
        s = self.settings()
        have = anthropic_available()
        # the packaged program cannot be given the part Claude needs: offered there only when it came with it
        offered = [p for p in PROVIDERS if p != "claude" or have or not packaged() or s.provider == "claude"]
        return {"settings": s.public(), "providers": [{"id": p, "label": PROVIDER_LABELS[p], **DEFAULTS[p]}
                                                       for p in offered],
                "keys": {p: self.keys.source(p) for p in ("claude", "openai", "local")},
                "key_env": dict(ENV), "can_store_keys": self.keys.can_store,
                "anthropic_installed": have, "packaged": packaged()}

    def set_settings(self, body: AssistBody) -> dict:
        try:
            save(self.dir, AssistSettings(body.provider, body.base_url, body.model, body.timeout_s))
        except AssistError as e:
            raise ApiError(e.status, e.detail, e.hint) from None
        except OSError as e:
            log.warning("the assistant's settings could not be written: %s", e)
            raise ApiError(500, "The assistant's settings could not be saved.", "Try again.") from None
        log.info("assistant set to %s", body.provider)
        return self.state()

    def set_key(self, body: KeyBody) -> dict:
        try:
            self.keys.set(body.provider, body.key)
        except AssistError as e:
            raise ApiError(e.status, e.detail, e.hint) from None
        except OSError as e:
            log.warning("the assistant's key could not be kept: %s", e)
            raise ApiError(500, "The key could not be kept.", "Try again.") from None
        log.info("assistant key for %s stored", body.provider)
        return self.state()

    def clear_key(self, provider: str) -> dict:
        try:
            self.keys.clear(provider)
        except AssistError as e:
            raise ApiError(e.status, e.detail, e.hint) from None
        except OSError as e:
            log.warning("the assistant's key could not be removed: %s", e)
            raise ApiError(500, "The key could not be removed.", "Try again.") from None
        return self.state()

    def _key(self, s: AssistSettings) -> str | None:
        return self.keys.get(s.provider) if s.provider in ("claude", "openai", "local") else None

    @contextmanager
    def _one_at_a_time(self, s: AssistSettings) -> Iterator[None]:
        """A paid service is not asked twice by a second click, and a local model answers one question at a time."""
        if not s.on:
            yield
            return
        with self._lock:
            if s.provider in self._asking:
                raise ApiError(409, "The assistant is still answering another question.", "Wait for its answer.")
            self._asking.add(s.provider)
        try:
            yield
        finally:
            with self._lock:
                self._asking.discard(s.provider)

    def test(self) -> dict:
        s = self.settings()
        try:
            # room for a thinking model's thinking before its one word
            with self._one_at_a_time(s):
                r = self.chat_fn(s, self._key(s), "Answer with one word.", "Say: ready", max_tokens=4000)
        except AssistError as e:
            raise ApiError(e.status if 400 <= e.status < 600 else 502, e.detail, e.hint) from None
        return {"ok": True, "provider": r.provider, "model": r.model, "ms": r.ms, "reply": r.text.strip()[:80]}

    # ------------------------------------------------------------------ the doctor
    def _report(self, pid: str, sid: str) -> tuple[Path, dict, dict]:
        res = Path(self.st.projects.result_dir(pid, sid))
        path = res / "report.json"
        try:
            stat = path.stat()
        except FileNotFoundError:
            raise ApiError(404, "This scan has no mesh yet, so there is nothing to explain.",
                           "Make the mesh first.") from None
        if stat.st_size > MAX_REPORT_BYTES:
            raise ApiError(413, "This scan's report is too large to read.")
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ApiError(500, "This scan's report could not be read.", "Make the mesh again.") from None
        return res, report, {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}

    @staticmethod
    def _same(saved: dict, made_from: dict, s: AssistSettings) -> bool:
        return (saved.get("made_from") == made_from and saved.get("provider") == s.provider
                and (saved.get("source") == "findings" or saved.get("model") == s.model_name()))

    def doctor_get(self, pid: str, sid: str) -> dict:
        res, _, made_from = self._report(pid, sid)
        s = self.settings()
        try:
            saved = json.loads((res / DOCTOR_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = None
        if isinstance(saved, dict) and self._same(saved, made_from, s):
            return self._answer(saved, s)
        return self._answer(None, s)

    def _answer(self, found: dict | None, s: AssistSettings) -> dict:
        """``address``: where a question goes, for the line beside the button ("" when off); ``has_key``: whether a key
        goes with it (yes or no, never the key)."""
        return {"doctor": found, "assistant": s.provider, "address": s.url() if s.on else "",
                "has_key": s.on and self.keys.source(s.provider) is not None}

    def doctor_run(self, pid: str, sid: str) -> dict:
        k = (pid, sid)
        with self._lock:
            if k in self._busy:
                raise ApiError(409, "The assistant is already looking at this scan.", "Wait for its answer.")
            self._busy.add(k)
        try:
            res, report, made_from = self._report(pid, sid)
            s = self.settings()
            with self._one_at_a_time(s):
                out = doctor.run(report, s, self._key(s), chat_fn=self.chat_fn)
            out.update(made_from=made_from, made=now_iso())
            tmp = res / (DOCTOR_FILE + ".tmp")
            tmp.write_text(json.dumps(jsonable(out), indent=1, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, res / DOCTOR_FILE)
            log.info("scan doctor %s/%s: %s, %d points, %d dropped", pid, sid, out["source"], len(out["points"]),
                     len(out["dropped"]))
            return self._answer(out, s)
        finally:
            with self._lock:
                self._busy.discard(k)


def add_routes(app: Any, st: Any, manager: Optional[AssistManager] = None) -> AssistManager:
    """Register the assistant's routes on ``app``; the manager is kept at ``app.state.assist``."""
    from fastapi.responses import JSONResponse

    m = manager or AssistManager(st)
    app.state.assist = m

    def j(x: Any, status: int = 200) -> JSONResponse:
        return JSONResponse(jsonable(x), status_code=status, headers={"Cache-Control": "no-store"})

    @app.get("/api/assist")
    def assist_state() -> JSONResponse:
        return j(m.state())

    @app.post("/api/assist")
    def assist_set(body: AssistBody) -> JSONResponse:
        return j(m.set_settings(body))

    @app.post("/api/assist/key")
    def assist_key(body: KeyBody) -> JSONResponse:
        return j(m.set_key(body))

    @app.delete("/api/assist/key/{provider}")
    def assist_key_clear(provider: str) -> JSONResponse:
        return j(m.clear_key(provider))

    @app.post("/api/assist/test")
    def assist_test() -> JSONResponse:
        return j(m.test())

    @app.get("/api/projects/{pid}/scans/{sid}/doctor")
    def doctor_get(pid: str, sid: str) -> JSONResponse:
        return j(m.doctor_get(pid, sid))

    @app.post("/api/projects/{pid}/scans/{sid}/doctor")
    def doctor_run(pid: str, sid: str) -> JSONResponse:
        return j(m.doctor_run(pid, sid))

    return m
