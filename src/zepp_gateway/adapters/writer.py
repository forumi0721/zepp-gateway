"""Write adapter wrapping fjulio_amazfit-mcp (templates & calendar scheduling)."""

from __future__ import annotations

import contextlib
import os
from datetime import date, timedelta
from datetime import time as dtime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .._loader import ensure_submodules
from ..auth import ZeppAuthManager


class WriterAdapter:
    """Writes workout templates and calendar entries via fjulio_amazfit-mcp."""

    def __init__(self, auth: ZeppAuthManager) -> None:
        self._auth = auth
        self._fjulio_client: Any = None

    def _client(self) -> Any:
        ensure_submodules()
        from zepp_client import ZeppClient as FjulioClient

        cred = self._auth.get_credential()
        if self._fjulio_client is None:
            cli = FjulioClient(
                email=self._auth.email or "",
                password=self._auth.password or "",
                country=self._auth.country,
                token_cache=None,
            )

            def _unified_login() -> None:
                refreshed = self._auth.get_credential(force_refresh=True)
                cli._app_token = refreshed.app_token
                cli._user_id = refreshed.user_id
                cli.auth_source = "gateway"

            cli.login = _unified_login
            self._fjulio_client = cli

        # Always sync latest unified token
        self._fjulio_client._app_token = cred.app_token
        self._fjulio_client._user_id = cred.user_id
        self._fjulio_client.auth_source = cred.auth_source
        return self._fjulio_client

    @staticmethod
    def _calendar_tz() -> ZoneInfo:
        name = os.environ.get("ZEPP_TIMEZONE")
        if not name:
            link = os.path.realpath("/etc/localtime")
            name = link.split("zoneinfo/", 1)[1] if "zoneinfo/" in link else "UTC"
        try:
            return ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            return ZoneInfo("UTC")

    def list_workout_templates(self) -> list[dict[str, Any]]:
        ensure_submodules()
        import training as T

        return [T.template_summary(t) for t in self._client().training_templates()]

    def get_workout_template(self, template_id: str | int) -> dict[str, Any]:
        ensure_submodules()
        import training as T

        found = [
            t
            for t in self._client().training_templates(workout_ids=[template_id])
            if str(t.get("id")) == str(template_id)
        ]
        if not found:
            raise ValueError(f"No template with id {template_id}")
        return T.template_summary(found[0])

    def create_workout_template(
        self,
        title: str,
        steps: list[dict[str, Any]],
        sport: str = "outdoor_run",
        description: str = "",
    ) -> dict[str, Any]:
        ensure_submodules()
        import training as T

        body = T.build_template(title, steps, sport=sport, description=description)
        return T.template_summary(self._client().save_training_template(body))

    def delete_workout_template(self, template_id: str | int) -> dict[str, Any]:
        self._client().delete_training_template(template_id)
        return {"template_id": str(template_id), "deleted": True}

    def list_scheduled_workouts(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[dict[str, Any]]:
        ensure_submodules()
        import normalize as N
        import training as T

        lo = date.fromisoformat(from_date) if from_date else date.today()
        hi = date.fromisoformat(to_date) if to_date else (lo + timedelta(weeks=10))
        frm, to = N.date_range_ms(lo.isoformat(), hi.isoformat())
        tz = self._calendar_tz()
        out = [
            T.calendar_entry_summary(e, tz)
            for e in self._client().training_calendar(frm, to)
        ]
        out = [e for e in out if e["date"] is None or lo.isoformat() <= e["date"] <= hi.isoformat()]
        return sorted(out, key=lambda e: (e["date"] or "", e["start"] or ""))

    def schedule_workout(
        self,
        day: str,
        title: str,
        steps: list[dict[str, Any]],
        sport: str = "outdoor_run",
        description: str = "",
        start_time: str = "18:30",
        duration_min: int = 60,
        if_exists: str = "skip",
    ) -> dict[str, Any]:
        ensure_submodules()
        import normalize as N
        import training as T

        if if_exists not in {"skip", "replace", "add"}:
            raise ValueError("if_exists must be one of skip, replace, add")

        day_ = date.fromisoformat(day)
        tz = self._calendar_tz()
        cli = self._client()
        body = T.build_template(
            title, steps, sport=sport, description=description, calendar_copy=True
        )
        slot = dtime.fromisoformat(start_time)
        replaced: list[str] = []

        if if_exists != "add":
            frm, to = N.date_range_ms(day_.isoformat(), day_.isoformat())
            for entry in cli.training_calendar(frm, to):
                s = T.calendar_entry_summary(entry, tz)
                if s["date"] == day_.isoformat() and (s["title"] or "").strip() == title.strip():
                    if if_exists == "skip":
                        return {"skipped": "already scheduled", **s}
                    cli.delete_calendar_entry(s["id"])
                    if s["template_id"]:
                        with contextlib.suppress(Exception):
                            cli.delete_training_template(s["template_id"])
                    replaced.append(s["id"])

        template = cli.save_training_template(body)
        try:
            entry = cli.add_calendar_entry(
                T.build_calendar_entry(title, day_, template["id"], tz, slot, duration_min)
            )
        except Exception:
            with contextlib.suppress(Exception):
                cli.delete_training_template(template["id"])
            raise

        out = {
            **T.calendar_entry_summary(entry, tz),
            "steps": T.template_summary(template)["steps"],
        }
        return {**out, "replaced": replaced} if replaced else out

    def unschedule_workout(self, entry_id: str) -> dict[str, Any]:
        ensure_submodules()
        import training as T

        cli = self._client()
        all_time_ms = (0, 4_102_444_800_000)
        entry = next(
            (e for e in cli.training_calendar(*all_time_ms) if e.get("id") == entry_id), None
        )
        if entry is None:
            raise ValueError(f"No calendar entry {entry_id}")
        s = T.calendar_entry_summary(entry, self._calendar_tz())
        cli.delete_calendar_entry(s["id"])
        copy_deleted = False
        if s["template_id"]:
            found = cli.training_templates(workout_ids=[s["template_id"]])
            if any(t.get("id") == s["template_id"] and t.get("sourceType") == 1 for t in found):
                cli.delete_training_template(s["template_id"])
                copy_deleted = True
        return {**s, "deleted": True, "template_copy_deleted": copy_deleted}
