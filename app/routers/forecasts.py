"""预报登记与查询接口。预报一经登记不可修改。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query, Request

from ..errors import ApiError
from ..schemas import (
    BatchResultOut,
    ForecastBatchIn,
    ForecastOut,
)
from ..services import ForecastService

router = APIRouter(prefix="/forecasts", tags=["forecasts"])


def _pair_dates(start_date: date | None, end_date: date | None) -> tuple[date | None, date | None]:
    if (start_date is None) != (end_date is None):
        raise ApiError(
            status_code=422,
            code="date_range_incomplete",
            message="start_date 与 end_date 必须同时提供，或都不提供",
        )
    if start_date and end_date and end_date < start_date:
        raise ApiError(
            status_code=400,
            code="invalid_date_range",
            message="end_date 不能早于 start_date",
        )
    return start_date, end_date


@router.post(
    "",
    response_model=BatchResultOut,
    status_code=201,
    summary="成批登记已发布的集合预报（按站号+UTC小时，不可改）",
)
def register_forecasts(payload: ForecastBatchIn, request: Request) -> BatchResultOut:
    result = ForecastService(request.app.state.db).register(payload)
    return BatchResultOut(
        accepted=result["registered"],
        detail={"segments_built": result["segments_built"]},
    )


@router.get(
    "",
    response_model=list[ForecastOut],
    summary="查询已登记预报（可选 UTC 日期范围与站号）",
)
def list_forecasts(
    request: Request,
    start_date: date | None = Query(default=None, description="UTC 起始日期（含）"),
    end_date: date | None = Query(default=None, description="UTC 结束日期（含）"),
    station_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=500, ge=1, le=2000),
) -> list[ForecastOut]:
    start_date, end_date = _pair_dates(start_date, end_date)
    records = ForecastService(request.app.state.db).list_range(
        start_date, end_date, station_id, limit
    )
    return [
        ForecastOut(
            station_id=r.station_id,
            hour_utc=r.hour_utc,
            member_count=len(r.members),
            members=r.members,
            created_at=r.created_at,
        )
        for r in records
    ]
