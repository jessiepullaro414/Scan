"""Which assistant to use (docs/AI_PLAN.md section 2), kept in ``<data_dir>/assist.json``.

Its own file, not the config file: a setting here never needs the config's other keys, and the file holds no key
(:mod:`ohs.assist.keys` keeps those). ``provider`` is one of :data:`PROVIDERS`:

* ``"off"``: no assistant (the default). Nothing makes a network request.
* ``"local"``: a model on this PC or the local network through the OpenAI-style chat interface that Ollama,
  LM Studio and llama.cpp's server offer. No key needed (an optional one is sent if stored).
* ``"claude"``: Anthropic's API, with the user's own key.
* ``"openai"``: OpenAI's API (ChatGPT's models), with the user's own key.

Only a local model has an address to choose. Claude's and OpenAI's are fixed (:data:`DEFAULTS`), so that a key cannot
go anywhere else: an address left over from a local model, or written into the file, is not used for them.
"""
from __future__ import annotations

import json
import logging
import math
import os
import socket
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ohs.assist.errors import AssistError

__all__ = ["PROVIDERS", "PROVIDER_LABELS", "DEFAULTS", "AssistSettings", "load", "on_this_pc", "save", "FILE_NAME"]

log = logging.getLogger(__name__)

FILE_NAME = "assist.json"

PROVIDERS = ("off", "local", "claude", "openai")
PROVIDER_LABELS = {"off": "Off", "local": "A local model (Ollama, LM Studio)", "claude": "Claude (Anthropic)",
                   "openai": "ChatGPT (OpenAI)"}

#: per provider, the address and model used when the setting is left empty
DEFAULTS: dict[str, dict[str, str]] = {
    "off": {"base_url": "", "model": ""},
    "local": {"base_url": "http://127.0.0.1:11434/v1", "model": ""},  # Ollama's address; the model is the user's
    "claude": {"base_url": "https://api.anthropic.com", "model": "claude-opus-5-5"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": ""},
}

MAX_TEXT = 200
TIMEOUT_RANGE = (5.0, 600.0)


def on_this_pc(url: str) -> bool:
    """Whether an address is this PC's own (localhost, 127.x.x.x, ::1); the page's ``receiver`` decides the same way."""
    try:
        host = urlparse(url).hostname or ""
        if host == "localhost":
            return True
        if ":" in host:
            return socket.inet_pton(socket.AF_INET6, host) == bytes(15) + b"\x01"
        return socket.inet_aton(host)[0] == 127
    except (OSError, ValueError):
        return False


@dataclass
class AssistSettings:
    """``base_url`` and ``model`` empty mean the provider's default (:data:`DEFAULTS`)."""

    provider: str = "off"
    base_url: str = ""
    model: str = ""
    timeout_s: float = 300.0

    @property
    def on(self) -> bool:
        return self.provider != "off"

    @property
    def needs_key(self) -> bool:
        return self.provider in ("claude", "openai")

    def url(self) -> str:
        own = self.base_url if self.provider == "local" else ""
        return (own or DEFAULTS[self.provider]["base_url"]).rstrip("/")

    def model_name(self) -> str:
        return self.model or DEFAULTS[self.provider]["model"]

    def checked(self) -> "AssistSettings":
        """A copy with every value checked; raises :class:`AssistError` (422)."""
        p = str(self.provider or "off").strip().lower()
        if p not in PROVIDERS:
            raise AssistError("There is no such assistant.", "Choose one from the list.", status=422)
        base = str(self.base_url or "").strip() if p == "local" else ""
        model = str(self.model or "").strip()
        if len(base) > MAX_TEXT or len(model) > MAX_TEXT:
            raise AssistError("The address or the model's name is too long.", "Shorten it.", status=422)
        if base:
            try:
                u = urlparse(base)
                ok = u.scheme in ("http", "https") and bool(u.hostname) and (u.port is None or u.port > 0)
            except ValueError:  # a port that is no number, a bracket left open
                ok = False
            if not ok or any(c.isspace() for c in base):
                raise AssistError("That is not an address Studio can use.",
                                  "It starts with http:// or https://, like http://127.0.0.1:11434/v1.", status=422)
            if u.username is not None or u.query or u.fragment:
                raise AssistError("The address has a name, a password or a question mark in it.",
                                  "Give only the server's address, like http://127.0.0.1:11434/v1.", status=422)
        if any(c.isspace() for c in model):
            raise AssistError("A model's name has no spaces in it.", "Check the name.", status=422)
        try:
            t = float(self.timeout_s)
        except (TypeError, ValueError):
            raise AssistError("The longest wait is a number of seconds.", "Enter 300, for example.", status=422) from None
        if not math.isfinite(t) or t <= 0:  # an emptied field
            t = AssistSettings.timeout_s
        t = min(max(t, TIMEOUT_RANGE[0]), TIMEOUT_RANGE[1])
        return AssistSettings(provider=p, base_url=base, model=model, timeout_s=t)

    def public(self) -> dict[str, Any]:
        """For the page: the stored values and what is used when they are empty."""
        return {**asdict(self), "url_used": self.url() if self.on else "", "model_used": self.model_name()}


def load(data_dir: str | Path) -> AssistSettings:
    """The saved settings, or the defaults (off) when there are none or the file cannot be read."""
    path = Path(data_dir) / FILE_NAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return AssistSettings()
    except (OSError, ValueError) as e:
        log.warning("could not read %s (%s); the assistant is off", path, e)
        return AssistSettings()
    if not isinstance(raw, dict):
        return AssistSettings()
    try:
        return AssistSettings(**{k: raw[k] for k in ("provider", "base_url", "model", "timeout_s") if k in raw}).checked()
    except (TypeError, AssistError) as e:
        log.warning("the assistant settings in %s are not valid (%s); the assistant is off", path, e)
        return AssistSettings()


def save(data_dir: str | Path, s: AssistSettings) -> AssistSettings:
    """Check and write the settings (atomically); returns what was written."""
    s = s.checked()
    path = Path(data_dir) / FILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(asdict(s), indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return s
