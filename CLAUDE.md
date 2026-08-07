# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

독립 웹 애플리케이션(FastAPI + Jinja2 + 바닐라 JS, REST API가 제품이 아니라
검색 페이지가 제품). 브라우저에서 아파트명/도로명주소를 입력하거나 지도를
클릭하고, 조회기간(YYYY-MM-DD~YYYY-MM-DD)+반경(+선택적으로 오피스텔/단독·다가구/
전월세 포함)을 설정하면 국토교통부 실거래가 + 공동주택(단지) 기본정보를 단지별·
전용면적별·매매/전월세 탭으로 정리해서 보여준다. 챗봇/LLM tool-calling이나
MCP를 쓰지 않는다.

**단독/다가구는 다른 매물 유형과 근본적으로 다르게 처리된다** - 지번이 마스킹돼
있어(`"6**"`) 정밀 지오코딩이 안 되므로 반경이 아니라 법정동 단위로만 포함한다
(`_fetch_house_groups`, 아파트/오피스텔의 `_group_with_kapt_info` 경로와 완전히
분리된 별도 함수). 이 제약을 모르고 반경 필터링 로직에 그대로 끼워 넣지 말 것.

**실거래가 없어도 kapt에 등록되어 있고 반경 안이면 결과에 넣는다** (`rows: []`,
`_find_kapt_only_groups`) - 처음엔 "거래가 있는 단지"만 후보로 삼았는데, 준공
직후 전매제한으로 매매가 아예 없는 신축 단지가 결과에서 통째로 빠지는 걸 실제
사용자가 겪고 나서 추가했다. 검색 결과가 비거나 특정 단지가 안 나온다고 바로
"버그"로 판단하지 말고, 원본 API(MOLIT)에 애초에 그 기간 거래 자체가 없는 건지
먼저 확인할 것 - 이 기능이 있어도 kapt에조차 없는 단지(신축 미등록 등)는 여전히
못 잡는다.

**`README.md`가 설계/구현/알려진 리스크의 authoritative 문서다.** 코드를 바꾸면
README의 해당 절(특히 "알려진 리스크 / 검증 필요 항목")도 같이 갱신할 것.

## 다른 저장소와의 관계

`OGD_Integrated View`(별도 저장소, 실거래가/공동주택 대시보드)와는 **코드 공유가
전혀 없다** — 이 저장소만 보고 작업할 것. 처음엔 그 대시보드가 호출하는 헤드리스
REST 서비스로 설계했다가, 사용자가 "독립 REST 서비스가 아니라 웹 애플리케이션"을
원한다고 명시적으로 정정해서 지금 구조(브라우저에서 직접 여는 검색 페이지)로
다시 만들었다 — 이 배경을 모르고 REST-only로 되돌리지 말 것.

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
GET /            검색 페이지 (templates/index.html - 네이버 지도 + 폼 + 결과표)
POST /api/search 검색 실행 (routers/search.py, 업스트림 에러를 502로 변환)
  └─ services/search.py:run_search()  (오케스트레이션, 유일한 검색 진입점)
       └─ clients/  (카카오/네이버/MOLIT/kapt/building_ledger 각각의 httpx 래퍼)
```

- 검색 조건이 아파트명이든 도로명주소든 지도 클릭 좌표든 **전부 `run_search()`
  하나로 합쳐진다** — "중심좌표를 구하고 그 반경 안 실거래를 찾는다"는 동일한
  로직을 탄다. 흐름을 두 갈래로 나누고 싶은 유혹이 들어도(예: "이름 검색은 반경
  없이 그 단지만") 사용자가 명시적으로 반경을 셋 다 동일 적용하길 원했다는 걸
  기억할 것.
- `app/config.py:get_setting()`이 모든 API 키 조회의 단일 창구다. `data/settings.json`
  (런타임, `/settings` 화면에서 갱신) → 환경변수 순으로 폴백한다. 클라이언트
  모듈에서 `os.environ`을 직접 읽지 말고 항상 이 함수를 거칠 것.
- `services/matching.py:normalize_apt_name()`이 실거래 API "아파트명"과 kapt
  "kaptName" 사이의 표기 차이(공백, "아파트" 접미사, 괄호, 법정동 접두어)를
  흡수하는 유일한 지점이고, `run_search()`의 그룹핑 키로도 그대로 쓰인다.
  **kapt 후보와 실제로 매칭할 때는 반드시 `find_best_match()`를 거칠 것** —
  `normalize_apt_name()`으로 직접 완전일치(`==`)만 비교하는 코드를 새로 짜면
  예전에 실제로 있었던 버그(부분열 폴백이 정의만 되고 한 번도 호출된 적이
  없어서 표기가 조금만 달라도 매칭이 통째로 실패하던 버그)를 반복하게 된다.
- 실거래·kapt 데이터 모두 좌표가 없다는 게 이 프로젝트 전체에서 가장 중요한
  제약이다 — 반경 판정은 전부 "실거래 도로명을 지오코딩"하는 우회로에 의존한다.
  README의 검색 흐름 절과 `app/services/search.py`의 모듈 docstring 참고.
- `NAVER_CLIENT_ID`는 서버 인증 헤더로도 쓰이고 검색 페이지의 지도 JS SDK
  스크립트 태그에 그대로 노출도 된다(의도된 동작, README 참고) —
  `NAVER_CLIENT_SECRET`은 절대 템플릿 컨텍스트에 넣지 말 것.

## 알려진 함정 (요약 — 전체는 README 참고)

- **kapt/건축HUB 엔드포인트는 실키로 검증 완료** (`app/clients/kapt.py`,
  `app/clients/building_ledger.py`) — data.go.kr 데이터셋 상세페이지의 raw
  HTML에 서버 렌더링된 Swagger 스펙이 그대로 박혀 있어서(로그인 없이 `curl`로도
  보임) 거기서 정확한 서비스명/오퍼레이션명을 뽑아냈다. 새 data.go.kr API를
  또 추가할 일이 있으면 이 방법(`curl -A "Mozilla/5.0" https://www.data.go.kr/data/{id}/openapi.do`
  → `grep`으로 `"paths":{...}`, `"host":...`, `gwSvcNm` 찾기)을 재사용할 것 —
  단순히 웹 검색해서 나온 URL을 믿지 말고 실제로 호출해서 `NO_OPENAPI_SERVICE_ERROR`
  가 나는지부터 확인하는 습관이 이번에 확실히 도움이 됐다.
- kapt는 API 하나로 안 끝난다 — 기본정보(세대수/시공사/준공일자)와 상세정보
  (주차대수)가 서로 다른 오퍼레이션이다. 건축HUB는 총괄표제부에 레코드가 없는
  단지(단일 동 등)가 흔해서 표제부로 폴백해야 한다. 둘 다 `app/clients/kapt.py`,
  `app/clients/building_ledger.py`의 모듈 docstring에 이유가 적혀 있다.
- **건축HUB 표제부는 건폐율/용적률 말고도 준공일자(`useAprDay`)/호수(`hoCnt`)/
  주차대수(자주식+기계식 합)가 있다** — 처음엔 건폐율/용적률만 뽑아 쓰다가
  오피스텔에 세대수/준공일자/주차대수가 하나도 안 나온다는 지적을 받고 나서야
  이 필드들을 추가로 뽑아냈다. kapt 값이 있으면 절대 덮어쓰지 않는다(단지 전체
  기준인 kapt가 건물 1개 기준인 표제부보다 정확함) - `_attach_building_ledger_info`
  참고. 시공사만은 이 API에 필드 자체가 없어 kapt 매칭 실패 시 대안이 없다.
- 네이버 Reverse Geocoding 응답 파싱은 실제 검색에서 legal_dong이 매번 정확히
  나와서 간접 검증됐다(전국 예외 케이스까지 확인한 건 아님).
- 네이버 지도 JS SDK는 `ncpKeyId` 파라미터를 써야 한다 — 예전 이름 `ncpClientId`는
  같은 키/도메인 화이트리스트로도 `Authentication Failed`가 난다. 실제로 겪고
  고쳤다(`templates/index.html`).
- Starlette의 `Jinja2Templates.TemplateResponse`는 이 프로젝트가 쓰는 버전에서
  `(request, name, context)` 순서를 요구한다. 예전 방식 `(name, {"request":...})`으로
  쓰면 조용히 깨지지 않고 "unhashable dict" TypeError로 즉시 드러나긴 하지만,
  에러 메시지만 보면 원인을 짐작하기 어려우니 이 노트를 남겨둔다.
- **`MAX_GEOCODE_CALLS` 상한은 매물 유형별로 따로 적용해야 한다** —
  `_filter_by_radius`가 아파트+오피스텔을 합친 목록 하나에 상한을 걸었더니
  먼저 오는 아파트가 상한을 다 써버려서 오피스텔이 지오코딩을 아예 못 받는
  버그가 실제로 있었다. 매물 유형을 더 추가할 때 이 패턴을 잊지 말 것.
- 오피스텔 실거래 API(`RTMSDataSvcOffiTrade`)는 아파트 API와 응답 필드가
  다르다 - 도로명주소가 없고 지번(`jibun`)만 있다. `app/clients/molit.py`가
  "시군구+법정동+지번" 문자열을 만들어 `road_address` 필드 자리에 그대로
  채워서, 이후 파이프라인은 출처(아파트/오피스텔)를 몰라도 되게 통일해뒀다.
- **아파트 전월세 API(`RTMSDataSvcAptRent`)의 `roadnm` 필드는 매매 API의
  `roadNm`과 이름만 같지 의미가 다르다** - 매매는 도로명만 주고 번지는
  `roadNmBonbun`에 따로 있지만, 전월세는 `roadnm` 자체가 이미 "도로명 번지"까지
  다 포함한 완전한 문자열이다. 매매 파서를 그대로 재사용해서 `roadnm` +
  `roadnmbonbun`을 또 이어붙였다가 "삼성로51길 37 37"처럼 번지가 중복돼 지오코딩이
  전부 실패하는 버그를 실제로 냈다 - 전월세가 항상 0건으로만 나왔었다. 새 MOLIT
  API를 추가할 때 필드명이 비슷하다고 같은 조합 로직을 재사용하지 말고 반드시
  실제 응답을 먼저 찍어볼 것 (`_build_rent_road_address` vs `_build_road_address`).
- `MAX_GEOCODE_CALLS` 상한을 (매물 유형, 매매/전월세)까지 쪼개서 적용해야 한다는
  걸 두 번째로 겪었다 - 처음엔 아파트/오피스텔 사이에서, 이번엔 같은 아파트라도
  매매/전월세 사이에서 거래량 많은 쪽이 상한을 다 써버리는 문제가 재발했다
  (`_filter_by_radius`). 매물 축을 하나 더 늘릴 때마다 이 상한 분리를 잊지 않는
  게 이제 이 프로젝트의 반복되는 함정이다.
- 버킷을 다 쪼갠 뒤에도 **버킷 하나 안의 고유 주소 수 자체가 상한을 넘으면
  검색한 대상 자신조차 상한 밖으로 밀릴 수 있다** - 조회기간을 넉넉히 잡을수록
  잘 터진다(실제로 19개월치를 조회했을 때 겪음). `_road_priority`가 `run_search`
  에서 아파트명/도로명주소로 검색했을 때만 알 수 있는 `target_road_address`를
  최우선 순번으로 놓아서 고친다 - **좌표를 클릭해서 검색한 경우는 우선시할
  대상이 없어 이 보정이 적용되지 않는다는 한계가 남아있다.**
- 위 보정으로도 **검색 대상이 아닌 "근처의 다른 단지"**는 여전히 실제 거리와
  무관하게 통째로 빠질 수 있었다 - 실제로 "오산 SKVIEW 2차"를 검색하면 반경
  1km 안인 "오산칸타빌더퍼스트"가 상한(옛 기본값 40) 밖으로 밀려 지오코딩
  자체를 못 받고 빠졌다. 처음엔 "검색 중심과 같은 법정동이면 우선"이라는
  이분 티어를 추가했는데, 칸타빌더퍼스트는 검색 중심과 **다른** 법정동(누읍동
  vs 가수동)이라 이걸로는 못 잡혔다 - `MAX_GEOCODE_CALLS`를 120으로 올린
  덕에 우연히 고쳐진 상태였다. 최종적으로는 이분 티어를 버리고, 도로명주소를
  지오코딩하기 전에 **그 주소가 속한 법정동 이름만** 먼저 지오코딩해서
  (도로명주소보다 훨씬 적다 - 오산시 실측 145개 vs 법정동 20개,
  `_geocode_legal_dongs`) 검색 중심과의 거리 오름차순으로 정렬 우선순위를
  매기는 방식으로 바꿨다(`_road_priority`가 `(티어, 법정동중심거리)` 튜플을
  반환). **이건 배제가 아니라 정렬로만 쓴다** - 법정동은 원이 아니라 삐뚤빼뚤한
  행정구역이라 중심좌표 거리로 "반경 밖이니 제외"를 하면 실제로 가까운 주소를
  잘못 쳐내는 걸로 같은 버그를 형태만 바꿔 재현하게 된다. 새 도로명주소 축을
  추가할 때 이 함수들의 시그니처(`_road_priority`가 튜플 반환, `_filter_by_radius`
  가 `dong_distance_km` dict를 요구)를 그대로 유지할 것. README "알려진 리스크" 표
  참고 (`.env`/`.env.example`의 `MAX_GEOCODE_CALLS`도 함께 갱신할 것 -
  `os.environ` 값이 코드 기본값을 덮어쓴다).
- 위 정렬 수정은 **이미 실거래 데이터가 있는** 경로(`_filter_by_radius`)만
  고친다 - "매매 0건(전매제한)+전월세 미포함"처럼 실거래 자체가 없는 단지는
  전혀 다른 경로(`_find_kapt_only_groups`, "kapt 등록+반경 안이면 건축물정보만
  으로 포함")를 타는데, 이 경로는 kapt 단지목록을 **검색 중심의 법정동코드
  하나만으로** 조회했었다(`fetch_complex_list`가 법정동 단위로만 됨) - 실제로
  "오산 SKVIEW 1차"를 전월세 미포함으로 조회하면 반경 1km 안인 칸타빌더퍼스트
  (검색 중심과 다른 법정동)가 통째로 빠졌다. `_nearby_dong_bjd_codes`로 인접
  법정동의 법정동코드도 구해서(반경+2km 마진, 최대 `_MAX_NEARBY_DONGS`=6개)
  `_group_with_kapt_info`가 여러 법정동의 kapt 단지목록을 합치도록 고쳤다.
  **이 과정에서 kapt(data.go.kr) API 자체의 요청 상한(429)을 실제로 겪었다** -
  네이버 지오코딩과는 별개 서비스라 상한도 따로 관리해야 한다. kapt 후보 조회
  전용 상한(`_MAX_KAPT_CANDIDATE_LOOKUPS`=30)을 도로명주소용 `MAX_GEOCODE_CALLS`
  와 분리하고, 후보 정렬도 `_dong_distance_km`(가까운 법정동 것부터) 기준으로
  했다. 그래도 "실거래 0건 단지 포함" 경로가 걸리는 조회는 여러 단계가 순서대로
  쌓여서(법정동 지오코딩 → 인접 법정동 역지오코딩 → 법정동별 kapt 단지목록 →
  kapt 후보 주소 조회 → 기본정보 조회) 눈에 띄게 느려진다(재현 사례 실측 약
  20초) - 아직 캐싱은 안 넣었다. README "알려진 리스크" 표 참고.
