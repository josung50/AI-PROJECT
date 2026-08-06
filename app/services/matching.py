import re

_SUFFIXES = ("아파트", "apt", "APT")
_PAREN_CHARS = re.compile(r"[()（）]")


def normalize_apt_name(name: str, strip_prefix: str = "") -> str:
    """아파트명 비교용 정규화.

    실거래 API의 "아파트명"과 kapt API의 "kaptName"은 같은 단지라도 표기가
    상당히 다를 수 있다는 게 실제 검색으로 확인됐다 (예: 풍무동의 한 단지가
    MOLIT엔 "양도마을(서해그랑블)"로, kapt엔 "풍무양도마을서해"로 등록되어
    있다). 두 가지 차이를 처리한다:
    - 괄호 문자만 제거하고 안의 내용(주로 시공사 브랜드 병기)은 그대로 둔다
      → "양도마을(서해그랑블)" -> "양도마을서해그랑블". 내용까지 지워버리면
      "고창마을(반도유보라)"와 "고창마을(신영지웰)"처럼 괄호 안 내용으로만
      구분되는 서로 다른 단지가 하나로 뭉쳐버려서(실제로 같은 택지지구에
      이런 케이스가 여러 개 있었다) 안 된다 - 문자만 벗겨서 kapt가 붙이는
      무공백 표기("양도마을서해")와 부분열로라도 겹치게만 만든다.
    - kapt가 종종 붙이는 법정동 이름 접두어 제거. 어떤 접두어를 뗄지는
      호출부가 현재 검색 중인 법정동명에서 뽑아 `strip_prefix`로 넘겨준다
      (`dong_prefix_from_legal_name` 참고) - "풍무양도마을서해"에서 "풍무"를
      떼면 "양도마을서해"가 되어 위 "양도마을서해그랑블"과 부분열로 겹친다.
    공백이나 "아파트" 접미사 유무 차이(예: "래미안 강남" vs "래미안강남아파트")도
    함께 처리한다.
    """
    if not name:
        return ""
    cleaned = _PAREN_CHARS.sub("", name)
    cleaned = re.sub(r"\s+", "", cleaned)
    for suffix in _SUFFIXES:
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]
            break
    if strip_prefix and cleaned.startswith(strip_prefix):
        cleaned = cleaned[len(strip_prefix) :]
    return cleaned.lower()


def dong_prefix_from_legal_name(legal_dong_name: str) -> str:
    """"경기도 김포시 풍무동" -> "풍무".

    kapt 단지명이 법정동 이름을 접두어로 붙이는 관행("풍무자이1단지" 등)을
    역이용해서, 비교 전에 그 접두어를 떼어내기 위한 값을 뽑는다. 마지막
    토큰이 "동"으로 끝나지 않는 경우(리/가 등)는 이 관행이 적용 안 될
    가능성이 높아 빈 문자열을 반환해 안전하게 아무것도 안 뗀다.
    """
    if not legal_dong_name:
        return ""
    tokens = legal_dong_name.split()
    if not tokens:
        return ""
    last = tokens[-1]
    if last.endswith("동") and len(last) > 1:
        return last[:-1]
    return ""


def find_best_match(
    target_name: str, candidates: list[dict], name_key: str = "kapt_name", dong_prefix: str = ""
) -> dict | None:
    """정규화한 이름이 완전히 같은 후보를 우선 채택하고, 없으면 부분열 포함 관계로 폴백한다.

    완전일치가 없다고 그냥 실패 처리하면 "래미안강남" vs "래미안강남1차"처럼 흔한
    표기 차이에도 매칭이 통째로 깨지므로, 부분열 포함을 2차 기준으로 둔다. 다만 이
    폴백은 오탐 가능성이 있으므로(예: "자이" 계열 단지가 여러 개인 지역) 후보가
    여러 개면 첫 번째를 기계적으로 채택한다는 한계가 있다 - 정밀도가 중요해지면
    rapidfuzz 같은 라이브러리로 교체를 검토할 것.

    dong_prefix는 후보(kapt 쪽) 이름에만 적용한다 - MOLIT "아파트명"은 법정동
    접두어를 붙이는 관행이 없어서 target에 적용하면 오히려 다른 단지와 잘못
    겹칠 위험만 생긴다.
    """
    target = normalize_apt_name(target_name)
    if not target:
        return None

    exact = [c for c in candidates if normalize_apt_name(c.get(name_key, ""), dong_prefix) == target]
    if exact:
        return exact[0]

    partial = [
        c
        for c in candidates
        if target in normalize_apt_name(c.get(name_key, ""), dong_prefix)
        or normalize_apt_name(c.get(name_key, ""), dong_prefix) in target
    ]
    return partial[0] if partial else None
