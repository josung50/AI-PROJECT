# apt-summary-service

아파트명/도로명주소를 입력하거나 지도를 클릭해서 좌표를 찍고, 조회기간(시작일~종료일)과
반경을 설정하면 **국토교통부 실거래가**와 **공동주택(단지) 기본정보**를 아파트별·
전용면적별로 정리해서 보여주는 독립 웹 애플리케이션.

챗봇/LLM tool-calling이나 MCP 프로토콜을 전혀 쓰지 않는다 — 브라우저에서 검색폼을
채우면 서버가 공공 API를 직접 호출해서 결과 표를 그린다. Docker 이미지 하나로 어느
서버에든 즉시 배포해서 재사용하는 것을 목표로 만들어졌다.

## 이 저장소와 OGD_Integrated View의 관계

**완전히 독립된 별도 프로젝트다.** 코드/모듈을 공유하지 않는다. 이 서비스는
`OGD_Integrated View` 대시보드와 무관하게 그 자체로 완결된 웹 페이지를 제공한다
(브라우저로 이 서비스의 URL을 직접 열어서 쓴다). `app/clients/molit.py`의 MOLIT
XML API 호출 방식은 `OGD_Integrated View/vendor/A2A-MCP-RealEstate`에서 이미
운영 검증된 방식을 참고해서 새로 작성했다(코드 재사용이 아니라 검증된 지식만
참고) — XML 태그 파싱, 도로명 조립 로직 등.

## 아키텍처

```
브라우저 ───────▶ GET  /            검색 페이지 (Jinja2 + 네이버 지도 JS SDK + 순수 JS)
         ◀────── POST /api/search   검색 실행 (fetch, 같은 페이지 안에서 호출)
                 GET/POST /settings API 키 입력 화면
                 GET  /health

                 ┌───────────────────────────────────────┐
                 │  services/search.py  (오케스트레이션)    │
                 │   run_search(): 검색 조건 3종을 "중심좌표 │
                 │   + 기간 + 반경" 하나의 로직으로 통합 처리 │
                 │   matching.py: 아파트명 정규화/매칭       │
                 └───────────────┬─────────────────────────┘
                                 │
                 ┌───────────────┴───────────────────────┐
                 │  clients/  (외부 API 래퍼, httpx)        │
                 │   ├─ kakao.py  장소명→도로명주소          │
                 │   ├─ naver.py  지오코딩 / 역지오코딩       │
                 │   ├─ molit.py  실거래가 XML API           │
                 │   └─ kapt.py   단지목록 / 기본정보 API    │
                 └─────────────────────────────────────────┘
```

### 검색 흐름 (`services/search.py:run_search`)

세 가지 검색 조건(아파트명, 도로명주소, 지도 클릭 좌표) 중 어느 것으로 들어와도
**결과적으로 동일한 로직**을 탄다 — "중심좌표를 하나 정하고, 그 반경 안의 실거래를
찾는다"는 게 이 서비스의 유일한 검색 모델이다.

1. **중심좌표 확보**
   - 아파트명/도로명주소 입력 → **카카오** 키워드검색으로 도로명주소 정규화 →
     **네이버** Geocoding으로 좌표 변환. (네이버 지오코더는 도로명/지번 주소
     문자열만 인식하고 장소명 검색을 지원하지 않아 카카오 단계가 필수다.)
   - 지도 클릭 → 브라우저가 이미 좌표를 알고 있으니 이 단계 생략.
2. **네이버** Reverse Geocoding(`orders=legalcode`)으로 좌표 → 10자리 법정동코드.
   앞 5자리가 MOLIT/kapt API의 시군구코드(`LAWD_CD`)다.
3. 조회기간(시작일~종료일)이 걸치는 모든 월(`YYYYMM`)에 대해 **MOLIT** 실거래가
   XML API를 동시에 호출해 그 시군구의 거래 전체를 가져온 뒤, 요청한 날짜 범위
   안의 거래만 남긴다. 이 API 자체엔 주소/기간 필터 파라미터가 없어서(월 단위
   스냅샷만 제공) 반드시 클라이언트 사이드로 걸러야 한다.
4. **반경 필터링** — 실거래/kapt 데이터 모두 좌표가 없다는 게 이 서비스 전체에서
   가장 중요한 제약이다. 그래서 "반경 내 거래"는 각 거래의 도로명을 지오코딩해서
   좌표를 얻고 haversine 거리로 판정한다. 같은 도로명(=같은 건물)의 중복 거래는
   묶어서 한 번만 지오코딩(`MAX_GEOCODE_CALLS` 상한 준수, 호출량 절약)한다.
   ⚠️ 최근 거래가 없는 단지는 좌표를 추정할 방법이 없어 반경 안에 있어도 결과에서
   누락될 수 있다 (아래 "알려진 리스크" 참고).
5. 반경 안으로 확인된 거래를 **kapt** 단지목록에서 정규화된 아파트명으로 매칭해
   `kaptCode`를 특정하고, kapt 기본정보 API로 세대수·시공사·준공일자·주차대수를
   붙인다.
6. 아파트(단지)별로 그룹핑하고, 그룹 안에서는 전용면적 → 거래일자 순으로 정렬해서
   반환한다. 각 단계 실패는 전체 실패로 처리하지 않고 `warnings`에 담아 부분
   성공을 최대한 반환한다.

## 디렉터리 구조

```
app/
├── main.py                 FastAPI 앱 생성, 라우터 등록
├── config.py                설정값 조회 (.env + data/settings.json 오버레이)
├── settings_store.py        data/settings.json read/write, 마스킹
├── routers/
│   ├── search.py            GET / (검색 페이지), POST /api/search, 업스트림 에러 처리
│   └── settings.py          GET/POST /settings (인증 없는 HTML 폼)
├── clients/                 외부 API를 httpx로 직접 호출하는 얇은 래퍼들
│   ├── kakao.py
│   ├── naver.py
│   ├── molit.py
│   └── kapt.py
├── services/                오케스트레이션 + 도메인 로직
│   ├── search.py             검색 조건 3종을 통합 처리하는 유일한 진입점
│   └── matching.py           아파트명 정규화/매칭
└── models/
    └── schemas.py            Pydantic 요청/응답 모델
templates/
├── index.html                검색 페이지 (네이버 지도 + 폼 + 결과표, 바닐라 JS)
└── settings.html             /settings 화면
data/
└── settings.json             런타임 저장 설정 (git-ignored, 최초엔 없음)
```

## 설정(Settings) — 우선순위와 사용법

| 우선순위 | 소스 | 용도 |
|---|---|---|
| 1 (있으면 우선) | `data/settings.json` | `/settings` 화면에서 입력한 값. 컨테이너 재시작 없이 다음 요청부터 즉시 반영 |
| 2 | `.env` / 환경변수 | 배포 시 고정값 (Docker `--env-file`, `docker-compose.yml`의 `env_file`) |

필요한 키 5개: `KAKAO_API_KEY`, `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`,
`MOLIT_API_KEY`, `KAPT_API_KEY`. `.env.example` 참고.

`/settings`는 인증 없이 열려 있다(사용자 요청으로 Basic Auth를 뺐다). 화면에
표시되는 현재 값은 마스킹 처리(`settings_store.mask`)되며, 빈 칸으로 제출한
필드는 기존 값을 유지한다(부분 갱신). API 키를 입력하는 화면이 인증 없이
열려 있다는 뜻이므로, 신뢰할 수 없는 네트워크에 그대로 노출하지 말고 내부망
또는 리버스 프록시 단의 접근 제어와 함께 배포할 것.

**`NAVER_CLIENT_ID`는 두 곳에서 다르게 쓰인다**: 서버 쪽 지오코딩 호출의
`X-NCP-APIGW-API-KEY-ID` 헤더로도 쓰이고, 검색 페이지(`GET /`)가 네이버 지도
JS SDK를 로드할 때 `ncpClientId` 쿼리파라미터로 **브라우저에 그대로 노출**된다.
NCP Maps Application은 원래 이 Client ID를 도메인 제한으로 보호하는 구조라
노출 자체는 정상이다 — 하지만 `NAVER_CLIENT_SECRET`은 서버 쪽 호출에만 쓰이고
절대 템플릿에 노출하면 안 된다 (`app/routers/search.py`의 `index()` 참고).

## 검색 페이지 (`GET /`)

- 텍스트 입력(아파트명/도로명주소) 또는 지도 클릭 — 텍스트를 입력하면 지도 선택이
  풀리고, 지도를 클릭하면 텍스트 입력이 비워진다(상호 배타적).
- 조회 시작일/종료일(날짜 선택기, 기본값은 오늘 기준 최근 1년), 반경(km, 기본값은
  `DEFAULT_RADIUS_KM`).
- "조회" 클릭 시 `POST /api/search`를 호출해 결과를 같은 페이지에 표로 렌더링.
  결과는 아파트(단지)별 카드로 나뉘고, 카드 헤더에 세대수/시공사/준공일자/주차대수
  (매칭됐을 때만), 카드 본문에 전용면적·거래일자·거래금액·층·중심에서 거리 표.
- `NAVER_CLIENT_ID`가 비어 있으면 지도 없이 텍스트 검색만 동작하도록 자동으로
  안내 문구를 보여준다.

## `POST /api/search` (페이지가 내부적으로 쓰는 API)

REST API를 외부에 제공하는 게 목적이 아니라 검색 페이지의 백엔드 호출이지만,
`/docs`(Swagger UI)에서 스키마를 확인할 수 있다.

요청 본문(`SearchRequest`): `query`(아파트명/도로명주소, 좌표와 양자택일) 또는
`lat`+`lon`, 그리고 `start_date`/`end_date`(YYYY-MM-DD), `radius_km`.

응답(`SearchResponse`): `center`(중심좌표+법정동명), `period`, `radius_km`,
`groups`(아파트별 카드 — `kapt_name`/`household_count`/`builder`/
`completion_date`/`parking`/`rows`), `warnings`.

## 로컬 개발

```bash
# uv 사용 시
uv sync
uv run uvicorn app.main:app --reload --port 8080

# 또는 pip
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080
```

`.env.example`을 `.env`로 복사해서 키를 채워 넣고 `http://127.0.0.1:8080/`을 연다.

## Docker 배포 (다른 서버로 이관)

```bash
# 이미지 빌드
docker build -t apt-summary-service:latest .

# 로컬 개발 (compose가 .env, data/ 볼륨을 함께 관리)
docker compose up --build

# 다른 서버에 직접 배포
docker run -d \
  --name apt-summary-service \
  -p 8080:8080 \
  --env-file .env \
  -v $(pwd)/data:/app/data \
  apt-summary-service:latest
```

`-v .../data:/app/data`를 반드시 볼륨 마운트해야 `/settings`에서 입력한 값이
컨테이너를 재생성해도 유지된다. CI에서는 `docker build` → 레지스트리 `push` →
대상 서버에서 `docker pull && docker run`(또는 `docker compose pull && up -d`)
흐름을 권장한다.

## 알려진 리스크 / 검증 필요 항목

이 스캐폴딩은 설계 검토 단계에서 확인된 지식을 바탕으로 작성한 **1차
구현**이다. 실제 발급받은 키로 아래 항목을 반드시 검증한 뒤 운영에 투입할 것.

| 항목 | 내용 | 위치 |
|---|---|---|
| **kapt API 엔드포인트 버전** | data.go.kr 공식 Swagger 콘솔은 로그인이 필요해 직접 열람하지 못했고, 공개 웹 검색으로 교차 확인한 결과 신뢰도가 둘로 갈린다. ① **기본정보**(`AptBasisInfoServiceV3/getAphusBassInfoV3`, 파라미터 `kaptCode`)는 서로 다른 두 출처가 동일하게 제시해 비교적 신뢰도가 높다. ② **단지목록**(`AptListService/getLegaldongAptList`)은 경로는 여러 출처가 일치했지만, 법정동코드를 넘기는 파라미터명이 출처마다 `loadCode`/`bjdCode`로 엇갈려 확정하지 못했다 — 그래서 `fetch_complex_list()`가 두 이름을 한 요청에 같이 보내는 방어 코드를 넣었다. 최종 확정은 data.go.kr 마이페이지 > 활용신청 상세보기(로그인 필요)에서 Swagger "Try it out"으로 실제 키로 한 번 호출해보는 게 가장 확실하다. 다르면 `.env`의 `KAPT_LIST_URL`/`KAPT_BASIS_URL`로 덮어쓸 것 | `app/clients/kapt.py` |
| **네이버 Reverse Geocoding 응답 스키마** | `results[].code.id`를 법정동코드로 파싱하도록 작성했지만 실제 응답으로 검증하지 못했다. 첫 실제 호출 결과를 로그로 확인할 것 | `app/clients/naver.py` |
| **아파트명 매칭 정확도** | 실거래 API "아파트명"과 kapt "kaptName" 표기 차이를 정규화+부분열매칭으로 처리하는데, 같은 브랜드 계열 단지가 여러 개인 지역(예: "OO자이 1차/2차")에서는 오탐 가능성이 있다. 정밀도가 중요해지면 `rapidfuzz` 등으로 교체 검토 | `app/services/matching.py` |
| **kapt 데이터의 좌표 유무** | 조사 시점엔 위경도 필드를 확인하지 못했다(주소만 있는 것으로 추정). 실제로 있다면 "반경 내 단지가 실거래에 의존해야만 잡힌다"는 한계를 없앨 수 있으니 최우선으로 확인해볼 가치가 있다 | `app/clients/kapt.py`, `app/services/search.py` |
| **공급면적 / 용적률 / 건폐율** | 설계 검토 결론대로 이번 범위에서 제공하지 않는다(K-apt 두 API엔 필드 자체가 없음, 건축HUB 건축물대장 API는 별도 활용신청+지번 매칭 필요) | 응답의 `warnings`에 항상 명시됨 |
| **의존성 버전 고정** | 개발 시점 `pip install`로 fastapi 0.141.1 / starlette 1.4.1 / jinja2 3.1.6 조합을 확인했고, 이 조합에서 `Jinja2Templates.TemplateResponse`는 `(request, name, context)` 순서를 요구한다(구버전 `(name, {"request":...})` 방식이 아님 — 실제로 이 버그를 잡아서 고쳤다). 의존성을 큰 폭으로 올릴 때는 페이지가 렌더링되는지부터 확인할 것 | `app/routers/search.py`, `app/routers/settings.py` |
| **경계 지역 반경 검색** | 반경이 인접 시군구까지 걸쳐도 지금은 중심좌표가 속한 시군구(`LAWD_CD`) 하나만 조회한다. 시군구 경계 근처를 클릭하면 실제로는 반경 안인데 다른 시군구라 빠지는 거래가 있을 수 있다 | `app/services/search.py:run_search` |
| **네이버 지도 JS SDK는 도메인 화이트리스트가 별도로 필요** | 서버 쪽 지오코딩/역지오코딩은 도메인 제한이 없어 `NAVER_CLIENT_ID`를 그대로 재사용해도 잘 되지만, 브라우저에서 지도를 그리는 Web Dynamic Map은 NCP 콘솔의 **"Web 서비스 URL"에 요청 도메인이 등록되어 있어야** 한다. 안 되어 있으면 지도 자리에 `Authentication Failed`(에러코드 200) 메시지가 뜬다. 로컬 개발 시 `http://127.0.0.1:8080`/`http://localhost:8080`을, 배포 서버마다 그 서버의 실제 도메인/IP를 **NCP 콘솔 > AI·Application Service > Maps > 해당 Application > Web 서비스 URL**에 추가해야 한다 — 서버를 옮길 때마다 매번 잊기 쉬운 항목이라 명시해둔다 | `templates/index.html`(지도 로드), NCP 콘솔(코드 밖 설정) |
