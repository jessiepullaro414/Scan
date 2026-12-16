"""One ``chat`` call for every assistant provider (docs/AI_PLAN.md section 2).

* **Claude** goes through Anthropic's official ``anthropic`` package, an optional dependency (the ``assist`` extra):
  it is imported only when Claude is used, and its absence is told to the user in words. Model default
  ``claude-opus-5-5``; refusals are handled (``stop_reason`` "refusal") and, on the models that take it, the API's
  server-side fallback is asked for.
* **A local model and OpenAI** speak the OpenAI-style ``/chat/completions`` interface, sent with the standard
  library (no new dependency).

**Where a key goes.** Claude's and OpenAI's addresses are fixed (:data:`ohs.assist.settings.DEFAULTS`, https), and no
redirect is followed: the standard library would copy the ``Authorization`` header to the new host, and the SDK's
HTTP client its ``x-api-key``. A local model's optional key goes to the user's own address, also over plain http; the
page's "what is sent" line then says that the connection is not encrypted. This PC's own address is never reached
through a proxy. A key is never put in an error or the log (:func:`_quoted` takes it out of a server's
own words).

**Time.** ``timeout_s`` is the whole call's, not one read's (:func:`_within`).

Every failure comes back as :class:`AssistError` with a sentence saying what happened and what to do. Only the text
given is sent: no picture, recording or mesh.
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import logging
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from ohs.assist.errors import AssistError
from ohs.assist.settings import DEFAULTS, AssistSettings, on_this_pc

__all__ = ["AssistError", "Reply", "chat", "anthropic_available", "packaged", "FALLBACK_MODELS"]

log = logging.getLogger(__name__)

#: Claude models that take the API's server-side refusal fallback (``fallbacks: "default"``)
FALLBACK_MODELS = frozenset({"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5",
                             "claude-sonnet-5-5"})
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_REPLY = 200_000
MAX_SERVER_WORDS = 200
SETTINGS_HINT = "Check the model in Settings, under Assistant."


@dataclass
class Reply:
    text: str
    provider: str
    model: str
    ms: float


def anthropic_available() -> bool:
    """Whether the package is there, without loading it (Settings asks each time it opens)."""
    try:
        return importlib.util.find_spec("anthropic") is not None
    except ValueError:
        return False


def packaged() -> bool:
    """Whether this is the packaged program (PyInstaller), where the user cannot add a Python package."""
    return bool(getattr(sys, "frozen", False))


def chat(s: AssistSettings, key: str | None, system: str, user: str, *, max_tokens: int = 16000,
         anthropic_client: Any = None, urlopen: Callable[..., Any] | None = None) -> Reply:
    """Send one system prompt and one user message; return the model's text.

    ``anthropic_client`` / ``urlopen`` replace the real ones in tests."""
    if not s.on:
        raise AssistError("The assistant is off.", "Choose one in Settings, under Assistant.", status=409)
    if s.needs_key and not key:
        raise AssistError("There is no API key for " + ("Claude." if s.provider == "claude" else "OpenAI."),
                          "Enter one in Settings, under Assistant.", status=409)
    model = s.model_name()
    if not model:
        raise AssistError("No model is chosen.", "Enter the model's name in Settings, under Assistant.", status=409)
    t0 = time.perf_counter()
    if s.provider == "claude":
        who = "Claude"
        text = _within(s.timeout_s, who,
                       lambda: _claude(s, key or "", model, system, user, max_tokens, anthropic_client))
    else:
        who = _who(s)
        text = _within(s.timeout_s, who, lambda: _openai_style(s, key, model, system, user, urlopen or _urlopen))
    return Reply(text=text[:MAX_REPLY], provider=s.provider, model=model, ms=round((time.perf_counter() - t0) * 1e3, 1))


def _who(s: AssistSettings) -> str:
    return "OpenAI" if s.provider == "openai" else "The local model"


def _too_late(who: str) -> AssistError:
    hint = "Try again, or allow a longer wait in Settings, under Assistant."
    if who != "The local model":  # the request left behind is not called back
        hint += f" {who} may still finish this question and charge for it, so asking again can cost twice."
    return AssistError(f"{who} did not answer in time.", hint, status=504)


def _within(seconds: float, who: str, fn: Callable[[], str]) -> str:
    """``fn()``'s result, or the "in time" error after ``seconds`` in all. A socket's own limit is for one read, so a
    server that sends a little at a time could hold the call for ever. The call left behind ends by that limit."""
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["text"] = fn()
        except BaseException as e:  # noqa: BLE001 - raised again in the caller's thread
            box["raised"] = e

    th = threading.Thread(target=work, name="assist-chat", daemon=True)
    th.start()
    th.join(seconds)
    if "raised" in box:
        raise box["raised"]
    if "text" not in box:
        raise _too_late(who)
    return box["text"]


def _quoted(words: Any, key: str | None) -> str:
    """A server's own reason, labelled as its words: one line, cut short, the key taken out; "" when there is none."""
    if not isinstance(words, str):
        return ""
    if key:
        words = words.replace(key, "(the key)")
    words = " ".join(words.split()).replace('"', "'")
    if not words:
        return ""
    if len(words) > MAX_SERVER_WORDS:
        words = words[:MAX_SERVER_WORDS].rstrip() + "..."
    return f' The server\'s words: "{words}".'


# ---------------------------------------------------------------------------------------------- Claude
def _claude(s: AssistSettings, key: str, model: str, system: str, user: str, max_tokens: int, client: Any) -> str:
    try:
        import anthropic
    except ImportError:
        anthropic = None  # type: ignore[assignment]
        if client is None:
            hint = ("This version of Studio comes without it. Choose a local model or ChatGPT in Settings." if packaged()
                    else "Add it to Studio's Python (the AI plan in the documentation says how), or choose another "
                         "assistant in Settings.")
            raise AssistError("Claude needs an extra part, the anthropic package, which is not there.", hint,
                              status=409) from None
    if client is None:
        # the address is given, so that ANTHROPIC_BASE_URL cannot send the key elsewhere
        client = anthropic.Anthropic(api_key=key, base_url=DEFAULTS["claude"]["base_url"], timeout=s.timeout_s,
                                     max_retries=1,
                                     http_client=anthropic.DefaultHttpxClient(follow_redirects=False))
    kw: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "system": system,
                          "messages": [{"role": "user", "content": user}]}
    try:
        if model in FALLBACK_MODELS:
            resp = client.beta.messages.create(betas=[_FALLBACK_BETA], fallbacks="default", **kw)
        else:
            resp = client.messages.create(**kw)
    except Exception as e:  # noqa: BLE001 - mapped to words below
        raise _claude_error(e, anthropic, key) from None
    if getattr(resp, "stop_reason", None) == "refusal":
        raise AssistError("Claude declined to answer this.", "Try again, or choose another model.")
    text = "".join(getattr(b, "text", "") for b in (getattr(resp, "content", None) or [])
                   if getattr(b, "type", None) == "text")
    if not text.strip():
        raise AssistError("Claude sent an empty answer.", "Try again.")
    return text


def _claude_error(e: Exception, anthropic: Any, key: str) -> AssistError:
    log.warning("Claude's request failed: %s%s", type(e).__name__, _quoted(str(e), key))
    if anthropic is not None:
        if isinstance(e, anthropic.AuthenticationError):
            return AssistError("Claude did not accept the API key.", "Check the key in Settings, under Assistant.",
                               status=401)
        if isinstance(e, anthropic.PermissionDeniedError):
            return AssistError("This API key may not use that model.", "Choose another model, or check the key's "
                               "workspace in the Claude Console.", status=403)
        if isinstance(e, anthropic.NotFoundError):
            return AssistError("Claude does not know that model name.", SETTINGS_HINT, status=404)
        if isinstance(e, anthropic.RateLimitError):
            return AssistError("Claude is busy or the key's limit is reached.", "Wait a minute and try again.",
                               status=429)
        if isinstance(e, anthropic.BadRequestError):
            body = getattr(e, "body", None)
            err = body.get("error") if isinstance(body, dict) else None
            words = err.get("message") if isinstance(err, dict) else None
            return AssistError("Claude refused the request." + _quoted(words, key), SETTINGS_HINT, status=400)
        if isinstance(e, anthropic.APITimeoutError):
            return _too_late("Claude")
        if isinstance(e, anthropic.APIStatusError):
            return AssistError(f"Claude answered with an error ({e.status_code}).", "Try again later.")
        if isinstance(e, anthropic.APIConnectionError):
            return AssistError("Studio could not reach Claude.", "Check the internet connection.", status=503)
    return AssistError("Claude could not answer.", "Try again. If it keeps failing, save a log in Settings.")


# ---------------------------------------------------------------------------------------------- OpenAI-style
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an error: the standard library would send the key along to the new address."""

    def redirect_request(self, *a: Any, **k: Any) -> None:
        return None


def _urlopen(req: urllib.request.Request, timeout: float) -> Any:
    handlers: list[Any] = [_NoRedirect]
    if on_this_pc(req.full_url):  # a proxy set on the PC would carry the question to another one
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def _openai_style(s: AssistSettings, key: str | None, model: str, system: str, user: str, urlopen: Callable) -> str:
    who = _who(s)
    body = json.dumps({"model": model, "stream": False,
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(s.url() + "/chat/completions", data=body.encode("utf-8"), headers=headers,
                                 method="POST")
    try:
        with urlopen(req, timeout=s.timeout_s) as r:
            raw = r.read(MAX_REPLY * 4)
    except urllib.error.HTTPError as e:
        raise _http_error(e.code, s, _server_words(e), key) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        if isinstance(getattr(e, "reason", e), TimeoutError) or isinstance(e, TimeoutError):
            raise _too_late(who) from None
        log.warning("%s could not be reached: %s", who, type(e).__name__)
        hint = (f"Check that Ollama, LM Studio or your own server is running and that its address is right: {s.url()}."
                if s.provider == "local" else "Check the internet connection.")
        raise AssistError("Studio could not reach " + ("the local model." if s.provider == "local" else "OpenAI."),
                          hint, status=503) from None
    try:
        data = json.loads(raw.decode("utf-8"))
        text = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise AssistError(f"{who} sent an answer Studio could not read.",
                          "Check the address in Settings: it should end in /v1." if s.provider == "local"
                          else "Try again later.") from None
    if not isinstance(text, str) or not text.strip():
        raise AssistError(f"{who} sent an empty answer.", "Try again, or choose another model.")
    return text


def _server_words(e: urllib.error.HTTPError) -> str:
    """The server's own reason from its JSON answer ("" when it gives none)."""
    try:
        err = json.loads(e.read(20_000).decode("utf-8", "replace")).get("error")
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return ""
    msg = err.get("message") if isinstance(err, dict) else err
    return msg if isinstance(msg, str) else ""


def _http_error(code: int, s: AssistSettings, words: str, key: str | None) -> AssistError:
    who, local = _who(s), s.provider == "local"
    log.warning("%s answered with status %d.%s", who, code, _quoted(words, key))
    if 300 <= code < 400:
        return AssistError(f"{who} answered from another address, which Studio does not follow.",
                           "Enter the server's final address in Settings, under Assistant." if local
                           else "Try again later.")
    if code in (401, 403):
        return AssistError(f"{who} did not accept the API key.",
                           "This server wants a key: set the OHS_LOCAL_KEY environment variable to it and restart "
                           "Studio." if local else "Check the key in Settings, under Assistant.", status=401)
    if code == 404:
        return AssistError(f"{who} does not know that model or address.",
                           "Check the model's name and the address in Settings, under Assistant." if local
                           else SETTINGS_HINT, status=404)
    if code == 429:
        return AssistError(f"{who} is busy or the key's limit is reached.", "Wait a minute and try again.",
                           status=429)
    if local and "out of memory" in words.lower():
        return AssistError("The local model did not fit in the graphics card's memory.",
                           "Close what else is using the card (another loaded model, for example), or choose a "
                           "smaller model.", status=503)
    return AssistError(f"{who} answered with an error ({code})." + _quoted(words, key), "Try again later.")
