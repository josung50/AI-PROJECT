import os

import httpx

from app.config import get_setting

# 아래 세 엔드포인트는 실제 발급받은 서비스키로 직접 호출해서 검증했다
# (data.go.kr 공식 Swagger 콘솔은 로그인 필요라 못 열었지만, 각 데이터셋
# 상세페이지의 raw HTML에 서버 렌더링된 Swagger 스펙이 있어서 거기서 정확한
# 서비스명/오퍼레이션명을 확인한 뒤 실제로 호출해 데이터를 받아봤다):
#   - 단지목록: AptListService(구버전)가 아니라 AptListService3, bjdCode 파라미터
#     확인(loadCode 아님).
#   - 기본정보: AptBasisInfoServiceV3/V2가 아니라 V4(getAphusBassInfoV4). 세대수/
#     시공사/준공일자는 있지만 주차대수 필드는 여기 없다.
#   - 상세정보: 기본정보와 같은 서비스(AptBasisInfoServiceV4)의 다른 오퍼레이션인
#     getAphusDtlInfoV4에 주차대수(kaptdPcnt/kaptdPcntu)가 있다 - 기본정보 하나로
#     다 될 줄 알았는데 실제로는 호출을 2번 해야 한다.
DEFAULT_KAPT_LIST_URL = "https://apis.data.go.kr/1613000/AptListService3/getLegaldongAptList3"
DEFAULT_KAPT_BASIS_URL = "https://apis.data.go.kr/1613000/AptBasisInfoServiceV4/getAphusBassInfoV4"
DEFAULT_KAPT_DETAIL_URL = "https://apis.data.go.kr/1613000/AptBasisInfoServiceV4/getAphusDtlInfoV4"


def _list_url() -> str:
    return os.environ.get("KAPT_LIST_URL", DEFAULT_KAPT_LIST_URL)


def _basis_url() -> str:
    return os.environ.get("KAPT_BASIS_URL", DEFAULT_KAPT_BASIS_URL)


def _detail_url() -> str:
    return os.environ.get("KAPT_DETAIL_URL", DEFAULT_KAPT_DETAIL_URL)


def _require_key() -> str:
    api_key = get_setting("KAPT_API_KEY")
    if not api_key:
        raise RuntimeError("KAPT_API_KEY가 설정되지 않았습니다 (/settings에서 등록)")
    return api_key


async def fetch_complex_list(bjd_code: str, client: httpx.AsyncClient) -> list[dict]:
    """법정동코드(10자리)로 그 동네에 등록된 공동주택 단지 목록(kaptCode+kaptName)을 가져온다."""
    response = await client.get(
        _list_url(),
        params={
            "serviceKey": _require_key(),
            "bjdCode": bjd_code,
            "numOfRows": 500,
            "pageNo": 1,
            "_type": "json",
        },
        timeout=30.0,
    )
    response.raise_for_status()
    body = response.json().get("response", {}).get("body", {})
    items = body.get("items", {})
    items = items.get("item", []) if isinstance(items, dict) else items
    if isinstance(items, dict):
        items = [items]
    return [{"kapt_code": i.get("kaptCode"), "kapt_name": i.get("kaptName")} for i in items]


async def fetch_address(kapt_code: str, client: httpx.AsyncClient) -> str | None:
    """단지코드로 도로명주소(doroJuso, 없으면 지번주소 kaptAddr)만 가져온다.

    이름 매칭이 실패했을 때(개명 등으로 MOLIT "아파트명"과 kapt "kaptName"이
    아예 다른 단어를 쓰는 경우) 주소로 다시 매칭을 시도하기 위한 가벼운 조회 -
    상세정보(주차대수)까지 곁들이는 fetch_complex_basis보다 필요한 것만 받는다.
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
    return item.get("doroJuso") or item.get("kaptAddr")


async def fetch_complex_basis(kapt_code: str, client: httpx.AsyncClient) -> dict | None:
    """단지코드(kaptCode)로 세대수/시공사/준공일자(사용승인일)/주차대수를 가져온다.

    기본정보(getAphusBassInfoV4) + 상세정보(getAphusDtlInfoV4) 두 API를 합쳐야
    완성된다 - 세대수/시공사/준공일자는 기본정보에, 주차대수는 상세정보에만 있다.
    상세정보 호출이 실패해도 기본정보는 이미 얻었으니 주차대수만 빈 채로 반환한다
    (전체를 실패 처리하지 않는다).

    공급면적/용적률/건폐율은 이 두 API 어디에도 없다 (사전 검토 결론, 용적률/건폐율은
    building_ledger.py가 별도로 담당) - 호출부가 warnings에 그 사실을 명시해야
    사용자가 "빠진 데이터"로 오해하지 않는다.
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

    # kaptdaCnt(세대수)가 0이거나 비어 있는 준공 직후 신축 단지가 실제로 있다
    # ("오산칸타빌더퍼스트" 실측: kaptdaCnt=0.0인데 같은 응답의 hoCnt=514는 채워져
    # 있었다 - "세대수 정보가 아예 없다"가 아니라 kapt가 kaptdaCnt를 이 필드보다
    # 늦게 채워넣는 것으로 보인다). kaptdaCnt가 없을 때만 hoCnt로 폴백한다 -
    # 정상적으로 kaptdaCnt가 채워진 단지는 그 값을 그대로 쓴다.
    household_count = _to_int(item.get("kaptdaCnt")) or _to_int(item.get("hoCnt"))
    ground, underground = await _fetch_parking(kapt_code, client)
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


async def _fetch_parking(kapt_code: str, client: httpx.AsyncClient) -> tuple[int | None, int | None]:
    try:
        response = await client.get(
            _detail_url(),
            params={"serviceKey": _require_key(), "kaptCode": kapt_code, "_type": "json"},
            timeout=30.0,
        )
        response.raise_for_status()
        item = response.json().get("response", {}).get("body", {}).get("item")
    except httpx.HTTPError:
        return None, None
    if not item:
        return None, None
    return _to_int(item.get("kaptdPcnt")), _to_int(item.get("kaptdPcntu"))


def _to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
