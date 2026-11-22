"""Unit and integration tests for zepp-gateway."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from unittest.mock import MagicMock

import httpx

from zepp_gateway import UnifiedCredential, ZeppGateway, ensure_submodules


def test_submodules_import_without_collision() -> None:
    ensure_submodules()
    import amazfit_mcp.metrics
    import normalize
    import training
    import zepp_client
    import zepp_mcp.auth

    assert hasattr(zepp_mcp.auth, "login")
    assert hasattr(zepp_client, "ZeppClient")
    assert hasattr(training, "build_template")
    assert hasattr(normalize, "track")
    assert hasattr(amazfit_mcp.metrics, "fitness_fatigue")


def test_unified_auth_explicit_token_and_cache(tmp_path: Path) -> None:
    cache_file = tmp_path / "token.json"
    gw = ZeppGateway(
        app_token="tok_123",
        user_id="uid_456",
        region_host="api-mifit-us3.zepp.com",
        token_cache=cache_file,
    )
    cred = gw.auth.get_credential()
    assert isinstance(cred, UnifiedCredential)
    assert cred.app_token == "tok_123"
    assert cred.user_id == "uid_456"
    assert cred.region_host == "api-mifit-us3.zepp.com"
    assert cred.auth_source == "explicit"

    status = gw.reader.get_auth_status()
    assert status["status"] == "ok"
    assert status["user_id"] == "uid_456"


def test_shared_token_injected_into_reader_and_writer() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("apptoken") == "shared_tok"
        return httpx.Response(200, json={"data": {"userId": "u1"}})

    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport)

    gw = ZeppGateway(
        app_token="shared_tok",
        user_id="u1",
        token_cache=None,
        http=http_client,
    )

    # Reader uses shared token
    res = gw.reader.raw_request("/v1/users/u1/profile")
    assert res["status"] == "ok"

    # Writer receives the exact same token without calling login()
    w_cli = gw.writer._client()
    assert w_cli._app_token == "shared_tok"
    assert w_cli._user_id == "u1"
    assert w_cli.auth_source == "explicit"


def test_writer_routes_to_fjulio_training(monkeypatch) -> None:
    gw = ZeppGateway(app_token="tok_w", user_id="u_w", token_cache=None)
    w_cli = gw.writer._client()
    w_cli.save_training_template = MagicMock(
        return_value={
            "id": 999,
            "title": "Threshold Run",
            "trainingTypeId": 1,
            "trainingInterval": {"children": []},
        }
    )

    out = gw.writer.create_workout_template(
        title="Threshold Run",
        steps=[{"type": "warmup", "duration_s": 600}, {"type": "run", "distance_m": 1000}],
    )
    assert out["id"] == 999
    assert out["title"] == "Threshold Run"
    w_cli.save_training_template.assert_called_once()


def test_analyzer_bridges_cloud_data_to_matheus_metrics() -> None:
    gw = ZeppGateway(app_token="tok_a", user_id="u_a", token_cache=None)

    today = dt.date.today()
    d1 = (today - dt.timedelta(days=2)).isoformat()
    d2 = (today - dt.timedelta(days=1)).isoformat()

    gw.reader.list_workouts = MagicMock(
        return_value={
            "status": "ok",
            "workouts": [
                {
                    "sport": "outdoor_running",
                    "start_local": f"{d1}T07:00:00",
                    "end_local": f"{d1}T07:45:00",
                    "elapsed_seconds": 2700,
                    "summary": {
                        "moving_time_seconds": 2700,
                        "distance_metres": 8000,
                        "avg_heart_rate": 152,
                        "max_heart_rate": 170,
                        "calorie": 520,
                    },
                }
            ],
        }
    )
    gw.reader.get_sleep = MagicMock(
        return_value={
            "status": "ok",
            "nights": [
                {
                    "status": "ok",
                    "date": d1,
                    "total_asleep_minutes": 420,
                    "deep_minutes": 90,
                    "rem_minutes": 100,
                    "light_minutes": 230,
                    "resting_heart_rate_bpm": 52,
                },
                {
                    "status": "ok",
                    "date": d2,
                    "total_asleep_minutes": 450,
                    "deep_minutes": 95,
                    "rem_minutes": 110,
                    "light_minutes": 245,
                    "resting_heart_rate_bpm": 50,
                },
            ],
        }
    )
    gw.reader.get_health_metrics = MagicMock(
        return_value={
            "status": "ok",
            "days": [
                {"date": d1, "sleep_hrv_rmssd_ms": 58},
                {"date": d2, "sleep_hrv_rmssd_ms": 64},
            ],
        }
    )

    ff = gw.analyzer.get_fitness_fatigue(from_date=d1, to_date=today.isoformat())
    assert len(ff) >= 2
    assert any(row["load"] > 0 for row in ff)

    note = gw.analyzer.render_daily_note(d1)
    assert f"date: {d1}" in note
    assert "Resting HR: 52 bpm" in note

    report = gw.analyzer.render_health_report_html(days=7)
    assert "<svg" in report["html"]
    assert report["workouts"] == 1


def test_register_mcp_tools() -> None:
    gw = ZeppGateway(app_token="tok_m", user_id="u_m", token_cache=None)
    registered = {}

    class DummyMCP:
        def tool(self, name: str):
            def decorator(fn):
                registered[name] = fn
                return fn

            return decorator

    gw.register_mcp_tools(DummyMCP(), prefix="zepp_")
    assert "zepp_auth_status" in registered
    assert "zepp_list_workouts" in registered
    assert "zepp_schedule_workout" in registered
    assert "zepp_fitness_fatigue" in registered
