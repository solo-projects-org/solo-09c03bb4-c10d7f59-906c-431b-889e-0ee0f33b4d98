"""FastAPI 应用工厂。

运行：
    uvicorn app.main:app --host 0.0.0.0 --port 8000
（容器内由 Dockerfile 的 CMD 启动；``RW_SEED_ON_START=1`` 时首次启动写入演示数据。）
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import Settings
from .db import Database
from .errors import ApiError
from .routers import forecasts, health, observations, verification

logger = logging.getLogger("road_rank_verify")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.seed_on_start:
            # 延迟导入：seed 复用服务层，避免模块导入环。
            from .seed import seed_if_empty

            try:
                seeded = seed_if_empty(app.state.db)
                if seeded:
                    logger.info("demo seed data inserted into %s", settings.db_path)
            except Exception:  # noqa: BLE001 - 种子失败不应阻止 API 启动
                logger.exception("failed to seed demo data")
        yield

    app = FastAPI(
        title="路温集合预报排名核验 API",
        description=(
            "按站号与 UTC 小时保存已发布预报成员温度列表与实测；"
            "在 [0,1] 同一尺度上返回排名区间等宽桶计数与有效站时数。"
        ),
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = Database(settings.db_path)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }},
        )

    @app.exception_handler(sqlite3.Error)
    async def sqlite_error_handler(request: Request, exc: sqlite3.Error) -> JSONResponse:
        # 事务上下文已回滚；这里只返回统一错误，不泄露内部 SQL 细节。
        logger.exception("sqlite error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "database_error",
                               "message": "数据库操作失败，事务已回滚，沿用原有数据与结果"}},
        )

    @app.get("/", tags=["meta"], summary="服务说明")
    def root() -> dict[str, str]:
        return {
            "service": "road-temperature-rank-verify",
            "docs": "/docs",
            "health": "/health",
            "histogram": "/api/v1/verification/rank-histogram",
        }

    app.include_router(health.router)
    app.include_router(forecasts.router, prefix="/api/v1")
    app.include_router(observations.router, prefix="/api/v1")
    app.include_router(verification.router, prefix="/api/v1")

    return app


# uvicorn app.main:app
app = create_app()
