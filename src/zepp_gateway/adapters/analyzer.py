"""Analytics adapter wrapping matheus_amazfit-mcp with cloud data from ReaderAdapter."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from .._loader import ensure_submodules
from ..exceptions import ZeppAPIError
from .reader import ReaderAdapter


class AnalyzerAdapter:
    """Computes TRIMP, CTL/ATL/TSB, ACWR, readiness z-scores, and reports."""

    def __init__(self, reader: ReaderAdapter, xlsx_path: str | Path | None = None) -> None:
        self._reader = reader
        self._xlsx_path = Path(xlsx_path).expanduser() if xlsx_path else None
        self.last_collection_meta: dict[str, Any] = {
            "status": "ok",
            "truncated": False,
            "notes": [],
        }

    def _load_weeks(self) -> list[Any]:
        ensure_submodules()
        from amazfit_mcp import spreadsheet as sp

        if self._xlsx_path and self._xlsx_path.is_file():
            return sp.load_weeks(self._xlsx_path)
        return []

    def build_cloud_workouts(self, from_date: str, to_date: str) -> list[Any]:
        """Convert cloud workouts from ReaderAdapter into matheus Workout objects."""
        ensure_submodules()
        from amazfit_mcp import workouts as m_wk

        listed = self._reader.list_workouts(from_date=from_date, to_date=to_date, limit=None)
        status = listed.get("status", "ok")
        if status == "error":
            raise ZeppAPIError(
                "Failed to fetch workouts for analysis.",
                response=listed,
            )
        truncated = bool(listed.get("truncated"))
        notes = list((listed.get("coverage") or {}).get("notes") or [])
        self.last_collection_meta = {
            "status": "partial" if truncated or status == "partial" else status,
            "truncated": truncated,
            "notes": notes,
        }
        out: list[Any] = []
        for w in listed.get("workouts", []):
            start_local = w.get("start_local") or ""
            date_str = start_local[:10]
            if not date_str:
                continue
            summary = w.get("summary") or {}
            moving_s = summary.get("moving_time_seconds") or w.get("elapsed_seconds")
            dur_min = round(moving_s / 60.0, 1) if moving_s else None
            dist_m = summary.get("distance_metres")
            dist_km = round(dist_m / 1000.0, 3) if dist_m else None
            avg_hr = summary.get("avg_heart_rate")
            max_hr = summary.get("max_heart_rate")
            kcal = summary.get("calorie")
            sport_name = str(w.get("sport") or "other")
            pace = round(dur_min / dist_km, 2) if dur_min and dist_km else None
            out.append(
                m_wk.Workout(
                    date=date_str,
                    start=start_local or None,
                    end=w.get("end_local"),
                    name=sport_name,
                    kind=m_wk._kind(sport_name),
                    duration_min=dur_min,
                    distance_km=dist_km,
                    pace_min_km=pace,
                    avg_hr=float(avg_hr) if avg_hr is not None else None,
                    max_hr=float(max_hr) if max_hr is not None else None,
                    kcal=float(kcal) if kcal is not None else None,
                    trimp=m_wk._trimp(dur_min, float(avg_hr) if avg_hr is not None else None),
                )
            )
        out.sort(key=lambda item: (item.date, item.start or ""))
        return out

    def build_cloud_recovery(self, from_date: str, to_date: str) -> dict[str, Any]:
        """Convert cloud sleep & readiness/HRV into matheus RecoveryDay objects."""
        ensure_submodules()
        from amazfit_mcp.models import RecoveryDay

        sleep_resp = self._reader.get_sleep(from_date=from_date, to_date=to_date)
        if sleep_resp.get("status") == "error":
            raise ZeppAPIError(
                "Failed to fetch sleep data for recovery analysis.", response=sleep_resp
            )
        readiness_resp = self._reader.get_health_metrics(
            "readiness", from_date=from_date, to_date=to_date
        )
        if readiness_resp.get("status") == "error":
            raise ZeppAPIError(
                "Failed to fetch readiness data for recovery analysis.", response=readiness_resp
            )

        notes = list((sleep_resp.get("coverage") or {}).get("notes") or [])
        notes.extend((readiness_resp.get("coverage") or {}).get("notes") or [])
        is_partial = (
            sleep_resp.get("status") == "partial"
            or readiness_resp.get("status") == "partial"
        )
        self.last_collection_meta = {
            "status": "partial" if is_partial else "ok",
            "truncated": is_partial,
            "notes": notes,
        }

        by_date: dict[str, dict[str, Any]] = {}
        for night in sleep_resp.get("nights", []):
            day = night.get("date")
            if not day or night.get("status") != "ok":
                continue
            asleep_min = night.get("total_asleep_minutes")
            deep_min = night.get("deep_minutes")
            rem_min = night.get("rem_minutes")
            light_min = night.get("light_minutes")
            by_date[day] = {
                "resting_hr": night.get("resting_heart_rate_bpm"),
                "sleep": {
                    "asleep_h": round(asleep_min / 60.0, 2) if asleep_min is not None else None,
                    "deep_h": round(deep_min / 60.0, 2) if deep_min is not None else None,
                    "rem_h": round(rem_min / 60.0, 2) if rem_min is not None else None,
                    "core_h": round(light_min / 60.0, 2) if light_min is not None else None,
                    "in_bed_h": None,
                    "start": night.get("bedtime_local"),
                    "end": night.get("wake_time_local"),
                },
            }

        for r in readiness_resp.get("days", []):
            day = r.get("date")
            if not day:
                continue
            entry = by_date.setdefault(day, {})
            if r.get("sleep_hrv_rmssd_ms") is not None:
                entry["hrv_sdnn"] = r["sleep_hrv_rmssd_ms"]
            if entry.get("resting_hr") is None and r.get("sleep_rhr_bpm") is not None:
                entry["resting_hr"] = r["sleep_rhr_bpm"]

        out: dict[str, Any] = {}
        for day in sorted(by_date):
            d = by_date[day]
            out[day] = RecoveryDay(
                date=day,
                resting_hr=d.get("resting_hr"),
                hr_avg=None,
                hrv_sdnn=d.get("hrv_sdnn"),
                respiratory_rate=None,
                sleep=d.get("sleep"),
            )
        return out

    def get_fitness_fatigue(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        ctl_days: int = 42,
        atl_days: int = 7,
        include_spreadsheet: bool = False,
    ) -> list[dict[str, Any]]:
        ensure_submodules()
        from amazfit_mcp import metrics as mx

        start, end = self._reader._default_range(from_date, to_date, days=90)
        workouts = self.build_cloud_workouts(start, end)
        weeks = self._load_weeks() if include_spreadsheet else []
        loads = mx.daily_load_series(weeks, workouts)
        return mx.fitness_fatigue(loads, ctl_days=ctl_days, atl_days=atl_days, start=start, end=end)

    def get_trends(
        self,
        metric: str = "hrv_sdnn",
        from_date: str | None = None,
        to_date: str | None = None,
        baseline_days: int = 28,
    ) -> list[dict[str, Any]]:
        ensure_submodules()
        from amazfit_mcp import metrics as mx

        start, end = self._reader._default_range(from_date, to_date, days=60)
        recovery = self.build_cloud_recovery(start, end)
        return mx.trend_series(recovery, metric, baseline_days=baseline_days)

    def get_readiness_breakdown(
        self,
        date: str | None = None,
        subjective: float | None = None,
    ) -> dict[str, Any]:
        ensure_submodules()
        from amazfit_mcp import metrics as mx

        end = date or dt.date.today().isoformat()
        start = (dt.date.fromisoformat(end) - dt.timedelta(days=45)).isoformat()
        recovery = self.build_cloud_recovery(start, end)
        ff = self.get_fitness_fatigue(from_date=start, to_date=end)
        tsb = next((row["tsb"] for row in reversed(ff) if row["date"] == end), None)
        res = mx.readiness_score(end, recovery, tsb=tsb, subjective=subjective)
        if self.last_collection_meta.get("status") == "partial":
            res["status"] = "partial"
            res["truncated"] = True
            res["coverage_notes"] = self.last_collection_meta.get("notes", [])
        return res

    def render_daily_note(self, date: str) -> str:
        ensure_submodules()
        from amazfit_mcp import obsidian as obs

        start = (dt.date.fromisoformat(date) - dt.timedelta(days=45)).isoformat()
        recovery = self.build_cloud_recovery(start, date)
        workouts = [w for w in self.build_cloud_workouts(date, date) if w.date == date]
        ff = self.get_fitness_fatigue(from_date=start, to_date=date)
        f = next((row for row in ff if row["date"] == date), None)
        metrics_d = None
        if f:
            rs = self.get_readiness_breakdown(date=date)
            metrics_d = {
                "ctl": f["ctl"],
                "atl": f["atl"],
                "tsb": f["tsb"],
                "readiness_score": rs.get("score"),
            }
        return obs.render_daily_note(
            date,
            session=None,
            recovery=recovery.get(date),
            workouts=workouts,
            metrics=metrics_d,
        )

    def render_health_report_html(
        self,
        days: int = 30,
        save_path: str | Path | None = None,
    ) -> dict[str, Any]:
        ensure_submodules()
        from amazfit_mcp import report as rp

        end = dt.date.today().isoformat()
        start = (dt.date.today() - dt.timedelta(days=max(days, 45))).isoformat()
        recovery = self.build_cloud_recovery(start, end)
        workouts = self.build_cloud_workouts(start, end)
        ff = self.get_fitness_fatigue(from_date=start, to_date=end)
        form_series = ff[-days:] if days > 0 else ff
        latest_day = max(recovery) if recovery else end
        readiness = self.get_readiness_breakdown(date=latest_day) if recovery else {}
        html = rp.render_health_report(
            form_series,
            latest_recovery=recovery.get(latest_day),
            readiness=readiness,
            workouts=workouts[-10:],
            generated=end,
        )
        out: dict[str, Any] = {
            "html": html,
            "days": len(form_series),
            "workouts": min(len(workouts), 10),
            "status": self.last_collection_meta.get("status", "ok"),
            "truncated": self.last_collection_meta.get("truncated", False),
        }
        if save_path:
            p = Path(save_path).expanduser()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(html, encoding="utf-8")
            out["path"] = str(p)
        return out
