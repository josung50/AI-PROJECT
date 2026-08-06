import httpx

from app.config import get_setting

KAKAO_KEYWORD_SEARCH_URL = "https://dapi.kakao.com/v2/local/search/keyword.json"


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
