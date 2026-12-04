"""API 请求/响应模型。"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def _finite_temperature(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("temperature must be a finite number")
    return value


class ForecastItemIn(BaseModel):
    station_id: str = Field(min_length=1, max_length=64, description="站号")
    hour_utc: datetime = Field(description="UTC 站时，任意带时区 ISO-8601；按整点归一")
    members: list[float] = Field(min_length=1, max_length=500,
                                 description="已发布集合成员温度列表（顺序不影响排名）")

    @field_validator("station_id")
    @classmethod
    def _strip_station(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("station_id must not be empty")
        return v

    @field_validator("members")
    @classmethod
    def _finite_members(cls, v: list[float]) -> list[float]:
        if any(not math.isfinite(x) for x in v):
            raise ValueError("all member temperatures must be finite numbers")
        return v


class ForecastBatchIn(BaseModel):
    forecasts: list[ForecastItemIn] = Field(min_length=1, max_length=1000)


class ObservationItemIn(BaseModel):
    station_id: str = Field(min_length=1, max_length=64)
    hour_utc: datetime
    temperature: float = Field(description="实测路温（摄氏度）")

    @field_validator("station_id")
    @classmethod
    def _strip_station(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("station_id must not be empty")
        return v

    @field_validator("temperature")
    @classmethod
    def _finite(cls, v: float) -> float:
        return _finite_temperature(v)


class ObservationBatchIn(BaseModel):
    """成批补报或更正：按 (station_id, hour_utc) upsert。"""

    observations: list[ObservationItemIn] = Field(min_length=1, max_length=1000)


class WithdrawItemIn(BaseModel):
    station_id: str = Field(min_length=1, max_length=64)
    hour_utc: datetime

    @field_validator("station_id")
    @classmethod
    def _strip_station(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("station_id must not be empty")
        return v


class WithdrawBatchIn(BaseModel):
    items: list[WithdrawItemIn] = Field(min_length=1, max_length=1000)


# ---------- 响应模型 ----------

class ForecastOut(BaseModel):
    station_id: str
    hour_utc: str
    member_count: int
    members: list[float]
    created_at: str | None = None


class ObservationOut(BaseModel):
    station_id: str
    hour_utc: str
    temperature: float
    updated_at: str | None = None


class BucketOut(BaseModel):
    index: int
    start: float
    end: float
    count: float


class HistogramOut(BaseModel):
    scale: Literal["unit-interval-rank"] = "unit-interval-rank"
    allocation: str = (
        "one count spread uniformly over [l/(n+1),(l+e+1)/(n+1)] "
        "and split by overlap length with each equal-width bucket"
    )
    start_date: str
    end_date: str
    bucket_count: int
    station_id: str | None = None
    edges: list[float]
    buckets: list[BucketOut]
    counts: list[float]
    valid_station_hours: int
    tie_station_hours: int
    allocated_total: float


class BatchResultOut(BaseModel):
    accepted: int
    detail: dict[str, int] = {}


class WithdrawResultOut(BaseModel):
    requested: int
    withdrawn_observations: int
    removed_segments: int


class HealthOut(BaseModel):
    status: str
    service: str
    sqlite: str
