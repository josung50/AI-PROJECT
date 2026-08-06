from pydantic import BaseModel


class ParkingInfo(BaseModel):
    ground: int | None = None
    underground: int | None = None
    total: int | None = None
    per_household: float | None = None


class ComplexInfo(BaseModel):
    kapt_code: str | None = None
    kapt_name: str | None = None
    household_count: int | None = None
    builder: str | None = None
    completion_date: str | None = None
    parking: ParkingInfo | None = None


class TransactionRecord(BaseModel):
    date: str
    price_10k_won: int
    area_m2: float
    floor: int | None = None


class TransactionSummary(BaseModel):
    period: str
    count: int
    avg_price_10k_won: float | None = None
    avg_price_per_pyeong: float | None = None
    recent: list[TransactionRecord] = []


class SummaryResponse(BaseModel):
    resolved_address: str | None = None
    matched_complex: ComplexInfo | None = None
    transactions: TransactionSummary | None = None
    warnings: list[str] = []


class RadiusCenter(BaseModel):
    lat: float
    lon: float
    legal_dong: str | None = None


class RadiusComplexEntry(BaseModel):
    kapt_name: str | None = None
    household_count: int | None = None
    transaction_summary: TransactionSummary | None = None


class RadiusAggregate(BaseModel):
    total_household_count: int | None = None
    avg_completion_year: float | None = None
    builder_distribution: dict[str, int] = {}
    transaction_avg_price_per_pyeong: float | None = None


class RadiusSummaryResponse(BaseModel):
    center: RadiusCenter
    complex_count: int
    complexes: list[RadiusComplexEntry]
    aggregate: RadiusAggregate
    limitations: list[str] = []
