from pydantic import BaseModel


class ParkingInfo(BaseModel):
    ground: int | None = None
    underground: int | None = None
    total: int | None = None
    per_household: float | None = None


class TransactionRow(BaseModel):
    area_m2: float
    deal_date: str
    price_10k_won: int
    floor: int | None = None
    distance_km: float


class ApartmentGroup(BaseModel):
    kapt_name: str
    property_type: str = "아파트"
    household_count: int | None = None
    builder: str | None = None
    completion_date: str | None = None
    parking: ParkingInfo | None = None
    coverage_ratio: float | None = None
    floor_area_ratio: float | None = None
    site_area_m2: float | None = None
    rows: list[TransactionRow]


class SearchCenter(BaseModel):
    lat: float
    lon: float
    legal_dong: str | None = None


class SearchPeriod(BaseModel):
    start: str
    end: str


class SearchRequest(BaseModel):
    query: str | None = None
    lat: float | None = None
    lon: float | None = None
    start_date: str
    end_date: str
    radius_km: float
    include_officetel: bool = False


class SearchResponse(BaseModel):
    center: SearchCenter | None = None
    period: SearchPeriod
    radius_km: float
    groups: list[ApartmentGroup] = []
    warnings: list[str] = []
