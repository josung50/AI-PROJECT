import json
from pathlib import Path

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "data" / "settings.json"

MANAGED_KEYS = [
    "KAKAO_API_KEY",
    "NAVER_CLIENT_ID",
    "NAVER_CLIENT_SECRET",
    "MOLIT_API_KEY",
    "KAPT_API_KEY",
    "BUILDING_LEDGER_API_KEY",
]


def load_settings() -> dict[str, str]:
    """data/settings.json을 읽는다. /settings 화면에서 저장한 런타임 오버라이드값이다.

    파일이 없거나 깨져있으면 빈 dict를 반환해 환경변수만으로도 정상 동작하게 한다
    (컨테이너 최초 기동 시에는 이 파일이 아예 없는 게 정상 상태).
    """
    if not SETTINGS_PATH.exists():
        return {}
    try:
        return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_settings(values: dict[str, str]) -> None:
    """전달받은 키만 골라서 기존 설정 위에 병합 저장한다 (부분 갱신 지원)."""
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    current = load_settings()
    current.update({k: v for k, v in values.items() if k in MANAGED_KEYS})
    SETTINGS_PATH.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")


def mask(value: str) -> str:
    """설정화면에 값 원문을 그대로 노출하지 않기 위한 마스킹."""
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}{'*' * (len(value) - 8)}{value[-4:]}"
