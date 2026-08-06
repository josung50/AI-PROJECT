from fastapi import FastAPI

from app.routers import search, settings

app = FastAPI(
    title="apt-summary-service",
    description=(
        "아파트명/도로명주소 검색 또는 지도 클릭 좌표+기간+반경으로 실거래가와 "
        "공동주택 기본정보를 조회하는 웹 애플리케이션. 상세 설계는 README.md 참고."
    ),
    version="0.2.0",
)

app.include_router(search.router)
app.include_router(settings.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
