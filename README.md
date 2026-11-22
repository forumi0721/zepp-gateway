# zepp-gateway

세 개의 업스트림 Zepp/Amazfit MCP 레포지토리를 Git 서브모듈로 통합하여 **단일 토큰 인증**과 **기능별 라우팅**을 제공하는 통합 Python 클라이언트입니다. 기존 MCP 서버나 Python 애플리케이션에 바로 임베드하여 사용할 수 있습니다.

## 서브모듈 구성 (`submodules/[id]_[repo]`)

| 서브모듈 경로 | 업스트림 | 역할 |
| :--- | :--- | :--- |
| `submodules/dhaval_zepp-mcp` | `DhavalBhimani44/zepp-mcp` | 인증 베이스, 141개 이상의 스포츠 디코딩, 수면/심박수/HRV/체성분 조회 |
| `submodules/fjulio_amazfit-mcp` | `fjuliofontes/amazfit-mcp` | 쓰기 작업(운동 템플릿, 트레이닝 캘린더) 및 다운샘플링된 GPS/HR 트랙 |
| `submodules/matheus_amazfit-mcp` | `MatheuslFavaretto/amazfit-mcp` | 데이터 분석(Banister TRIMP, CTL/ATL/TSB, 컨디션 z-score, Obsidian/HTML 리포트) |

## 설치 방법

서브모듈을 포함해 클론한 뒤 설치합니다:

```bash
git clone --recurse-submodules https://github.com/forumi0721/zepp-gateway.git
cd zepp-gateway
pip install -e .
```

다른 프로젝트의 `pyproject.toml`에서 의존성으로 추가할 때:

```toml
dependencies = [
    # 로컬 경로 참조 시
    "zepp-gateway @ file:///path/to/zepp",
    # 또는 Git 저장소 직접 참조 시
    # "zepp-gateway @ git+https://github.com/forumi0721/zepp-gateway.git",
]
```

또는 `pip`로 직접 설치:

```bash
pip install -e /path/to/zepp
```

> 참고: `pyproject.toml`의 `force-include` 설정으로 wheel 빌드 시에도 서브모듈 코드가 `zepp_gateway/_submodules`에 함께 패키징되므로 editable 설치가 아닌 일반 설치(`file://`, `git+https://`) 환경에서도 정상 동작합니다.

## 빠른 시작 (Quick Start)

```python
from zepp_gateway import ZeppGateway

# 1. 한 번만 초기화 (환경변수 ZEPP_EMAIL/ZEPP_PASSWORD 또는 ZEPP_APP_TOKEN/ZEPP_USER_ID 지원)
gw = ZeppGateway()

# 2. 데이터 조회 (dhaval_zepp-mcp)
workouts = gw.reader.list_workouts(limit=10)
sleep = gw.reader.get_sleep()

# 3. 데이터 쓰기 (fjulio_amazfit-mcp, 동일한 인증 토큰 재사용)
gw.writer.create_workout_template(
    title="5x1000m Intervals",
    steps=[{"type": "warmup", "duration_s": 600}, {"repeat": 5, "steps": [{"type": "run", "distance_m": 1000}]}],
)

# 4. 분석 및 리포트 (matheus_amazfit-mcp, 클라우드 데이터 연동)
form = gw.analyzer.get_fitness_fatigue()
report = gw.analyzer.render_health_report_html(days=30, save_path="report.html")
```

### 기존 MCP 서버에 마운트하기

```python
from mcp.server.fastmcp import FastMCP
from zepp_gateway import ZeppGateway

mcp = FastMCP("my-server")
gw = ZeppGateway()
gw.register_mcp_tools(mcp, prefix="zepp_")
```

## 스모크 테스트

실제 Zepp 계정으로 인증·조회·쓰기·분석 4단계를 대화형으로 점검하려면 다음 스크립트를 실행하세요:

```bash
python tools/smoke_test.py
```

## 크레딧 및 라이선스 (Credits & Licenses)

`zepp-gateway`는 [MIT License](LICENSE)로 배포됩니다.

이 프로젝트는 아래 세 개의 오픈소스 Zepp/Amazfit MCP 프로젝트를 Git 서브모듈로 통합하여 사용합니다. 각 업스트림 프로젝트의 저작권 및 라이선스 고지는 다음과 같습니다:

| 프로젝트 | 저작권자 (Copyright) | 역할 | 라이선스 |
| :--- | :--- | :--- | :--- |
| [DhavalBhimani44/zepp-mcp](https://github.com/DhavalBhimani44/zepp-mcp) | Copyright (c) 2026 Dhaval Bhimani | 인증 베이스, 스포츠 디코딩, 수면/심박수/HRV/체성분 조회 | [MIT License](submodules/dhaval_zepp-mcp/LICENSE) |
| [fjuliofontes/amazfit-mcp](https://github.com/fjuliofontes/amazfit-mcp) | Copyright (c) 2026 Fernando Fontes | 운동 템플릿·트레이닝 캘린더 쓰기 및 GPS/HR 트랙 다운샘플링 | [MIT License](submodules/fjulio_amazfit-mcp/LICENSE) |
| [MatheuslFavaretto/amazfit-mcp](https://github.com/MatheuslFavaretto/amazfit-mcp) | Copyright (c) 2026 Matheus Favaretto | Banister TRIMP, CTL/ATL/TSB, 컨디션 z-score 분석 및 리포트 | [MIT License](submodules/matheus_amazfit-mcp/LICENSE) |
