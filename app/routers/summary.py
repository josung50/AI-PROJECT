import httpx
from fastapi import APIRouter, HTTPException, Query

from app.models.schemas import RadiusSummaryResponse, SummaryResponse
from app.services import radius_lookup, text_lookup

router = APIRouter(tags=["summary"])

# RuntimeError: 이 서비스가 직접 던지는 "키 미설정" 등 설정 오류.
# httpx.HTTPStatusError: 카카오/네이버/MOLIT/kapt가 4xx/5xx를 반환한 경우
#   (키 오류, 요청 한도 초과, 상대 서버 장애 등) - 이걸 안 잡으면 응답 본문 없는
#   생 500 트레이스백이 클라이언트에 노출된다.
# httpx.RequestError: 상대 서버에 연결 자체가 안 되는 경우(타임아웃, DNS 등).
_UPSTREAM_ERRORS = (RuntimeError, httpx.HTTPStatusError, httpx.RequestError)


def _upstream_error_detail(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"외부 API 오류: {exc.request.url.host} 가 {exc.response.status_code}를 반환했습니다"
    if isinstance(exc, httpx.RequestError):
        return f"외부 API 연결 실패: {exc.request.url.host}"
    return str(exc)


@router.get("/summary", response_model=SummaryResponse)
async def get_summary(
    query: str = Query(..., description="아파트명 또는 도로명주소"),
    months: int = Query(12, ge=1, le=36, description="실거래 조회 개월수 (오늘 기준 역산)"),
) -> dict:
    try:
        return await text_lookup.build_summary(query, months=months)
    except _UPSTREAM_ERRORS as exc:
        raise HTTPException(status_code=502, detail=_upstream_error_detail(exc)) from exc


@router.get("/summary/radius", response_model=RadiusSummaryResponse)
async def get_radius_summary(
    lat: float = Query(..., description="중심 위도"),
    lon: float = Query(..., description="중심 경도"),
    radius_km: float | None = Query(None, gt=0, description="검색 반경(km). 생략 시 DEFAULT_RADIUS_KM 사용"),
    months: int = Query(12, ge=1, le=36, description="실거래 조회 개월수"),
) -> dict:
    try:
        return await radius_lookup.build_radius_summary(lat, lon, radius_km, months=months)
    except _UPSTREAM_ERRORS as exc:
        raise HTTPException(status_code=502, detail=_upstream_error_detail(exc)) from exc
