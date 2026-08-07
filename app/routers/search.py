import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.config import get_radius_defaults, get_setting
from app.models.schemas import SearchRequest, SearchResponse
from app.services.search import run_search

router = APIRouter()
templates = Jinja2Templates(directory="templates")

# ValueError: 검색 조건 누락(쿼리도 좌표도 없음). RuntimeError: 이 서비스가 던지는
# 키 미설정 등 설정 오류. httpx.HTTPStatusError/RequestError: 카카오/네이버/MOLIT/kapt
# 쪽 4xx·5xx 또는 연결 실패 - 안 잡으면 프런트에 생 500이 그대로 노출된다.
_UPSTREAM_ERRORS = (ValueError, RuntimeError, httpx.HTTPStatusError, httpx.RequestError)


def _error_detail(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"외부 API 오류: {exc.request.url.host} 가 {exc.response.status_code}를 반환했습니다"
    if isinstance(exc, httpx.RequestError):
        return f"외부 API 연결 실패: {exc.request.url.host}"
    return str(exc)


@router.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    default_radius, _ = get_radius_defaults()
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            # Naver Maps JS SDK의 ncpClientId는 브라우저에 공개되는 값으로 설계되어
            # 있다(도메인 제한으로 보호) - 서버 전용인 NAVER_CLIENT_SECRET과는 다르다.
            "naver_client_id": get_setting("NAVER_CLIENT_ID"),
            "default_radius_km": default_radius,
        },
    )


@router.post("/api/search", response_model=SearchResponse)
async def api_search(payload: SearchRequest) -> dict:
    try:
        return await run_search(
            query=payload.query,
            lat=payload.lat,
            lon=payload.lon,
            start_date=payload.start_date,
            end_date=payload.end_date,
            radius_km=payload.radius_km,
            include_officetel=payload.include_officetel,
            include_house=payload.include_house,
            include_rent=payload.include_rent,
        )
    except _UPSTREAM_ERRORS as exc:
        status_code = 400 if isinstance(exc, ValueError) else 502
        raise HTTPException(status_code=status_code, detail=_error_detail(exc)) from exc
