"""Unified ZeppGateway client routing auth, read, write, and analytics."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import httpx

from .adapters.analyzer import AnalyzerAdapter
from .adapters.reader import ReaderAdapter
from .adapters.writer import WriterAdapter
from .auth import _UNSET, UnifiedCredential, ZeppAuthManager
from .timezone import resolve_timezone


class ZeppGateway:
    """Single entrypoint for Zepp/Amazfit operations with unified token auth."""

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
        timezone: str | dt.tzinfo | None = None,
        xlsx_path: str | Path | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        self.timezone = resolve_timezone(timezone)
        self.auth = ZeppAuthManager(
            email=email,
            password=password,
            country=country,
            app_token=app_token,
            user_id=user_id,
            region_host=region_host,
            token_cache=token_cache,
            auth_method=auth_method,
            use_env=use_env,
            http=http,
        )
        self.reader = ReaderAdapter(self.auth, timezone=self.timezone, http=http)
        self.writer = WriterAdapter(self.auth, timezone=self.timezone)
        self.analyzer = AnalyzerAdapter(self.reader, xlsx_path=xlsx_path)

    # ---- Auth lifecycle ------------------------------------------------

    def login(self, force: bool = True) -> UnifiedCredential:
        """Explicitly authenticate and return the active credential."""
        return self.auth.login(force=force)

    def validate_auth(self) -> dict[str, Any]:
        """Validate current credential (or authenticate lazily) and return metadata."""
        return self.auth.validate()

    def logout(self, clear_disk_cache: bool = False) -> None:
        """Wipe in-memory tokens and cached responses across all adapters."""
        self.auth.logout(clear_disk_cache=clear_disk_cache)
        self.reader.clear_cache()
        self.writer.clear_token()

    # ---- Selective MCP registration ------------------------------------

    def get_mcp_tool_map(
        self,
        prefix: str = "zepp_",
        *,
        include_read: bool = True,
        include_write: bool = True,
        include_analyze: bool = True,
        only: Iterable[str] | None = None,
        exclude: Iterable[str] | None = None,
    ) -> dict[str, Callable[..., Any]]:
        """Build a filtered mapping of `{tool_name: callable}` without registering."""
        read_tools: dict[str, Callable[..., Any]] = {
            "auth_status": self.reader.get_auth_status,
            "profile": self.reader.get_profile,
            "devices": self.reader.get_devices,
            "daily_summary": self.reader.get_daily_summary,
            "heart_rate": self.reader.get_heart_rate,
            "sleep": self.reader.get_sleep,
            "list_workouts": self.reader.list_workouts,
            "summarize_workouts": self.reader.summarize_workouts,
            "workout_detail": self.reader.get_workout_detail,
            "workout_track": self.reader.get_workout_track,
            "workout_stats": self.reader.get_workout_stats,
            "health_metrics": self.reader.get_health_metrics,
            "training_thresholds": self.reader.get_training_thresholds,
            "body_composition": self.reader.get_body_composition,
            "raw_request": self.reader.raw_request,
        }
        write_tools: dict[str, Callable[..., Any]] = {
            "list_workout_templates": self.writer.list_workout_templates,
            "get_workout_template": self.writer.get_workout_template,
            "create_workout_template": self.writer.create_workout_template,
            "delete_workout_template": self.writer.delete_workout_template,
            "list_scheduled_workouts": self.writer.list_scheduled_workouts,
            "schedule_workout": self.writer.schedule_workout,
            "unschedule_workout": self.writer.unschedule_workout,
        }
        analyze_tools: dict[str, Callable[..., Any]] = {
            "fitness_fatigue": self.analyzer.get_fitness_fatigue,
            "trends": self.analyzer.get_trends,
            "readiness_breakdown": self.analyzer.get_readiness_breakdown,
            "daily_note": self.analyzer.render_daily_note,
            "health_report": self.analyzer.render_health_report_html,
        }

        selected: dict[str, Callable[..., Any]] = {}
        if include_read:
            selected.update(read_tools)
        if include_write:
            selected.update(write_tools)
        if include_analyze:
            selected.update(analyze_tools)

        only_set = set(only) if only is not None else None
        exclude_set = set(exclude) if exclude is not None else set()

        out: dict[str, Callable[..., Any]] = {}
        for base_name, fn in selected.items():
            full_name = f"{prefix}{base_name}"
            if only_set is not None and base_name not in only_set and full_name not in only_set:
                continue
            if base_name in exclude_set or full_name in exclude_set:
                continue
            out[full_name] = fn
        return out

    def register_mcp_tools(
        self,
        mcp_server: Any,
        prefix: str = "zepp_",
        *,
        include_read: bool = True,
        include_write: bool = True,
        include_analyze: bool = True,
        only: Iterable[str] | None = None,
        exclude: Iterable[str] | None = None,
    ) -> list[str]:
        """Mount selected Zepp tools onto an existing FastMCP/MCPServer instance.

        Returns the list of registered tool names.
        """
        tool_map = self.get_mcp_tool_map(
            prefix=prefix,
            include_read=include_read,
            include_write=include_write,
            include_analyze=include_analyze,
            only=only,
            exclude=exclude,
        )
        for name, fn in tool_map.items():
            mcp_server.tool(name=name)(fn)
        return list(tool_map)
