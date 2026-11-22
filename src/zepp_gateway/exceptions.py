"""Custom exceptions for zepp-gateway."""

from __future__ import annotations

from typing import Any


class ZeppAPIError(RuntimeError):
    """Raised when an upstream Zepp API request fails (never swallowed as empty data)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_kind: str | None = None,
        response: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_kind = error_kind
        self.response = response
