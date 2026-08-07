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

_SUCCESS_CODES = {"00", "000"}


def _parse_price_area_floor(fields: dict[str, str]) -> tuple[int, float, int | None]:
    price_raw = fields.get("dealAmount", "").replace(",", "")
    price = int(price_raw) if price_raw.isdigit() else 0
    area = float(fields["excluUseAr"]) if fields.get("excluUseAr") else 0.0
    floor_raw = fields.get("floor", "")
    floor = int(floor_raw) if floor_raw.lstrip("-").isdigit() else None
    return price, area, floor


def _parse_deal_date(fields: dict[str, str]) -> str:
    deal_year = fields.get("dealYear", "")
    deal_month = fields.get("dealMonth", "")
    deal_day = fields.get("dealDay", "")
    if deal_year and deal_month and deal_day:
        return f"{deal_year}-{deal_month.zfill(2)}-{deal_day.zfill(2)}"
    return ""


def _parse_apt_item(item: ET.Element) -> dict:
    fields = {child.tag: (child.text or "").strip() for child in item}
    price, area, floor = _parse_price_area_floor(fields)

    road_nm = fields.get("roadNm", "")
    road_bonbun = fields.get("roadNmBonbun", "").lstrip("0")
    road_bubun = fields.get("roadNmBubun", "").lstrip("0")
    road_address = ""
    if road_nm and road_bonbun:
        road_address = f"{road_nm} {road_bonbun}"
        if road_bubun:
            road_address += f"-{road_bubun}"

    return {
        "apt_name": fields.get("aptNm", ""),
        "price_10k_won": price,
        "area_m2": area,
        "floor": floor,
        "deal_date": _parse_deal_date(fields),
        "legal_dong": fields.get("umdNm", ""),
        "road_address": road_address,
        "property_type": "아파트",
    }


def _parse_offi_item(item: ET.Element) -> dict:
    """오피스텔 API는 도로명주소 필드가 없다 - 시군구명(estateAgentSggNm)+법정동
    (umdNm)+지번(jibun)으로 지번주소 문자열을 만들어서, 나머지 파이프라인(지오코딩
    기반 반경 필터링, 건축HUB PNU 변환)이 "road_address"라는 이름 그대로 재사용하게
    한다 - 실제로는 지번주소이지만 필드명을 통일해서 search.py 쪽 코드를 안 건드린다.
    """
    fields = {child.tag: (child.text or "").strip() for child in item}
    price, area, floor = _parse_price_area_floor(fields)

    sgg_name = fields.get("estateAgentSggNm", "")
    dong_name = fields.get("umdNm", "")
    jibun = fields.get("jibun", "")
    jibun_address = " ".join(part for part in [sgg_name, dong_name, jibun] if part)

    return {
        "apt_name": fields.get("offiNm", ""),
        "price_10k_won": price,
        "area_m2": area,
        "floor": floor,
        "deal_date": _parse_deal_date(fields),
        "legal_dong": dong_name,
        "road_address": jibun_address,
        "property_type": "오피스텔",
    }


def _parse_sh_item(item: ET.Element) -> dict:
    fields = {child.tag: (child.text or "").strip() for child in item}
    price_raw = fields.get("dealAmount", "").replace(",", "")
    price = int(price_raw) if price_raw.isdigit() else 0
    area = float(fields["totalFloorAr"]) if fields.get("totalFloorAr") else 0.0

    return {
        "apt_name": "",
        "price_10k_won": price,
        "area_m2": area,
        "floor": None,
        "deal_date": _parse_deal_date(fields),
        "legal_dong": fields.get("umdNm", ""),
        "road_address": "",
        "property_type": fields.get("houseType", "") or "단독/다가구",
    }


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
