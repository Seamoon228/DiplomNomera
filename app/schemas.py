from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


FuelType = Literal["gasoline", "diesel", "hybrid", "electric", "unknown"]
CheckStatus = Literal["ok", "not_found", "error"]


class RecognizeEventIn(BaseModel):
    plate_raw: str = Field(min_length=3, max_length=20)
    confidence: Optional[float] = None
    camera_id: Optional[str] = None
    image_path: Optional[str] = None
    force_refresh: bool = False


class LookupResult(BaseModel):
    plate: str
    fuel_type: FuelType
    check_status: CheckStatus
    source: str
    from_cache: bool
    last_checked_at: Optional[datetime] = None
    next_recheck_at: Optional[datetime] = None
    raw_payload: Optional[dict[str, Any]] = None


class VehicleOut(BaseModel):
    plate: str
    fuel_type: FuelType
    source: str
    check_status: CheckStatus
    last_checked_at: Optional[datetime] = None
    next_recheck_at: Optional[datetime] = None
    raw_payload: Optional[str] = None


class ManualFuelUpdateIn(BaseModel):
    fuel_type: FuelType
