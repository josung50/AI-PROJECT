import xml.etree.ElementTree as ET
from collections.abc import Callable

import httpx

from app.config import get_setting

MOLIT_APT_TRADE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
"""국토교통부 아파트매매 실거래가 XML API. 이 프로젝트의 자매 저장소
(OGD_Integrated View, vendor/A2A-MCP-RealEstate)에서 이미 검증되어 운영 중인
엔드포인트라 별도 확인 없이 그대로 가져왔다."""

MOLIT_OFFI_TRADE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcOffiTrade/getRTMSDataSvcOffiTrade"
"""국토교통부 오피스텔매매 실거래가 XML API. data.go.kr 데이터셋(15126464) 상세페이지의
raw HTML에 박힌 Swagger 스펙으로 서비스명을 확인하고 실제 키로 검증했다(kapt/건축HUB와
같은 방법). 아파트 API와 파라미터(LAWD_CD+DEAL_YMD)는 같지만 응답 필드가 다르다 -
건물명이 aptNm이 아니라 offiNm이고, 결정적으로 도로명 관련 필드가 아예 없다(jibun만
있음) - 그래서 지오코딩용 주소 문자열을 "시군구 + 법정동 + 지번"으로 따로 만들어야 한다."""

MOLIT_SH_TRADE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcSHTrade/getRTMSDataSvcSHTrade"
"""국토교통부 단독/다가구 매매 실거래가 XML API. 데이터셋(15126465) 상세페이지로 같은
방법(raw HTML의 Swagger 스펙)으로 검증했다. 이 데이터는 구조가 근본적으로 다르다:
- 지번(jibun)이 "6**"처럼 개인정보 보호 목적으로 마스킹되어 있어 정밀 지오코딩이
  안 된다 - 그래서 반경 기반 필터링을 포기하고 "검색 중심과 같은 법정동"인 거래만
  법정동 단위로 포함한다(search.py 참고).
- 단지/건물명 필드가 아예 없다(단독주택이니 당연함) - houseType("단독"/"다가구")을
  대신 property_type으로 쓴다.
- 전용면적(excluUseAr) 대신 연면적(totalFloorAr)만 있고, 층(floor) 필드가 없다."""

MOLIT_APT_RENT_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"
MOLIT_OFFI_RENT_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcOffiRent/getRTMSDataSvcOffiRent"
MOLIT_SH_RENT_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcSHRent/getRTMSDataSvcSHRent"
"""전월세 3종(아파트/오피스텔/단독·다가구) - 데이터셋(15126474/15126475/15126472)
상세페이지로 같은 방법으로 검증했다. 매매와 파라미터는 같지만 가격 필드가
dealAmount 하나가 아니라 deposit(보증금)+monthlyRent(월세, 전세면 0)로 나뉘어
있다.

아파트 전월세는 도로명 필드명이 소문자(roadnm/roadnmbonbun/roadnmbubun, 매매는
대문자 카멜케이스 roadNm/roadNmBonbun/roadNmBubun)인 것도 다르지만, 그보다 훨씬
치명적인 차이가 있다: **`roadnm` 자체가 이미 번지까지 포함한 완전한 도로명주소
다**(예: "삼성로51길 37" - 매매의 `roadNm`은 "삼성로51길"까지만 주고 번지는
`roadNmBonbun`에 따로 있음). 매매와 같은 방식으로 `roadnm` + `roadnmbonbun`을
이어붙이면 "삼성로51길 37 37"처럼 번지가 중복된 문자열이 되어 네이버 지오코더가
못 찾는다 - 실제로 이 버그 때문에 전월세가 항상 0건으로만 나왔었다
(`_build_rent_road_address` 참고, 매매용 `_build_road_address`와 다른 함수임).

오피스텔 전월세는 매매와 달리 시군구명 필드가 estateAgentSggNm이 아니라 sggNm이다."""

_SUCCESS_CODES = {"00", "000"}


def _parse_area_floor(fields: dict[str, str], area_field: str) -> tuple[float, int | None]:
    area = float(fields[area_field]) if fields.get(area_field) else 0.0
    floor_raw = fields.get("floor", "")
    floor = int(floor_raw) if floor_raw.lstrip("-").isdigit() else None
    return area, floor


def _parse_amount(fields: dict[str, str], field: str) -> int:
    raw = fields.get(field, "").replace(",", "")
    return int(raw) if raw.isdigit() else 0


def _parse_deal_date(fields: dict[str, str]) -> str:
    deal_year = fields.get("dealYear", "")
    deal_month = fields.get("dealMonth", "")
    deal_day = fields.get("dealDay", "")
    if deal_year and deal_month and deal_day:
        return f"{deal_year}-{deal_month.zfill(2)}-{deal_day.zfill(2)}"
    return ""


def _base_row(
    *,
    apt_name: str,
    area: float,
    floor: int | None,
    fields: dict[str, str],
    legal_dong: str,
    road_address: str,
    property_type: str,
    deal_type: str,
    price: int = 0,
    deposit: int = 0,
    monthly_rent: int = 0,
) -> dict:
    return {
        "apt_name": apt_name,
        "price_10k_won": price,
        "deposit_10k_won": deposit,
        "monthly_rent_10k_won": monthly_rent,
        "area_m2": area,
        "floor": floor,
        "deal_date": _parse_deal_date(fields),
        "legal_dong": legal_dong,
        "road_address": road_address,
        "property_type": property_type,
        "deal_type": deal_type,
    }


def _build_rent_road_address(fields: dict[str, str], nm_key: str, bubun_key: str) -> str:
    """전월세 API 전용 - 여기서는 `roadnm` 필드 자체가 이미 "도로명 번지"까지 다
    포함한 완전한 문자열이다(예: "삼성로51길 37"). 매매 API의 `roadNm`이 도로명만
    주고 번지는 `roadNmBonbun`에 따로 있는 것과 다르다 - 이 차이를 모르고 매매와
    같은 방식으로 `roadnmbonbun`을 또 이어붙이면 "삼성로51길 37 37"처럼 번지가
    중복되어 지오코딩이 통째로 실패한다(실제로 겪은 버그 - 전월세가 항상 0건으로
    나왔었다). 그래서 bonbun은 아예 쓰지 않고 bubun(끝자리, 보통 0)만 필요할 때
    "-{bubun}"으로 덧붙인다.
    """
    road_nm = fields.get(nm_key, "").strip()
    if not road_nm:
        return ""
    road_bubun = fields.get(bubun_key, "").lstrip("0")
    return f"{road_nm}-{road_bubun}" if road_bubun else road_nm


def _build_road_address(fields: dict[str, str], nm_key: str, bonbun_key: str, bubun_key: str) -> str:
    road_nm = fields.get(nm_key, "")
    road_bonbun = fields.get(bonbun_key, "").lstrip("0")
    road_bubun = fields.get(bubun_key, "").lstrip("0")
    if not (road_nm and road_bonbun):
        return ""
    road_address = f"{road_nm} {road_bonbun}"
    if road_bubun:
        road_address += f"-{road_bubun}"
    return road_address


def _parse_apt_item(item: ET.Element) -> dict:
    fields = {child.tag: (child.text or "").strip() for child in item}
    price = _parse_amount(fields, "dealAmount")
    area, floor = _parse_area_floor(fields, "excluUseAr")
    road_address = _build_road_address(fields, "roadNm", "roadNmBonbun", "roadNmBubun")
    return _base_row(
        apt_name=fields.get("aptNm", ""),
        area=area,
        floor=floor,
        fields=fields,
        legal_dong=fields.get("umdNm", ""),
        road_address=road_address,
        property_type="아파트",
        deal_type="매매",
        price=price,
    )


def _parse_apt_rent_item(item: ET.Element) -> dict:
    fields = {child.tag: (child.text or "").strip() for child in item}
    deposit = _parse_amount(fields, "deposit")
    monthly_rent = _parse_amount(fields, "monthlyRent")
    area, floor = _parse_area_floor(fields, "excluUseAr")
    road_address = _build_rent_road_address(fields, "roadnm", "roadnmbubun")
    return _base_row(
        apt_name=fields.get("aptNm", ""),
        area=area,
        floor=floor,
        fields=fields,
        legal_dong=fields.get("umdNm", ""),
        road_address=road_address,
        property_type="아파트",
        deal_type="전월세",
        deposit=deposit,
        monthly_rent=monthly_rent,
    )


def _parse_offi_item(item: ET.Element) -> dict:
    """오피스텔 API는 도로명주소 필드가 없다 - 시군구명(estateAgentSggNm)+법정동
    (umdNm)+지번(jibun)으로 지번주소 문자열을 만들어서, 나머지 파이프라인(지오코딩
    기반 반경 필터링, 건축HUB PNU 변환)이 "road_address"라는 이름 그대로 재사용하게
    한다 - 실제로는 지번주소이지만 필드명을 통일해서 search.py 쪽 코드를 안 건드린다.
    """
    fields = {child.tag: (child.text or "").strip() for child in item}
    price = _parse_amount(fields, "dealAmount")
    area, floor = _parse_area_floor(fields, "excluUseAr")
    jibun_address = " ".join(
        part for part in [fields.get("estateAgentSggNm", ""), fields.get("umdNm", ""), fields.get("jibun", "")] if part
    )
    return _base_row(
        apt_name=fields.get("offiNm", ""),
        area=area,
        floor=floor,
        fields=fields,
        legal_dong=fields.get("umdNm", ""),
        road_address=jibun_address,
        property_type="오피스텔",
        deal_type="매매",
        price=price,
    )


def _parse_offi_rent_item(item: ET.Element) -> dict:
    """오피스텔 전월세는 매매와 달리 시군구명이 estateAgentSggNm이 아니라 sggNm이다."""
    fields = {child.tag: (child.text or "").strip() for child in item}
    deposit = _parse_amount(fields, "deposit")
    monthly_rent = _parse_amount(fields, "monthlyRent")
    area, floor = _parse_area_floor(fields, "excluUseAr")
    jibun_address = " ".join(
        part for part in [fields.get("sggNm", ""), fields.get("umdNm", ""), fields.get("jibun", "")] if part
    )
    return _base_row(
        apt_name=fields.get("offiNm", ""),
        area=area,
        floor=floor,
        fields=fields,
        legal_dong=fields.get("umdNm", ""),
        road_address=jibun_address,
        property_type="오피스텔",
        deal_type="전월세",
        deposit=deposit,
        monthly_rent=monthly_rent,
    )


def _parse_sh_item(item: ET.Element) -> dict:
    fields = {child.tag: (child.text or "").strip() for child in item}
    price = _parse_amount(fields, "dealAmount")
    area, _floor = _parse_area_floor(fields, "totalFloorAr")
    return _base_row(
        apt_name="",
        area=area,
        floor=None,
        fields=fields,
        legal_dong=fields.get("umdNm", ""),
        road_address="",
        property_type=fields.get("houseType", "") or "단독/다가구",
        deal_type="매매",
        price=price,
    )


def _parse_sh_rent_item(item: ET.Element) -> dict:
    fields = {child.tag: (child.text or "").strip() for child in item}
    deposit = _parse_amount(fields, "deposit")
    monthly_rent = _parse_amount(fields, "monthlyRent")
    area, _floor = _parse_area_floor(fields, "totalFloorAr")
    return _base_row(
        apt_name="",
        area=area,
        floor=None,
        fields=fields,
        legal_dong=fields.get("umdNm", ""),
        road_address="",
        property_type=fields.get("houseType", "") or "단독/다가구",
        deal_type="전월세",
        deposit=deposit,
        monthly_rent=monthly_rent,
    )


async def _fetch_items(
    url: str, lawd_cd: str, deal_ymd: str, client: httpx.AsyncClient, parse_item: Callable[[ET.Element], dict]
) -> list[dict]:
    api_key = get_setting("MOLIT_API_KEY")
    if not api_key:
        raise RuntimeError("MOLIT_API_KEY가 설정되지 않았습니다 (/settings에서 등록)")

    response = await client.get(
        url,
        params={"serviceKey": api_key, "LAWD_CD": lawd_cd, "DEAL_YMD": deal_ymd, "numOfRows": 1000, "pageNo": 1},
        timeout=30.0,
    )
    response.raise_for_status()

    root = ET.fromstring(response.text)
    result_code = root.findtext(".//resultCode")
    if result_code not in _SUCCESS_CODES:
        result_msg = root.findtext(".//resultMsg") or "알 수 없는 오류"
        raise RuntimeError(f"MOLIT API 오류({result_code}): {result_msg}")

    items = root.findall(".//items/item")
    return [parse_item(item) for item in items]


async def fetch_monthly_trades(lawd_cd: str, deal_ymd: str, client: httpx.AsyncClient) -> list[dict]:
    """지정한 법정동코드(5자리)+계약년월(YYYYMM)의 아파트 매매 실거래 전체를 가져온다.

    이 API 자체엔 주소/단지명 필터링 파라미터가 없어서, 특정 단지를 찾으려면
    이 함수가 반환한 그 시군구 한 달치 전체 거래를 호출부가 걸러야 한다.
    """
    return await _fetch_items(MOLIT_APT_TRADE_URL, lawd_cd, deal_ymd, client, _parse_apt_item)


async def fetch_monthly_officetel_trades(lawd_cd: str, deal_ymd: str, client: httpx.AsyncClient) -> list[dict]:
    """지정한 법정동코드+계약년월의 오피스텔 매매 실거래 전체를 가져온다."""
    return await _fetch_items(MOLIT_OFFI_TRADE_URL, lawd_cd, deal_ymd, client, _parse_offi_item)


async def fetch_monthly_sh_trades(lawd_cd: str, deal_ymd: str, client: httpx.AsyncClient) -> list[dict]:
    """지정한 법정동코드(5자리 시군구코드)+계약년월의 단독/다가구 매매 실거래 전체를
    가져온다. 시군구 전체이므로 특정 법정동(동)만 원하면 호출부가 `legal_dong`
    필드로 걸러야 한다."""
    return await _fetch_items(MOLIT_SH_TRADE_URL, lawd_cd, deal_ymd, client, _parse_sh_item)


async def fetch_monthly_apt_rent_trades(lawd_cd: str, deal_ymd: str, client: httpx.AsyncClient) -> list[dict]:
    """지정한 법정동코드+계약년월의 아파트 전월세 실거래 전체를 가져온다."""
    return await _fetch_items(MOLIT_APT_RENT_URL, lawd_cd, deal_ymd, client, _parse_apt_rent_item)


async def fetch_monthly_officetel_rent_trades(lawd_cd: str, deal_ymd: str, client: httpx.AsyncClient) -> list[dict]:
    """지정한 법정동코드+계약년월의 오피스텔 전월세 실거래 전체를 가져온다."""
    return await _fetch_items(MOLIT_OFFI_RENT_URL, lawd_cd, deal_ymd, client, _parse_offi_rent_item)


async def fetch_monthly_sh_rent_trades(lawd_cd: str, deal_ymd: str, client: httpx.AsyncClient) -> list[dict]:
    """지정한 법정동코드+계약년월의 단독/다가구 전월세 실거래 전체를 가져온다."""
    return await _fetch_items(MOLIT_SH_RENT_URL, lawd_cd, deal_ymd, client, _parse_sh_rent_item)
