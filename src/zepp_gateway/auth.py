"""Unified single-token authentication manager for Zepp/Amazfit."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ._loader import ensure_submodules

DEFAULT_TOKEN_CACHE = Path.home() / ".cache" / "zepp-gateway" / "token.json"
DEFAULT_REGION_HOST = "api-mifit.zepp.com"
_UNSET = object()


class ZeppAuthError(RuntimeError):
    """Authentication failed. Never includes raw credentials."""


@dataclass
class UnifiedCredential:
    app_token: str = field(repr=False)
    user_id: str
    region_host: str = DEFAULT_REGION_HOST
    country_code: str = "US"
    expires_at: float = 0.0
    auth_source: str = "login"

    @property
    def expired(self) -> bool:
        if self.expires_at <= 0:
            return False
        # Refresh 1 hour early to avoid mid-request expiry.
        return time.time() >= self.expires_at - 3600

    def to_json(self) -> dict[str, Any]:
        return {
            "app_token": self.app_token,
            "user_id": self.user_id,
            "region_host": self.region_host,
            "country_code": self.country_code,
            "expires_at": self.expires_at,
            "auth_source": self.auth_source,
        }

    @classmethod
    def from_json(cls, blob: dict[str, Any]) -> UnifiedCredential:
        return cls(
            app_token=str(blob["app_token"]),
            user_id=str(blob["user_id"]),
            region_host=str(blob.get("region_host") or DEFAULT_REGION_HOST),
            country_code=str(blob.get("country_code") or "US"),
            expires_at=float(blob.get("expires_at") or 0.0),
            auth_source="cache",
        )


class ZeppAuthManager:
    """Manages a single Zepp app_token shared across all submodule adapters."""

    def __init__(
        self,
        email: str | None = None,
        password: str | None = None,
        country: str | None = None,
        app_token: str | None = None,
        user_id: str | None = None,
        region_host: str | None = None,
        token_cache: Path | str | None | object = _UNSET,
        auth_method: str = "auto",
        use_env: bool = True,
        http: httpx.Client | None = None,
    ) -> None:
        explicit_email = email
        explicit_password = password
        explicit_token = app_token
        explicit_uid = user_id

        self.use_env = use_env
        if use_env:
            self.email = explicit_email or os.environ.get("ZEPP_EMAIL")
            self.password = (
                explicit_password
                or os.environ.get("ZEPP_PASSWORD")
                or os.environ.get("ZEPP_PASS")
            )
            self.country = country or os.environ.get("ZEPP_COUNTRY", "US")
            self._explicit_region = region_host or os.environ.get(
                "ZEPP_REGION_HOST", DEFAULT_REGION_HOST
            )
        else:
            self.email = explicit_email
            self.password = explicit_password
            self.country = country or "US"
            self._explicit_region = region_host or DEFAULT_REGION_HOST

        self.auth_method = auth_method

        # Explicit Vault email+password must take precedence over ambient env tokens.
        if explicit_token and explicit_uid:
            resolved_token: str | None = explicit_token
            resolved_uid: str | None = str(explicit_uid)
        elif explicit_email and explicit_password:
            resolved_token = None
            resolved_uid = None
        elif use_env:
            resolved_token = explicit_token or os.environ.get("ZEPP_APP_TOKEN")
            resolved_uid = explicit_uid or os.environ.get("ZEPP_USER_ID")
        else:
            resolved_token = None
            resolved_uid = None

        if token_cache is None:
            self.token_cache: Path | None = None
        elif token_cache is _UNSET:
            if use_env:
                cache_env = os.environ.get("ZEPP_TOKEN_CACHE")
                if cache_env is not None:
                    if cache_env.lower() in ("0", "off", "none", ""):
                        self.token_cache = None
                    else:
                        self.token_cache = Path(cache_env).expanduser()
                else:
                    self.token_cache = DEFAULT_TOKEN_CACHE
            else:
                self.token_cache = None
        else:
            text = str(token_cache).strip()
            if text.lower() in ("0", "off", "none", ""):
                self.token_cache = None
            else:
                self.token_cache = Path(text).expanduser()

        self._cache_identity = (
            hashlib.sha256(
                json.dumps(
                    [self.email, self.country, self._explicit_region, self.auth_method]
                ).encode()
            ).hexdigest()
            if self.email and not resolved_token else None
        )
        self._lock = threading.RLock()
        self._http = http
        self._credential: UnifiedCredential | None = None
        if resolved_token and resolved_uid:
            self._credential = UnifiedCredential(
                app_token=resolved_token,
                user_id=str(resolved_uid),
                region_host=self._explicit_region,
                country_code=self.country,
                expires_at=0.0,
                auth_source="explicit",
            )

    def get_credential(self, force_refresh: bool = False) -> UnifiedCredential:
        with self._lock:
            return self._get_credential(force_refresh)

    def _get_credential(self, force_refresh: bool) -> UnifiedCredential:
        if not force_refresh and self._credential and not self._credential.expired:
            return self._credential

        if not force_refresh:
            cached = self._load_cached()
            if cached is not None:
                self._credential = cached
                return cached

        if not self.email or not self.password:
            raise ZeppAuthError(
                "Zepp credentials not configured. Provide app_token + user_id, "
                "email + password, or set ZEPP_APP_TOKEN/ZEPP_USER_ID or "
                "ZEPP_EMAIL/ZEPP_PASSWORD."
            )

        if self.auth_method == "web":
            self._credential = self._login_via_fjulio()
        elif self.auth_method == "mobile":
            self._credential = self._login_via_dhaval()
        else:
            try:
                self._credential = self._login_via_dhaval()
            except ZeppAuthError:
                self._credential = self._login_via_fjulio()

        self._save_cached(self._credential)
        return self._credential

    def login(self, force: bool = True) -> UnifiedCredential:
        """Explicitly authenticate and return the active credential."""
        return self.get_credential(force_refresh=force)

    def validate(self) -> dict[str, Any]:
        """Ensure a valid credential exists and return non-secret metadata."""
        cred = self.get_credential(force_refresh=False)
        return {
            "status": "ok",
            "user_id": cred.user_id,
            "region_host": cred.region_host,
            "country_code": cred.country_code,
            "auth_source": cred.auth_source,
            "expired": cred.expired,
            "expires_at": cred.expires_at,
            "in_memory_only": self.token_cache is None,
        }

    def logout(self, clear_disk_cache: bool = False) -> None:
        """Clear in-memory credential (and optionally the disk cache)."""
        self._credential = None
        if clear_disk_cache and self.token_cache:
            with contextlib.suppress(OSError):
                self.token_cache.unlink(missing_ok=True)

    def clear_cache(self) -> None:
        self.logout(clear_disk_cache=True)

    def _login_via_dhaval(self) -> UnifiedCredential:
        ensure_submodules()
        from zepp_mcp.auth import LoginError
        from zepp_mcp.auth import login as dhaval_login

        client = self._http or httpx.Client(timeout=30)
        close_after = self._http is None
        try:
            cred = dhaval_login(client, self.email, self.password, self.country)
            return UnifiedCredential(
                app_token=cred.app_token,
                user_id=cred.user_id,
                region_host=cred.region_host,
                country_code=cred.country_code,
                expires_at=cred.expires_at,
                auth_source="login",
            )
        except LoginError:
            raise ZeppAuthError("Zepp mobile login failed") from None
        finally:
            if close_after:
                client.close()

    def _login_via_fjulio(self) -> UnifiedCredential:
        ensure_submodules()
        import requests
        from zepp_client import ZeppError, _web_login

        session = requests.Session()
        try:
            app_token, user_id = _web_login(
                session, self.email, self.password, self.country
            )
            return UnifiedCredential(
                app_token=app_token,
                user_id=user_id,
                region_host=self._explicit_region,
                country_code=self.country,
                expires_at=time.time() + 2592000,
                auth_source="web_login",
            )
        except ZeppError:
            raise ZeppAuthError("Zepp web login failed") from None
        finally:
            session.close()

    def _load_cached(self) -> UnifiedCredential | None:
        if not self._cache_identity or not self.token_cache or not self.token_cache.is_file():
            return None
        try:
            blob = json.loads(self.token_cache.read_text(encoding="utf-8"))
            if blob.get("cache_identity") != self._cache_identity:
                return None
            cred = UnifiedCredential.from_json(blob)
            if cred.expired:
                return None
            return cred
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _save_cached(self, cred: UnifiedCredential) -> None:
        if not self.token_cache or not self._cache_identity:
            return
        temp_path = None
        try:
            self.token_cache.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.token_cache.parent,
                prefix=".token-", delete=False,
            ) as fh:
                temp_path = Path(fh.name)
                json.dump({**cred.to_json(), "cache_identity": self._cache_identity}, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temp_path, self.token_cache)
        except OSError:
            pass
        finally:
            if temp_path is not None:
                with contextlib.suppress(OSError):
                    temp_path.unlink(missing_ok=True)
