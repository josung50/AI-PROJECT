import os

from dotenv import load_dotenv

from app.settings_store import load_settings

load_dotenv()

SETTINGS_KEYS = [
    "KAKAO_API_KEY",
    "NAVER_CLIENT_ID",
    "NAVER_CLIENT_SECRET",
    "MOLIT_API_KEY",
    "KAPT_API_KEY",
    "BUILDING_LEDGER_API_KEY",
]


def get_setting(key: str) -> str:
    """data/settings.json(런타임 오버라이드)을 우선, 없으면 환경변수를 쓴다.

    /settings 화면에서 값을 바꾸면 컨테이너 재시작 없이 다음 요청부터 바로 반영되어야
    하므로, 캐싱하지 않고 매 호출마다 파일을 다시 읽는다. 이 서비스는 트래픽이 크지
    않은 요약 조회용이라 파일 I/O 비용은 무시할 수준이다 - 트래픽이 커지면 그때
    TTL 캐시를 고려한다.
    """
    overrides = load_settings()
    value = overrides.get(key)
    if value:
        return value
    return os.environ.get(key, "")


def get_radius_defaults() -> tuple[float, int]:
    default_radius = float(os.environ.get("DEFAULT_RADIUS_KM", "1.0"))
    max_geocode = int(os.environ.get("MAX_GEOCODE_CALLS", "120"))
    return default_radius, max_geocode
