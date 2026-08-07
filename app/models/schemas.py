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
    # 단독/다가구는 지번이 마스킹되어 있어 정밀 거리 계산이 안 되고, 법정동 중심
    # 기준 근사값(또는 그마저 실패하면 None)만 넣는다 - 아파트/오피스텔은 항상 값이 있다.
    distance_km: float | None = None


class RentTransactionRow(BaseModel):
    area_m2: float
    deal_date: str
    deposit_10k_won: int
    monthly_rent_10k_won: int
    floor: int | None = None
    distance_km: float | None = None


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
    rent_rows: list[RentTransactionRow] = []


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
    include_house: bool = False
    include_rent: bool = False


class SearchResponse(BaseModel):
    center: SearchCenter | None = None
    period: SearchPeriod
    radius_km: float
    groups: list[ApartmentGroup] = []
    warnings: list[str] = []
