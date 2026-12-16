"""API keys for the assistant (docs/AI_PLAN.md section 2), one per provider that needs one.

* An environment variable wins when set: ``OHS_CLAUDE_KEY`` / ``OHS_OPENAI_KEY`` (:data:`ENV`).
* Otherwise the key entered in Studio, kept in ``<data_dir>/assist-key-<provider>.bin`` encrypted with Windows'
  data protection (DPAPI, ``CryptProtectData``): only the same Windows user on the same PC can read it back.
* Elsewhere than Windows nothing is written: the key comes from the environment variable only
  (:attr:`KeyStore.can_store` is False and :meth:`KeyStore.set` refuses).

A key is never returned to the page, logged, or written into a project, a report or a recording.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from ohs.assist.errors import AssistError

__all__ = ["KeyStore", "ENV", "KEY_PROVIDERS"]

KEY_PROVIDERS = ("claude", "openai", "local")
ENV = {"claude": "OHS_CLAUDE_KEY", "openai": "OHS_OPENAI_KEY", "local": "OHS_LOCAL_KEY"}
_ENTROPY = b"OpenHandScan assistant key"
MAX_KEY = 400


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b: bytes) -> tuple[BLOB, ctypes.Array]:
        buf = ctypes.create_string_buffer(b, len(b))
        return BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    src, _keep1 = blob(data)
    ent, _keep2 = blob(_ENTROPY)
    out = BLOB()
    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if protect:
        ok = fn(ctypes.byref(src), "OpenHandScan", ctypes.byref(ent), None, None, flags, ctypes.byref(out))
    else:
        ok = fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, flags, ctypes.byref(out))
    if not ok:
        raise OSError("Windows could not " + ("protect" if protect else "read") + " the key.")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


class KeyStore:
    """Keys in ``data_dir``. ``protect``/``unprotect`` can be given for tests (default DPAPI on Windows)."""

    def __init__(self, data_dir: str | Path, *, protect=None, unprotect=None, env: dict | None = None) -> None:
        self.dir = Path(data_dir)
        win = sys.platform == "win32"
        self._protect = protect or ((lambda b: _dpapi(b, True)) if win else None)
        self._unprotect = unprotect or ((lambda b: _dpapi(b, False)) if win else None)
        self._env = os.environ if env is None else env

    @property
    def can_store(self) -> bool:
        return self._protect is not None

    def _path(self, provider: str) -> Path:
        if provider not in KEY_PROVIDERS:
            raise AssistError("No key is kept for that assistant.", status=404)
        return self.dir / f"assist-key-{provider}.bin"

    def source(self, provider: str) -> str | None:
        """Where the key comes from: ``"env"``, ``"stored"`` or None (no key)."""
        if (self._env.get(ENV[provider]) or "").strip():
            return "env"
        return "stored" if self._path(provider).is_file() else None

    def get(self, provider: str) -> str | None:
        env = (self._env.get(ENV[provider]) or "").strip()
        if env:
            return env
        path = self._path(provider)
        if not path.is_file() or self._unprotect is None:
            return None
        try:
            return self._unprotect(path.read_bytes()).decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None  # another user's or another PC's file: as if there were none

    def set(self, provider: str, key: str) -> None:
        key = (key or "").strip()
        if not key:
            raise AssistError("The key is empty.", "Paste the key.", status=422)
        if len(key) > MAX_KEY or any(c.isspace() for c in key):
            raise AssistError("That does not look like an API key: it is too long or has spaces in it.",
                              "Copy the key again.", status=422)
        if not self.can_store:
            raise AssistError("This computer cannot keep the key safely.",
                              f"Set the {ENV[provider]} environment variable instead.", status=422)
        path = self._path(provider)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(self._protect(key.encode("utf-8")))
        os.replace(tmp, path)

    def clear(self, provider: str) -> bool:
        path = self._path(provider)
        if path.is_file():
            path.unlink()
            return True
        return False
