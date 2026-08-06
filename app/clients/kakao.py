import httpx

from app.config import get_setting

KAKAO_KEYWORD_SEARCH_URL = "https://dapi.kakao.com/v2/local/search/keyword.json"
KAKAO_ADDRESS_SEARCH_URL = "https://dapi.kakao.com/v2/local/search/address.json"


async def resolve_to_road_address(query: str, client: httpx.AsyncClient) -> str | None:
    """아파트명 등 장소명을 도로명주소로 정규화한다.

    네이버 지오코더는 도로명/지번 주소 문자열만 인식하고 장소명(단지명) 검색을
    지원하지 않는다 - 그래서 사용자가 "은마아파트"처럼 단지명만 입력했을 때는
    반드시 이 함수를 먼저 거쳐서 도로명주소로 바꿔야 이후 네이버 지오코딩이 성공한다.
    도로명주소가 이미 입력된 경우에도 표기 정규화 효과가 있어 그대로 태운다.
    """
    api_key = get_setting("KAKAO_API_KEY")
    if not api_key:
        raise RuntimeError("KAKAO_API_KEY가 설정되지 않았습니다 (/settings에서 등록)")

    response = await client.get(
        KAKAO_KEYWORD_SEARCH_URL,
        headers={"Authorization": f"KakaoAK {api_key}"},
        params={"query": query},
        timeout=10.0,
    )
    response.raise_for_status()
    documents = response.json().get("documents", [])
    if not documents:
        return None
    return documents[0].get("road_address_name") or documents[0].get("address_name")


async def resolve_jibun(road_address: str, client: httpx.AsyncClient) -> dict | None:
    """도로명주소를 지번(PNU) 구성요소로 변환한다.

    건축HUB 건축물대장 API(총괄표제부)는 법정동코드+지번(대지구분/번/지)으로
    조회하지, 도로명주소나 kaptCode로는 조회가 안 된다. 카카오의 "주소검색"
    엔드포인트(키워드검색과는 다른 엔드포인트 - resolve_to_road_address가 쓰는
    키워드검색 응답에는 이 정보가 없다)는 정확한 도로명/지번 주소 문자열을 넣으면
    응답의 `address` 객체에 `b_code`(10자리 법정동코드)와
    `main_address_no`/`sub_address_no`(번/지)를 이미 포함해서 주므로, 이 프로젝트
    안에 별도 주소↔PNU 변환 API를 추가할 필요가 없다.
    """
    api_key = get_setting("KAKAO_API_KEY")
    if not api_key:
        raise RuntimeError("KAKAO_API_KEY가 설정되지 않았습니다 (/settings에서 등록)")

    response = await client.get(
        KAKAO_ADDRESS_SEARCH_URL,
        headers={"Authorization": f"KakaoAK {api_key}"},
        params={"query": road_address},
        timeout=10.0,
    )
    response.raise_for_status()
    documents = response.json().get("documents", [])
    if not documents:
        return None

    addr = documents[0].get("address")
    if not addr:
        return None
    b_code = addr.get("b_code", "")
    if len(b_code) != 10:
        return None

    return {
        "sigungu_cd": b_code[:5],
        "bjdong_cd": b_code[5:],
        "plat_gb_cd": "1" if addr.get("mountain_yn") == "Y" else "0",
        "bun": (addr.get("main_address_no") or "0").zfill(4),
        "ji": (addr.get("sub_address_no") or "0").zfill(4),
    }
