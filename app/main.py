from fastapi import FastAPI

from app.routers import settings, summary

app = FastAPI(
    title="apt-summary-service",
    description=(
        "아파트명/도로명주소 또는 좌표+반경으로 실거래가와 공동주택 기본정보를 "
        "요약해서 제공하는 독립 REST 서비스. 상세 설계는 README.md 참고."
    ),
    version="0.1.0",
)

app.include_router(summary.router)
app.include_router(settings.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
