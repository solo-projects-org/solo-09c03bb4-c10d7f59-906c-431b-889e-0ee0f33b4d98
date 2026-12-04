"""用例编排层。

数据流：

1. 预报登记 ``ForecastService.register``：
   批量插入 ``forecasts``；同键已存在 -> 409，整批回滚（预报不可改）。
   若该站时已有实测，顺手在同一事务内重建派生段。
2. 实测补报/更正 ``ObservationService.upsert_batch``：
   一个事务内 upsert ``observations``，然后**只对本批涉及的站时键**
   回读原始预报+实测、重算 ``rank_segments``。任一步失败整体回滚，
   原始数据与既有结果都保持原样。
3. 实测撤回 ``ObservationService.withdraw_batch``：
   同一事务删除 ``observations`` 与对应 ``rank_segments``。
4. 核验查询 ``VerificationService.histogram``：
   只读 ``rank_segments``（不重读原始明细），在 Python 内做桶重叠分配；
   日期范围/桶数变化都只是对同一读模型的不同聚合。
"""

from __future__ import annotations

from datetime import date

from .db import Database
from .errors import ApiError
from .repositories import (
    ForecastRecord,
    ForecastRepository,
    ObservationRecord,
    ObservationRepository,
    SegmentRepository,
    StationHourKey,
)
from .schemas import ForecastBatchIn, ObservationBatchIn, WithdrawBatchIn
from .timeutil import normalize_hour, utc_day_bounds
from .verify import (
    RankSegment,
    allocate_counts,
    bucket_edges,
    make_segment,
)


def _segment_from_raw_row(row) -> RankSegment:
    import json

    members = json.loads(row["members_json"])
    return make_segment(
        station_id=row["station_id"],
        hour_utc=row["hour_utc"],
        members=members,
        observation=float(row["observation"]),
    )


def _ensure_unique_keys(keys: list[StationHourKey], label: str) -> None:
    if len(set(keys)) != len(keys):
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        raise ApiError(
            status_code=400,
            code="duplicate_keys_in_batch",
            message=f"{label} 批次内存在重复的 (station_id, hour_utc) 键",
            details={"duplicate_keys": [list(k) for k in duplicates[:20]]},
        )


class ForecastService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.forecasts = ForecastRepository()
        self.segments = SegmentRepository()

    def register(self, batch: ForecastBatchIn) -> dict[str, int]:
        records: list[ForecastRecord] = []
        keys: list[StationHourKey] = []
        for item in batch.forecasts:
            hour = normalize_hour(item.hour_utc)
            keys.append((item.station_id, hour))
            records.append(ForecastRecord(
                station_id=item.station_id, hour_utc=hour,
                members=list(item.members),
            ))
        _ensure_unique_keys(keys, "预报")

        segments_built = 0
        with self.db.write_transaction() as conn:
            existing = self.forecasts.existing_keys(conn, keys)
            if existing:
                # 预报登记后不可修改：冲突即整批失败，不写入任何一行。
                raise ApiError(
                    status_code=409,
                    code="forecast_already_registered",
                    message="部分站时的预报已登记；预报登记后不可更改，如需更正请走新的站时",
                    details={"conflicting_keys": [list(k) for k in sorted(existing)[:50]]},
                )

            self.forecasts.insert_many(conn, records)

            # 允许实测先于预报到达：登记预报时若实测已存在，立即补建派生段。
            raw_pairs = self.forecasts.load_raw_pairs_for_keys(conn, keys)
            segments = [_segment_from_raw_row(r) for r in raw_pairs]
            if segments:
                self.segments.upsert_many(conn, segments)
            segments_built = len(segments)

        return {"registered": len(records), "segments_built": segments_built}

    def list_range(self, start_date: date | None, end_date: date | None,
                   station_id: str | None, limit: int):
        if start_date is not None and end_date is not None:
            lower, upper = utc_day_bounds(start_date, end_date)
        else:
            lower = upper = None
        with self.db.read_transaction() as conn:
            return self.forecasts.list_range(conn, lower, upper, station_id, limit)


class ObservationService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.observations = ObservationRepository()
        self.forecasts = ForecastRepository()
        self.segments = SegmentRepository()

    def upsert_batch(self, batch: ObservationBatchIn) -> dict[str, int]:
        records: list[ObservationRecord] = []
        keys: list[StationHourKey] = []
        for item in batch.observations:
            hour = normalize_hour(item.hour_utc)
            keys.append((item.station_id, hour))
            records.append(ObservationRecord(
                station_id=item.station_id, hour_utc=hour,
                temperature=float(item.temperature),
            ))
        _ensure_unique_keys(keys, "实测")

        segments_rebuilt = 0
        with self.db.write_transaction() as conn:
            # 1) 原始实测成批写入（补报/更正都是 upsert）。
            self.observations.upsert_many(conn, records)

            # 2) 只回读本批涉及站时的原始预报+实测，重算并覆盖派生段。
            raw_pairs = self.forecasts.load_raw_pairs_for_keys(conn, keys)
            segments = [_segment_from_raw_row(r) for r in raw_pairs]
            if segments:
                self.segments.upsert_many(conn, segments)
            segments_rebuilt = len(segments)
            # 若某个键此前因预报缺失而没有段、本次仍缺预报，则保持无段；
            # 段表不会产生与原始数据不一致的残留。

        return {"accepted": len(records), "segments_rebuilt": segments_rebuilt}

    def withdraw_batch(self, batch: WithdrawBatchIn) -> dict[str, int]:
        keys: list[StationHourKey] = []
        for item in batch.items:
            keys.append((item.station_id, normalize_hour(item.hour_utc)))
        _ensure_unique_keys(keys, "撤回")

        with self.db.write_transaction() as conn:
            withdrawn = self.observations.delete_keys(conn, keys)
            removed_segments = self.segments.delete_keys(conn, keys)

        return {
            "requested": len(keys),
            "withdrawn_observations": withdrawn,
            "removed_segments": removed_segments,
        }

    def list_range(self, start_date: date | None, end_date: date | None,
                   station_id: str | None, limit: int):
        if start_date is not None and end_date is not None:
            lower, upper = utc_day_bounds(start_date, end_date)
        else:
            lower = upper = None
        with self.db.read_transaction() as conn:
            return self.observations.list_range(conn, lower, upper, station_id, limit)


class VerificationService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.segments = SegmentRepository()

    def histogram(self, start_date: date, end_date: date, bucket_count: int,
                  station_id: str | None) -> dict:
        lower, upper = utc_day_bounds(start_date, end_date)

        # 单次读事务 + 单条 SELECT：查询期间所有计数来自同一已提交快照，
        # 且这里读取的只是派生段表，不重读预报成员/实测明细。
        with self.db.read_transaction() as conn:
            segments = self.segments.list_in_range(
                conn, lower, upper, station_id=station_id
            )

        exact_counts = allocate_counts(segments, bucket_count)
        counts = [float(c) for c in exact_counts]
        edges = bucket_edges(bucket_count)
        buckets = [
            {
                "index": k,
                "start": edges[k],
                "end": edges[k + 1],
                "count": counts[k],
            }
            for k in range(bucket_count)
        ]
        return {
            "scale": "unit-interval-rank",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "bucket_count": bucket_count,
            "station_id": station_id,
            "edges": edges,
            "buckets": buckets,
            "counts": counts,
            "valid_station_hours": len(segments),
            "tie_station_hours": sum(1 for s in segments if s.e > 0),
            "allocated_total": float(sum(exact_counts)),
        }
