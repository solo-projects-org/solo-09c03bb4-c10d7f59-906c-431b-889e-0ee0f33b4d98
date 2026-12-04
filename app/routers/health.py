"""健康检查。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from ..schemas import HealthOut

router = APIRouter(tags=["meta"])


@router.get("/health", response_model=HealthOut, summary="健康检查")
def health(request: Request) -> HealthOut:
    db = request.app.state.db
    ok = db.quick_check()
    return HealthOut(
        status="ok" if ok else "degraded",
        service="road-temperature-rank-verify",
        sqlite=str(db.path),
    )
