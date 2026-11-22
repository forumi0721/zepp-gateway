"""Unified ZeppGateway client routing auth, read, write, and analytics."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from .adapters.analyzer import AnalyzerAdapter
from .adapters.reader import ReaderAdapter
from .adapters.writer import WriterAdapter
from .auth import DEFAULT_TOKEN_CACHE, ZeppAuthManager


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
        token_cache: Path | str | None = DEFAULT_TOKEN_CACHE,
        xlsx_path: str | Path | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        self.auth = ZeppAuthManager(
            email=email,
            password=password,
            country=country,
            app_token=app_token,
            user_id=user_id,
            region_host=region_host,
            token_cache=token_cache,
            http=http,
        )
        self.reader = ReaderAdapter(self.auth, http=http)
        self.writer = WriterAdapter(self.auth)
        self.analyzer = AnalyzerAdapter(self.reader, xlsx_path=xlsx_path)

    def register_mcp_tools(self, mcp_server: Any, prefix: str = "zepp_") -> None:
        """Mount unified Zepp tools onto an existing FastMCP/MCPServer instance."""
        tools = {
            f"{prefix}auth_status": self.reader.get_auth_status,
            f"{prefix}profile": self.reader.get_profile,
            f"{prefix}devices": self.reader.get_devices,
            f"{prefix}daily_summary": self.reader.get_daily_summary,
            f"{prefix}heart_rate": self.reader.get_heart_rate,
            f"{prefix}sleep": self.reader.get_sleep,
            f"{prefix}list_workouts": self.reader.list_workouts,
            f"{prefix}workout_detail": self.reader.get_workout_detail,
            f"{prefix}workout_track": self.reader.get_workout_track,
            f"{prefix}workout_stats": self.reader.get_workout_stats,
            f"{prefix}health_metrics": self.reader.get_health_metrics,
            f"{prefix}training_thresholds": self.reader.get_training_thresholds,
            f"{prefix}body_composition": self.reader.get_body_composition,
            f"{prefix}raw_request": self.reader.raw_request,
            f"{prefix}list_workout_templates": self.writer.list_workout_templates,
            f"{prefix}get_workout_template": self.writer.get_workout_template,
            f"{prefix}create_workout_template": self.writer.create_workout_template,
            f"{prefix}delete_workout_template": self.writer.delete_workout_template,
            f"{prefix}list_scheduled_workouts": self.writer.list_scheduled_workouts,
            f"{prefix}schedule_workout": self.writer.schedule_workout,
            f"{prefix}unschedule_workout": self.writer.unschedule_workout,
            f"{prefix}fitness_fatigue": self.analyzer.get_fitness_fatigue,
            f"{prefix}trends": self.analyzer.get_trends,
            f"{prefix}readiness_breakdown": self.analyzer.get_readiness_breakdown,
            f"{prefix}daily_note": self.analyzer.render_daily_note,
            f"{prefix}health_report": self.analyzer.render_health_report_html,
        }
        for name, fn in tools.items():
            mcp_server.tool(name=name)(fn)
