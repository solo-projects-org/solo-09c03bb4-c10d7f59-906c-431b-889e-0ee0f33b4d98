"""确定性演示数据。

构造一条约 20 天、两个站、每天 00/06/12/18 UTC 四个站时的序列：

- 2026-11-01 .. 2026-11-10（扩容前）：每个预报只有 5 个集合成员（n+1=6 个秩格）；
- 2026-11-11 .. 2026-11-20（扩容后）：每个预报有 11 个集合成员（n+1=12 个秩格）。

为了让养护气象组在同一把 [0,1] 尺上直观看到两个时期的排名分布，
每个站时的实测被放置到一个**确定性循环的目标秩格**中（l 均匀遍历 0..n），
因此两个时期的直方图都覆盖整个 [0,1] 而不是挤在中部。
温度仍保持合理的路温量级（季节趋势 + 日变化 + 站间差），成员宽间距、
保留两位小数，避免取整造成的意外相等；另在两个指定站时把实测设为某成员的
精确值，专门覆盖并列（e>0）的分摊路径。

数据完全由公式生成、无随机数，重复运行结果一致。
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from .db import Database
from .schemas import (
    ForecastBatchIn,
    ForecastItemIn,
    ObservationBatchIn,
    ObservationItemIn,
)
from .services import ForecastService, ObservationService

STATIONS = ("ROAD-01", "ROAD-02")
DAY_HOURS = (0, 6, 12, 18)
START_DATE = date(2026, 11, 1)
PRE_EXPANSION_DAYS = 10  # 11-01..11-10 -> n=5
TOTAL_DAYS = 20          # 11-01..11-20 -> 后 10 天 n=11
HOURS_PER_DAY = len(DAY_HOURS)
ERA_STATION_HOURS = PRE_EXPANSION_DAYS * HOURS_PER_DAY  # 每站每时期 40 站时

# 故意制造精确并列的站时：(station_index, day_index, hour_index)
TIE_KEYS = {
    (0, 2, 1),   # ROAD-01, 2026-11-03 06Z, 扩容前
    (1, 13, 2),  # ROAD-02, 2026-11-14 12Z, 扩容后
}


def _round2(value: float) -> float:
    # 微小正偏置仅用于抵消二进制舍入边界，演示数据不涉及精度承诺。
    return round(value + 1e-12, 2)


def _build_station_hour(station_index: int, day_index: int, hour_index: int,
                        hour: int) -> tuple[list[float], float]:
    """返回单个站时的 (成员温度列表, 实测温度)，排名槽位确定性循环。"""
    pre_era = day_index < PRE_EXPANSION_DAYS
    n = 5 if pre_era else 11
    era_day_index = day_index if pre_era else day_index - PRE_EXPANSION_DAYS
    era_key = era_day_index * HOURS_PER_DAY + hour_index  # 0..39，时期内连续

    # 合理的路温背景：初冬 3~9℃，带日变化与站间差。
    base = (4.0 + 0.22 * day_index
            + (0.9 if station_index == 1 else 0.0)
            + 1.6 * math.sin((hour - 9) / 24.0 * 2.0 * math.pi))

    # 成员以固定间距展开，叠加确定性微扰后排序（集合成员本就无序）。
    step = 0.55
    raw_members = []
    for j in range(n):
        jitter = (((era_key * 7 + j * 13 + station_index * 5) % 7) - 3) * 0.02
        raw_members.append(_round2(base + (j - (n - 1) / 2.0) * step + jitter))
    members = sorted(raw_members)

    # 目标秩格 l ∈ 0..n：用与 n+1 互质的步长 5 循环，保证各秩格次数均衡。
    target_l = (era_key * 5 + station_index * 3) % (n + 1)

    if (station_index, day_index, hour_index) in TIE_KEYS:
        # 并列样例：实测精确等于中间成员（JSON 同一数值 -> == 成立）。
        observation = members[n // 2]
    elif target_l == 0:
        observation = _round2(members[0] - 0.35)          # 低于全部成员
    elif target_l == n:
        observation = _round2(members[-1] + 0.35)         # 高于全部成员
    else:
        # 严格落在第 target_l-1 与 target_l 个成员之间 -> l 恰为 target_l。
        observation = _round2((members[target_l - 1] + members[target_l]) / 2.0)

    return members, observation


def build_demo_payloads() -> tuple[ForecastBatchIn, ObservationBatchIn]:
    forecast_items: list[ForecastItemIn] = []
    observation_items: list[ObservationItemIn] = []

    for station_index, station_id in enumerate(STATIONS):
        for day_index in range(TOTAL_DAYS):
            day = START_DATE + timedelta(days=day_index)
            for hour_index, hour in enumerate(DAY_HOURS):
                hour_dt = datetime(day.year, day.month, day.day, hour,
                                   tzinfo=timezone.utc)
                members, observation = _build_station_hour(
                    station_index, day_index, hour_index, hour
                )
                forecast_items.append(
                    ForecastItemIn(station_id=station_id, hour_utc=hour_dt,
                                   members=members)
                )
                observation_items.append(
                    ObservationItemIn(station_id=station_id, hour_utc=hour_dt,
                                      temperature=observation)
                )

    return (
        ForecastBatchIn(forecasts=forecast_items),
        ObservationBatchIn(observations=observation_items),
    )


def seed_database(db: Database) -> tuple[int, int]:
    """通过正式服务层写入演示数据（与 API 路径完全一致的事务与重建逻辑）。"""
    forecast_batch, observation_batch = build_demo_payloads()
    forecast_result = ForecastService(db).register(forecast_batch)
    observation_result = ObservationService(db).upsert_batch(observation_batch)
    return forecast_result["registered"], observation_result["accepted"]


def seed_if_empty(db: Database) -> bool:
    """仅当 forecasts 表为空时播种；幂等。返回是否执行了播种。"""
    with db.read_transaction() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM forecasts").fetchone()["c"]
    if int(count) > 0:
        return False
    seed_database(db)
    return True


def main() -> None:
    from .config import Settings

    settings = Settings.from_env()
    db = Database(settings.db_path)
    if seed_if_empty(db):
        print(f"demo seed inserted (160 forecasts / 160 observations) "
              f"into {settings.db_path}")
    else:
        print(f"database already seeded; skipped: {settings.db_path}")


if __name__ == "__main__":
    main()
