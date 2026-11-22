"""Read adapter wrapping dhaval_zepp-mcp (and fjulio_amazfit-mcp track decoder)."""

from __future__ import annotations

import datetime as dt
import os
from typing import Any

import httpx

from .._loader import ensure_submodules
from ..auth import ZeppAuthManager


class ReaderAdapter:
    """Reads Zepp health, sleep, workout, and device data via dhaval_zepp-mcp."""

    def __init__(
        self,
        auth: ZeppAuthManager,
        http: httpx.Client | None = None,
    ) -> None:
        self._auth = auth
        self._http = http
        self._dhaval_client: Any = None

    def _client(self) -> Any:
        ensure_submodules()
        from zepp_mcp import auth as d_auth
        from zepp_mcp import client as d_client

        if self._dhaval_client is None:
            cli = d_client.ZeppClient(
                email=self._auth.email or "",
                password=self._auth.password or "",
                country=self._auth.country,
                http=self._http,
            )

            def _unified_credential() -> d_auth.Credential:
                u = self._auth.get_credential()
                return d_auth.Credential(
                    app_token=u.app_token,
                    user_id=u.user_id,
                    region_host=u.region_host,
                    country_code=u.country_code,
                    expires_at=u.expires_at or (dt.datetime.now(dt.UTC).timestamp() + 86400 * 30),
                )

            def _unified_reauth() -> d_auth.Credential:
                u = self._auth.get_credential(force_refresh=True)
                return d_auth.Credential(
                    app_token=u.app_token,
                    user_id=u.user_id,
                    region_host=u.region_host,
                    country_code=u.country_code,
                    expires_at=u.expires_at or (dt.datetime.now(dt.UTC).timestamp() + 86400 * 30),
                )

            cli.credential = _unified_credential
            cli._reauthenticate = _unified_reauth
            self._dhaval_client = cli

        return self._dhaval_client

    @staticmethod
    def _default_range(
        from_date: str | None, to_date: str | None, days: int = 7
    ) -> tuple[str, str]:
        if from_date and not to_date:
            to_date = dt.date.today().isoformat()
        if to_date and not from_date:
            from_date = (dt.date.fromisoformat(to_date) - dt.timedelta(days=days)).isoformat()
        if not from_date or not to_date:
            today = dt.date.today()
            return (today - dt.timedelta(days=days)).isoformat(), today.isoformat()
        return from_date, to_date

    def get_auth_status(self) -> dict[str, Any]:
        cred = self._auth.get_credential()
        return {
            "status": "ok",
            "user_id": cred.user_id,
            "region_host": cred.region_host,
            "country_code": cred.country_code,
            "auth_source": cred.auth_source,
            "expired": cred.expired,
        }

    def get_profile(self, include_devices: bool = True) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import body
        from zepp_mcp import client as api

        cli = self._client()
        outcome = api.profile(cli)
        if outcome.status != "ok":
            res = outcome.as_dict()
            res.pop("data", None)
        else:
            data = outcome.data.get("data") if isinstance(outcome.data, dict) else None
            res = (
                {"status": "ok", **body.profile(data)}
                if isinstance(data, dict)
                else {"status": "error", "note": "Profile payload had no data object."}
            )
        if include_devices:
            dev = api.devices(cli)
            if dev.status == "ok":
                res["devices"] = body.device_summary(dev.data)
            else:
                res["devices"] = {k: v for k, v in dev.as_dict().items() if k != "data"}
        return res

    def get_devices(self) -> list[dict[str, Any]]:
        profile = self.get_profile(include_devices=True)
        devices_block = profile.get("devices") or {}
        if isinstance(devices_block, dict) and isinstance(devices_block.get("devices"), list):
            return devices_block["devices"]
        return []

    def get_daily_summary(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        include_hourly: bool = False,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import analysis, decode
        from zepp_mcp import client as api

        start, end = self._default_range(from_date, to_date, days=7)
        collected = api.band_data_range(self._client(), start, end)
        if collected.status == "error":
            return {"status": "error", "coverage": collected.coverage()}

        days = []
        for row in collected.items:
            day = decode.summarise_day(row)
            if include_hourly:
                hours = decode.hourly_steps(row.get("data") or "")
                if hours:
                    day["hourly_steps"] = hours
            days.append(day)

        return {
            "status": collected.status,
            "range": {"from": start, "to": end},
            "day_count": len(days),
            "days": days,
            "totals": {
                "steps": sum(d.get("steps") or 0 for d in days),
                "distance_km": round(sum(d.get("distance_metres") or 0 for d in days) / 1000, 2),
                "avg_daily_steps": int(analysis.mean_of(days, "steps", 0) or 0),
            }
            if days
            else {},
        }

    def get_heart_rate(
        self, date: str | None = None, include_series: bool = False
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api
        from zepp_mcp import decode

        day = date or dt.date.today().isoformat()
        outcome = api.band_data(self._client(), day, day)
        if outcome.status != "ok":
            return outcome.as_dict()
        rows = [r for r in (outcome.data.get("data") or []) if isinstance(r, dict)]
        if not rows:
            return {"status": "no_data", "date": day}
        minutes = decode.decode_hr_minutes(rows[0].get("data_hr") or "")
        present = [(i, v) for i, v in enumerate(minutes) if v is not None]
        if not present:
            return {"status": "no_data", "date": day}
        values = [v for _, v in present]
        res: dict[str, Any] = {
            "status": "ok",
            "date": day,
            "unit": "bpm",
            "samples": len(values),
            "min": min(values),
            "max": max(values),
            "avg": round(sum(values) / len(values), 1),
        }
        if include_series:
            res["per_minute"] = minutes
        return res

    def get_sleep(
        self,
        date: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api
        from zepp_mcp import decode

        if from_date or to_date:
            start, end = self._default_range(from_date, to_date, days=7)
        else:
            day = date or dt.date.today().isoformat()
            start, end = day, day

        collected = api.band_data_range(self._client(), start, end)
        if collected.status == "error":
            return {"status": "error", "coverage": collected.coverage()}

        nights = []
        for row in collected.items:
            summary = decode.summarise_day(row)
            sleep = summary.get("sleep")
            if sleep:
                status = "ok" if sleep.get("main_sleep_recorded", True) else "no_data"
                nights.append({"status": status, "date": summary["date"], **sleep})

        return {
            "status": collected.status,
            "range": {"from": start, "to": end},
            "nights": nights,
        }

    def list_workouts(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        sport: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api
        from zepp_mcp import sports, workouts

        start, end = self._default_range(from_date, to_date, days=90)
        collected = api.workout_history_all(self._client(), start, end)
        if collected.status == "error":
            return {"status": "error", "coverage": collected.coverage()}

        items = [workouts.normalise(r) for r in collected.items]
        if sport:
            items = [i for i in items if sports.matches(i, sport)]
        items.sort(key=lambda i: i.get("start_local") or "", reverse=True)
        page = items[offset : offset + limit]
        return {
            "status": collected.status,
            "range": {"from": start, "to": end},
            "total": len(items),
            "offset": offset,
            "returned": len(page),
            "workouts": page,
        }

    def get_workout_detail(
        self,
        track_id: str,
        source: str = "run.mi.com",
        include: list[str] | None = None,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api
        from zepp_mcp import decode

        outcome = api.workout_detail(self._client(), track_id, source)
        if outcome.status != "ok":
            return outcome.as_dict()
        data = outcome.data.get("data") if isinstance(outcome.data, dict) else None
        if not isinstance(data, dict):
            return {"status": "error", "note": "Detail payload had no data object."}
        sections = set(include or ["summary", "laps", "splits"])
        return {
            "status": "ok",
            "track_id": track_id,
            **decode.decode_detail(data, sections, dt.UTC),
        }

    def get_workout_track(
        self,
        track_id: str,
        source: str = "run.mi.com",
        max_points: int = 200,
        fields: list[str] | None = None,
    ) -> dict[str, Any]:
        """Downsampled time-series track using fjulio_amazfit-mcp's normalize.track."""
        ensure_submodules()
        import normalize as f_norm
        from zepp_mcp import client as api

        outcome = api.workout_detail(self._client(), track_id, source)
        if outcome.status != "ok":
            return outcome.as_dict()
        data = outcome.data.get("data") if isinstance(outcome.data, dict) else {}
        return {
            "status": "ok",
            "trackid": track_id,
            **f_norm.track(data, max_points=max_points, fields=fields),
        }

    def get_workout_stats(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        sport: str | None = None,
        group_by: str = "month",
        metric: str | None = None,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import analysis

        listed = self.list_workouts(from_date=from_date, to_date=to_date, sport=sport, limit=1000)
        if listed.get("status") == "error":
            return listed
        items = listed.get("workouts", [])
        res: dict[str, Any] = {
            "status": listed.get("status"),
            "range": listed.get("range"),
            "overall": analysis.totals(items),
            "by_sport": analysis.grouped(items, "sport"),
            "records": analysis.records(items),
        }
        if group_by not in ("none", "sport", "sport_family"):
            res["by_period"] = {"group_by": group_by, "periods": analysis.grouped(items, group_by)}
        if metric:
            res["series"] = analysis.series(items, metric)
        return res

    def get_health_metrics(
        self,
        metric: str,
        from_date: str | None = None,
        to_date: str | None = None,
        include_samples: bool = False,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api
        from zepp_mcp import events

        start, end = self._default_range(from_date, to_date, days=30)
        cli = self._client()
        tz = dt.UTC
        tz_name = os.environ.get("ZEPP_TIMEZONE", "UTC")

        if metric == "readiness":
            col = api.events_v2(cli, "readiness", "watch_score", start, end, 20)
            days = events.readiness({"items": col.items}, tz)
        elif metric == "hrv":
            col = api.events_v2(cli, "HRVRMSSD", "real_data", start, end, 20)
            days = events.hrv_rmssd({"items": col.items}, tz)
        elif metric == "stress":
            col = api.events_v1(cli, "all_day_stress", start, end)
            days = events.all_day_stress({"items": col.items}, tz, include_samples)
        elif metric == "pai":
            col = api.events_v1(cli, "PaiHealthInfo", start, end)
            days = events.pai({"items": col.items}, tz)
        elif metric == "spo2":
            col = api.events_by_date(cli, "blood_oxygen", "odi", start, end, tz_name)
            days = events.overnight_spo2({"items": col.items}, tz)
        elif metric == "respiratory_rate":
            col = api.events_v2(cli, "RespiratoryRate", "real_data", start, end, 20)
            days = events.respiratory_rate({"items": col.items}, tz)
        elif metric == "body_charge":
            col = api.events_v2(cli, "Charge", "real_data", start, end, 7)
            days = events.body_charge({"items": col.items}, tz, include_samples)
        elif metric == "daily_goals":
            col = api.events_v2(cli, "DailyHealth", "summary", start, end, 20)
            days = events.daily_health({"items": col.items})
        else:
            raise ValueError(f"Unknown health metric: {metric!r}")

        return {
            "status": col.status,
            "metric": metric,
            "range": {"from": start, "to": end},
            "days": days,
        }

    def get_training_thresholds(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api

        start, end = self._default_range(from_date, to_date, days=180)
        outcome = api.lactate_threshold_history(self._client(), start, end)
        if outcome.status != "ok":
            return outcome.as_dict()
        return {
            "status": "ok",
            "range": {"from": start, "to": end},
            "estimates": api.parse_lactate_threshold_events(outcome.data),
        }

    def get_body_composition(self, limit: int = 20, before: str | None = None) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import body
        from zepp_mcp import client as api

        outcome = api.weight_records(self._client(), limit=limit, before=before)
        if outcome.status != "ok":
            return outcome.as_dict()
        items = api.parse_weight_items(outcome.data)
        readings = [body.normalise(i) for i in items]
        readings.sort(key=lambda r: r.get("date") or "", reverse=True)
        return {"status": "ok", "readings": readings[:limit]}

    def raw_request(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not path.startswith("/"):
            return {"status": "error", "error": "path must start with '/'"}
        return self._client().get(path, params or {}).as_dict()
