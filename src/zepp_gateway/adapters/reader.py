"""Read adapter wrapping dhaval_zepp-mcp (and fjulio_amazfit-mcp decoders)."""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .._loader import ensure_submodules
from ..auth import ZeppAuthManager
from ..exceptions import ZeppAPIError
from ..timezone import resolve_timezone, tz_name


def _decode_sleep_stages(
    slp: dict[str, Any], date_str: str | None, tz: dt.tzinfo
) -> list[dict[str, str]]:
    stages = slp.get("stage")
    if not isinstance(stages, list) or not date_str:
        return []
    modes = {4: "light", 5: "deep", 7: "awake", 8: "rem"}
    base = dt.datetime.fromisoformat(date_str).replace(tzinfo=tz) - dt.timedelta(days=1)
    out: list[dict[str, str]] = []
    for st in stages:
        if not isinstance(st, dict):
            continue
        start_m = st.get("start")
        stop_m = st.get("stop")
        if not isinstance(start_m, int) or not isinstance(stop_m, int):
            continue
        out.append(
            {
                "stage": modes.get(st.get("mode"), f"mode {st.get('mode')}"),
                "start": (base + dt.timedelta(minutes=start_m)).isoformat(timespec="minutes"),
                "end": (base + dt.timedelta(minutes=stop_m + 1)).isoformat(timespec="minutes"),
            }
        )
    return out


class ReaderAdapter:
    """Reads Zepp health, sleep, workout, and device data via dhaval_zepp-mcp."""

    def __init__(
        self,
        auth: ZeppAuthManager,
        timezone: ZoneInfo | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        self._auth = auth
        self.timezone: ZoneInfo = timezone or resolve_timezone(None)
        self._http = http
        self._dhaval_client: Any = None
        self._source_cache: dict[str, str] = {}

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
                    expires_at=u.expires_at
                    or (dt.datetime.now(dt.UTC).timestamp() + 86400 * 30),
                )

            def _unified_reauth() -> d_auth.Credential:
                u = self._auth.get_credential(force_refresh=True)
                return d_auth.Credential(
                    app_token=u.app_token,
                    user_id=u.user_id,
                    region_host=u.region_host,
                    country_code=u.country_code,
                    expires_at=u.expires_at
                    or (dt.datetime.now(dt.UTC).timestamp() + 86400 * 30),
                )

            cli.credential = _unified_credential
            cli._reauthenticate = _unified_reauth
            self._dhaval_client = cli

        return self._dhaval_client

    def clear_cache(self) -> None:
        if self._dhaval_client is not None:
            self._dhaval_client.clear_cache()

    def _default_range(
        self, from_date: str | None, to_date: str | None, days: int = 7
    ) -> tuple[str, str]:
        today = dt.datetime.now(self.timezone).date()
        if from_date and not to_date:
            to_date = today.isoformat()
        if to_date and not from_date:
            from_date = (dt.date.fromisoformat(to_date) - dt.timedelta(days=days)).isoformat()
        if not from_date or not to_date:
            return (today - dt.timedelta(days=days)).isoformat(), today.isoformat()
        return from_date, to_date

    def get_auth_status(self, include_workout_count: bool = False) -> dict[str, Any]:
        meta = self._auth.validate()
        meta["logged_in"] = bool(meta.get("user_id"))
        meta["timezone"] = tz_name(self.timezone)
        if include_workout_count:
            items, collected, _, _ = self._fetch_all_workouts(
                from_date="1970-01-01",
                to_date=dt.datetime.now(self.timezone).date().isoformat(),
            )
            if collected.status == "error":
                raise ZeppAPIError(
                    "Failed to count workouts on record.",
                    status_code=collected.error.http_status if collected.error else None,
                    error_kind=collected.error.error_kind if collected.error else None,
                )
            meta["workouts_on_record"] = len(items)
            meta["workouts_truncated"] = collected.status == "partial"
        return meta

    def get_status(self, include_workout_count: bool = True) -> dict[str, Any]:
        """Alias for get_auth_status(include_workout_count=True) matching fjulio zepp_status."""
        return self.get_auth_status(include_workout_count=include_workout_count)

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
        ensure_submodules()
        import normalize as f_norm
        from zepp_mcp import client as api

        outcome = api.devices(self._client())
        if outcome.status == "error":
            raise ZeppAPIError(
                outcome.note or "Failed to fetch devices from Zepp API.",
                status_code=outcome.http_status,
                error_kind=outcome.error_kind,
                response=outcome.as_dict(),
            )
        if outcome.status != "ok" or not isinstance(outcome.data, dict):
            return []
        names = f_norm.device_names()
        out: list[dict[str, Any]] = []
        for d in outcome.data.get("items") or []:
            if not isinstance(d, dict):
                continue
            src = str(d.get("deviceSource") or "")
            bound_at = None
            app_time = f_norm._pos(d.get("applicationTime"))
            if app_time:
                bound_at = dt.datetime.fromtimestamp(app_time, tz=self.timezone).isoformat(
                    timespec="seconds"
                )
            out.append(
                f_norm._clean(
                    {
                        "device_source": src,
                        "model": names.get(src) or d.get("displayName") or None,
                        "firmware": d.get("firmwareVersion"),
                        "active": bool(d.get("activeStatus")),
                        "bound": bool(d.get("bindingStatus")),
                        "mac": d.get("macAddress"),
                        "bound_at": bound_at,
                    }
                )
            )
        return out

    def get_daily_summary(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        include_hourly: bool = False,
        include_sleep_stages: bool = False,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import analysis, decode
        from zepp_mcp import client as api

        start, end = self._default_range(from_date, to_date, days=7)
        collected = api.band_data_range(self._client(), start, end)
        if collected.status == "error":
            out: dict[str, Any] = {
                "status": "error",
                "range": {"from": start, "to": end},
                "coverage": collected.coverage(),
                "days": [],
            }
            if collected.error is not None:
                out["error"] = {
                    k: v for k, v in collected.error.as_dict().items() if k != "data"
                }
            return out

        days: list[dict[str, Any]] = []
        for row in collected.items:
            day = decode.summarise_day(row)
            # fjulio-compatible top-level aliases
            if "distance_metres" in day:
                day.setdefault("distance_m", day["distance_metres"])
            if "calories_kcal" in day:
                day.setdefault("calories", day["calories_kcal"])

            if include_hourly:
                hours = decode.hourly_steps(row.get("data") or "")
                if hours:
                    day["hourly_steps"] = hours

            raw_summary = decode.decode_band_summary(row.get("summary") or "")
            slp = raw_summary.get("slp") or {}
            if "sleep" in day and isinstance(day["sleep"], dict):
                s = day["sleep"]
                # fjulio-compatible sleep aliases
                if "start_local" in s:
                    s.setdefault("bedtime", s["start_local"])
                if "end_local" in s:
                    s.setdefault("wake_time", s["end_local"])
                if "total_asleep_minutes" in s:
                    s.setdefault("total_min", s["total_asleep_minutes"])
                if "deep_minutes" in s:
                    s.setdefault("deep_min", s["deep_minutes"])
                if "light_minutes" in s:
                    s.setdefault("light_min", s["light_minutes"])
                if "rem_minutes" in s:
                    s.setdefault("rem_min", s["rem_minutes"])
                if "awake_minutes" in s:
                    s.setdefault("awake_min", s["awake_minutes"])
                if "sleep_score" in s:
                    s.setdefault("score", s["sleep_score"])
                if "resting_heart_rate_bpm" in s:
                    s.setdefault("resting_hr", s["resting_heart_rate_bpm"])
                if include_sleep_stages and slp.get("stage"):
                    tz_offset = raw_summary.get("tz")
                    if isinstance(tz_offset, int):
                        stage_tz: dt.tzinfo = dt.timezone(dt.timedelta(seconds=tz_offset))
                    else:
                        stage_tz = self.timezone
                    stages = _decode_sleep_stages(slp, day.get("date"), stage_tz)
                    if stages:
                        s["stages"] = stages
            days.append(day)

        result: dict[str, Any] = {
            "status": collected.status,
            "range": {"from": start, "to": end},
            "coverage": collected.coverage(),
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
        if collected.error is not None:
            result["error"] = {
                k: v for k, v in collected.error.as_dict().items() if k != "data"
            }
        return result

    def get_heart_rate(
        self, date: str | None = None, include_series: bool = False
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api
        from zepp_mcp import decode

        day = date or dt.datetime.now(self.timezone).date().isoformat()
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
        include_sleep_stages: bool = False,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api
        from zepp_mcp import decode

        if from_date or to_date:
            start, end = self._default_range(from_date, to_date, days=7)
        else:
            day = date or dt.datetime.now(self.timezone).date().isoformat()
            start, end = day, day

        collected = api.band_data_range(self._client(), start, end)
        if collected.status == "error":
            return {"status": "error", "coverage": collected.coverage(), "nights": []}

        nights = []
        for row in collected.items:
            summary = decode.summarise_day(row)
            sleep = summary.get("sleep")
            if sleep:
                status = "ok" if sleep.get("main_sleep_recorded", True) else "no_data"
                if include_sleep_stages:
                    raw_summary = decode.decode_band_summary(row.get("summary") or "")
                    slp = raw_summary.get("slp") or {}
                    if slp.get("stage"):
                        tz_offset = raw_summary.get("tz")
                        stage_tz: dt.tzinfo = (
                            dt.timezone(dt.timedelta(seconds=tz_offset))
                            if isinstance(tz_offset, int)
                            else self.timezone
                        )
                        stages = _decode_sleep_stages(slp, summary.get("date"), stage_tz)
                        if stages:
                            sleep["stages"] = stages
                nights.append({"status": status, "date": summary["date"], **sleep})

        return {
            "status": collected.status,
            "range": {"from": start, "to": end},
            "coverage": collected.coverage(),
            "nights": nights,
        }

    def _fetch_all_workouts(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        sport: str | None = None,
    ) -> tuple[list[dict[str, Any]], Any, str, str]:
        ensure_submodules()
        import normalize as f_norm
        from zepp_mcp import client as api
        from zepp_mcp import sports, workouts

        if from_date is None and to_date is None:
            start = "1970-01-01"
            end = dt.datetime.now(self.timezone).date().isoformat()
        else:
            start, end = self._default_range(from_date, to_date, days=90)
        collected = api.workout_history_all(self._client(), start, end)
        if collected.status == "error":
            return [], collected, start, end

        device_map = f_norm.device_names()
        items: list[dict[str, Any]] = []
        for r in collected.items:
            if r.get("trackid") and r.get("source"):
                self._source_cache[str(r["trackid"])] = str(r["source"])
            # Apply explicit gateway timezone if row carries no syncedTimezone
            row = r if r.get("syncedTimezone") else {**r, "syncedTimezone": tz_name(self.timezone)}
            norm = workouts.normalise(row)
            local_day = (norm.get("start_local") or "")[:10]
            if local_day and not (start <= local_day <= end):
                continue
            if sport and not sports.matches(norm, sport):
                continue

            # Enrich with fjulio UI-compatible aliases & device model name
            summary = norm.get("summary") or {}
            dev_id = str(r.get("devicesource") or "") or None
            device_name = device_map.get(dev_id, dev_id) if dev_id else None
            if device_name is not None:
                norm["device"] = device_name
            norm.setdefault("trackid", norm.get("track_id"))
            norm.setdefault("type", norm.get("sport_code"))
            norm.setdefault("start", norm.get("start_local"))
            norm.setdefault("end", norm.get("end_local"))
            if summary.get("moving_time_seconds") is not None:
                norm.setdefault("duration_s", summary["moving_time_seconds"])
            if norm.get("elapsed_seconds") is not None:
                norm.setdefault("elapsed_s", norm["elapsed_seconds"])
            if summary.get("distance_metres") is not None:
                norm.setdefault("distance_m", summary["distance_metres"])
            if summary.get("calorie") is not None:
                norm.setdefault("calories", summary["calorie"])
            if summary.get("avg_heart_rate") is not None:
                norm.setdefault("avg_hr", summary["avg_heart_rate"])
            if summary.get("max_heart_rate") is not None:
                norm.setdefault("max_hr", summary["max_heart_rate"])
            if summary.get("min_heart_rate") is not None:
                norm.setdefault("min_hr", summary["min_heart_rate"])
            if summary.get("exercise_load") is not None:
                norm.setdefault("training_load", summary["exercise_load"])
            if summary.get("VO2_max") is not None:
                norm.setdefault("vo2max", summary["VO2_max"])
            if summary.get("aerobic_training_effect") is not None:
                norm.setdefault("aerobic_te", summary["aerobic_training_effect"])
            if summary.get("anaerobic_training_effect") is not None:
                norm.setdefault("anaerobic_te", summary["anaerobic_training_effect"])
            if summary.get("avg_cadence_per_minute") is not None:
                norm.setdefault("avg_cadence_spm", summary["avg_cadence_per_minute"])
            if summary.get("max_cadence_per_minute") is not None:
                norm.setdefault("max_cadence_spm", summary["max_cadence_per_minute"])
            if summary.get("avg_power_watts") is not None:
                norm.setdefault("avg_power_w", summary["avg_power_watts"])
            if summary.get("max_power_watts") is not None:
                norm.setdefault("max_power_w", summary["max_power_watts"])
            items.append(norm)

        items.sort(key=lambda i: i.get("start_local") or "", reverse=True)
        return items, collected, start, end

    def list_workouts(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        sport: str | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        items, collected, start, end = self._fetch_all_workouts(
            from_date=from_date, to_date=to_date, sport=sport
        )
        if collected.status == "error":
            return {"status": "error", "coverage": collected.coverage(), "workouts": []}

        page = items[offset : offset + limit] if limit is not None else items[offset:]
        return {
            "status": collected.status,
            "range": {"from": start, "to": end},
            "coverage": collected.coverage(),
            "truncated": collected.status == "partial",
            "total": len(items),
            "offset": offset,
            "returned": len(page),
            "workouts": page,
        }

    def get_workout_detail(
        self,
        track_id: str,
        source: str | None = None,
        include: list[str] | None = None,
    ) -> dict[str, Any]:
        ensure_submodules()
        import normalize as f_norm
        from zepp_mcp import client as api
        from zepp_mcp import decode

        tid = str(track_id)
        resolved_source = source or self._source_cache.get(tid) or "run.mi.com"
        outcome = api.workout_detail(self._client(), tid, resolved_source)
        if outcome.status != "ok":
            return outcome.as_dict()
        data = outcome.data.get("data") if isinstance(outcome.data, dict) else None
        if not isinstance(data, dict):
            return {"status": "error", "note": "Detail payload had no data object."}

        sections = set(include or ["summary", "laps", "splits"])
        res: dict[str, Any] = {
            "status": "ok",
            "track_id": tid,
            **decode.decode_detail(data, sections, self.timezone),
        }
        # Enrich with fjulio's splits, first_vs_second_half drift, and available_track_fields
        splits = f_norm.km_splits(data)
        if splits:
            res["km_splits"] = splits
        halves = f_norm.halves(data)
        if halves:
            res["first_vs_second_half"] = halves
        ch = f_norm._channels(data)
        res["available_track_fields"] = sorted(ch)
        res["has_gps"] = "lat" in ch
        return res

    def get_workout_track(
        self,
        track_id: str,
        source: str | None = None,
        max_points: int = 200,
        fields: list[str] | None = None,
    ) -> dict[str, Any]:
        """Downsampled time-series track using fjulio_amazfit-mcp's normalize.track."""
        ensure_submodules()
        import normalize as f_norm
        from zepp_mcp import client as api

        tid = str(track_id)
        resolved_source = source or self._source_cache.get(tid) or "run.mi.com"
        outcome = api.workout_detail(self._client(), tid, resolved_source)
        if outcome.status != "ok":
            return outcome.as_dict()
        data = outcome.data.get("data") if isinstance(outcome.data, dict) else {}
        clamped = max(2, min(int(max_points), 5000))
        return {
            "status": "ok",
            "trackid": tid,
            "track_id": tid,
            **f_norm.track(data, max_points=clamped, fields=fields),
        }

    @staticmethod
    def _period_key_for_date(date_str: str, group_by: str) -> str:
        d = dt.date.fromisoformat(date_str)
        if group_by == "day":
            return d.isoformat()
        if group_by == "week":
            y, w, _ = d.isocalendar()
            return f"{y}-W{w:02d}"
        if group_by == "month":
            return f"{d.year}-{d.month:02d}"
        if group_by == "year":
            return str(d.year)
        return "all"

    def summarize_workouts(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        group_by: str = "week",
        by_sport: bool = True,
        sport: str | None = None,
    ) -> list[dict[str, Any]]:
        """fjulio-compatible workout aggregation over ALL workouts in range."""
        if group_by not in {"day", "week", "month", "year", "all"}:
            raise ValueError("group_by must be one of day, week, month, year, all")
        start = from_date or (
            dt.datetime.now(self.timezone).date() - dt.timedelta(weeks=12)
        ).isoformat()
        items, collected, _, _ = self._fetch_all_workouts(
            from_date=start, to_date=to_date, sport=sport
        )
        if collected.status == "error":
            raise ZeppAPIError(
                "Failed to fetch workout history for summarize_workouts.",
                status_code=collected.error.http_status if collected.error else None,
                error_kind=collected.error.error_kind if collected.error else None,
            )

        buckets: dict[tuple[str, str], dict[str, Any]] = {}
        for w in items:
            if w.get("sport_code") == 2001:
                continue
            local_day = (w.get("start_local") or "")[:10]
            if not local_day:
                continue
            key = (
                self._period_key_for_date(local_day, group_by),
                str(w.get("sport") or "unknown") if by_sport else "all",
            )
            b = buckets.setdefault(
                key,
                {
                    "count": 0,
                    "duration_s": 0.0,
                    "distance_m": 0.0,
                    "calories": 0.0,
                    "elevation_gain_m": 0.0,
                    "training_load": 0.0,
                    "_hr_weighted": 0.0,
                    "_hr_secs": 0.0,
                },
            )
            summary = w.get("summary") or {}
            dur = float(summary.get("moving_time_seconds") or w.get("elapsed_seconds") or 0)
            b["count"] += 1
            b["duration_s"] += dur
            b["distance_m"] += float(summary.get("distance_metres") or 0)
            b["calories"] += float(summary.get("calorie") or 0)
            b["training_load"] += float(summary.get("exercise_load") or 0)
            elev = (
                (w.get("foot") or {}).get("elevation_gain_metres")
                or (w.get("hike") or {}).get("elevation_gain_metres")
                or (w.get("ride") or {}).get("elevation_gain_metres")
                or 0
            )
            b["elevation_gain_m"] += float(elev)
            avg_hr = summary.get("avg_heart_rate")
            if avg_hr and dur:
                b["_hr_weighted"] += float(avg_hr) * dur
                b["_hr_secs"] += dur

        out: list[dict[str, Any]] = []
        for (period, sp), b in sorted(buckets.items(), reverse=True):
            row: dict[str, Any] = {
                "period": period,
                "sport": sp,
                "count": b["count"],
                "duration_h": round(b["duration_s"] / 3600, 2),
                "distance_km": round(b["distance_m"] / 1000, 2) or None,
                "calories": round(b["calories"]) or None,
                "elevation_gain_m": round(b["elevation_gain_m"]) or None,
                "training_load": round(b["training_load"]) or None,
                "avg_hr": round(b["_hr_weighted"] / b["_hr_secs"]) if b["_hr_secs"] else None,
            }
            out.append({k: v for k, v in row.items() if v is not None})
        return out

    def get_workout_stats(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        sport: str | None = None,
        group_by: str = "month",
        by_sport: bool = True,
        metric: str | None = None,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import analysis

        items, collected, start, end = self._fetch_all_workouts(
            from_date=from_date, to_date=to_date, sport=sport
        )
        if collected.status == "error":
            return {"status": "error", "coverage": collected.coverage()}

        res: dict[str, Any] = {
            "status": collected.status,
            "range": {"from": start, "to": end},
            "coverage": collected.coverage(),
            "truncated": collected.status == "partial",
            "total_workouts_analyzed": len(items),
            "overall": analysis.totals(items),
            "by_sport": analysis.grouped(items, "sport"),
            "records": analysis.records(items),
        }
        if group_by not in ("none", "sport", "sport_family"):
            if group_by == "day":
                res["by_period"] = {
                    "group_by": "day",
                    "periods": self.summarize_workouts(
                        from_date=start,
                        to_date=end,
                        group_by="day",
                        by_sport=by_sport,
                        sport=sport,
                    ),
                }
            elif group_by == "all":
                res["by_period"] = {
                    "group_by": "all",
                    "periods": self.summarize_workouts(
                        from_date=start,
                        to_date=end,
                        group_by="all",
                        by_sport=by_sport,
                        sport=sport,
                    ),
                }
            else:
                res["by_period"] = {
                    "group_by": group_by,
                    "periods": analysis.grouped(items, group_by),
                }
        if metric:
            res["series"] = analysis.series(items, metric)
        return res

    def get_health_metrics(
        self,
        metric: str | list[str] | None = "readiness",
        from_date: str | None = None,
        to_date: str | None = None,
        include_samples: bool = False,
        include_stress_series: bool = False,
    ) -> dict[str, Any]:
        ensure_submodules()
        from zepp_mcp import client as api
        from zepp_mcp import events

        if isinstance(metric, list) or metric is None:
            wanted = list(metric or ["readiness", "pai", "stress", "spo2"])
            start, end = self._default_range(from_date, to_date, days=7)
            per_metric: dict[str, dict[str, Any]] = {}
            statuses: list[str] = []
            for m in wanted:
                res = self.get_health_metrics(
                    metric=m,
                    from_date=start,
                    to_date=end,
                    include_samples=include_samples or include_stress_series,
                )
                statuses.append(str(res.get("status", "ok")))
                by_day: dict[str, Any] = {}
                for row in res.get("days", []):
                    d = row.get("date")
                    if d:
                        by_day[d] = row
                per_metric[m] = by_day
            all_dates = sorted(
                {d for m_map in per_metric.values() for d in m_map if start <= d <= end}
            )
            merged_days = [
                {
                    "date": d,
                    **{name: m_map[d] for name, m_map in per_metric.items() if d in m_map},
                }
                for d in all_dates
            ]
            overall_status = (
                "error"
                if statuses and all(s == "error" for s in statuses)
                else "partial"
                if any(s in ("error", "partial") for s in statuses)
                else "ok"
                if merged_days
                else "no_data"
            )
            return {
                "status": overall_status,
                "metrics": wanted,
                "range": {"from": start, "to": end},
                "days": merged_days,
            }

        start, end = self._default_range(from_date, to_date, days=30)
        cli = self._client()
        tz = self.timezone
        tz_str = tz_name(tz)

        if metric == "readiness":
            col = api.events_v2(cli, "readiness", "watch_score", start, end, 20)
            days = events.readiness({"items": col.items}, tz)
        elif metric == "hrv":
            col = api.events_v2(cli, "HRVRMSSD", "real_data", start, end, 20)
            days = events.hrv_rmssd({"items": col.items}, tz)
        elif metric == "stress":
            col = api.events_v1(cli, "all_day_stress", start, end)
            days = events.all_day_stress(
                {"items": col.items}, tz, include_samples or include_stress_series
            )
        elif metric == "pai":
            col = api.events_v1(cli, "PaiHealthInfo", start, end)
            days = events.pai({"items": col.items}, tz)
        elif metric == "spo2":
            col = api.events_by_date(cli, "blood_oxygen", "odi", start, end, tz_str)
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

        days = [d for d in days if start <= str(d.get("date") or "")[:10] <= end]
        for d in days:
            if metric == "readiness":
                if "readiness_score" in d:
                    d.setdefault("score", d["readiness_score"])
                if "sleep_hrv_rmssd_ms" in d:
                    d.setdefault("overnight_hrv", d["sleep_hrv_rmssd_ms"])
                    d.setdefault("overnight_hrv_ms", d["sleep_hrv_rmssd_ms"])
                if "sleep_resting_hr_bpm" in d:
                    d.setdefault("sleeping_rhr", d["sleep_resting_hr_bpm"])
                if "sleep_breathing_score" in d:
                    d.setdefault("breathing_score", d["sleep_breathing_score"])
                if "physical_score" in d:
                    d.setdefault("physical_recovery_score", d["physical_score"])
                if "mental_score" in d:
                    d.setdefault("mental_recovery_score", d["mental_score"])
                if "skin_temperature_score" in d:
                    d.setdefault("skin_temp_score", d["skin_temperature_score"])
            elif metric == "pai":
                if "pai_earned_today" in d:
                    d.setdefault("daily_pai", d["pai_earned_today"])
                if "pai_7_day" in d:
                    d.setdefault("weekly_pai", d["pai_7_day"])
                if "resting_heart_rate_bpm" in d:
                    d.setdefault("resting_hr", d["resting_heart_rate_bpm"])
                if "max_heart_rate_bpm" in d:
                    d.setdefault("max_hr", d["max_heart_rate_bpm"])
            elif metric == "spo2":
                if "sleep_breathing_score" in d:
                    d.setdefault("score", d["sleep_breathing_score"])
                if "odi_events_per_hour" in d:
                    d.setdefault("odi_per_hour", d["odi_events_per_hour"])
                if "odi_event_count" in d:
                    d.setdefault("desaturation_events", d["odi_event_count"])
                if "valid_duration_minutes" in d:
                    d.setdefault("measured_min", d["valid_duration_minutes"])
                d.setdefault(
                    "overnight",
                    {
                        k: v
                        for k, v in {
                            "score": d.get("score"),
                            "odi_per_hour": d.get("odi_per_hour"),
                            "desaturation_events": d.get("desaturation_events"),
                            "measured_min": d.get("measured_min"),
                        }.items()
                        if v is not None
                    },
                )
            elif metric == "stress":
                zones = d.get("zones_percent")
                if isinstance(zones, dict):
                    for z_key in ("relaxed", "normal", "medium", "high"):
                        if z_key in zones:
                            d.setdefault(f"pct_{z_key}", zones[z_key])
        return {
            "status": col.status,
            "metric": metric,
            "timezone": tz_str,
            "range": {"from": start, "to": end},
            "coverage": col.coverage(),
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
