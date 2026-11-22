"""Unit and integration tests for zepp-gateway covering all req.md contracts."""

from __future__ import annotations

import base64
import datetime as dt
import json
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from zepp_gateway import UnifiedCredential, ZeppAPIError, ZeppGateway, ensure_submodules
from zepp_gateway._loader import validate_submodules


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


def test_unified_auth_explicit_token_and_in_memory_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Even when ZEPP_TOKEN_CACHE is set, token_cache=None MUST disable disk I/O.
    env_cache = tmp_path / "env_should_not_exist.json"
    monkeypatch.setenv("ZEPP_TOKEN_CACHE", str(env_cache))

    gw = ZeppGateway(
        app_token="tok_123",
        user_id="uid_456",
        region_host="api-mifit-us3.zepp.com",
        token_cache=None,
    )
    assert gw.auth.token_cache is None

    cred = gw.login(force=False)
    assert isinstance(cred, UnifiedCredential)
    assert cred.app_token == "tok_123"
    assert not env_cache.exists()

    status = gw.validate_auth()
    assert status["status"] == "ok"
    assert status["in_memory_only"] is True
    assert not env_cache.exists()

    # Logout wipes in-memory credential
    gw.logout()
    assert gw.auth._credential is None


def test_shared_token_injected_into_reader_and_writer() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("apptoken") == "shared_tok"
        return httpx.Response(200, json={"data": {"userId": "u1"}})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    gw = ZeppGateway(
        app_token="shared_tok",
        user_id="u1",
        token_cache=None,
        http=http_client,
    )

    res = gw.reader.raw_request("/v1/users/u1/profile")
    assert res["status"] == "ok"

    w_cli = gw.writer._client()
    assert w_cli._app_token == "shared_tok"
    assert w_cli._user_id == "u1"
    assert w_cli.auth_source == "explicit"


def test_daily_summary_sleep_stages_and_partial_failure() -> None:
    summary_blob = base64.b64encode(
        json.dumps(
            {
                "tz": 32400,
                "goal": 8000,
                "stp": {"ttl": 8500, "dis": 6200, "cal": 320},
                "slp": {
                    "st": 1700000000,
                    "ed": 1700025200,
                    "dp": 90,
                    "lt": 230,
                    "dt": 100,
                    "wk": 15,
                    "ss": 85,
                    "rhr": 52,
                    "stage": [
                        {"mode": 4, "start": 1400, "stop": 1459},
                        {"mode": 5, "start": 1460, "stop": 1519},
                    ],
                },
            }
        ).encode()
    ).decode()

    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"date_time": "2026-10-01", "summary": summary_blob},
                    ]
                },
            )
        return httpx.Response(500, text="upstream error")

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    gw = ZeppGateway(
        app_token="tok",
        user_id="u1",
        token_cache=None,
        timezone="Asia/Seoul",
        http=http_client,
    )

    # 40-day span triggers 2 chunks: chunk 1 succeeds, chunk 2 fails -> status == "partial"
    res = gw.reader.get_daily_summary(
        from_date="2026-10-01",
        to_date="2026-11-10",
        include_sleep_stages=True,
    )
    assert res["status"] == "partial"
    assert res["day_count"] == 1
    day = res["days"][0]
    assert day["distance_m"] == 6200
    assert day["sleep"]["deep_min"] == 90
    assert len(day["sleep"]["stages"]) == 2
    assert day["sleep"]["stages"][0]["stage"] == "light"


def test_workout_stats_over_1000_workouts() -> None:
    # 1,250 mocked workouts across 3 pages
    base_ts = int(dt.datetime(2026, 11, 1, 8, 0, tzinfo=dt.UTC).timestamp())
    pages = [
        [
            {
                "trackid": str(base_ts + i * 3600),
                "end_time": str(base_ts + i * 3600 + 1800),
                "type": 1,
                "run_time": 1800,
                "dis": 5000,
                "calorie": 300,
                "avg_heart_rate": 150,
            }
            for i in range(500)
        ],
        [
            {
                "trackid": str(base_ts + (500 + i) * 3600),
                "end_time": str(base_ts + (500 + i) * 3600 + 1800),
                "type": 1,
                "run_time": 1800,
                "dis": 5000,
                "calorie": 300,
                "avg_heart_rate": 150,
            }
            for i in range(500)
        ],
        [
            {
                "trackid": str(base_ts + (1000 + i) * 3600),
                "end_time": str(base_ts + (1000 + i) * 3600 + 1800),
                "type": 1,
                "run_time": 1800,
                "dis": 5000,
                "calorie": 300,
                "avg_heart_rate": 150,
            }
            for i in range(250)
        ],
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("trackid")
        if cursor is None:
            return httpx.Response(200, json={"data": {"summary": pages[0], "next": 1}})
        if cursor == "1":
            return httpx.Response(200, json={"data": {"summary": pages[1], "next": 2}})
        return httpx.Response(200, json={"data": {"summary": pages[2], "next": -1}})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    gw = ZeppGateway(
        app_token="tok",
        user_id="u1",
        token_cache=None,
        timezone="Asia/Seoul",
        http=http_client,
    )

    stats = gw.reader.get_workout_stats(
        from_date="2026-10-01", to_date="2026-12-31", group_by="day"
    )
    assert stats["total_workouts_analyzed"] == 1250
    assert stats["truncated"] is False
    assert stats["overall"]["workouts"] == 1250

    summaries = gw.reader.summarize_workouts(
        from_date="2026-10-01", to_date="2026-12-31", group_by="all"
    )
    assert len(summaries) == 1
    assert summaries[0]["count"] == 1250


def test_explicit_timezone_midnight_boundary_and_validation() -> None:
    with pytest.raises(ValueError, match="Invalid IANA timezone"):
        ZeppGateway(app_token="t", user_id="u", token_cache=None, timezone="Invalid/Zone")

    # 2026-11-21T16:30:00Z == 2026-11-22T01:30:00+09:00 (Asia/Seoul)
    ts_ms = int(dt.datetime(2026, 11, 21, 16, 30, tzinfo=dt.UTC).timestamp() * 1000)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "timestamp": ts_ms,
                        "value": json.dumps({"timestamp": ts_ms, "rdnsScore": 82}),
                    }
                ]
            },
        )

    gw_seoul = ZeppGateway(
        app_token="t",
        user_id="u",
        token_cache=None,
        timezone="Asia/Seoul",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    res_seoul = gw_seoul.reader.get_health_metrics(
        "readiness", from_date="2026-11-21", to_date="2026-11-22"
    )
    assert res_seoul["days"][0]["date"] == "2026-11-22"

    gw_utc = ZeppGateway(
        app_token="t",
        user_id="u",
        token_cache=None,
        timezone="UTC",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    res_utc = gw_utc.reader.get_health_metrics(
        "readiness", from_date="2026-11-21", to_date="2026-11-22"
    )
    assert res_utc["days"][0]["date"] == "2026-11-21"


def test_selective_mcp_tool_registration() -> None:
    gw = ZeppGateway(app_token="tok_m", user_id="u_m", token_cache=None)

    class DummyMCP:
        def __init__(self) -> None:
            self.tools: dict[str, object] = {}

        def tool(self, name: str):
            def decorator(fn):
                self.tools[name] = fn
                return fn

            return decorator

    read_only_mcp = DummyMCP()
    registered = gw.register_mcp_tools(
        read_only_mcp, prefix="zepp_", include_write=False, include_analyze=False
    )
    assert "zepp_list_workouts" in registered
    assert "zepp_schedule_workout" not in read_only_mcp.tools
    assert "zepp_create_workout_template" not in read_only_mcp.tools
    assert "zepp_fitness_fatigue" not in read_only_mcp.tools


def test_writer_schedule_replace_and_rollback() -> None:
    gw = ZeppGateway(
        app_token="tok_w", user_id="u_w", token_cache=None, timezone="Asia/Seoul"
    )
    w_cli = gw.writer._client()
    w_cli.training_calendar = MagicMock(return_value=[])
    w_cli.save_training_template = MagicMock(
        return_value={"id": 777, "title": "Tempo", "trainingTypeId": 1}
    )
    w_cli.add_calendar_entry = MagicMock(side_effect=RuntimeError("calendar API error"))
    w_cli.delete_training_template = MagicMock()

    with pytest.raises(RuntimeError, match="calendar API error"):
        gw.writer.schedule_workout(
            day="2026-11-25",
            title="Tempo",
            steps=[{"type": "run", "duration_s": 1200}],
        )
    # Rollback must delete the orphaned template copy
    w_cli.delete_training_template.assert_called_once_with(777)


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


def test_missing_submodules_fail_fast(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="Required submodule directory or entrypoint not found"):
        validate_submodules(tmp_path)


def test_wheel_bundles_vendor_submodules(tmp_path: Path) -> None:
    import subprocess
    import sys

    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            ".",
            "-w",
            str(wheel_dir),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0
    wheels = list(wheel_dir.glob("zepp_gateway-*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as zf:
        names = set(zf.namelist())
        assert "zepp_gateway/_vendor/dhaval/zepp_mcp/__init__.py" in names
        assert "zepp_gateway/_vendor/fjulio/zepp_client.py" in names
        assert "zepp_gateway/_vendor/matheus/amazfit_mcp/__init__.py" in names

        # Clean-environment isolation test: extract wheel to tmp_path/site and import
        # from a fresh Python subprocess outside the repo (no submodules/ directory).
        site_dir = tmp_path / "site"
        zf.extractall(site_dir)

    isolated = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from zepp_gateway import ZeppGateway, ensure_submodules; "
                "ensure_submodules(); "
                "gw = ZeppGateway(app_token='t', user_id='u', token_cache=None); "
                "assert gw.validate_auth()['user_id'] == 'u'"
            ),
        ],
        cwd=str(tmp_path),
        env={"PYTHONPATH": str(site_dir), "PATH": ""},
        capture_output=True,
        text=True,
        check=True,
    )
    assert isolated.returncode == 0


def test_build_hook_fails_fast_when_submodules_missing(tmp_path: Path) -> None:
    import shutil
    import subprocess
    import sys

    repo_root = Path(__file__).resolve().parents[1]
    shutil.copy2(repo_root / "pyproject.toml", tmp_path / "pyproject.toml")
    shutil.copy2(repo_root / "hatch_build.py", tmp_path / "hatch_build.py")
    (tmp_path / "README.md").write_text("# test", encoding="utf-8")
    (tmp_path / "src" / "zepp_gateway").mkdir(parents=True)
    (tmp_path / "src" / "zepp_gateway" / "__init__.py").write_text("", encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", str(tmp_path), "-w", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "Cannot build zepp-gateway: missing upstream submodule" in proc.stderr + proc.stdout


def test_vault_credentials_override_env_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZEPP_APP_TOKEN", "env_tok")
    monkeypatch.setenv("ZEPP_USER_ID", "env_uid")

    # Explicit email+password must NOT use ZEPP_APP_TOKEN/ZEPP_USER_ID
    gw_vault = ZeppGateway(
        email="vault@example.com",
        password="secret",
        country="KR",
        token_cache=None,
    )
    assert gw_vault.auth._credential is None
    assert gw_vault.auth.email == "vault@example.com"

    # use_env=False must ignore all ZEPP_* env vars
    gw_no_env = ZeppGateway(
        email="vault@example.com",
        password="secret",
        use_env=False,
    )
    assert gw_no_env.auth._credential is None
    assert gw_no_env.auth.token_cache is None


def test_error_propagation_vs_empty_data() -> None:
    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="server error")

    gw_err = ZeppGateway(
        app_token="t",
        user_id="u",
        token_cache=None,
        http=httpx.Client(transport=httpx.MockTransport(err_handler)),
    )
    with pytest.raises(ZeppAPIError):
        gw_err.reader.get_devices()
    with pytest.raises(ZeppAPIError):
        gw_err.reader.summarize_workouts(from_date="2026-11-01", to_date="2026-11-10")
    with pytest.raises(ZeppAPIError):
        gw_err.analyzer.get_fitness_fatigue(from_date="2026-11-01", to_date="2026-11-10")

    def empty_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": []})

    gw_empty = ZeppGateway(
        app_token="t",
        user_id="u",
        token_cache=None,
        http=httpx.Client(transport=httpx.MockTransport(empty_handler)),
    )
    assert gw_empty.reader.get_devices() == []


def test_ui_contract_aliases_and_all_time_workouts() -> None:
    ts = int(dt.datetime(2026, 11, 20, 7, 0, tzinfo=dt.UTC).timestamp())

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "history.json" in path:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "summary": [
                            {
                                "trackid": str(ts),
                                "end_time": str(ts + 1800),
                                "type": 1,
                                "run_time": 1800,
                                "dis": 5000,
                                "calorie": 310,
                                "avg_heart_rate": 150,
                                "devicesource": "10289411",
                            }
                        ],
                        "next": -1,
                    }
                },
            )
        if "events" in path:
            et = request.url.params.get("eventType")
            ms = int(dt.datetime(2026, 11, 20, 7, 0, tzinfo=dt.UTC).timestamp() * 1000)
            if et == "readiness":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "timestamp": ms,
                                "value": json.dumps(
                                    {"timestamp": ms, "rdnsScore": 88, "sleepHRV": 65}
                                ),
                            }
                        ]
                    },
                )
            if et == "PaiHealthInfo":
                return httpx.Response(
                    200,
                    json={"items": [{"timestamp": ms, "dailyPai": 12.5, "totalPai": 74.0}]},
                )
        return httpx.Response(200, json={"items": []})

    gw = ZeppGateway(
        app_token="t",
        user_id="u",
        token_cache=None,
        timezone="Asia/Seoul",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    listed = gw.reader.list_workouts()
    assert listed["range"]["from"] == "1970-01-01"
    w = listed["workouts"][0]
    assert w["device"] == "Amazfit Helio Strap"
    assert w["distance_m"] == 5000
    assert w["trackid"] == str(ts)

    status = gw.reader.get_auth_status(include_workout_count=True)
    assert status["workouts_on_record"] == 1
    assert status["logged_in"] is True

    r_res = gw.reader.get_health_metrics(
        "readiness", from_date="2026-11-19", to_date="2026-11-21"
    )
    assert r_res["days"][0]["score"] == 88
    assert r_res["days"][0]["overnight_hrv"] == 65

    p_res = gw.reader.get_health_metrics(
        "pai", from_date="2026-11-19", to_date="2026-11-21"
    )
    assert p_res["days"][0]["daily_pai"] == 12.5
    assert p_res["days"][0]["weekly_pai"] == 74.0


def test_analyzer_over_1000_workouts() -> None:
    gw = ZeppGateway(app_token="t", user_id="u", token_cache=None)
    base_day = dt.date(2026, 1, 1)
    mock_workouts = [
        {
            "sport": "outdoor_running",
            "start_local": f"{(base_day + dt.timedelta(days=i % 300)).isoformat()}T07:00:00",
            "elapsed_seconds": 1800,
            "summary": {
                "moving_time_seconds": 1800,
                "distance_metres": 5000,
                "avg_heart_rate": 150,
            },
        }
        for i in range(1250)
    ]
    gw.reader.list_workouts = MagicMock(
        return_value={"status": "ok", "truncated": False, "workouts": mock_workouts}
    )
    workouts = gw.analyzer.build_cloud_workouts("2026-01-01", "2026-12-31")
    assert len(workouts) == 1250
    gw.reader.list_workouts.assert_called_once_with(
        from_date="2026-01-01", to_date="2026-12-31", limit=None
    )
