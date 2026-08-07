import os

import httpx

from app.config import get_setting

# 국토교통부_건축HUB_건축물대장정보 서비스 - 두 오퍼레이션을 실제 서비스키로
# 호출해서 검증했다 (데이터셋 상세페이지 raw HTML에 서버 렌더링된 Swagger 스펙이
# 있어서 서비스명은 정확히 확인했고, 응답도 실제로 받아봤다).
DEFAULT_RECAP_TITLE_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrRecapTitleInfo"
DEFAULT_TITLE_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"


def _recap_url() -> str:
    return os.environ.get("BUILDING_LEDGER_RECAP_URL", DEFAULT_RECAP_TITLE_URL)


def _title_url() -> str:
    return os.environ.get("BUILDING_LEDGER_TITLE_URL", DEFAULT_TITLE_URL)


def _require_key() -> str:
    api_key = get_setting("BUILDING_LEDGER_API_KEY")
    if not api_key:
        raise RuntimeError("BUILDING_LEDGER_API_KEY가 설정되지 않았습니다 (/settings에서 등록)")
    return api_key


async def fetch_recap_title(
    sigungu_cd: str, bjdong_cd: str, plat_gb_cd: str, bun: str, ji: str, client: httpx.AsyncClient
) -> dict | None:
    """건폐율(bcRat)/용적률(vlRat)과 준공일자/호수/주차대수를 조회한다.

    총괄표제부(getBrRecapTitleInfo)를 먼저 시도하고, 결과가 없으면 표제부
    (getBrTitleInfo)로 폴백한다 - 실제로 확인해보니 총괄표제부는 한 대지 안에
    여러 개의 일반 건축물이 있는 단지에만 존재하고, 단일 동 단지는 총괄표제부
    레코드 자체가 없어 표제부만 봐야 한다(둘 다 필드 구성은 동일).

    시공사 정보는 이 API에 없다 - kapt(공동주택 한정)에서만 나온다. 준공일자
    (useAprDay)/호수(hoCnt)/주차대수(자주식+기계식, 옥내+옥외 합산)는 아파트가
    아닌 건물(오피스텔 등)에도 있어서, kapt 매칭이 안 되는 그룹에 대한 유일한
    출처가 된다 - search.py가 kapt 값이 없을 때만 이 값으로 채운다(kapt가 더
    정확하므로 덮어쓰지 않음).
    """
    params = {
        "serviceKey": _require_key(),
        "sigunguCd": sigungu_cd,
        "bjdongCd": bjdong_cd,
        "platGbCd": plat_gb_cd,
        "bun": bun,
        "ji": ji,
        "numOfRows": 5,
        "pageNo": 1,
        "_type": "json",
    }

    item = await _fetch_first_item(_recap_url(), params, client)
    if not item:
        item = await _fetch_first_item(_title_url(), params, client)
    if not item:
        return None

    parking_fields = ("indrAutoUtcnt", "oudrAutoUtcnt", "indrMechUtcnt", "oudrMechUtcnt")
    parking_counts = [_to_int(item.get(f)) for f in parking_fields]
    parking_total = sum(c for c in parking_counts if c is not None) if any(c is not None for c in parking_counts) else None

    return {
        "coverage_ratio": _to_float(item.get("bcRat")),
        "floor_area_ratio": _to_float(item.get("vlRat")),
        "site_area_m2": _to_float(item.get("platArea")),
        "completion_date": item.get("useAprDay") or None,
        "unit_count": _to_int(item.get("hoCnt")),
        "parking_total": parking_total,
    }


async def _fetch_first_item(url: str, params: dict, client: httpx.AsyncClient) -> dict | None:
    response = await client.get(url, params=params, timeout=30.0)
    response.raise_for_status()
    body = response.json().get("response", {}).get("body", {})
    items = body.get("items", {})
    items = items.get("item", []) if isinstance(items, dict) else items
    if isinstance(items, dict):
        items = [items]
    return items[0] if items else None


def _to_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
