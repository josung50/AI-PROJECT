# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

독립 FastAPI 서비스. 아파트명/도로명주소 또는 좌표+반경을 입력받아 국토교통부
실거래가 + 공동주택(단지) 기본정보를 요약해서 JSON으로 반환한다. 챗봇/LLM
tool-calling이나 MCP를 쓰지 않는다 — 순수 REST 호출 + 파이썬 집계.

**`README.md`가 설계/구현/알려진 리스크의 authoritative 문서다.** 코드를 바꾸면
README의 해당 절(특히 "알려진 리스크 / 검증 필요 항목")도 같이 갱신할 것.

## 다른 저장소와의 관계

`OGD_Integrated View`(별도 저장소, 실거래가/공동주택 대시보드)의 새 탭이 이
서비스를 HTTP로 호출해서 쓴다. **코드 공유는 전혀 없다** — 이 저장소만 보고
작업할 것. 반대로 이 저장소가 그쪽 코드를 참조하는 일도 없어야 한다.

## Commands

```bash
# 로컬 개발
uv sync
uv run uvicorn app.main:app --reload --port 8080
# 또는: pip install -r requirements.txt && uvicorn app.main:app --reload --port 8080

# Docker
docker compose up --build
```

테스트 스위트는 아직 없다. 변경 후 최소한 `python -m py_compile app/**/*.py`로
구문 확인하고, 가능하면 `fastapi.testclient.TestClient`로 관련 엔드포인트를
직접 호출해서 실제 응답을 확인할 것 — 이 프로젝트 초기 스캐폴딩 때도 그렇게
해서 `TemplateResponse` 인자 순서 버그를 실제로 잡았다(README 하단 표 참고).

## Architecture

```
routers/  (FastAPI 엔드포인트, 업스트림 에러를 502로 변환)
  └─ services/  (오케스트레이션: 주소해석→지오코딩→실거래조회→단지매칭)
       └─ clients/  (카카오/네이버/MOLIT/kapt 각각의 httpx 래퍼)
```

- `app/config.py:get_setting()`이 모든 API 키 조회의 단일 창구다. `data/settings.json`
  (런타임, `/settings` 화면에서 갱신) → 환경변수 순으로 폴백한다. 클라이언트
  모듈에서 `os.environ`을 직접 읽지 말고 항상 이 함수를 거칠 것.
- `services/matching.py:normalize_apt_name()`이 실거래 API "아파트명"과 kapt
  "kaptName" 사이의 표기 차이(공백, "아파트" 접미사)를 흡수하는 유일한 지점이다.
- 실거래·kapt 데이터 모두 좌표가 없다는 게 이 프로젝트 전체에서 가장 중요한
  제약이다 — 좌표가 필요한 곳(흐름 B의 반경 판정)은 전부 "실거래 도로명을
  지오코딩"하는 우회로에 의존한다. README의 아키텍처 절과
  `app/services/radius_lookup.py`의 모듈 docstring 참고.

## 알려진 함정 (요약 — 전체는 README 참고)

- kapt API 엔드포인트(`app/clients/kapt.py`의 `DEFAULT_KAPT_*_URL`)는 조사 시점
  후보값이라 실제 승인된 활용신청과 다를 수 있다.
- 네이버 Reverse Geocoding 응답 파싱(`app/clients/naver.py`)은 실제 호출로
  검증되지 않았다.
- Starlette의 `Jinja2Templates.TemplateResponse`는 이 프로젝트가 쓰는 버전에서
  `(request, name, context)` 순서를 요구한다. 예전 방식 `(name, {"request":...})`으로
  쓰면 조용히 깨지지 않고 "unhashable dict" TypeError로 즉시 드러나긴 하지만,
  에러 메시지만 보면 원인을 짐작하기 어려우니 이 노트를 남겨둔다.
