import re

_SUFFIXES = ("아파트", "apt", "APT")


def normalize_apt_name(name: str) -> str:
    """아파트명 비교용 정규화.

    실거래 API의 "아파트명"과 kapt API의 "kaptName"은 같은 단지라도 공백이나
    "아파트" 접미사 유무가 다를 수 있다(예: "래미안 강남" vs "래미안강남아파트") -
    두 소스를 이름으로 매칭하려면 반드시 이 정규화를 거쳐야 한다.
    """
    if not name:
        return ""
    cleaned = re.sub(r"\s+", "", name)
    for suffix in _SUFFIXES:
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]
            break
    return cleaned.lower()


def find_best_match(target_name: str, candidates: list[dict], name_key: str = "kapt_name") -> dict | None:
    """정규화한 이름이 완전히 같은 후보를 우선 채택하고, 없으면 부분열 포함 관계로 폴백한다.

    완전일치가 없다고 그냥 실패 처리하면 "래미안강남" vs "래미안강남1차"처럼 흔한
    표기 차이에도 매칭이 통째로 깨지므로, 부분열 포함을 2차 기준으로 둔다. 다만 이
    폴백은 오탐 가능성이 있으므로(예: "자이" 계열 단지가 여러 개인 지역) 후보가
    여러 개면 첫 번째를 기계적으로 채택한다는 한계가 있다 - 정밀도가 중요해지면
    rapidfuzz 같은 라이브러리로 교체를 검토할 것.
    """
    target = normalize_apt_name(target_name)
    if not target:
        return None

    exact = [c for c in candidates if normalize_apt_name(c.get(name_key, "")) == target]
    if exact:
        return exact[0]

    partial = [
        c
        for c in candidates
        if target in normalize_apt_name(c.get(name_key, "")) or normalize_apt_name(c.get(name_key, "")) in target
    ]
    return partial[0] if partial else None
