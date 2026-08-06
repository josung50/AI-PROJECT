import httpx

from app.config import get_setting

GEOCODE_URL = "https://maps.apigw.ntruss.com/map-geocode/v2/geocode"
REVERSE_GEOCODE_URL = "https://maps.apigw.ntruss.com/map-reversegeocode/v2/gc"


def _require_keys() -> dict[str, str]:
    client_id = get_setting("NAVER_CLIENT_ID")
    client_secret = get_setting("NAVER_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError("NAVER_CLIENT_ID/NAVER_CLIENT_SECRET이 설정되지 않았습니다 (/settings에서 등록)")
    return {"X-NCP-APIGW-API-KEY-ID": client_id, "X-NCP-APIGW-API-KEY": client_secret}


async def geocode(query: str, client: httpx.AsyncClient) -> tuple[float, float] | None:
    """도로명/지번 주소 문자열을 좌표(lat, lon)로 변환한다. 장소명은 인식하지 못한다."""
    response = await client.get(GEOCODE_URL, headers=_require_keys(), params={"query": query}, timeout=10.0)
    response.raise_for_status()
    addresses = response.json().get("addresses", [])
    if not addresses:
        return None
    return float(addresses[0]["y"]), float(addresses[0]["x"])


async def reverse_geocode_legal_dong(lat: float, lon: float, client: httpx.AsyncClient) -> dict | None:
    """좌표 -> 법정동코드.

    orders=legalcode로 결과를 받으면 응답의 results[].code.id가 10자리 법정동코드다
    (앞 5자리가 MOLIT/kapt API에서 쓰는 시군구코드 LAWD_CD와 같다). 이 스키마는
    네이버 공식 문서 구조를 근거로 작성했지만 실제 응답으로 검증하지 못했으니,
    첫 실제 호출 결과를 반드시 로그로 확인하고 필요하면 파싱 경로를 조정할 것
    (README "알려진 리스크" 참고).
    """
    response = await client.get(
        REVERSE_GEOCODE_URL,
        headers=_require_keys(),
        params={"coords": f"{lon},{lat}", "orders": "legalcode", "output": "json"},
        timeout=10.0,
    )
    response.raise_for_status()
    results = response.json().get("results", [])
    legal = next((r for r in results if r.get("name") == "legalcode"), None)
    if not legal:
        return None

    region = legal.get("region", {})
    name_parts = [region.get(f"area{i}", {}).get("name", "") for i in range(1, 4)]
    return {
        "legal_dong_name": " ".join(part for part in name_parts if part),
        "bjd_code": legal.get("code", {}).get("id", ""),
    }
