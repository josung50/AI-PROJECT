import asyncio
from datetime import date
from math import atan2, cos, radians, sin, sqrt

import httpx

from app.clients import building_ledger, kakao, kapt, molit, naver
from app.config import get_radius_defaults
from app.services.matching import dong_prefix_from_legal_name, find_best_match, normalize_apt_name

_EARTH_RADIUS_KM = 6371.0
_SUPPLY_AREA_WARNING = "공급면적은 이 서비스에서 제공되지 않습니다 (설계 단계에서 확인된 한계)"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * atan2(sqrt(a), sqrt(1 - a))


def _months_between(start: date, end: date) -> list[str]:
    months = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        months.append(cursor.strftime("%Y%m"))
        cursor = date(cursor.year + 1, 1, 1) if cursor.month == 12 else date(cursor.year, cursor.month + 1, 1)
    return months


async def run_search(
    query: str | None,
    lat: float | None,
    lon: float | None,
    start_date: str,
    end_date: str,
    radius_km: float,
    include_officetel: bool = False,
    include_house: bool = False,
    include_rent: bool = False,
) -> dict:
    """검색 조건 3종(아파트명/도로명/좌표) 중 무엇으로 들어왔든 결국 "중심좌표 + 기간 +
    반경" 하나의 조건으로 합쳐서 처리한다 - 세 검색방식이 결과적으로 동일한 로직을
    타야 한다는 게 이 서비스 설계의 핵심 요구사항이다.

    반환값은 아파트(단지)별로 그룹핑하고, 그룹 안에서는 전용면적 -> 거래일자 순으로
    정렬한 거래 목록이다. 각 그룹에는 kapt 매칭이 되면 세대수/시공사/준공일자/
    주차대수를 같이 붙인다.
    """
    warnings: list[str] = []

    target_road_address: str | None = None

    async with httpx.AsyncClient() as client:
        if lat is None or lon is None:
            if not query or not query.strip():
                raise ValueError("아파트명/도로명주소 또는 좌표 중 하나는 필요합니다")
            road_address = await kakao.resolve_to_road_address(query, client)
            if not road_address:
                return _empty_result(None, start_date, end_date, radius_km, [f"'{query}'로 주소를 찾을 수 없습니다"])
            coords = await naver.geocode(road_address, client)
            if not coords:
                return _empty_result(None, start_date, end_date, radius_km, ["주소는 찾았지만 좌표 변환(지오코딩)에 실패했습니다"])
            lat, lon = coords
            target_road_address = road_address

        legal = await naver.reverse_geocode_legal_dong(lat, lon, client)
        if not legal or not legal.get("bjd_code"):
            center = {"lat": lat, "lon": lon, "legal_dong": None}
            return _empty_result(center, start_date, end_date, radius_km, ["좌표에서 법정동코드를 확인하지 못했습니다"])
        lawd_cd = legal["bjd_code"][:5]
        center = {"lat": lat, "lon": lon, "legal_dong": legal.get("legal_dong_name")}
        legal_dong_name = legal.get("legal_dong_name") or ""
        # "경기도 오산시 가수동"에서 마지막 토큰(동 이름)을 뗀 앞부분 - MOLIT 거래의
        # legal_dong 필드(umdNm, "가수동"처럼 동 이름만 줌)를 지오코딩용 주소로 다시
        # 조립할 때 시군구를 붙여 동명이인 지역과 헷갈리지 않게 한다.
        legal_dong_tokens = legal_dong_name.split()
        sigungu_prefix = " ".join(legal_dong_tokens[:-1]) if len(legal_dong_tokens) > 1 else None
        own_dong_name = legal_dong_tokens[-1] if legal_dong_tokens else None

        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if start > end:
            start, end = end, start

        deal_ymd_list = _months_between(start, end)
        fetchers = [molit.fetch_monthly_trades(lawd_cd, ymd, client) for ymd in deal_ymd_list]
        if include_officetel:
            fetchers += [molit.fetch_monthly_officetel_trades(lawd_cd, ymd, client) for ymd in deal_ymd_list]
        if include_rent:
            fetchers += [molit.fetch_monthly_apt_rent_trades(lawd_cd, ymd, client) for ymd in deal_ymd_list]
            if include_officetel:
                fetchers += [
                    molit.fetch_monthly_officetel_rent_trades(lawd_cd, ymd, client) for ymd in deal_ymd_list
                ]
        monthly_results = await asyncio.gather(*fetchers, return_exceptions=True)
        all_trades: list[dict] = []
        for result in monthly_results:
            if isinstance(result, list):
                all_trades.extend(result)
            elif isinstance(result, Exception):
                warnings.append(f"실거래 월별 조회 중 일부 실패: {result}")

        start_iso, end_iso = start.isoformat(), end.isoformat()
        in_range = [t for t in all_trades if t["deal_date"] and start_iso <= t["deal_date"] <= end_iso]

        # 매매 실거래(위 fetchers 첫 줄)는 체크박스와 무관하게 항상 가져오므로,
        # 여기 등장하는 법정동 이름들은 "전월세 미포함" 조회에서도 항상 얻을 수
        # 있다 - 이 좌표를 도로명주소 정렬 우선순위(`_filter_by_radius`)와 인접
        # 법정동의 kapt 후보 확장(`_nearby_dong_bjd_codes`) 둘 다에 재사용한다.
        all_legal_dongs = {t.get("legal_dong") for t in in_range if t.get("legal_dong")}
        dong_coords = await _geocode_legal_dongs(all_legal_dongs, sigungu_prefix, client)
        dong_distance_km = {dong: _haversine_km(lat, lon, c[0], c[1]) for dong, c in dong_coords.items()}

        nearby = await _filter_by_radius(
            in_range, lat, lon, radius_km, client, target_road_address, dong_distance_km
        )
        if not nearby:
            warnings.append("조건에 맞는 실거래가 없습니다")

        extra_bjd_codes = await _nearby_dong_bjd_codes(
            dong_coords, lat, lon, radius_km, own_dong_name, client
        )
        bjd_codes = [(legal["bjd_code"], 0.0), *extra_bjd_codes]

        dong_prefix = dong_prefix_from_legal_name(legal.get("legal_dong_name", ""))
        groups, complex_list, used_kapt_codes = await _group_with_kapt_info(
            nearby, bjd_codes, dong_prefix, client, warnings
        )
        groups += await _find_kapt_only_groups(complex_list, used_kapt_codes, lat, lon, radius_km, client, warnings)
        await _attach_building_ledger_info(groups, client, warnings)
        warnings.append(_SUPPLY_AREA_WARNING)

        if include_house:
            house_groups = await _fetch_house_groups(
                lawd_cd,
                deal_ymd_list,
                start_iso,
                end_iso,
                legal.get("legal_dong_name", ""),
                lat,
                lon,
                include_rent,
                client,
                warnings,
            )
            groups = groups + house_groups

        return {
            "center": center,
            "period": {"start": start_iso, "end": end_iso},
            "radius_km": radius_km,
            "groups": groups,
            "warnings": warnings,
        }


def _road_priority(
    road: str,
    target_road_address: str | None,
    dong_distance_km: float | None,
) -> tuple[int, float]:
    """검색 대상 자신의 주소를 최우선으로, 그다음은 그 도로명주소가 속한 법정동의
    중심좌표가 검색 중심에 가까운 순으로 지오코딩 상한 안에 먼저 넣는 우선순위.

    조회기간이 길거나 거래량이 많은 시군구에서는 (매물유형,매매/전월세) 버킷
    안에서도 고유 도로명이 상한(MAX_GEOCODE_CALLS)을 훌쩍 넘을 수 있다 - 실제로
    19개월치를 조회했더니 검색한 바로 그 주소(사용자가 입력한 도로명주소)조차
    상한 밖으로 밀려서 전월세가 0건으로 나온 사례가 있었다. 정확히 같은 주소를
    0순위, 같은 도로명(번지 제외 - 긴 대로엔 단지가 여러 개 있어 이 단계만으론
    특정 단지가 보장되지 않음)을 1순위로 앞세운다.

    이 두 규칙만으로는 "검색한 대상이 아닌 다른 근처 단지"는 여전히 상한 밖으로
    밀릴 수 있었다 - 실제로 "오산 SKVIEW 2차"를 검색하면 반경 1km 안인
    "오산칸타빌더퍼스트"(오산시 전체 아파트 전월세 고유 주소 145개 중 102번째)가
    상한(옛 기본값 40) 밖으로 밀려 지오코딩 자체를 못 받고 빠지는 게 실제로
    확인됐다. 처음엔 "검색 중심과 같은 법정동이면 우선"이라는 단순 이분 티어를
    추가했는데, 이건 칸타빌더퍼스트처럼 검색 중심과 **다른** 법정동(누읍동 vs
    가수동)인 실제로 가까운 사례를 못 잡았다. 그래서 이분법 대신 `_filter_by_radius`
    가 도로명주소보다 훨씬 적은 수의 법정동 중심좌표만 먼저 지오코딩해서 구한
    `dong_distance_km`(그 도로명주소가 속한 법정동의 중심좌표 - 검색 중심 거리)를
    연속값 정렬 기준으로 쓴다 - 나머지(2순위) 그룹 안에서 법정동이 가까울수록
    앞에 온다. **이건 배제가 아니라 정렬일 뿐이다** - 법정동 경계는 원이 아니라
    삐뚤빼뚤하므로 중심좌표 거리만으로 "반경 밖이니 제외"를 하면 실제로 가까운
    주소를 잘못 쳐낼 위험이 있다(정확히 이 사례가 그랬다). 정렬만 하고 상한
    안에서 실제 개별 도로명주소 지오코딩까지 마쳐야 진짜 반경 판정이 난다.
    """
    if target_road_address and road:
        if road in target_road_address:
            return (0, 0.0)
        road_name = road.split()[0]
        if road_name and road_name in target_road_address:
            return (1, 0.0)
    return (2, dong_distance_km if dong_distance_km is not None else float("inf"))


async def _geocode_legal_dongs(
    dong_names: set[str],
    sigungu_prefix: str | None,
    client: httpx.AsyncClient,
) -> dict[str, tuple[float, float]]:
    """법정동 이름별로 "시군구+법정동" 하나만 지오코딩해서 중심좌표를 구한다 -
    도로명주소 개수보다 법정동 개수가 훨씬 적어서(오산시 실측: 도로명주소 145개
    vs 법정동 20개) 도로명주소 하나하나를 지오코딩하는 것보다 훨씬 싸다. 이
    좌표는 두 곳에서 재사용된다: ① `_road_priority`의 정렬 우선순위(법정동
    중심좌표-검색중심 거리), ② `_nearby_dong_bjd_codes`가 반경 안 인접 법정동의
    법정동코드를 역으로 찾을 때.

    `sigungu_prefix`가 없으면(이론상 legal_dong_name이 비정상일 때만) 동 이름만으로
    지오코딩을 시도한다 - 동명이인 지역이 있으면 부정확할 수 있지만 정렬/후보
    확장용 근사치일 뿐이라 감수한다. 지오코딩에 실패한 법정동은 결과 dict에서
    빠진다.
    """
    if not dong_names:
        return {}
    semaphore = asyncio.Semaphore(10)

    async def _locate(dong: str) -> tuple[str, tuple[float, float] | None]:
        async with semaphore:
            query = f"{sigungu_prefix} {dong}".strip() if sigungu_prefix else dong
            coords = await naver.geocode(query, client)
            return dong, coords

    pairs = await asyncio.gather(*(_locate(dong) for dong in dong_names))
    return {dong: coords for dong, coords in pairs if coords}


# kapt(data.go.kr) API는 도로명주소 지오코딩(네이버)과는 별도로 자체 요청
# 상한(429)이 있다는 게 이 기능을 넣으면서 실제로 드러났다 - 인접 법정동을
# 몇 개나 추가로 훑을지, 그리고 그 법정동들에서 나온 kapt 후보를 몇 개나 더
# 조회할지를 낮게 잡아야 한다.
_MAX_NEARBY_DONGS = 6
# `_find_kapt_only_groups`/`_match_remaining_by_address`가 kapt 후보 하나당
# `fetch_address`를 하나씩 쓴다 - 인접 법정동까지 합친 뒤로는 이 후보 수가
# 도로명주소 지오코딩용 `MAX_GEOCODE_CALLS`보다 훨씬 커질 수 있어서 별도로
# 낮게 잡는다(같은 상한을 재사용했다가 kapt API 429를 실제로 겪었다).
_MAX_KAPT_CANDIDATE_LOOKUPS = 30


async def _nearby_dong_bjd_codes(
    dong_coords: dict[str, tuple[float, float]],
    lat: float,
    lon: float,
    radius_km: float,
    exclude_dong: str | None,
    client: httpx.AsyncClient,
) -> list[tuple[str, float]]:
    """검색 중심의 법정동 하나만으로는 못 잡는, 반경 안의 인접 법정동들의
    법정동코드(+그 법정동 중심좌표까지의 거리)를 구한다.

    kapt 단지목록 API(`fetch_complex_list`)는 법정동코드 단위로만 조회할 수 있어서,
    "실거래 0건이어도 kapt+반경 안이면 포함"(`_find_kapt_only_groups`)이 검색
    중심의 법정동 하나만 보면 다른 법정동에 등록된 단지는 반경 안이어도 애초에
    후보에도 못 오른다 - 실제 사례: "오산 SKVIEW 1차"를 전월세 미포함으로
    조회하면 매매가 0건(전매제한)인 "오산칸타빌더퍼스트"(누읍동, 검색 중심인
    가수동과는 다른 법정동)가 반경 1km 안인데도 통째로 안 보였다. 매매 실거래는
    체크박스와 무관하게 항상 가져오므로, 거기 등장하는 법정동 중심좌표
    (`_geocode_legal_dongs`)가 검색 반경 + 여유 마진 안이면 그 법정동의
    법정동코드도 같이 조회 대상에 넣는다.

    `_road_priority`처럼 "배제가 아니라 후보 확장"으로만 쓴다 - 여기서 넉넉히
    후보를 넓혀도, 실제 반경 판정은 각 단지 주소를 지오코딩하는
    `_find_kapt_only_groups`가 다시 하므로 마진이 넓다고 엉뚱한 단지가
    결과에 섞이지는 않는다. 다만 법정동코드를 알아내려면 그 중심좌표를 다시
    역지오코딩해야 하고, 뒤에서 그 법정동마다 kapt 단지목록을 또 조회해야
    하므로(호출부가 kapt 요청 상한을 겪었다), 대도시에서 무한정 늘어나지 않도록
    가까운 순 `_MAX_NEARBY_DONGS`개까지만 처리한다. 거리를 같이 반환하는 이유는
    `_find_kapt_only_groups`가 이 법정동에서 나온 kapt 후보들을 "가까운 법정동
    것부터" 정렬해서, 상한(`_MAX_KAPT_CANDIDATE_LOOKUPS`)에 걸려도 먼 법정동
    후보가 가까운 후보의 조회 기회를 뺏지 않게 하기 위해서다.
    """
    margin_km = radius_km + 2.0
    candidates = []
    for dong, coords in dong_coords.items():
        if dong == exclude_dong:
            continue
        distance_km = _haversine_km(lat, lon, coords[0], coords[1])
        if distance_km <= margin_km:
            candidates.append((distance_km, coords))
    candidates.sort(key=lambda c: c[0])
    candidates = candidates[:_MAX_NEARBY_DONGS]

    semaphore = asyncio.Semaphore(10)

    async def _lookup(distance_km: float, coords: tuple[float, float]) -> tuple[str, float] | None:
        async with semaphore:
            legal = await naver.reverse_geocode_legal_dong(coords[0], coords[1], client)
            code = legal.get("bjd_code") if legal else None
            return (code, distance_km) if code else None

    results = await asyncio.gather(*(_lookup(distance_km, coords) for distance_km, coords in candidates))
    return [pair for pair in results if pair]


async def _filter_by_radius(
    trades: list[dict],
    lat: float,
    lon: float,
    radius_km: float,
    client: httpx.AsyncClient,
    target_road_address: str | None = None,
    dong_distance_km: dict[str, float] | None = None,
) -> list[dict]:
    """같은 도로명(=같은 건물)의 중복 거래는 지오코딩을 한 번만 하도록 도로명 단위로
    묶고, 지오코딩 호출 상한(MAX_GEOCODE_CALLS) 안에서 처리한다.

    이 상한은 (매물 유형, 매매/전월세) 조합별로 따로 적용한다 - 합쳐서 하나의
    상한을 쓰면 먼저 처리되는 쪽(항상 아파트 매매가 먼저 온다)이 상한을 다
    써버려서 뒤에 오는 쪽이 지오코딩 기회 자체를 못 받는 문제가 실제로 두 번
    있었다: 처음엔 아파트/오피스텔 사이에서, 나중엔 같은 아파트라도 매매/전월세
    사이에서(전월세 거래량이 매매보다 훨씬 많은 지역에서 매매가 40개 상한을 다
    써버려 전월세가 0건으로 나왔었다). 같은 주소는 유형이 달라도 지오코딩을
    한 번만 하도록 `seen_roads`로 중복 호출은 막는다.

    `target_road_address`(아파트명/도로명주소로 검색했을 때만 있음)가 있으면
    `_road_priority`가 검색 대상 자신을 최우선으로 넣는다. 그 외 나머지는
    호출부(`run_search`)가 미리 구해서 넘겨준 `dong_distance_km`(법정동 중심좌표
    -검색중심 거리, `_geocode_legal_dongs`로 도로명주소보다 훨씬 적게 지오코딩)로
    가까운 법정동 순으로 정렬한다(배제가 아니라 정렬 - `_road_priority` docstring
    참고).
    """
    _, max_geocode = get_radius_defaults()
    dong_distance_km = dong_distance_km or {}

    road_legal_dong: dict[str, str] = {}
    for t in trades:
        if t["road_address"] and t["road_address"] not in road_legal_dong:
            road_legal_dong[t["road_address"]] = t.get("legal_dong") or ""

    unique_roads: list[str] = []
    seen_roads: set[str] = set()
    buckets = dict.fromkeys((t["property_type"], t["deal_type"]) for t in trades)
    for property_type, deal_type in buckets:
        candidates = list(
            dict.fromkeys(
                t["road_address"]
                for t in trades
                if t["road_address"] and t["property_type"] == property_type and t["deal_type"] == deal_type
            )
        )
        type_roads = sorted(
            candidates,
            key=lambda road: _road_priority(
                road, target_road_address, dong_distance_km.get(road_legal_dong.get(road, ""))
            ),
        )[:max_geocode]
        for road in type_roads:
            if road not in seen_roads:
                seen_roads.add(road)
                unique_roads.append(road)

    semaphore = asyncio.Semaphore(10)

    async def _geocode(road: str):
        async with semaphore:
            coords = await naver.geocode(road, client)
            return road, coords

    geocoded_pairs = await asyncio.gather(*(_geocode(road) for road in unique_roads))
    geocoded: dict[str, tuple[float, float]] = {road: coords for road, coords in geocoded_pairs if coords}

    nearby = []
    for trade in trades:
        coords = geocoded.get(trade["road_address"])
        if not coords:
            continue
        distance_km = _haversine_km(lat, lon, coords[0], coords[1])
        if distance_km <= radius_km:
            nearby.append({**trade, "distance_km": round(distance_km, 3)})
    return nearby


_UPSTREAM_ERRORS = (RuntimeError, httpx.HTTPStatusError, httpx.RequestError)


def _describe_upstream_error(source: str, exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{source} API 오류(엔드포인트 미검증 상태 - README 참고): {exc.response.status_code}"
    if isinstance(exc, httpx.RequestError):
        return f"{source} API 연결 실패"
    return str(exc)


_KAPT_ERRORS = _UPSTREAM_ERRORS


def _describe_kapt_error(exc: Exception) -> str:
    return _describe_upstream_error("kapt", exc)


async def _group_with_kapt_info(
    trades: list[dict],
    bjd_codes: list[tuple[str, float]],
    dong_prefix: str,
    client: httpx.AsyncClient,
    warnings: list[str],
) -> tuple[list[dict], list[dict], set[str]]:
    """kapt(공동주택 단지목록/기본정보) 조회가 실패해도 실거래 결과 자체는 이미
    확보했으니 전체 요청을 502로 죽이지 않는다 - warnings에 남기고 건축물정보
    없이(household_count 등 None) 계속 진행한다. kapt 엔드포인트가 아직 실키로
    검증되지 않은 상태(README "알려진 리스크" 참고)라 이 폴백이 특히 중요하다.

    거래 목록뿐 아니라 kapt 단지목록(complex_list)과 실제로 거래에 매칭된 kaptCode
    집합도 같이 반환한다 - 호출부(run_search)가 "실거래는 없지만 반경 안에 있는
    단지"(`_find_kapt_only_groups`)를 찾을 때 재사용하기 위해서다.

    `bjd_codes`는 검색 중심의 법정동코드 하나만이 아니라, 반경 안에 걸칠 수 있는
    인접 법정동코드(+검색 중심까지의 거리)도 같이 들어올 수 있다
    (`_nearby_dong_bjd_codes`) - kapt 단지목록 API가 법정동 단위로만 조회되기
    때문에, 검색 중심 법정동 하나만 보면 정말 가까운 다른 법정동의 단지를
    통째로 놓치는 문제가 실제로 있었다(오산칸타빌더퍼스트 사례, README "알려진
    리스크" 참고). 여러 법정동의 결과를 kaptCode 기준으로 중복 제거해서 합치고,
    각 후보에 그 출처 법정동의 거리를 `_dong_distance_km`로 달아둔다 -
    `_find_kapt_only_groups`가 kapt 요청 상한(`_MAX_KAPT_CANDIDATE_LOOKUPS`) 안에서
    먼 법정동보다 가까운 법정동 후보를 먼저 조회하도록 정렬할 때 쓴다.

    `trades`는 매매/전월세가 섞여 들어올 수 있다(`trade["deal_type"]`) - 같은
    건물이면 매매든 전월세든 같은 그룹으로 묶이고, deal_type에 따라 `rows`(매매)
    또는 `rent_rows`(전월세)로 나뉘어 들어간다. kaptCode 매칭은 어느 deal_type이든
    건물명이 같으므로 동일하게 시도한다.
    """
    # 법정동코드 하나였을 때는 순차 호출도 무시할 만했지만, 인접 법정동까지
    # 합치면(최대 `_MAX_NEARBY_DONGS`+1개) 순차 호출은 그만큼 응답이 느려진다 -
    # kapt API 자체 요청 상한(429)을 겪은 적이 있어 세마포어로 동시성은 낮게
    # (3) 잡는다 - 무제한 동시 호출은 상한을 다시 건드릴 위험이 있다.
    list_semaphore = asyncio.Semaphore(3)

    async def _fetch_one(bjd_code: str, dong_distance_km: float) -> list[dict]:
        async with list_semaphore:
            try:
                fetched = await kapt.fetch_complex_list(bjd_code, client)
            except _KAPT_ERRORS as exc:
                warnings.append(_describe_kapt_error(exc))
                return []
            for candidate in fetched:
                candidate["_dong_distance_km"] = dong_distance_km
            return fetched

    fetched_lists = await asyncio.gather(*(_fetch_one(code, dist) for code, dist in bjd_codes))

    complex_list: list[dict] = []
    seen_kapt_codes: set[str] = set()
    for fetched in fetched_lists:
        for candidate in fetched:
            code = candidate.get("kapt_code")
            if code and code in seen_kapt_codes:
                continue
            if code:
                seen_kapt_codes.add(code)
            complex_list.append(candidate)

    groups: dict[str, dict] = {}
    basis_cache: dict[str, dict | None] = {}

    for trade in trades:
        key = normalize_apt_name(trade["apt_name"]) or trade["road_address"]
        group = groups.setdefault(
            key,
            {
                "kapt_name": trade["apt_name"] or trade["road_address"],
                "property_type": trade["property_type"],
                "household_count": None,
                "builder": None,
                "completion_date": None,
                "parking": None,
                "coverage_ratio": None,
                "floor_area_ratio": None,
                "site_area_m2": None,
                "rows": [],
                "rent_rows": [],
                "_kapt_code": None,
                # 대표 도로명주소 - 건축HUB 조회(총괄표제부)를 위한 PNU 변환에 씀.
                # 같은 그룹 안 거래는 전부 같은 건물이라 첫 거래 것만 있으면 충분하다.
                "_road_address": trade["road_address"],
            },
        )
        if trade["deal_type"] == "전월세":
            group["rent_rows"].append(
                {
                    "area_m2": trade["area_m2"],
                    "deal_date": trade["deal_date"],
                    "deposit_10k_won": trade["deposit_10k_won"],
                    "monthly_rent_10k_won": trade["monthly_rent_10k_won"],
                    "floor": trade["floor"],
                    "distance_km": trade["distance_km"],
                }
            )
        else:
            group["rows"].append(
                {
                    "area_m2": trade["area_m2"],
                    "deal_date": trade["deal_date"],
                    "price_10k_won": trade["price_10k_won"],
                    "floor": trade["floor"],
                    "distance_km": trade["distance_km"],
                }
            )

        # kapt(공동주택관리정보시스템)는 아파트 전용 등록부라 오피스텔은 애초에
        # 목록에 없다 - 매칭을 시도해봤자 실패만 하니 아파트 그룹만 시도한다.
        if group["_kapt_code"] is None and group["property_type"] == "아파트":
            # 완전일치만 보면 "풍무센트럴푸르지오"(MOLIT, 이미 동이름 포함) 같은
            # 경우도 놓친다 - find_best_match의 부분열 폴백까지 반드시 거쳐야 한다
            # (이 폴백 로직이 정의만 되고 실제로는 호출된 적이 없던 버그를 여기서 고쳤다).
            matched = find_best_match(trade["apt_name"], complex_list, dong_prefix=dong_prefix)
            if matched and matched.get("kapt_code"):
                group["_kapt_code"] = matched["kapt_code"]

    await _match_remaining_by_address(groups, complex_list, client, warnings)
    used_kapt_codes = {g["_kapt_code"] for g in groups.values() if g["_kapt_code"]}

    for group in groups.values():
        kapt_code = group.pop("_kapt_code", None)
        if not kapt_code:
            continue
        if kapt_code not in basis_cache:
            try:
                basis_cache[kapt_code] = await kapt.fetch_complex_basis(kapt_code, client)
            except _KAPT_ERRORS as exc:
                warnings.append(_describe_kapt_error(exc))
                basis_cache[kapt_code] = None
        basis = basis_cache[kapt_code]
        if basis:
            group["kapt_name"] = basis["kapt_name"] or group["kapt_name"]
            group["household_count"] = basis["household_count"]
            group["builder"] = basis["builder"]
            group["completion_date"] = basis["completion_date"]
            group["parking"] = basis["parking"]

    result = list(groups.values())
    for group in result:
        group["rows"].sort(key=lambda r: (r["area_m2"], r["deal_date"]))
        group["rent_rows"].sort(key=lambda r: (r["area_m2"], r["deal_date"]))
    result.sort(key=lambda g: g["kapt_name"])
    return result, complex_list, used_kapt_codes


async def _match_remaining_by_address(
    groups: dict[str, dict], complex_list: list[dict], client: httpx.AsyncClient, warnings: list[str]
) -> None:
    """이름 매칭이 실패한 그룹을 도로명주소로 다시 매칭해본다.

    같은 단지가 개명되는 경우(예: "김포풍무푸르지오" -> "풍무푸르지오센트레빌")
    MOLIT "아파트명"과 kapt "kaptName"이 공통 부분열조차 없을 수 있다 - 이런
    경우 이름 기반 매칭은 원리적으로 답이 없다. 하지만 도로명주소는 개명과
    무관하게 그대로이므로, 이름이 안 맞은 그룹만 대상으로 kapt 기본정보의
    도로명주소(doroJuso)를 가져와 대조한다.

    이름 매칭에 실패한 그룹이 없으면(가장 흔한 경우) 이 함수는 API 호출을
    전혀 하지 않는다 - 실패한 그룹이 있을 때만, 그리고 이미 다른 그룹에
    배정된 kaptCode는 제외하고, 남은 후보의 주소를 동시에 조회한다. 후보 수는
    `_MAX_KAPT_CANDIDATE_LOOKUPS`로 상한을 둔다 - `_find_kapt_only_groups`와
    같은 이유(인접 법정동까지 합친 뒤로 kapt API 자체 요청 상한(429)에
    걸릴 수 있음)다. 가까운 법정동 것부터 쓰도록 `_dong_distance_km`로 정렬한다.
    """
    unmatched = [
        g for g in groups.values() if g["_kapt_code"] is None and g["_road_address"] and g["property_type"] == "아파트"
    ]
    if not unmatched:
        return

    used_codes = {g["_kapt_code"] for g in groups.values() if g["_kapt_code"]}
    remaining = [c for c in complex_list if c.get("kapt_code") and c["kapt_code"] not in used_codes]
    if not remaining:
        return
    remaining.sort(key=lambda c: c.get("_dong_distance_km") if c.get("_dong_distance_km") is not None else float("inf"))
    remaining = remaining[:_MAX_KAPT_CANDIDATE_LOOKUPS]

    semaphore = asyncio.Semaphore(10)

    async def _fetch(candidate: dict):
        async with semaphore:
            try:
                address = await kapt.fetch_address(candidate["kapt_code"], client)
            except _KAPT_ERRORS:
                return candidate["kapt_code"], None
            return candidate["kapt_code"], address

    pairs = await asyncio.gather(*(_fetch(c) for c in remaining))
    address_by_code = {code: addr for code, addr in pairs if addr}
    if not address_by_code:
        warnings.append("도로명주소 기반 재매칭에 필요한 kapt 주소 조회가 모두 실패했습니다")
        return

    for group in unmatched:
        road_address = group["_road_address"]
        matched_code = next((code for code, addr in address_by_code.items() if road_address in addr), None)
        if matched_code:
            group["_kapt_code"] = matched_code
            address_by_code.pop(matched_code, None)  # 한 그룹당 한 번만 쓰이게


async def _find_kapt_only_groups(
    complex_list: list[dict],
    used_kapt_codes: set[str],
    lat: float,
    lon: float,
    radius_km: float,
    client: httpx.AsyncClient,
    warnings: list[str],
) -> list[dict]:
    """실거래가 하나도 없어도, kapt에 등록되어 있고 반경 안에 있으면 건축물정보만
    으로 그룹을 만든다.

    실제 사용자 사례: 준공 후 전매제한 기간이라 매매 실거래가 전혀 없는 신축
    단지가 있었다. 기존 흐름은 거래를 기준으로 후보를 추리기 때문에 이런 단지는
    kapt에 멀쩡히 등록되어 있어도 결과에서 통째로 빠졌다 - 이 함수가 그 빈자리를
    채운다. 이미 거래로 매칭된 kaptCode(`used_kapt_codes`)는 중복이니 건너뛴다.

    거래 기반 그룹과 달리 처음부터 kaptCode를 알고 있어서 이름 매칭이 필요 없다 -
    다만 "반경 안인지"를 판정하려면 각 후보의 주소를 하나씩 조회+지오코딩해야
    한다. 이 조회는 `kapt.fetch_address`(kapt API)를 후보 수만큼 쓰는데, 인접
    법정동까지 합친 `complex_list`는(`_group_with_kapt_info`) 법정동 하나만 보던
    때보다 후보가 훨씬 많을 수 있어서 `MAX_GEOCODE_CALLS`(네이버 지오코딩용
    상한, 120)를 그대로 재사용하면 kapt API 자체의 요청 상한(429)에 걸린다 -
    실제로 겪었다. 그래서 kapt 후보 조회는 별도의 더 낮은 상한
    (`_MAX_KAPT_CANDIDATE_LOOKUPS`)을 쓰고, `_group_with_kapt_info`가 각 후보에
    달아둔 `_dong_distance_km`(그 후보가 나온 법정동의 검색중심 거리)로 가까운
    법정동 후보부터 정렬해서 상한 안에서도 먼 법정동이 가까운 법정동의 조회
    기회를 뺏지 않게 한다(배제가 아니라 정렬 - `_road_priority`와 같은 원칙).
    """
    remaining = [c for c in complex_list if c.get("kapt_code") and c["kapt_code"] not in used_kapt_codes]
    if not remaining:
        return []

    remaining.sort(key=lambda c: c.get("_dong_distance_km") if c.get("_dong_distance_km") is not None else float("inf"))
    remaining = remaining[:_MAX_KAPT_CANDIDATE_LOOKUPS]
    semaphore = asyncio.Semaphore(10)

    async def _locate(candidate: dict) -> tuple[str, str, float] | None:
        async with semaphore:
            try:
                address = await kapt.fetch_address(candidate["kapt_code"], client)
            except _KAPT_ERRORS:
                return None
            if not address:
                return None
            coords = await naver.geocode(address, client)
            if not coords:
                return None
            distance_km = _haversine_km(lat, lon, coords[0], coords[1])
            if distance_km > radius_km:
                return None
            return candidate["kapt_code"], address, round(distance_km, 3)

    located = [item for item in await asyncio.gather(*(_locate(c) for c in remaining)) if item]
    if not located:
        return []

    groups: list[dict] = []
    for kapt_code, address, _distance_km in located:
        try:
            basis = await kapt.fetch_complex_basis(kapt_code, client)
        except _KAPT_ERRORS as exc:
            warnings.append(_describe_kapt_error(exc))
            continue
        if not basis:
            continue
        groups.append(
            {
                "kapt_name": basis["kapt_name"] or address,
                "property_type": "아파트",
                "household_count": basis["household_count"],
                "builder": basis["builder"],
                "completion_date": basis["completion_date"],
                "parking": basis["parking"],
                "coverage_ratio": None,
                "floor_area_ratio": None,
                "site_area_m2": None,
                "rows": [],
                "rent_rows": [],
                "_road_address": address,
            }
        )

    if groups:
        warnings.append(
            f"이 기간 동안 실거래는 없지만 반경 안에 있는 단지 {len(groups)}곳을 "
            "건축물정보만으로 결과에 포함했습니다 (전매제한 등으로 매매가 없는 신축 단지 등)"
        )
    return groups


async def _attach_building_ledger_info(groups: list[dict], client: httpx.AsyncClient, warnings: list[str]) -> None:
    """그룹별 대표 도로명주소로 건폐율/용적률(건축HUB 총괄표제부)을 붙인다.

    카카오 주소검색(PNU 변환) + 건축HUB 조회 두 단계라 그룹 수만큼 외부 호출이
    늘어난다 - 결과 단지가 많을수록 느려진다는 뜻. 실패는 kapt와 동일하게 절대
    전체 요청을 죽이지 않고, 그 그룹만 건폐율/용적률 없이 넘어간다. 같은 종류의
    에러 메시지가 그룹 수만큼 중복되지 않도록 한 번만 warnings에 남긴다.
    """
    seen_warnings: set[str] = set()

    def _warn_once(message: str) -> None:
        if message not in seen_warnings:
            seen_warnings.add(message)
            warnings.append(message)

    for group in groups:
        road_address = group.pop("_road_address", None)
        if not road_address:
            continue
        try:
            jibun = await kakao.resolve_jibun(road_address, client)
            if not jibun:
                continue
            ledger = await building_ledger.fetch_recap_title(
                jibun["sigungu_cd"], jibun["bjdong_cd"], jibun["plat_gb_cd"], jibun["bun"], jibun["ji"], client
            )
        except _UPSTREAM_ERRORS as exc:
            _warn_once(_describe_upstream_error("건축HUB 건축물대장", exc))
            continue
        if ledger:
            group["coverage_ratio"] = ledger["coverage_ratio"]
            group["floor_area_ratio"] = ledger["floor_area_ratio"]
            group["site_area_m2"] = ledger["site_area_m2"]
            # kapt가 이미 채운 값(더 정확함 - 단지 전체 기준)은 덮어쓰지 않는다.
            # 오피스텔처럼 kapt 매칭 자체가 안 되는 그룹에서는 이게 유일한 출처다.
            if group["completion_date"] is None:
                group["completion_date"] = ledger["completion_date"]
            if group["household_count"] is None:
                group["household_count"] = ledger["unit_count"]
            if group["parking"] is None and ledger["parking_total"] is not None:
                group["parking"] = {
                    "ground": None,
                    "underground": None,
                    "total": ledger["parking_total"],
                    "per_household": None,
                }


async def _fetch_house_groups(
    lawd_cd: str,
    deal_ymd_list: list[str],
    start_iso: str,
    end_iso: str,
    legal_dong_name: str,
    lat: float,
    lon: float,
    include_rent: bool,
    client: httpx.AsyncClient,
    warnings: list[str],
) -> list[dict]:
    """단독/다가구 매매(+선택 시 전월세) 실거래를 검색 중심과 같은 법정동 단위로만
    포함한다.

    이 API는 지번을 "6**"처럼 마스킹해서 줘서(개인정보 보호) 건물 단위 정밀
    지오코딩이 불가능하다 - 그래서 아파트/오피스텔과 같은 반경 필터링을 포기하고,
    검색 중심이 속한 법정동과 정확히 같은 동(umdNm 완전일치, 부분열 아님)의 거래만
    포함한다. 반경을 벗어난 오차나 반대로 같은 동 안인데 반경 밖으로 빠지는 경우가
    있을 수 있다는 뜻 - 사용자가 이 트레이드오프를 확인하고 선택했다.

    건물명 필드 자체가 없어 kaptCode 매칭도, 건축HUB PNU 조회(정확한 지번 필요)도
    할 수 없다 - houseType(단독/다가구)별로 "법정동 전체" 그룹 하나씩만 만든다.
    """
    target_dong = legal_dong_name.split()[-1] if legal_dong_name else ""
    if not target_dong:
        warnings.append("법정동명을 확인하지 못해 단독/다가구 거래를 조회하지 못했습니다")
        return []

    fetchers = [molit.fetch_monthly_sh_trades(lawd_cd, ymd, client) for ymd in deal_ymd_list]
    if include_rent:
        fetchers += [molit.fetch_monthly_sh_rent_trades(lawd_cd, ymd, client) for ymd in deal_ymd_list]
    monthly_results = await asyncio.gather(*fetchers, return_exceptions=True)
    all_trades: list[dict] = []
    for result in monthly_results:
        if isinstance(result, list):
            all_trades.extend(result)
        elif isinstance(result, Exception):
            warnings.append(f"단독/다가구 실거래 월별 조회 중 일부 실패: {result}")

    matched = [
        t
        for t in all_trades
        if t["legal_dong"] == target_dong and t["deal_date"] and start_iso <= t["deal_date"] <= end_iso
    ]
    if not matched:
        return []

    # 정밀 위치는 없으니 법정동 대표좌표(legal_dong_name 자체를 지오코딩) 하나로
    # 근사 거리만 낸다 - 실패해도 단독/다가구 결과 자체는 보여준다(거리만 비운다).
    dong_distance: float | None = None
    try:
        dong_coords = await naver.geocode(legal_dong_name, client)
        if dong_coords:
            dong_distance = round(_haversine_km(lat, lon, dong_coords[0], dong_coords[1]), 3)
    except _UPSTREAM_ERRORS:
        pass

    groups: dict[str, dict] = {}
    for trade in matched:
        house_type = trade["property_type"]
        group = groups.setdefault(
            house_type,
            {
                "kapt_name": f"{legal_dong_name} {house_type} 실거래 (법정동 전체 — 지번 마스킹으로 개별 위치 특정 불가)",
                "property_type": house_type,
                "household_count": None,
                "builder": None,
                "completion_date": None,
                "parking": None,
                "coverage_ratio": None,
                "floor_area_ratio": None,
                "site_area_m2": None,
                "rows": [],
                "rent_rows": [],
            },
        )
        if trade["deal_type"] == "전월세":
            group["rent_rows"].append(
                {
                    "area_m2": trade["area_m2"],
                    "deal_date": trade["deal_date"],
                    "deposit_10k_won": trade["deposit_10k_won"],
                    "monthly_rent_10k_won": trade["monthly_rent_10k_won"],
                    "floor": None,
                    "distance_km": dong_distance,
                }
            )
        else:
            group["rows"].append(
                {
                    "area_m2": trade["area_m2"],
                    "deal_date": trade["deal_date"],
                    "price_10k_won": trade["price_10k_won"],
                    "floor": None,
                    "distance_km": dong_distance,
                }
            )

    result = list(groups.values())
    for group in result:
        group["rows"].sort(key=lambda r: (r["area_m2"], r["deal_date"]))
        group["rent_rows"].sort(key=lambda r: (r["area_m2"], r["deal_date"]))
    return result


def _empty_result(center: dict | None, start_date: str, end_date: str, radius_km: float, warnings: list[str]) -> dict:
    return {
        "center": center,
        "period": {"start": start_date, "end": end_date},
        "radius_km": radius_km,
        "groups": [],
        "warnings": warnings,
    }
