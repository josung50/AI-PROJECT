from fastapi import APIRouter, Request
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
async def update_settings(request: Request) -> HTMLResponse:
    # SETTINGS_KEYS 기준으로 폼을 읽는다 - 키를 하나 더 추가할 때 이 파일을 손대지
    # 않아도 되도록(app/config.py 한 곳만 고치면 됨) 개별 Form(...) 파라미터로
    # 나열하지 않는다. 빈 칸으로 제출된 필드는 "값 유지"로 간주하고 덮어쓰지 않는다.
    form = await request.form()
    to_save = {key: str(form.get(key, "")).strip() for key in SETTINGS_KEYS}
    to_save = {key: value for key, value in to_save.items() if value}
    save_settings(to_save)

    values = {key: mask(get_setting(key)) for key in SETTINGS_KEYS}
    return templates.TemplateResponse(request, "settings.html", {"values": values, "saved": True})
