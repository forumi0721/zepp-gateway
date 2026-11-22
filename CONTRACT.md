# zepp-gateway 계약 및 마이그레이션 명세서 (`CONTRACT.md`)

이 문서는 `req.md`의 7가지 요구사항을 기준으로, 기존 `fjuliofontes/amazfit-mcp` (`submodules/fjulio_amazfit-mcp`)와 통합 게이트웨이 `zepp-gateway` 간의 **기능·데이터 계약·시간대·인증·도구 등록·패키징** 규격을 정의합니다.

---

## 1. 일일 요약 및 수면 단계 (`get_daily_summary`, `get_sleep`)

- **호출**: `gw.reader.get_daily_summary(from_date=None, to_date=None, include_hourly=False, include_sleep_stages=False)`
- **기본 기간**: 최근 7일 (설정한 `timezone` 기준).
- **응답 구조**:
  ```json
  {
    "status": "ok" | "no_data" | "partial" | "error",
    "range": {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"},
    "coverage": {"requests": 1, "items": 7, "notes": []},
    "day_count": 7,
    "days": [
      {
        "date": "YYYY-MM-DD",
        "steps": 8420,
        "step_goal": 8000,
        "distance_m": 6120,
        "distance_metres": 6120,
        "calories": 310,
        "calories_kcal": 310,
        "hourly_steps": [0, ...],
        "sleep": {
          "bedtime": "2026-11-21T23:40+09:00",
          "wake_time": "2026-11-22T07:10+09:00",
          "total_min": 420,
          "deep_min": 90,
          "light_min": 230,
          "rem_min": 100,
          "awake_min": 15,
          "score": 84,
          "resting_hr": 52,
          "stages": [
            {"stage": "light" | "deep" | "rem" | "awake", "start": "...", "end": "..."}
          ]
        }
      }
    ],
    "totals": {"steps": 58940, "distance_km": 42.84, "avg_daily_steps": 8420}
  }
  ```
- **빈 데이터 / 부분 실패**:
  - 빈 응답 시 `status: "no_data"`, `days: []`.
  - 31일 청크 중 일부만 실패하면 `status: "partial"`, 성공한 일자는 `days`에 유지되며 `coverage.notes`와 `error`에 누락 구간이 명시됩니다.

---

## 2. 운동 기록 전체 통계 (`get_workout_stats`, `summarize_workouts`, `list_workouts`)

- **1,000건 제한 해소**: `get_workout_stats()`와 `summarize_workouts()`는 내부적으로 `limit=None`을 사용하여 기간 내 모든 페이지(`MAX_PAGES=40`)를 순회 집계합니다.
- **잘림/부분 실패 명시**: `MAX_PAGES`에 도달하거나 후속 페이지가 실패하면 `status: "partial"` 및 `truncated: true`를 반환합니다.
- **집계 단위**: `group_by`는 `"day" | "week" | "month" | "year" | "all" | "sport" | "sport_family" | "none"`을 모두 지원하며, `by_sport: bool = True`로 종목별 분리를 제어합니다.
- **`summarize_workouts(...)`**: 기존 `fjulio`의 `summarize_workouts`와 동일한 리스트 형태(`period`, `sport`, `count`, `duration_h`, `distance_km`, `calories`, `elevation_gain_m`, `training_load`, `avg_hr`)를 반환합니다.

---

## 3. 명시적 IANA 시간대 (`timezone`)

- **설정 우선순위**:
  1. `ZeppGateway(..., timezone="Asia/Seoul")` (또는 `ZoneInfo("Asia/Seoul")`) 명시적 인자
  2. `ZEPP_TIMEZONE` 환경변수
  3. 시스템 IANA 타임존 (`/etc/localtime` / `TZ`)
  4. 기본값 `"UTC"`
- **오류 처리**: 잘못된 IANA 이름(예: `"Invalid/Zone"`)이나 고정 오프셋 `tzinfo` 전달 시 조용히 UTC로 폴백하지 않고 즉시 `ValueError`를 발생시킵니다.
- **적용 범위**: 일일 요약 기본 날짜, `get_health_metrics` 이벤트 날짜 귀속(`Asia/Seoul` 자정 전후 UTC 날짜 경계 분리), 운동 상세 `pauses`, 캘린더 조회/등록(`date_range_ms`).

---

## 4. 임베드/Vault 인증 및 토큰 캐시 제어

- **`token_cache=None` 최우선 보장**:
  - `ZeppGateway(..., token_cache=None)`을 명시하면 **`ZEPP_TOKEN_CACHE` 환경변수가 설정되어 있더라도 파일 캐시를 읽거나 쓰지 않고 100% 인메모리 전용**으로 동작합니다.
  - 생성자에서 `token_cache`를 생략한 경우에만 `ZEPP_TOKEN_CACHE` 환경변수 → 기본 경로(`~/.cache/zepp-gateway/token.json`) 순으로 폴백합니다.
- **공개 인증 수명주기 API**:
  - `gw.login(force=True) -> UnifiedCredential`: 즉시 인증 수행.
  - `gw.validate_auth() -> dict`: 자격 증명 상태 및 `in_memory_only` 여부 확인.
  - `gw.logout(clear_disk_cache=False) -> None`: 메모리 내 토큰 및 Reader/Writer/HTTP 응답 캐시 즉시 파기 (`clear_disk_cache=True`일 때만 디스크 캐시 삭제).

---

## 5. MCP 도구 선택 등록 (`register_mcp_tools`)

```python
gw.register_mcp_tools(
    mcp_server,
    prefix="zepp_",
    include_read=True,
    include_write=False,   # False 시 쓰기 도구는 목록에 아예 등록되지 않음
    include_analyze=True,
    only=None,
    exclude=None,
)
```
- **Read (15개)**: `auth_status`, `profile`, `devices`, `daily_summary`, `heart_rate`, `sleep`, `list_workouts`, `summarize_workouts`, `workout_detail`, `workout_track`, `workout_stats`, `health_metrics`, `training_thresholds`, `body_composition`, `raw_request`
- **Write (7개)**: `list_workout_templates`, `get_workout_template`, `create_workout_template`, `delete_workout_template`, `list_scheduled_workouts`, `schedule_workout`, `unschedule_workout`
- **Analyze (5개)**: `fitness_fatigue`, `trends`, `readiness_breakdown`, `daily_note`, `health_report`

---

## 6. 기존 `fjulio_amazfit-mcp` 기능 대조표

| 기존 도구 (`fjulio`) | `zepp-gateway` 대응 메서드 | 호환 및 개선 사항 |
| :--- | :--- | :--- |
| `zepp_status` | `gw.validate_auth()` / `gw.reader.get_auth_status()` | `in_memory_only` 등 메타데이터 확장 |
| `get_devices` | `gw.reader.get_devices()` | `known_devices` + `ZEPP_DEVICE_NAMES` 매핑, `timezone` 적용 |
| `list_workouts` | `gw.reader.list_workouts()` | `limit=None` 무제한 조회 및 `truncated` 명시 |
| `summarize_workouts` | `gw.reader.summarize_workouts()` / `get_workout_stats()` | 1,000건 제한 해소, `day`/`all` 추가 |
| `get_workout_detail` | `gw.reader.get_workout_detail()` | `source` 자동 조회, `km_splits`, `first_vs_second_half` 포함 |
| `get_workout_track` | `gw.reader.get_workout_track()` | `[2, 5000]` 포인트 클램핑, 다운샘플링 동일 |
| `get_daily_summary` | `gw.reader.get_daily_summary()` | `include_sleep_stages=True` 지원, `fjulio`+`dhaval` 필드 병행 |
| `get_health_metrics` | `gw.reader.get_health_metrics()` | 단일 `str` 및 다중 `list[str]` 모두 지원 |
| `list_workout_templates` 등 4종 | `gw.writer.*_workout_template*()` | 1:1 동일 |
| `list_scheduled_workouts` 등 3종 | `gw.writer.*schedule_workout*()` | `if_exists` (`skip`/`replace`/`add`), `sourceType==1` 사본만 삭제, 등록 실패 시 사본 롤백 |

---

## 7. 패키징 및 재현 가능한 설치

- `pyproject.toml` + `hatch_build.py`를 통해 Wheel 빌드 시 3개 서브모듈의 런타임 패키지가 `zepp_gateway/_vendor/`로 자동 번들링됩니다.
- 서브모듈 파일이 누락된 소스 트리에서 빌드하면 조용히 넘기지 않고 `RuntimeError`로 빌드를 즉시 중단합니다.
- `uv.lock`, Docker, CI 환경에서 `pip install git+https://...` 또는 `pip wheel --no-deps .`로 추가 설정 없이 바로 `import zepp_gateway`가 가능합니다.
