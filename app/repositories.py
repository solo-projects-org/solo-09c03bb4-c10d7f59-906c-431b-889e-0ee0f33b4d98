"""仓储层：只负责 SQL 与行映射，不含业务规则。

关键约束在数据访问层面的体现：
- ``ForecastRepository`` 只有插入与查询，没有 update/delete —— 预报登记后不改；
- 重建派生段时，``load_raw_pairs_for_keys`` 只回读传入站时键对应的原始行；
- 核验查询只访问 ``rank_segments``，不触碰 ``forecasts`` / ``observations`` 明细。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Sequence

from .verify import RankSegment


StationHourKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class ForecastRecord:
    station_id: str
    hour_utc: str
    members: list[float]
    created_at: str | None = None


@dataclass(frozen=True, slots=True)
class ObservationRecord:
    station_id: str
    hour_utc: str
    temperature: float
    updated_at: str | None = None


def _create_keys_temp(conn: sqlite3.Connection, keys: Sequence[StationHourKey],
                      table: str = "_rebuild_keys") -> None:
    """把本次涉及的站时键放进连接内临时表，避免大量 OR/占位符。"""
    conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.execute(
        f"CREATE TEMP TABLE {table} (station_id TEXT NOT NULL, hour_utc TEXT NOT NULL)"
    )
    conn.executemany(
        f"INSERT INTO {table}(station_id, hour_utc) VALUES (?, ?)",
        list(keys),
    )


class ForecastRepository:
    def insert_many(self, conn: sqlite3.Connection,
                     records: Sequence[ForecastRecord]) -> None:
        conn.executemany(
            """
            INSERT INTO forecasts (station_id, hour_utc, member_count, members_json)
            VALUES (?, ?, ?, ?)
            """,
            [
                (r.station_id, r.hour_utc, len(r.members),
                 json.dumps(r.members, separators=(",", ":"), allow_nan=False))
                for r in records
            ],
        )

    def existing_keys(self, conn: sqlite3.Connection,
                      keys: Sequence[StationHourKey]) -> set[StationHourKey]:
        if not keys:
            return set()
        _create_keys_temp(conn, keys, "_existing_keys")
        try:
            rows = conn.execute(
                """
                SELECT f.station_id AS station_id, f.hour_utc AS hour_utc
                FROM _existing_keys k
                JOIN forecasts f
                  ON f.station_id = k.station_id AND f.hour_utc = k.hour_utc
                """
            ).fetchall()
            return {(r["station_id"], r["hour_utc"]) for r in rows}
        finally:
            conn.execute("DROP TABLE IF EXISTS _existing_keys")

    def load_raw_pairs_for_keys(
        self, conn: sqlite3.Connection, keys: Sequence[StationHourKey]
    ) -> list[sqlite3.Row]:
        """只回读给定站时中预报与实测俱全的原始数据（成员列表 + 实测）。"""
        if not keys:
            return []
        _create_keys_temp(conn, keys, "_rebuild_keys")
        try:
            return conn.execute(
                """
                SELECT f.station_id AS station_id,
                       f.hour_utc   AS hour_utc,
                       f.members_json AS members_json,
                       o.temperature  AS observation
                FROM _rebuild_keys k
                JOIN forecasts f
                  ON f.station_id = k.station_id AND f.hour_utc = k.hour_utc
                JOIN observations o
                  ON o.station_id = k.station_id AND o.hour_utc = k.hour_utc
                """
            ).fetchall()
        finally:
            conn.execute("DROP TABLE IF EXISTS _rebuild_keys")

    def list_range(self, conn: sqlite3.Connection, lower: str | None,
                   upper: str | None, station_id: str | None,
                   limit: int) -> list[ForecastRecord]:
        sql = [
            "SELECT station_id, hour_utc, members_json, created_at FROM forecasts WHERE 1=1"
        ]
        params: list[object] = []
        if lower is not None:
            sql.append("AND hour_utc >= ?")
            params.append(lower)
        if upper is not None:
            sql.append("AND hour_utc < ?")
            params.append(upper)
        if station_id is not None:
            sql.append("AND station_id = ?")
            params.append(station_id)
        sql.append("ORDER BY hour_utc DESC, station_id ASC LIMIT ?")
        params.append(limit)
        rows = conn.execute(" ".join(sql), params).fetchall()
        return [
            ForecastRecord(
                station_id=r["station_id"],
                hour_utc=r["hour_utc"],
                members=json.loads(r["members_json"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def count(self, conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT COUNT(*) AS c FROM forecasts").fetchone()["c"])


class ObservationRepository:
    def upsert_many(self, conn: sqlite3.Connection,
                    records: Sequence[ObservationRecord]) -> None:
        """成批补报/更正：主键冲突时覆盖温度并刷新 updated_at。"""
        conn.executemany(
            """
            INSERT INTO observations (station_id, hour_utc, temperature)
            VALUES (?, ?, ?)
            ON CONFLICT (station_id, hour_utc) DO UPDATE SET
                temperature = excluded.temperature,
                updated_at  = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            [(r.station_id, r.hour_utc, r.temperature) for r in records],
        )

    def delete_keys(self, conn: sqlite3.Connection,
                    keys: Sequence[StationHourKey]) -> int:
        """批量撤回实测，返回实际删除行数（不存在的键不计）。"""
        if not keys:
            return 0
        _create_keys_temp(conn, keys, "_withdraw_keys")
        try:
            cursor = conn.execute(
                """
                DELETE FROM observations
                WHERE EXISTS (
                    SELECT 1 FROM _withdraw_keys k
                    WHERE k.station_id = observations.station_id
                      AND k.hour_utc = observations.hour_utc
                )
                """
            )
            return int(cursor.rowcount or 0)
        finally:
            conn.execute("DROP TABLE IF EXISTS _withdraw_keys")

    def list_range(self, conn: sqlite3.Connection, lower: str | None,
                   upper: str | None, station_id: str | None,
                   limit: int) -> list[ObservationRecord]:
        sql = [
            "SELECT station_id, hour_utc, temperature, updated_at "
            "FROM observations WHERE 1=1"
        ]
        params: list[object] = []
        if lower is not None:
            sql.append("AND hour_utc >= ?")
            params.append(lower)
        if upper is not None:
            sql.append("AND hour_utc < ?")
            params.append(upper)
        if station_id is not None:
            sql.append("AND station_id = ?")
            params.append(station_id)
        sql.append("ORDER BY hour_utc DESC, station_id ASC LIMIT ?")
        params.append(limit)
        rows = conn.execute(" ".join(sql), params).fetchall()
        return [
            ObservationRecord(
                station_id=r["station_id"], hour_utc=r["hour_utc"],
                temperature=float(r["temperature"]), updated_at=r["updated_at"],
            )
            for r in rows
        ]

    def count(self, conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT COUNT(*) AS c FROM observations").fetchone()["c"])


class SegmentRepository:
    """派生读模型仓储：核验查询的唯一数据来源。"""

    def upsert_many(self, conn: sqlite3.Connection,
                    segments: Sequence[RankSegment]) -> None:
        conn.executemany(
            """
            INSERT INTO rank_segments
                (station_id, hour_utc, n, l, e, lo_num, hi_num, denom)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (station_id, hour_utc) DO UPDATE SET
                n = excluded.n,
                l = excluded.l,
                e = excluded.e,
                lo_num = excluded.lo_num,
                hi_num = excluded.hi_num,
                denom = excluded.denom,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            [
                (s.station_id, s.hour_utc, s.n, s.l, s.e,
                 s.low_num, s.high_num, s.denom)
                for s in segments
            ],
        )

    def delete_keys(self, conn: sqlite3.Connection,
                    keys: Sequence[StationHourKey]) -> int:
        if not keys:
            return 0
        _create_keys_temp(conn, keys, "_delete_seg_keys")
        try:
            cursor = conn.execute(
                """
                DELETE FROM rank_segments
                WHERE EXISTS (
                    SELECT 1 FROM _delete_seg_keys k
                    WHERE k.station_id = rank_segments.station_id
                      AND k.hour_utc = rank_segments.hour_utc
                )
                """
            )
            return int(cursor.rowcount or 0)
        finally:
            conn.execute("DROP TABLE IF EXISTS _delete_seg_keys")

    def list_in_range(
        self, conn: sqlite3.Connection, lower: str, upper: str,
        station_id: str | None = None,
    ) -> list[RankSegment]:
        """按 UTC 半开日期区间读取段参数；不读取任何原始明细。"""
        sql = (
            "SELECT station_id, hour_utc, n, l, e FROM rank_segments "
            "WHERE hour_utc >= ? AND hour_utc < ?"
        )
        params: list[object] = [lower, upper]
        if station_id is not None:
            sql += " AND station_id = ?"
            params.append(station_id)
        sql += " ORDER BY hour_utc ASC, station_id ASC"
        rows = conn.execute(sql, params).fetchall()
        return [
            RankSegment(
                station_id=r["station_id"], hour_utc=r["hour_utc"],
                n=int(r["n"]), l=int(r["l"]), e=int(r["e"]),
            )
            for r in rows
        ]

    def count(self, conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT COUNT(*) AS c FROM rank_segments").fetchone()["c"])
