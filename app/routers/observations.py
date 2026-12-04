"""实测批次接口：成批补报/更正（upsert）与撤回（delete），均为原子事务。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query, Request

from ..errors import ApiError
from ..schemas import (
    BatchResultOut,
    ObservationBatchIn,
    ObservationOut,
    WithdrawBatchIn,
    WithdrawResultOut,
)
from ..services import ObservationService

router = APIRouter(prefix="/observations", tags=["observations"])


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
    status_code=200,
    summary="成批补报/更正实测（按站号+UTC小时 upsert，整批原子）",
)
def upsert_observations(payload: ObservationBatchIn, request: Request) -> BatchResultOut:
    result = ObservationService(request.app.state.db).upsert_batch(payload)
    return BatchResultOut(
        accepted=result["accepted"],
        detail={"segments_rebuilt": result["segments_rebuilt"]},
    )


@router.post(
    "/withdraw",
    response_model=WithdrawResultOut,
    summary="成批撤回实测（删除实测并移除对应核验段，整批原子）",
)
def withdraw_observations(payload: WithdrawBatchIn, request: Request) -> WithdrawResultOut:
    result = ObservationService(request.app.state.db).withdraw_batch(payload)
    return WithdrawResultOut(**result)


@router.get(
    "",
    response_model=list[ObservationOut],
    summary="查询已保存实测（可选 UTC 日期范围与站号）",
)
def list_observations(
    request: Request,
    start_date: date | None = Query(default=None, description="UTC 起始日期（含）"),
    end_date: date | None = Query(default=None, description="UTC 结束日期（含）"),
    station_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=500, ge=1, le=2000),
) -> list[ObservationOut]:
    start_date, end_date = _pair_dates(start_date, end_date)
    records = ObservationService(request.app.state.db).list_range(
        start_date, end_date, station_id, limit
    )
    return [
        ObservationOut(
            station_id=r.station_id,
            hour_utc=r.hour_utc,
            temperature=r.temperature,
            updated_at=r.updated_at,
        )
        for r in records
    ]
