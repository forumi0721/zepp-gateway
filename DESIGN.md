# Zepp Gateway 설계 문서

## 서브모듈 경로 표준화 요약
- `submodules/dhaval_zepp-mcp`: `DhavalBhimani44/zepp-mcp` (Read 및 인증 베이스)
- `submodules/fjulio_amazfit-mcp`: `fjuliofontes/amazfit-mcp` (Write/캘린더 등록 및 트랙 다운샘플링)
- `submodules/matheus_amazfit-mcp`: `MatheuslFavaretto/amazfit-mcp` (분석/CTL/ATL/TSB/리포트 계산)

## 원본 패치 분석 결과 (Zero-Patch)
3개 업스트림 레포지토리 모두 **원본 코드 수정(패치) 없이** 그대로 서브모듈로 사용 가능합니다:
1. `dhaval_zepp-mcp`: `zepp_mcp.client.ZeppClient`의 `credential()` / `_reauthenticate()`를 래퍼에서 `ZeppAuthManager`로 바인딩하여 단일 토큰을 공유합니다.
2. `fjulio_amazfit-mcp`: `zepp_client.ZeppClient` 인스턴스 생성 시 `token_cache=None`으로 두고 `_app_token`, `_user_id`를 직접 주입하며 `login()` 콜백을 `ZeppAuthManager`로 연결합니다.
3. `matheus_amazfit-mcp`: `metrics`, `obsidian`, `report` 등이 순수 함수로 구현되어 있어 `ReaderAdapter`에서 가져온 클라우드 데이터를 `RecoveryDay`/`Workout`으로 변환해 바로 주입합니다.
