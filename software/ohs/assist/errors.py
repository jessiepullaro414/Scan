"""The assistant's one error: a sentence saying what happened and one saying what to do, both the app's own words."""
from __future__ import annotations

__all__ = ["AssistError"]


class AssistError(Exception):
    """``detail`` and ``hint`` are read by the user (``tests/test_server_error_words.py`` checks them); ``status`` is
    the HTTP status the routes answer with."""

    def __init__(self, detail: str, hint: str | None = None, *, status: int = 502) -> None:
        super().__init__(detail)
        self.detail = detail
        self.hint = hint
        self.status = status
