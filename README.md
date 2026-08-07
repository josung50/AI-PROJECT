# apt-summary-service

아파트명/도로명주소를 입력하거나 지도를 클릭해서 좌표를 찍고, 조회기간(시작일~종료일)과
반경을 설정하면 **국토교통부 실거래가**(아파트, 선택적으로 오피스텔·단독/다가구·전월세도)와
**공동주택(단지) 기본정보**를 단지별·전용면적별·매매/전월세 탭으로 정리해서 보여주는
독립 웹 애플리케이션.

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
                 │   ├─ kakao.py  장소명→도로명주소,        │
                 │   │            도로명주소→지번(PNU)       │
                 │   ├─ naver.py  지오코딩 / 역지오코딩       │
                 │   ├─ molit.py  실거래가 XML API(아파트/오피스텔/ │
                 │   │            단독·다가구)              │
                 │   ├─ kapt.py   단지목록/기본정보/상세정보  │
                 │   └─ building_ledger.py 건폐율·용적률     │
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
3. 조회기간(시작일~종료일)이 걸치는 모든 월(`YYYYMM`)에 대해 **MOLIT** 아파트
   실거래가 XML API를 동시에 호출해 그 시군구의 거래 전체를 가져온 뒤, 요청한
   날짜 범위 안의 거래만 남긴다. 이 API 자체엔 주소/기간 필터 파라미터가 없어서
   (월 단위 스냅샷만 제공) 반드시 클라이언트 사이드로 걸러야 한다. `include_officetel`
   이 켜져 있으면 같은 방식으로 **오피스텔** 실거래가 API도 같이 호출한다 - 이
   API는 아파트 API와 달리 도로명주소 필드가 없고 지번(`jibun`)만 있어서,
   `시군구+법정동+지번` 문자열을 만들어 "도로명주소" 자리에 그대로 채워 넣는다
   (`app/clients/molit.py:_parse_offi_item`) - 이후 파이프라인이 출처를 몰라도
   되게 필드명을 통일한 것.
4. **반경 필터링** — 실거래/kapt 데이터 모두 좌표가 없다는 게 이 서비스 전체에서
   가장 중요한 제약이다. 그래서 "반경 내 거래"는 각 거래의 도로명(또는 오피스텔의
   지번주소)을 지오코딩해서 좌표를 얻고 haversine 거리로 판정한다. 같은 주소
   (=같은 건물)의 중복 거래는 묶어서 한 번만 지오코딩(`MAX_GEOCODE_CALLS` 상한
   준수, 호출량 절약)하는데, **이 상한은 아파트/오피스텔 유형별로 따로 적용한다**
   — 합쳐서 하나의 상한을 쓰면 항상 먼저 오는 아파트가 상한을 다 써버려서 오피스텔이
   지오코딩 기회 자체를 못 받는 버그가 실제로 있었다(거래량 많은 지역에서 오피스텔
   포함 검색 시 오피스텔이 결과에 통째로 0건으로 나왔다).
   ⚠️ 최근 거래가 없는 단지는 좌표를 추정할 방법이 없어 반경 안에 있어도 결과에서
   누락될 수 있다 (아래 "알려진 리스크" 참고).
5. 반경 안으로 확인된 거래 중 **아파트만** **kapt** 단지목록에서 정규화된 아파트명으로 매칭해
   `kaptCode`를 특정하고, kapt 기본정보+상세정보 API 조합(아래 참고)으로 세대수·
   시공사·준공일자·주차대수를 붙인다. **이름 매칭이 실패한 그룹만** 도로명주소
   기반 폴백을 한 번 더 시도한다 — 단지가 개명되면(예: "김포풍무푸르지오" →
   "풍무푸르지오센트레빌") MOLIT과 kapt 이름이 공통 부분열조차 없을 수 있는데,
   도로명주소는 개명과 무관하므로 남은 kapt 후보들의 주소(`doroJuso`)를 가져와
   대조한다(`app/services/search.py:_match_remaining_by_address`). **오피스텔
   그룹은 이 매칭 자체를 아예 시도하지 않는다** — kapt는 공동주택관리법 적용
   대상(아파트 등)만 등록하는 시스템이라 오피스텔은 애초에 목록에 없다.
6. 그룹별 대표 도로명주소를 **카카오 주소검색**(키워드검색과 다른 엔드포인트)으로
   지번(PNU: 법정동코드+대지구분+번+지)으로 변환하고, **건축HUB** 총괄표제부(없으면
   표제부로 폴백) API로 건폐율·용적률·준공일자(`useAprDay`)·호수(`hoCnt`)·주차대수
   (자주식+기계식, 옥내+옥외 합산)를 붙인다. 이름 매칭에 의존하지 않고 주소 기반이라,
   kapt 매칭에 실패한 단지(오피스텔 포함)도 대부분 채워진다 — 다만 **세대수/준공일자/
   주차대수는 kapt 값이 이미 있으면 덮어쓰지 않는다**(단지 전체 기준인 kapt 쪽이
   건물 1개 기준인 건축HUB 표제부보다 정확하다). 시공사만은 건축HUB에 필드 자체가
   없어 kapt 매칭에 실패하면 끝까지 안 나온다.
6-1. **실거래가 0건이어도 kapt에 등록되어 있고 반경 안이면 건축물정보만으로
   포함한다**(`_find_kapt_only_groups`). 실제로 겪은 사례: 준공 후 전매제한
   기간이라 매매 실거래가 아예 없는 신축 단지가 검색 결과에서 통째로 빠지고
   있었다 - 그때까지 후보를 전부 "실거래가 있는 건"에서만 뽑고 있었기 때문이다.
   이제는 아직 어느 그룹에도 안 쓰인 kapt 후보 전체(법정동 단위, `MAX_GEOCODE_CALLS`
   상한)를 대상으로 주소를 지오코딩해서 반경 안이면 `rows: []`인 그룹으로 넣고,
   6번과 동일한 건축HUB 조회도 그대로 태운다. 화면에는 "이 조회기간 동안
   실거래가 없습니다" 안내가 뜬다.
7. 아파트(단지)별로 그룹핑하고, 그룹 안에서는 전용면적 → 거래일자 순으로 정렬해서
   반환한다. 각 단계 실패는 전체 실패로 처리하지 않고 `warnings`에 담아 부분
   성공을 최대한 반환한다.

**`include_rent`가 켜지면 매매와 완전히 같은 파이프라인에 전월세도 같이 흘려보낸다**
— 아파트/오피스텔 전월세는 매매와 마찬가지로 도로명(또는 오피스텔 지번)주소가
있어서 `_filter_by_radius`를 그대로 같이 태운다(같은 건물이면 매매/전월세가
지오코딩 캐시도 같이 쓴다). `_group_with_kapt_info`가 `trade["deal_type"]`을
보고 매매는 `rows`에, 전월세는 `rent_rows`에 나눠 담는다 - 건물명이 같으면
매매/전월세가 같은 그룹으로 합쳐진다. 단독/다가구 전월세는 매매와 마찬가지로
법정동 단위로만(`_fetch_house_groups`) 포함된다.

**단독/다가구는 위 1~7과 완전히 다른 경로를 탄다** (`_fetch_house_groups`,
`include_house`가 켜졌을 때만). 이 API는 지번을 `"6**"`처럼 마스킹해서 줘서
정밀 지오코딩이 원리적으로 불가능하다 - 그래서 반경 필터링을 포기하고 **검색
중심과 같은 법정동(umdNm 완전일치)인 거래만** 포함한다. 건물명 필드 자체가
없어(단독주택이니 당연) 단지별 그룹핑도 불가능하므로, houseType(단독/다가구)별로
"그 법정동 전체" 그룹을 하나씩만 만든다. 개별 거리 대신 법정동 전체를 한 번만
지오코딩한 근사 거리를 모든 행에 공통으로 붙인다. kapt 매칭·건축HUB 조회는
아예 시도하지 않는다(정확한 지번이 없어서 시도해봤자 실패).

**kapt 쪽은 API 하나로 안 끝난다** — 기본정보(`getAphusBassInfoV4`)에 세대수/
시공사/준공일자는 있지만 주차대수 필드가 없고, 별도 상세정보(`getAphusDtlInfoV4`,
같은 서비스의 다른 오퍼레이션)에만 주차대수(`kaptdPcnt`/`kaptdPcntu`)가 있다 -
`kapt.fetch_complex_basis()`가 내부적으로 두 API를 호출해서 합친다.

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
│   ├── kakao.py              장소명→도로명주소, 도로명주소→지번(PNU)
│   ├── naver.py
│   ├── molit.py
│   ├── kapt.py                단지목록/기본정보/상세정보(주차대수)
│   └── building_ledger.py    건축HUB 총괄표제부/표제부 (건폐율·용적률)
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

필요한 키 6개: `KAKAO_API_KEY`, `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`,
`MOLIT_API_KEY`, `KAPT_API_KEY`, `BUILDING_LEDGER_API_KEY`. `.env.example` 참고.
뒤 세 개는 data.go.kr 계정당 하나의 "일반 인증키"가 공통으로 쓰이는 경우가
많아 보통 같은 값이면 된다 (실제로 검증됨).

`/settings`는 인증 없이 열려 있다(사용자 요청으로 Basic Auth를 뺐다). 화면에
표시되는 현재 값은 마스킹 처리(`settings_store.mask`)되며, 빈 칸으로 제출한
필드는 기존 값을 유지한다(부분 갱신). API 키를 입력하는 화면이 인증 없이
열려 있다는 뜻이므로, 신뢰할 수 없는 네트워크에 그대로 노출하지 말고 내부망
또는 리버스 프록시 단의 접근 제어와 함께 배포할 것.

**`NAVER_CLIENT_ID`는 두 곳에서 다르게 쓰인다**: 서버 쪽 지오코딩 호출의
`X-NCP-APIGW-API-KEY-ID` 헤더로도 쓰이고, 검색 페이지(`GET /`)가 네이버 지도
JS SDK를 로드할 때 `ncpKeyId` 쿼리파라미터로 **브라우저에 그대로 노출**된다
(예전 파라미터명 `ncpClientId`로 쓰면 같은 키로도 `Authentication Failed`가
난다 — 실제로 겪고 고침, 아래 "알려진 리스크" 참고). NCP Maps Application은
이 Client ID를 도메인 제한("Web 서비스 URL")으로 보호하는 구조라 노출 자체는
정상이다 — 하지만 `NAVER_CLIENT_SECRET`은 서버 쪽 호출에만 쓰이고 절대
템플릿에 노출하면 안 된다 (`app/routers/search.py`의 `index()` 참고).

## 검색 페이지 (`GET /`)

- 텍스트 입력(아파트명/도로명주소) 또는 지도 클릭 — 텍스트를 입력하면 지도 선택이
  풀리고, 지도를 클릭하면 텍스트 입력이 비워진다(상호 배타적).
- 조회 시작일/종료일(날짜 선택기, 기본값은 오늘 기준 최근 1년), 반경(km, 기본값은
  `DEFAULT_RADIUS_KM`), "오피스텔 포함"/"단독·다가구 포함"/"전월세 포함" 체크박스
  (셋 다 기본 꺼짐 — 켜면 해당 API를 추가로 호출해서 조회가 느려진다. 단독/다가구는
  반경이 아니라 검색 중심과 같은 법정동 전체를 포함한다는 안내 문구가 체크박스 밑에
  있음. "전월세 포함"은 이미 체크한 매물 유형의 전월세를 추가로 조회한다).
- "조회" 클릭 시 `POST /api/search`를 호출해 결과를 같은 페이지에 표로 렌더링.
  결과는 단지(건물)별 카드로 나뉘고(기본은 접힌 상태, 클릭하면 펼쳐짐 — "전체
  펼치기/접기" 버튼도 있음), 카드 이름 앞에 "아파트"/"오피스텔"/"단독"/"다가구" 배지,
  헤더에 세대수(오피스텔은 "호수"로 표시)/준공일자/주차대수(kapt 매칭 성공 시
  kapt 값, 실패해도 건축HUB 표제부 값으로 대부분 채워짐)/시공사(kapt 전용, 매칭
  안 되면 계속 빔)와 건폐율/용적률(주소 기반이라 매칭률이 더 높음). 매매·전월세가
  둘 다 있으면 카드 본문이 "매매 (N)"/"전월세 (M)" 탭으로 나뉘고, 하나만 있으면
  탭 없이 그 표만 보여준다. 매매 표는 전용면적(단독/다가구는 연면적)·거래일자·
  거래금액·층·중심에서 거리, 전월세 표는 같은 열에 거래금액 대신 보증금/월세.
- 조회 결과가 오면 지도가 응답의 `center`로 이동하고 그 자리에 마커를 찍은 뒤,
  실제 조회에 쓰인 반경(km)을 원(`naver.maps.Circle`)으로 그려서 어디를 어느
  범위로 조회했는지 시각적으로 보여준다(`showSearchResultOnMap`). 지도를 클릭해서
  좌표를 고른 경우 그 마커가 그대로 결과 마커로 재사용된다.
- `NAVER_CLIENT_ID`가 비어 있으면 지도 없이 텍스트 검색만 동작하도록 자동으로
  안내 문구를 보여준다.

## `POST /api/search` (페이지가 내부적으로 쓰는 API)

REST API를 외부에 제공하는 게 목적이 아니라 검색 페이지의 백엔드 호출이지만,
`/docs`(Swagger UI)에서 스키마를 확인할 수 있다.

요청 본문(`SearchRequest`): `query`(아파트명/도로명주소, 좌표와 양자택일) 또는
`lat`+`lon`, 그리고 `start_date`/`end_date`(YYYY-MM-DD), `radius_km`,
`include_officetel`(기본 `false`), `include_house`(단독/다가구, 기본 `false`),
`include_rent`(전월세, 기본 `false` - 이미 켠 매물 유형의 전월세를 추가로 조회).

응답(`SearchResponse`): `center`(중심좌표+법정동명), `period`, `radius_km`,
`groups`(단지별 카드 — `kapt_name`/`property_type`("아파트"/"오피스텔"/"단독"/"다가구")/
`household_count`/`builder`/
`completion_date`/`parking`/`coverage_ratio`(건폐율%)/`floor_area_ratio`(용적률%)/
`site_area_m2`/`rows`(매매)/`rent_rows`(전월세 - `deposit_10k_won`/
`monthly_rent_10k_won`)), `warnings`. `rows`와 `rent_rows`가 둘 다 빈 배열이면
해당 기간 실거래가 0건이었는데 kapt 반경 안이라 건축물정보만으로 포함된 단지라는
뜻이다.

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

| 항목 | 내용 | 위치 |
|---|---|---|
| ~~kapt/건축HUB API 엔드포인트~~ (해결됨) | data.go.kr 공식 Swagger 콘솔은 로그인이 필요해 직접 열람은 못 했지만, 각 데이터셋 상세페이지(`www.data.go.kr/data/{id}/openapi.do`)의 raw HTML에 서버 렌더링된 Swagger 스펙 JSON이 그대로 박혀 있다는 걸 발견해서 거기서 정확한 서비스명/오퍼레이션명을 뽑아내고, 실제 발급받은 키로 호출해서 진짜 데이터로 검증했다. 확정된 값: 단지목록 `AptListService3/getLegaldongAptList3`(파라미터는 `bjdCode`, `loadCode` 아님), 기본정보 `AptBasisInfoServiceV4/getAphusBassInfoV4`(세대수/시공사/준공일자, 주차대수는 없음), 상세정보 `AptBasisInfoServiceV4/getAphusDtlInfoV4`(주차대수만 여기 있음 — API 하나로는 안 되고 두 번 호출해야 함), 건축HUB `BldRgstHubService/getBrRecapTitleInfo`(총괄표제부, 없으면 `getBrTitleInfo` 표제부로 폴백) | `app/clients/kapt.py`, `app/clients/building_ledger.py` |
| **네이버 Reverse Geocoding 응답 스키마** | `results[].code.id`를 법정동코드로 파싱하도록 짠 코드가 실제 검색(예: "은마아파트"→"서울특별시 강남구 대치동", "역삼우정에쉐르2"→"서울특별시 강남구 역삼동")에서 매번 정확히 맞았다 — 간접적으로 검증됨. 다만 전국 모든 지역/예외 케이스(도서산간 등)까지 확인한 건 아니다 | `app/clients/naver.py` |
| ~~`find_best_match`가 실제로 호출된 적이 없던 버그~~ (해결됨) | `matching.py`에 부분열매칭 폴백까지 갖춘 `find_best_match()`를 만들어놓고, 정작 `search.py:_group_with_kapt_info`는 그걸 안 쓰고 완전일치(`==`)만 보는 자체 코드를 쓰고 있었다 — 그래서 "풍무센트럴푸르지오"처럼 MOLIT/kapt 표기가 글자 하나 안 틀리고 완전히 같아야만 매칭됐다. 풍무동 실검색으로 이 버그를 발견해서 `find_best_match()` 호출로 교체했다(세대수 None → 2467로 즉시 확인) | `app/services/search.py:_group_with_kapt_info` |
| **아파트명 매칭 정확도** (이름 정규화 + 주소 폴백 이후에도 남는 한계) | 이름 쪽은 두 가지를 처리한다: ① 괄호 안에 시공사 브랜드를 병기하는 관행(`양도마을(서해그랑블)`) — 괄호 문자만 벗기고 내용은 남긴다(내용까지 지우면 `고창마을(반도유보라)`/`고창마을(신영지웰)`처럼 괄호 안 내용으로만 구분되는 서로 다른 단지가 하나로 뭉쳐버려서 안 됨). ② kapt가 법정동 이름을 접두어로 붙이는 관행(`풍무양도마을서해`) — 현재 검색 중인 법정동명에서 뽑은 접두어를 kapt 후보 쪽에서만 뗀다. 그래도 `장릉마을(삼성쉐르빌)`처럼 kapt 정식명이 아예 다른 단어("…아파트입주자대표회의")를 쓰는 경우나 `김포풍무푸르지오`→`풍무푸르지오센트레빌`처럼 **개명**된 경우는 문자열 정리로 못 고친다 — 이런 경우는 도로명주소 기반 폴백(`_match_remaining_by_address`)이 대신 잡는다(실제로 "장릉마을(삼성쉐르빌)"은 이 폴백으로 해결됨). 그래도 남는 경우("풍년마을(대림)"/"풍년마을(현대)" 등)는 kapt에 아예 등록이 안 됐거나 주소 표기 자체가 겹치지 않는 진짜 한계다 — 정밀도가 더 필요해지면 `rapidfuzz` 등으로 교체 검토. **건폐율/용적률은 이름 매칭이 아니라 주소(PNU) 기반이라 이 문제의 영향을 받지 않는다** — 세대수/시공사/준공일자/주차대수만 이 리스크의 대상 | `app/services/matching.py`, `app/services/search.py:_match_remaining_by_address` |
| **kapt 데이터의 좌표 유무** | 여전히 미확인 — "반경 내 단지가 실거래에 의존해야만 잡힌다"는 한계는 남아있다 | `app/clients/kapt.py`, `app/services/search.py` |
| **공급면적** | 이번 범위에서 제공하지 않는다 (세 kapt API·건축HUB 어디에도 공급면적 필드 자체가 없음 — 용적률/건폐율과 달리 이건 API를 더 찾아봐도 없었다) | 응답의 `warnings`에 항상 명시됨 |
| **건축HUB 조회는 그룹마다 외부 호출 2단계(카카오 주소검색+건축HUB)가 추가로 붙는다** | 건폐율/용적률뿐 아니라 준공일자/호수/주차대수 폴백도 이 호출에서 같이 나온다 - 결과 단지 수만큼 호출이 늘어나므로 반경을 넓게 잡거나 거래가 많은 지역을 조회하면 그만큼 응답이 느려진다. 총괄표제부에 레코드가 없는 단지(단일 동 단지 등)는 표제부로 자동 폴백하는데 이것도 호출 1회가 더 든다 | `app/services/search.py:_attach_building_ledger_info` |
| **의존성 버전 고정** | 개발 시점 `pip install`로 fastapi 0.141.1 / starlette 1.4.1 / jinja2 3.1.6 조합을 확인했고, 이 조합에서 `Jinja2Templates.TemplateResponse`는 `(request, name, context)` 순서를 요구한다(구버전 `(name, {"request":...})` 방식이 아님 — 실제로 이 버그를 잡아서 고쳤다). 의존성을 큰 폭으로 올릴 때는 페이지가 렌더링되는지부터 확인할 것 | `app/routers/search.py`, `app/routers/settings.py` |
| **경계 지역 반경 검색** | 반경이 인접 시군구까지 걸쳐도 지금은 중심좌표가 속한 시군구(`LAWD_CD`) 하나만 조회한다. 시군구 경계 근처를 클릭하면 실제로는 반경 안인데 다른 시군구라 빠지는 거래가 있을 수 있다 | `app/services/search.py:run_search` |
| ~~네이버 지도 JS SDK 인증 실패~~ (해결됨) | Web Dynamic Map은 서버 지오코딩과 별개로 NCP 콘솔의 "Web 서비스 URL"에 요청 도메인이 등록되어 있어야 하는데, 도메인을 다 등록해도 계속 `Authentication Failed`(에러코드 200)가 났다. 원인은 도메인이 아니라 **스크립트 태그의 파라미터명**이었다 — SDK 내부 코드를 뜯어보니 예전 파라미터 `ncpClientId`는 지금 이 Application(신형 콘솔 체계)에서 막힌 인증 경로를 타고, 신형 파라미터 `ncpKeyId`로 바꾸니 바로 됐다. 다른 NCP Maps Application으로 옮길 때 이 증상이 재발하면 먼저 파라미터명부터 의심할 것 | `templates/index.html` |
| ~~오피스텔 포함 검색 시 오피스텔이 0건으로 나오던 버그~~ (해결됨) | `MAX_GEOCODE_CALLS` 상한을 아파트+오피스텔 합친 목록 전체에 하나로 적용했더니, 항상 먼저 처리되는 아파트가 상한(기본 40)을 다 써버려서 오피스텔은 지오코딩 자체를 못 받았다 — 거래량 많은 지역(강남구 등)에서 100% 재현됐다. 매물 유형별로 상한을 따로 적용하도록 고쳤다(`_filter_by_radius`). 앞으로 매물 유형을 더 추가하면(연립다세대 등) 이 함수의 `for property_type in (...)` 목록에도 추가해야 한다 | `app/services/search.py:_filter_by_radius` |
| **오피스텔 API는 도로명주소가 없다** | `RTMSDataSvcOffiTrade`는 아파트 API와 달리 `roadNm` 계열 필드가 아예 없고 `jibun`(지번)만 준다 - `"시군구 + 법정동 + 지번"` 문자열을 만들어 지오코딩용 주소로 쓴다. 네이버 지오코더가 지번주소도 인식해서 지금은 잘 되지만, 지번 형식이 특이한 경우(산 번지 등)는 실패할 수 있다 | `app/clients/molit.py:_parse_offi_item` |
| **단독/다가구는 지번이 마스킹되어 있어 반경 정밀도를 포기했다** | `RTMSDataSvcSHTrade`는 개인정보 보호 목적으로 지번을 `"6**"`처럼 뒷자리를 가려서 준다 - 그래서 아파트/오피스텔처럼 건물 단위로 정밀 지오코딩+반경 필터링을 할 수 없다. 대신 검색 중심이 속한 법정동과 완전히 같은 동(umdNm)인 거래만 포함하고, 개별 거리 대신 법정동 전체를 한 번 지오코딩한 근사 거리를 모든 행에 공통으로 붙인다 - 반경을 벗어난 동네가 포함되거나(동이 넓으면), 반대로 반경 안인데 동 경계 밖이라 빠지는 오차가 구조적으로 있다. 건물명 필드가 없어 kaptCode 매칭도, 건축HUB PNU 조회도 불가능해서 세대수/건폐율/용적률이 전혀 안 나온다 | `app/clients/molit.py:_parse_sh_item`, `app/services/search.py:_fetch_house_groups` |
| **실거래 0건 단지 포함(`_find_kapt_only_groups`)은 법정동 안 kapt 후보 수에 비례해 호출이 늘어난다** | 이미 거래로 매칭된 kaptCode를 뺀 "남은 후보 전체"를 대상으로 주소 조회+지오코딩을 하나씩 해야 반경 안인지 알 수 있다(`MAX_GEOCODE_CALLS` 상한 적용). kapt 단지목록이 큰 법정동(대규모 신도시 등)에서는 이 사이드 조회만으로 응답이 눈에 띄게 느려질 수 있다. household_count가 0으로 나오는 경우(예: `hoCnt`가 아직 등록 안 된 최신축)도 있다 - kapt/건축HUB 어느 쪽에서도 값을 못 얻은 게 아니라 원본 자체가 0인 경우다 | `app/services/search.py:_find_kapt_only_groups` |
| ~~아파트 전월세 API의 도로명주소가 항상 지오코딩 실패하던 버그~~ (해결됨) | 아파트 전월세(`RTMSDataSvcAptRent`)의 `roadnm` 필드는 매매 API의 `roadNm`과 이름만 비슷하고 의미가 다르다 - 매매는 도로명만("삼성로51길"), 전월세는 **번지까지 포함한 완전한 문자열**("삼성로51길 37")이다. 매매와 같은 방식으로 `roadnm` + `roadnmbonbun`을 이어붙였더니 "삼성로51길 37 37"처럼 번지가 중복되어 네이버 지오코더가 못 찾았고, 그 결과 전월세가 항상 0건으로만 나왔다. `_build_rent_road_address`로 매매용 함수와 분리해서 고쳤다 | `app/clients/molit.py` |
| ~~매매/전월세를 합치니 지오코딩 상한이 다시 매매 쪽으로 쏠리던 버그~~ (해결됨) | 위 버그를 고친 뒤에도, 한 법정동에 아파트 매매 주소가 100개+ 있으면 `MAX_GEOCODE_CALLS`(40) 전체를 매매가 다 써버려서 전월세 전용 주소는 여전히 지오코딩을 못 받았다 - 오피스텔/아파트 사이에서 이미 겪었던 것과 같은 유형의 문제가 매매/전월세 사이에서도 재발했다. `_filter_by_radius`의 상한 적용 단위를 `property_type`에서 `(property_type, deal_type)` 조합으로 세분화해서 고쳤다 | `app/services/search.py:_filter_by_radius` |
| ~~조회기간이 길면 검색한 주소 자신조차 상한 밖으로 밀리던 버그~~ (해결됨) | 위 두 버그를 다 고친 뒤에도, 조회기간을 넉넉히 잡으면(예: 19개월) 한 (매물유형, 매매/전월세) 버킷 안의 고유 도로명 수 자체가 40을 넘어서 - 이번엔 **검색한 바로 그 주소**가 상한 밖으로 밀렸다. 실제 사례: "경기 오산시 초평중앙로 140"(오산칸타빌더퍼스트)을 매매+전월세 포함으로 조회하면, 매매는 전매제한으로 0건인데 전월세는 실제 존재하는데도 0건으로 나왔다 - 오산시 아파트 전월세만 19개월 합쳐 고유 주소가 40개를 훌쩍 넘었기 때문. 검색어가 도로명주소/아파트명이면(좌표 클릭이 아니면) 그 주소를 `_road_priority`로 최우선 지오코딩 순번에 놓아서, 상한이 걸려도 검색 대상 자신은 반드시 포함되게 했다 - 같은 도로명(번지 제외)도 그 다음 우선순위. **좌표를 직접 클릭해서 검색한 경우는 우선시할 "타겟 주소"가 없어 이 보정이 적용되지 않는다** - 이 시나리오에서 여전히 넓은 기간+높은 상한 조합이면 일부 주소가 누락될 수 있다 | `app/services/search.py:_road_priority`, `_filter_by_radius` |
