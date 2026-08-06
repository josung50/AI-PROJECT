# apt-summary-service

아파트명 또는 도로명주소, 혹은 좌표+반경을 입력받아 **국토교통부 실거래가**와
**공동주택(단지) 기본정보**를 요약·합산해서 JSON으로 돌려주는 독립 REST 서비스.

챗봇/LLM tool-calling이나 MCP 프로토콜을 전혀 쓰지 않는다 — 순수하게 공공 API를
직접 호출하고 pandas 없이 파이썬 표준 집계로 요약한다. Docker 이미지 하나로 어느
서버에든 즉시 배포해서 재사용하는 것을 목표로 만들어졌다.

## 이 저장소와 OGD_Integrated View의 관계

**완전히 독립된 별도 프로젝트다.** 코드/모듈을 공유하지 않는다. `OGD_Integrated
View` 대시보드의 새 탭은 이 서비스가 뜬 URL에 HTTP로 `GET /summary`,
`GET /summary/radius`를 호출해서 결과를 표로 렌더링만 한다 — 그 반대(이 서비스가
대시보드 코드를 참조하는 것)는 없다. 이 서비스가 죽어도 대시보드 나머지 기능에는
영향이 없어야 한다는 게 이 경계를 나눈 이유다.

`app/clients/molit.py`의 MOLIT XML API 호출 방식은 `OGD_Integrated
View/vendor/A2A-MCP-RealEstate`에서 이미 운영 검증된 방식을 참고해서 새로
작성했다(코드 재사용이 아니라 검증된 지식만 참고) — XML 태그 파싱, 도로명 조립
로직 등.

## 아키텍처

```
                 ┌───────────────────────────────────┐
클라이언트 ──────▶│  FastAPI (app/main.py)              │
(대시보드 탭 등)   │   ├─ GET  /summary        (흐름 A)   │
                 │   ├─ GET  /summary/radius  (흐름 B)   │
                 │   ├─ GET  /health                    │
                 │   └─ GET/POST /settings  (HTML 폼)    │
                 └───────────────┬───────────────────────┘
                                 │
                 ┌───────────────┴───────────────────────┐
                 │  services/  (오케스트레이션)             │
                 │   ├─ text_lookup.py    (흐름 A)         │
                 │   ├─ radius_lookup.py  (흐름 B)         │
                 │   └─ matching.py       (아파트명 매칭)   │
                 └───────────────┬───────────────────────┘
                                 │
                 ┌───────────────┴───────────────────────┐
                 │  clients/  (외부 API 래퍼, httpx)        │
                 │   ├─ kakao.py  장소명→도로명주소          │
                 │   ├─ naver.py  지오코딩 / 역지오코딩       │
                 │   ├─ molit.py  실거래가 XML API           │
                 │   └─ kapt.py   단지목록 / 기본정보 API    │
                 └─────────────────────────────────────────┘
```

### 흐름 A — `GET /summary?query=`(아파트명 또는 도로명주소)

1. **카카오** 키워드검색으로 입력을 도로명주소로 정규화한다. 네이버 지오코더는
   도로명/지번 주소 문자열만 인식하고 장소명(단지명) 검색을 지원하지 않기 때문에
   이 단계가 필수다.
2. **네이버** Geocoding으로 그 도로명주소를 좌표로 변환한다.
3. **네이버** Reverse Geocoding(`orders=legalcode`)으로 좌표에서 10자리
   법정동코드를 얻는다. 앞 5자리가 MOLIT/kapt API에서 쓰는 시군구코드(`LAWD_CD`)다.
4. **MOLIT** 실거래가 API로 그 시군구의 최근 N개월 거래를 월별로 동시 조회한 뒤,
   입력 도로명주소의 마지막 두 토큰(도로명+번지)이 포함된 거래만 필터링한다 — 이
   API 자체엔 주소 필터 파라미터가 없어서 반드시 클라이언트 사이드로 걸러야 한다.
5. **kapt** 단지목록 API로 그 법정동의 단지 목록을 받아, 실거래 데이터의
   아파트명(또는 입력값)과 이름 매칭(`services/matching.py`)해서 `kaptCode`를
   특정하고, kapt 기본정보 API로 세대수·시공사·준공일자·주차대수를 가져온다.
6. 실거래 요약(건수/평균가/평당가/최근 10건)과 건축물정보를 하나의 JSON으로
   합쳐서 반환한다. 각 단계 실패는 전체 실패로 처리하지 않고 `warnings`에
   담아서 부분 성공을 최대한 반환한다.

### 흐름 B — `GET /summary/radius?lat=&lon=&radius_km=`

1. **네이버** Reverse Geocoding으로 좌표 → 법정동코드.
2. 그 시군구의 실거래 원자료를 월별로 가져온다.
3. **구조적 제약**: 실거래/kapt 데이터 모두 좌표가 없다. 그래서 "반경 내 단지가
   무엇인지"는 실거래 데이터에 의존해서 역으로 알아낼 수밖에 없다 — 같은
   도로명(=같은 건물)의 중복 거래는 묶어서 도로명 단위로만 지오코딩(호출량 절약,
   `MAX_GEOCODE_CALLS` 상한 준수)하고, 그 좌표와 중심점 사이 haversine 거리가
   반경 이내인 거래만 채택한다.
4. 반경 안으로 확인된 거래들을 정규화된 아파트명으로 그룹핑하고, 그룹별로 kapt
   단지목록에서 이름 매칭해 기본정보를 붙인다.
5. 세대수 합계, 시공사 분포, 실거래 평균 평당가 등을 집계해서 반환한다.

   ⚠️ **한계**: 최근 실거래가 없는 단지는 좌표를 추정할 방법이 없어 반경 안에
   있어도 결과에서 누락된다. kapt API 응답에 실제로 좌표 필드가 있는지 재확인되면
   (README 하단 "알려진 리스크" 참고) 이 한계는 해소할 수 있다.

## 디렉터리 구조

```
app/
├── main.py                 FastAPI 앱 생성, 라우터 등록
├── config.py                설정값 조회 (.env + data/settings.json 오버레이)
├── settings_store.py        data/settings.json read/write, 마스킹
├── routers/
│   ├── summary.py           GET /summary, GET /summary/radius, 업스트림 에러 처리
│   └── settings.py          GET/POST /settings (Basic Auth + HTML 폼)
├── clients/                 외부 API를 httpx로 직접 호출하는 얇은 래퍼들
│   ├── kakao.py
│   ├── naver.py
│   ├── molit.py
│   └── kapt.py
├── services/                오케스트레이션 + 도메인 로직
│   ├── text_lookup.py
│   ├── radius_lookup.py
│   └── matching.py
└── models/
    └── schemas.py            Pydantic 요청/응답 모델
templates/
└── settings.html             /settings 화면 (Jinja2, 순수 HTML, 외부 CSS/JS 없음)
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

`/settings`는 Basic Auth(`SETTINGS_BASIC_AUTH_USER`/`SETTINGS_BASIC_AUTH_PASSWORD`)로
보호된다. **배포 전 반드시 기본 비밀번호(`change-me`)를 교체할 것** — API 키를
입력하는 화면이라 인증 없이 열려 있으면 그 자체로 키 유출 경로가 된다. 화면에
표시되는 현재 값은 마스킹 처리(`settings_store.mask`)되며, 빈 칸으로 제출한
필드는 기존 값을 유지한다(부분 갱신).

## API 엔드포인트

### `GET /summary`

| 파라미터 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `query` | string | 예 | 아파트명 또는 도로명주소 |
| `months` | int | 아니오 (기본 12) | 오늘 기준 역산 조회 개월수 |

응답 스키마는 `app/models/schemas.py:SummaryResponse` 참고. 핵심 필드:
`resolved_address`, `matched_complex`(세대수/시공사/준공일자/주차대수),
`transactions`(건수/평균가/평당가/최근 10건), `warnings`.

### `GET /summary/radius`

| 파라미터 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `lat`, `lon` | float | 예 | 중심 좌표 |
| `radius_km` | float | 아니오 (기본 `DEFAULT_RADIUS_KM`) | 검색 반경 |
| `months` | int | 아니오 (기본 12) | 실거래 조회 개월수 |

응답 스키마는 `RadiusSummaryResponse` 참고. `complexes`(반경 내 단지별 요약),
`aggregate`(세대수 합계/시공사 분포/평균 평당가), `limitations` 포함.

두 엔드포인트 모두 실행 중 API 문서는 `/docs`(Swagger UI)에서 확인 가능하다.

## 로컬 개발

```bash
# uv 사용 시
uv sync
uv run uvicorn app.main:app --reload --port 8080

# 또는 pip
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080
```

`.env.example`을 `.env`로 복사해서 키를 채워 넣는다.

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
| **kapt API 엔드포인트 버전** | data.go.kr 공식 Swagger 콘솔은 로그인이 필요해 직접 열람하지 못했고, 공개 웹 검색으로 교차 확인한 결과 신뢰도가 둘로 갈린다. ① **기본정보**(`AptBasisInfoServiceV3/getAphusBassInfoV3`, 파라미터 `kaptCode`)는 서로 다른 두 출처가 동일하게 제시해 비교적 신뢰도가 높다. ② **단지목록**(`AptListService/getLegaldongAptList`)은 경로는 여러 출처가 일치했지만, 법정동코드를 넘기는 파라미터명이 출처마다 `loadCode`/`bjdCode`로 엇갈려 확정하지 못했다 — 그래서 `fetch_complex_list()`가 두 이름을 한 요청에 같이 보내는 방어 코드를 넣었다(정부 API는 대개 모르는 파라미터를 무시). 최종 확정은 data.go.kr 마이페이지 > 활용신청 상세보기(로그인 필요)에서 Swagger "Try it out"으로 실제 키로 한 번 호출해보는 게 가장 확실하다. 다르면 `.env`의 `KAPT_LIST_URL`/`KAPT_BASIS_URL`로 덮어쓸 것 | `app/clients/kapt.py` |
| **네이버 Reverse Geocoding 응답 스키마** | `results[].code.id`를 법정동코드로 파싱하도록 작성했지만 실제 응답으로 검증하지 못했다. 첫 실제 호출 결과를 로그로 확인할 것 | `app/clients/naver.py` |
| **아파트명 매칭 정확도** | 실거래 API "아파트명"과 kapt "kaptName" 표기 차이를 정규화+부분열매칭으로 처리하는데, 같은 브랜드 계열 단지가 여러 개인 지역(예: "OO자이 1차/2차")에서는 오탐 가능성이 있다. 정밀도가 중요해지면 `rapidfuzz` 등으로 교체 검토 | `app/services/matching.py` |
| **kapt 데이터의 좌표 유무** | 조사 시점엔 위경도 필드를 확인하지 못했다(주소만 있는 것으로 추정). 실제로 있다면 흐름 B의 "실거래에 의존한 반경 판정" 한계를 없앨 수 있으니 최우선으로 확인해볼 가치가 있다 | `app/clients/kapt.py`, `app/services/radius_lookup.py` |
| **공급면적 / 용적률 / 건폐율** | 설계 검토 결론대로 이번 범위에서 제공하지 않는다(K-apt 두 API엔 필드 자체가 없음, 건축HUB 건축물대장 API는 별도 활용신청+지번 매칭 필요) | 응답의 `warnings`/`limitations`에 항상 명시됨 |
| **의존성 버전 고정** | 개발 시점 `pip install`로 fastapi 0.141.1 / starlette 1.4.1 / jinja2 3.1.6 조합을 확인했고, 이 조합에서 `Jinja2Templates.TemplateResponse`는 `(request, name, context)` 순서를 요구한다(구버전 `(name, {"request":...})` 방식이 아님 — 실제로 이 버그를 잡아서 고쳤다). 의존성을 큰 폭으로 올릴 때는 `/settings` 화면이 렌더링되는지부터 확인할 것 | `app/routers/settings.py` |

## 대시보드 쪽 연동 예시 (참고용, 이 저장소 밖의 코드)

```python
import requests

resp = requests.get(f"{APT_SUMMARY_SERVICE_URL}/summary", params={"query": "은마아파트"})
data = resp.json()
```

`APT_SUMMARY_SERVICE_URL`은 대시보드 쪽 `.env`에 등록해서 쓴다 (이 저장소가
아니라 `OGD_Integrated View` 쪽 설정).
