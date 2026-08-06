from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.config import SETTINGS_KEYS, get_setting
from app.settings_store import mask, save_settings

router = APIRouter(tags=["settings"])
templates = Jinja2Templates(directory="templates")


@router.get("/settings", response_class=HTMLResponse)
def view_settings(request: Request) -> HTMLResponse:
    values = {key: mask(get_setting(key)) for key in SETTINGS_KEYS}
    return templates.TemplateResponse(request, "settings.html", {"values": values, "saved": False})


@router.post("/settings", response_class=HTMLResponse)
def update_settings(
    request: Request,
    KAKAO_API_KEY: str = Form(""),
    NAVER_CLIENT_ID: str = Form(""),
    NAVER_CLIENT_SECRET: str = Form(""),
    MOLIT_API_KEY: str = Form(""),
    KAPT_API_KEY: str = Form(""),
) -> HTMLResponse:
    submitted = {
        "KAKAO_API_KEY": KAKAO_API_KEY,
        "NAVER_CLIENT_ID": NAVER_CLIENT_ID,
        "NAVER_CLIENT_SECRET": NAVER_CLIENT_SECRET,
        "MOLIT_API_KEY": MOLIT_API_KEY,
        "KAPT_API_KEY": KAPT_API_KEY,
    }
    # 빈 칸으로 제출된 필드는 "값 유지"로 간주하고 덮어쓰지 않는다 -
    # 키 하나만 교체하고 싶을 때 나머지를 매번 다시 입력하지 않아도 되게 하기 위해서.
    to_save = {key: value for key, value in submitted.items() if value.strip()}
    save_settings(to_save)

    values = {key: mask(get_setting(key)) for key in SETTINGS_KEYS}
    return templates.TemplateResponse(request, "settings.html", {"values": values, "saved": True})
