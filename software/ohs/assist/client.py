"""One ``chat`` call for every assistant provider (docs/AI_PLAN.md section 2).

* **Claude** goes through Anthropic's official ``anthropic`` package, an optional dependency
  (``pip install anthropic``, or the ``assist`` extra): it is imported only when Claude is used, and its absence is
  told to the user in words. Model default ``claude-opus-5-5``; refusals are handled (``stop_reason`` "refusal")
  and, on the models that take it, the API's server-side fallback is asked for.
* **A local model and OpenAI** speak the OpenAI-style ``/chat/completions`` interface, sent with the standard
  library (no new dependency).

Every failure comes back as :class:`AssistError` with a sentence saying what happened and what to do. Only the text
given is sent: no picture, recording or mesh.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from ohs.assist.settings import AssistSettings

__all__ = ["AssistError", "Reply", "chat", "anthropic_available", "FALLBACK_MODELS"]

log = logging.getLogger(__name__)

#: Claude models that take the API's server-side refusal fallback (``fallbacks: "default"``)
FALLBACK_MODELS = frozenset({"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5",
                             "claude-sonnet-5-5"})
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_REPLY = 200_000


class AssistError(Exception):
    def __init__(self, detail: str, hint: str | None = None, *, status: int = 502) -> None:
        super().__init__(detail)
        self.detail = detail
        self.hint = hint
        self.status = status


@dataclass
class Reply:
    text: str
    provider: str
    model: str
    ms: float


def anthropic_available() -> bool:
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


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
        raise AssistError("No model is chosen.", "Enter the model's name in Settings, under Assistant "
                          "(for Ollama, a name from `ollama list`).", status=409)
    t0 = time.perf_counter()
    if s.provider == "claude":
        text = _claude(s, key or "", model, system, user, max_tokens, anthropic_client)
    else:
        text = _openai_style(s, key, model, system, user, urlopen or urllib.request.urlopen)
    return Reply(text=text[:MAX_REPLY], provider=s.provider, model=model, ms=round((time.perf_counter() - t0) * 1e3, 1))


# ---------------------------------------------------------------------------------------------- Claude
def _claude(s: AssistSettings, key: str, model: str, system: str, user: str, max_tokens: int, client: Any) -> str:
    try:
        import anthropic
    except ImportError:
        anthropic = None  # type: ignore[assignment]
        if client is None:
            raise AssistError("Claude needs the anthropic package, which is not installed.",
                              "Install it into Studio's Python with `pip install anthropic`, or choose a local "
                              "model.", status=409) from None
    if client is None:
        client = anthropic.Anthropic(api_key=key, timeout=s.timeout_s, max_retries=2)
    kw: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "system": system,
                          "messages": [{"role": "user", "content": user}]}
    try:
        if model in FALLBACK_MODELS:
            resp = client.beta.messages.create(betas=[_FALLBACK_BETA], fallbacks="default", **kw)
        else:
            resp = client.messages.create(**kw)
    except Exception as e:  # noqa: BLE001 - mapped to words below
        raise _claude_error(e, anthropic) from None
    if getattr(resp, "stop_reason", None) == "refusal":
        raise AssistError("Claude declined to answer this.", "Try again, or choose another model.")
    text = "".join(getattr(b, "text", "") for b in (getattr(resp, "content", None) or [])
                   if getattr(b, "type", None) == "text")
    if not text.strip():
        raise AssistError("Claude sent an empty answer.", "Try again.")
    return text


def _claude_error(e: Exception, anthropic: Any) -> AssistError:
    if anthropic is None:
        return AssistError(f"Claude could not answer: {e}.", "Try again.")
    if isinstance(e, anthropic.AuthenticationError):
        return AssistError("Claude did not accept the API key.", "Check the key in Settings, under Assistant.",
                           status=401)
    if isinstance(e, anthropic.PermissionDeniedError):
        return AssistError("This API key may not use that model.", "Choose another model, or check the key's "
                           "workspace in the Claude Console.", status=403)
    if isinstance(e, anthropic.NotFoundError):
        return AssistError("Claude does not know that model name.", "Check the model in Settings, under "
                           "Assistant (for example claude-opus-5-5).", status=404)
    if isinstance(e, anthropic.RateLimitError):
        return AssistError("Claude is busy or the key's limit is reached.", "Wait a minute and try again.",
                           status=429)
    if isinstance(e, anthropic.BadRequestError):
        return AssistError(f"Claude refused the request: {getattr(e, 'message', e)}.", "Check the model name.",
                           status=400)
    if isinstance(e, anthropic.APITimeoutError):
        return AssistError("Claude did not answer in time.", "Try again, or raise the time limit.", status=504)
    if isinstance(e, anthropic.APIStatusError):
        return AssistError(f"Claude answered with an error ({e.status_code}).", "Try again later.")
    if isinstance(e, anthropic.APIConnectionError):
        return AssistError("Studio could not reach Claude.", "Check the internet connection.", status=503)
    return AssistError(f"Claude could not answer: {e}.", "Try again.")


# ---------------------------------------------------------------------------------------------- OpenAI-style
def _openai_style(s: AssistSettings, key: str | None, model: str, system: str, user: str, urlopen: Callable) -> str:
    who = "OpenAI" if s.provider == "openai" else "The local model"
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
        raise _http_error(e.code, who, s) from None
    except (urllib.error.URLError, OSError) as e:
        if isinstance(getattr(e, "reason", e), TimeoutError) or isinstance(e, TimeoutError):
            raise AssistError(f"{who} did not answer in time.", "Try again, or raise the time limit.",
                              status=504) from None
        hint = ("Check that Ollama or LM Studio is running and its address in Settings is right "
                f"({s.url()})." if s.provider == "local" else "Check the internet connection.")
        raise AssistError(f"Studio could not reach {who.lower() if s.provider == 'local' else who}.", hint,
                          status=503) from None
    try:
        data = json.loads(raw.decode("utf-8"))
        text = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise AssistError(f"{who} sent an answer Studio could not read.", "Check the address: it should end in "
                          "/v1 (for Ollama, http://127.0.0.1:11434/v1).") from None
    if not isinstance(text, str) or not text.strip():
        raise AssistError(f"{who} sent an empty answer.", "Try again, or choose another model.")
    return text


def _http_error(code: int, who: str, s: AssistSettings) -> AssistError:
    if code in (401, 403):
        return AssistError(f"{who} did not accept the API key.", "Check the key in Settings, under Assistant.",
                           status=401)
    if code == 404:
        return AssistError(f"{who} does not know that model or address.",
                           "Check the model name and the address in Settings, under Assistant"
                           + (" (`ollama list` shows the models you have)." if s.provider == "local" else "."),
                           status=404)
    if code == 429:
        return AssistError(f"{who} is busy or the key's limit is reached.", "Wait a minute and try again.",
                           status=429)
    return AssistError(f"{who} answered with an error ({code}).", "Try again later.")
