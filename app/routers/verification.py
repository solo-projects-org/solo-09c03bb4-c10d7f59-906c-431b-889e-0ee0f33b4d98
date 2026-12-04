"""核验接口：[0,1] 等宽桶的排名区间计数直方图。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query, Request

from ..config import Settings
from ..errors import ApiError
from ..schemas import HistogramOut
from ..services import VerificationService

router = APIRouter(prefix="/verification", tags=["verification"])


@router.get(
    "/rank-histogram",
    response_model=HistogramOut,
    summary="排名区间等宽桶计数（同一 [0,1] 尺度，兼容不同成员数）",
)
def rank_histogram(
    request: Request,
    start_date: date = Query(..., description="UTC 起始日期，含当天，格式 YYYY-MM-DD"),
    end_date: date = Query(..., description="UTC 结束日期，含当天，格式 YYYY-MM-DD"),
    buckets: int = Query(..., ge=1, description="等宽桶数 B，桶边界 k/B"),
    station_id: str | None = Query(default=None, max_length=64,
                                   description="可选：只看某个站号"),
) -> HistogramOut:
    settings: Settings = request.app.state.settings
    if buckets > settings.max_buckets:
        raise ApiError(
            status_code=422,
            code="buckets_too_large",
            message=f"buckets 最大为 {settings.max_buckets}",
            details={"max_buckets": settings.max_buckets},
        )
    if end_date < start_date:
        raise ApiError(
            status_code=400,
            code="invalid_date_range",
            message="end_date 不能早于 start_date",
        )

    result = VerificationService(request.app.state.db).histogram(
        start_date=start_date,
        end_date=end_date,
        bucket_count=buckets,
        station_id=station_id.strip() if station_id and station_id.strip() else None,
    )
    return HistogramOut(**result)
