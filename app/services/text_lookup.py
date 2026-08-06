import asyncio
from datetime import datetime, timedelta

import httpx

from app.clients import kakao, kapt, molit, naver
from app.services.matching import find_best_match

_KAPT_UNAVAILABLE_WARNING = "공급면적/용적률/건폐율은 이 서비스에서 제공되지 않습니다 (설계 단계에서 확인된 한계)"


async def build_summary(query: str, months: int = 12) -> dict:
    """흐름 A: 아파트명 또는 도로명주소 입력 -> 실거래 요약 + 건축물(단지) 기본정보.

    각 단계는 실패해도 지금까지 얻은 결과는 최대한 반환하고, 실패 사유는
    warnings에 담는다 (완전 실패 대신 부분 성공을 우선한다).
    """
    async with httpx.AsyncClient() as client:
        road_address = await kakao.resolve_to_road_address(query, client)
        if not road_address:
            return {
                "resolved_address": None,
                "matched_complex": None,
                "transactions": None,
                "warnings": [f"'{query}'로 주소를 찾을 수 없습니다"],
            }

        coords = await naver.geocode(road_address, client)
        if not coords:
            return {
                "resolved_address": road_address,
                "matched_complex": None,
                "transactions": None,
                "warnings": ["주소는 찾았지만 좌표 변환(지오코딩)에 실패했습니다"],
            }

        legal = await naver.reverse_geocode_legal_dong(coords[0], coords[1], client)
        if not legal or not legal.get("bjd_code"):
            return {
                "resolved_address": road_address,
                "matched_complex": None,
                "transactions": None,
                "warnings": ["좌표에서 법정동코드를 확인하지 못했습니다"],
            }
        bjd_code = legal["bjd_code"]
        lawd_cd = bjd_code[:5]

        warnings: list[str] = []

        deal_ymd_list = [(datetime.now() - timedelta(days=30 * i)).strftime("%Y%m") for i in range(months)]
        monthly_results = await asyncio.gather(
            *(molit.fetch_monthly_trades(lawd_cd, ymd, client) for ymd in deal_ymd_list),
            return_exceptions=True,
        )
        all_trades: list[dict] = []
        for result in monthly_results:
            if isinstance(result, Exception):
                warnings.append(f"실거래 월별 조회 중 일부 실패: {result}")
            else:
                all_trades.extend(result)

        target_road_tokens = road_address.split()[-2:]
        matched_trades = [
            t
            for t in all_trades
            if t["road_address"] and any(token in t["road_address"] for token in target_road_tokens)
        ]
        if not matched_trades:
            warnings.append(f"최근 {months}개월 내 이 주소의 실거래가 없습니다")

        matched_complex = None
        try:
            complex_list = await kapt.fetch_complex_list(bjd_code, client)
            name_hint = matched_trades[0]["apt_name"] if matched_trades else query
            best = find_best_match(name_hint, complex_list)
            if best and best.get("kapt_code"):
                matched_complex = await kapt.fetch_complex_basis(best["kapt_code"], client)
        except RuntimeError as exc:
            warnings.append(str(exc))
        if not matched_complex:
            warnings.append("공동주택 단지 기본정보(kapt)를 이름으로 매칭하지 못했습니다")

        warnings.append(_KAPT_UNAVAILABLE_WARNING)

        transactions_summary = None
        if matched_trades:
            prices = [t["price_10k_won"] for t in matched_trades]
            recent = sorted(matched_trades, key=lambda t: t["deal_date"], reverse=True)[:10]
            transactions_summary = {
                "period": f"최근 {months}개월",
                "count": len(matched_trades),
                "avg_price_10k_won": round(sum(prices) / len(prices), 1),
                "avg_price_per_pyeong": _avg_price_per_pyeong(matched_trades),
                "recent": [
                    {
                        "date": t["deal_date"],
                        "price_10k_won": t["price_10k_won"],
                        "area_m2": t["area_m2"],
                        "floor": t["floor"],
                    }
                    for t in recent
                ],
            }

        return {
            "resolved_address": road_address,
            "matched_complex": matched_complex,
            "transactions": transactions_summary,
            "warnings": warnings,
        }


def _avg_price_per_pyeong(trades: list[dict]) -> float | None:
    values = [(t["price_10k_won"] * 10000) / (t["area_m2"] / 3.3058) for t in trades if t["area_m2"] > 0]
    return round(sum(values) / len(values)) if values else None
