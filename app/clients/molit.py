import xml.etree.ElementTree as ET

import httpx

from app.config import get_setting

MOLIT_TRADE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
"""국토교통부 아파트매매 실거래가 XML API. 이 프로젝트의 자매 저장소
(OGD_Integrated View, vendor/A2A-MCP-RealEstate)에서 이미 검증되어 운영 중인
엔드포인트라 별도 확인 없이 그대로 가져왔다. 파라미터는 LAWD_CD(5자리 시군구코드)
+ DEAL_YMD(계약년월, YYYYMM) 뿐이고 주소/단지명 필터링은 지원하지 않는다 -
특정 단지를 찾으려면 이 함수가 반환한 그 시군구 한 달치 전체 거래를 호출부가
아파트명/도로명으로 걸러야 한다."""

_SUCCESS_CODES = {"00", "000"}


def _parse_item(item: ET.Element) -> dict:
    fields = {child.tag: (child.text or "").strip() for child in item}

    price_raw = fields.get("dealAmount", "").replace(",", "")
    price = int(price_raw) if price_raw.isdigit() else 0
    area = float(fields["excluUseAr"]) if fields.get("excluUseAr") else 0.0
    floor_raw = fields.get("floor", "")
    floor = int(floor_raw) if floor_raw.lstrip("-").isdigit() else None

    road_nm = fields.get("roadNm", "")
    road_bonbun = fields.get("roadNmBonbun", "").lstrip("0")
    road_bubun = fields.get("roadNmBubun", "").lstrip("0")
    road_address = ""
    if road_nm and road_bonbun:
        road_address = f"{road_nm} {road_bonbun}"
        if road_bubun:
            road_address += f"-{road_bubun}"

    deal_year = fields.get("dealYear", "")
    deal_month = fields.get("dealMonth", "")
    deal_day = fields.get("dealDay", "")
    deal_date = (
        f"{deal_year}-{deal_month.zfill(2)}-{deal_day.zfill(2)}" if deal_year and deal_month and deal_day else ""
    )

    return {
        "apt_name": fields.get("aptNm", ""),
        "price_10k_won": price,
        "area_m2": area,
        "floor": floor,
        "deal_date": deal_date,
        "legal_dong": fields.get("umdNm", ""),
        "road_address": road_address,
    }


async def fetch_monthly_trades(lawd_cd: str, deal_ymd: str, client: httpx.AsyncClient) -> list[dict]:
    """지정한 법정동코드(5자리)+계약년월(YYYYMM)의 아파트 매매 실거래 전체를 가져온다."""
    api_key = get_setting("MOLIT_API_KEY")
    if not api_key:
        raise RuntimeError("MOLIT_API_KEY가 설정되지 않았습니다 (/settings에서 등록)")

    response = await client.get(
        MOLIT_TRADE_URL,
        params={
            "serviceKey": api_key,
            "LAWD_CD": lawd_cd,
            "DEAL_YMD": deal_ymd,
            "numOfRows": 1000,
            "pageNo": 1,
        },
        timeout=30.0,
    )
    response.raise_for_status()

    root = ET.fromstring(response.text)
    result_code = root.findtext(".//resultCode")
    if result_code not in _SUCCESS_CODES:
        result_msg = root.findtext(".//resultMsg") or "알 수 없는 오류"
        raise RuntimeError(f"MOLIT API 오류({result_code}): {result_msg}")

    items = root.findall(".//items/item")
    return [_parse_item(item) for item in items]
