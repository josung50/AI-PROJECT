import os

import httpx

from app.config import get_setting

# data.go.kr은 같은 서비스도 v1/v2/v3 등으로 버전을 올리며 실제 요청 URL이 종종 바뀐다.
# 아래 기본값은 조사 시점(2026-08) 기준 후보 엔드포인트이며 실제 승인받은 활용신청과
# 다를 수 있다 - 반드시 data.go.kr "마이페이지 > 활용신청 상세보기"에서 본인이
# 승인받은 정확한 Endpoint를 확인하고, 다르면 .env의 KAPT_LIST_URL / KAPT_BASIS_URL로
# 덮어쓸 것. (README "알려진 리스크" 참고 - 검증 안 된 상태로 두면 조용히 404/오류가 난다)
DEFAULT_KAPT_LIST_URL = "https://apis.data.go.kr/1611000/AptListService/getLegaldongAptList"
DEFAULT_KAPT_BASIS_URL = "https://apis.data.go.kr/1613000/AptBasisInfoServiceV3/getAphusBassInfoV3"


def _list_url() -> str:
    return os.environ.get("KAPT_LIST_URL", DEFAULT_KAPT_LIST_URL)


def _basis_url() -> str:
    return os.environ.get("KAPT_BASIS_URL", DEFAULT_KAPT_BASIS_URL)


def _require_key() -> str:
    api_key = get_setting("KAPT_API_KEY")
    if not api_key:
        raise RuntimeError("KAPT_API_KEY가 설정되지 않았습니다 (/settings에서 등록)")
    return api_key


async def fetch_complex_list(bjd_code: str, client: httpx.AsyncClient) -> list[dict]:
    """법정동코드(10자리)로 그 동네에 등록된 공동주택 단지 목록(kaptCode+kaptName)을 가져온다."""
    response = await client.get(
        _list_url(),
        params={"serviceKey": _require_key(), "bjdCode": bjd_code, "numOfRows": 500, "pageNo": 1, "_type": "json"},
        timeout=30.0,
    )
    response.raise_for_status()
    body = response.json().get("response", {}).get("body", {})
    items = body.get("items", {})
    items = items.get("item", []) if isinstance(items, dict) else items
    if isinstance(items, dict):
        items = [items]
    return [{"kapt_code": i.get("kaptCode"), "kapt_name": i.get("kaptName")} for i in items]


async def fetch_complex_basis(kapt_code: str, client: httpx.AsyncClient) -> dict | None:
    """단지코드(kaptCode)로 세대수/시공사/준공일자(사용승인일)/주차대수를 가져온다.

    공급면적/용적률/건폐율은 이 API에 없다 (사전 검토 결론) - 호출부가 warnings/
    limitations에 그 사실을 명시해야 사용자가 "빠진 데이터"로 오해하지 않는다.
    """
    response = await client.get(
        _basis_url(),
        params={"serviceKey": _require_key(), "kaptCode": kapt_code, "_type": "json"},
        timeout=30.0,
    )
    response.raise_for_status()
    item = response.json().get("response", {}).get("body", {}).get("item")
    if not item:
        return None

    household_count = _to_int(item.get("kaptdaCnt"))
    ground = _to_int(item.get("kaptdPcnt"))
    underground = _to_int(item.get("kaptdPcntu"))
    total = None
    if ground is not None or underground is not None:
        total = (ground or 0) + (underground or 0)

    return {
        "kapt_code": kapt_code,
        "kapt_name": item.get("kaptName"),
        "household_count": household_count,
        "builder": item.get("kaptBcompany"),
        "completion_date": item.get("kaptUsedate"),
        "parking": {
            "ground": ground,
            "underground": underground,
            "total": total,
            "per_household": round(total / household_count, 2) if total and household_count else None,
        },
    }


def _to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
