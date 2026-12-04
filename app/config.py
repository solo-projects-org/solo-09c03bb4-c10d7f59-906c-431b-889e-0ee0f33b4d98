"""运行配置：全部可通过环境变量覆盖，容器与本地自测共用同一套代码。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _as_bool(raw: str | None) -> bool:
    if raw is None:
        return False
    return raw.strip().lower() in {"1", "true", "yes", "on", "y"}


@dataclass(frozen=True, slots=True)
class Settings:
    db_path: Path
    seed_on_start: bool = False
    max_batch_items: int = 1000
    max_buckets: int = 200

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "Settings":
        env = os.environ if environ is None else environ
        return cls(
            db_path=Path(env.get("RW_DB_PATH", "data/road_weather.db")),
            seed_on_start=_as_bool(env.get("RW_SEED_ON_START")),
            max_batch_items=int(env.get("RW_MAX_BATCH_ITEMS", "1000")),
            max_buckets=int(env.get("RW_MAX_BUCKETS", "200")),
        )
