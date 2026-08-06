import asyncio
from datetime import datetime, timedelta
from math import atan2, cos, radians, sin, sqrt

import httpx

from app.clients import kapt, molit, naver
from app.config import get_radius_defaults
from app.services.matching import normalize_apt_name

_EARTH_RADIUS_KM = 6371.0
_KAPT_UNAVAILABLE_WARNING = "공급면적/용적률/건폐율은 이 서비스에서 제공되지 않습니다 (설계 단계에서 확인된 한계)"
_STALE_COMPLEX_WARNING = (
    "최근 실거래가 없는 단지는 좌표를 추정할 방법이 없어 반경 계산에서 누락될 수 있습니다 "
    "(kapt API 응답에 좌표 필드가 있는지 재확인되면 이 한계는 해소 가능 - README 참고)"
)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * atan2(sqrt(a), sqrt(1 - a))


async def build_radius_summary(lat: float, lon: float, radius_km: float | None, months: int = 12) -> dict:
    """흐름 B: 좌표+반경 -> 반경 내 단지 실거래 요약 + 건축물정보 합산.

    실거래/kapt 데이터 모두 좌표가 없어서, 반경 판정은 "실거래가 있는 도로명만
    지오코딩해서 거리 계산"하는 방식에 의존한다 - vendor MCP 서버의
    get_nearby_apartment_transactions가 쓰던 우선순위/중복제거 로직과 동일한 이유로
    지오코딩 호출을 도로명 단위로 묶어서 상한(max_geocode) 안에서 처리한다.
    """
    default_radius, max_geocode = get_radius_defaults()
    radius_km = radius_km or default_radius
    limitations = [_STALE_COMPLEX_WARNING, _KAPT_UNAVAILABLE_WARNING]

    async with httpx.AsyncClient() as client:
        legal = await naver.reverse_geocode_legal_dong(lat, lon, client)
        if not legal or not legal.get("bjd_code"):
            return {
                "center": {"lat": lat, "lon": lon, "legal_dong": None},
                "complex_count": 0,
                "complexes": [],
                "aggregate": {"total_household_count": None, "builder_distribution": {}},
                "limitations": ["좌표에서 법정동코드를 확인하지 못했습니다"],
            }
        bjd_code = legal["bjd_code"]
        lawd_cd = bjd_code[:5]

        deal_ymd_list = [(datetime.now() - timedelta(days=30 * i)).strftime("%Y%m") for i in range(months)]
        monthly_results = await asyncio.gather(
            *(molit.fetch_monthly_trades(lawd_cd, ymd, client) for ymd in deal_ymd_list),
            return_exceptions=True,
        )
        all_trades: list[dict] = []
        for result in monthly_results:
            if isinstance(result, list):
                all_trades.extend(result)

        # 같은 건물(도로명 동일)의 중복 거래는 지오코딩을 한 번만 하도록 도로명 기준으로 묶는다.
        by_road: dict[str, dict] = {}
        for trade in all_trades:
            if trade["road_address"]:
                by_road.setdefault(trade["road_address"], trade)
        road_candidates = list(by_road.items())[:max_geocode]

        semaphore = asyncio.Semaphore(10)

        async def _geocode(road: str):
            async with semaphore:
                coords = await naver.geocode(road, client)
                return road, coords

        geocoded_pairs = await asyncio.gather(*(_geocode(road) for road, _ in road_candidates))
        geocoded: dict[str, tuple[float, float]] = {road: coords for road, coords in geocoded_pairs if coords}

        nearby_trades = []
        for trade in all_trades:
            coords = geocoded.get(trade["road_address"])
            if not coords:
                continue
            distance_km = _haversine_km(lat, lon, coords[0], coords[1])
            if distance_km <= radius_km:
                nearby_trades.append(trade)

        groups: dict[str, list[dict]] = {}
        for trade in nearby_trades:
            key = normalize_apt_name(trade["apt_name"]) or trade["road_address"]
            groups.setdefault(key, []).append(trade)

        complex_list: list[dict] = []
        try:
            complex_list = await kapt.fetch_complex_list(bjd_code, client)
        except RuntimeError as exc:
            limitations.append(str(exc))

        complexes = []
        household_counts: list[int] = []
        builder_distribution: dict[str, int] = {}
        for key, trades in groups.items():
            prices = [t["price_10k_won"] for t in trades]
            tx_summary = {
                "period": f"최근 {months}개월",
                "count": len(trades),
                "avg_price_10k_won": round(sum(prices) / len(prices), 1),
                "avg_price_per_pyeong": None,
                "recent": [],
            }

            matched = next((c for c in complex_list if normalize_apt_name(c.get("kapt_name", "")) == key), None)
            basis = None
            if matched and matched.get("kapt_code"):
                try:
                    basis = await kapt.fetch_complex_basis(matched["kapt_code"], client)
                except RuntimeError as exc:
                    limitations.append(str(exc))

            display_name = basis["kapt_name"] if basis else trades[0]["apt_name"]
            complexes.append(
                {
                    "kapt_name": display_name,
                    "household_count": basis["household_count"] if basis else None,
                    "transaction_summary": tx_summary,
                }
            )
            if basis and basis.get("household_count"):
                household_counts.append(basis["household_count"])
            if basis and basis.get("builder"):
                builder_distribution[basis["builder"]] = builder_distribution.get(basis["builder"], 0) + 1

        aggregate = {
            "total_household_count": sum(household_counts) if household_counts else None,
            "avg_completion_year": None,
            "builder_distribution": builder_distribution,
            "transaction_avg_price_per_pyeong": _avg_price_per_pyeong(nearby_trades),
        }

        return {
            "center": {"lat": lat, "lon": lon, "legal_dong": legal.get("legal_dong_name")},
            "complex_count": len(complexes),
            "complexes": complexes,
            "aggregate": aggregate,
            "limitations": limitations,
        }


def _avg_price_per_pyeong(trades: list[dict]) -> float | None:
    values = [(t["price_10k_won"] * 10000) / (t["area_m2"] / 3.3058) for t in trades if t["area_m2"] > 0]
    return round(sum(values) / len(values)) if values else None
