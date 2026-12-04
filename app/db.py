"""SQLite 持久化与事务边界。

设计要点：
- 三张表：``forecasts``（已发布预报成员，登记后不可改）、
  ``observations``（实测，可成批补报/更正/撤回）、
  ``rank_segments``（由前两者派生的排名区间读模型）。
- 所有写操作在单个 ``BEGIN IMMEDIATE`` 事务内完成：原始表与派生表
  要么一起提交，要么一起回滚，失败时沿用原数据和原结果。
- 查询使用普通读事务，单次 ``SELECT`` 即一个一致性快照；
  WAL 模式下读不阻塞写、写不阻塞读。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS forecasts (
    station_id    TEXT    NOT NULL,
    hour_utc      TEXT    NOT NULL,
    member_count  INTEGER NOT NULL CHECK (member_count > 0),
    members_json  TEXT    NOT NULL,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (station_id, hour_utc)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS observations (
    station_id   TEXT    NOT NULL,
    hour_utc     TEXT    NOT NULL,
    temperature  REAL    NOT NULL,
    updated_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (station_id, hour_utc)
) WITHOUT ROWID;

-- 派生读模型：每个“预报+实测俱全”的站时一行，只保存排名区间的整数参数，
-- 使查询换日期范围/桶数时完全不需要重读预报成员或实测明细。
CREATE TABLE IF NOT EXISTS rank_segments (
    station_id  TEXT    NOT NULL,
    hour_utc    TEXT    NOT NULL,
    n           INTEGER NOT NULL CHECK (n > 0),
    l           INTEGER NOT NULL CHECK (l >= 0),
    e           INTEGER NOT NULL CHECK (e >= 0),
    lo_num      INTEGER NOT NULL,
    hi_num      INTEGER NOT NULL,
    denom       INTEGER NOT NULL,
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (station_id, hour_utc)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_forecasts_hour     ON forecasts(hour_utc);
CREATE INDEX IF NOT EXISTS idx_observations_hour  ON observations(hour_utc);
CREATE INDEX IF NOT EXISTS idx_rank_segments_hour  ON rank_segments(hour_utc);
"""


class Database:
    """轻量 SQLite 工厂：每个请求/事务使用独立连接。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        # isolation_level=None -> 自动提交模式，事务由我们显式 BEGIN/COMMIT 控制。
        conn = sqlite3.connect(
            str(self.path), timeout=30.0, isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(SCHEMA_SQL)
        finally:
            conn.close()

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """写事务：任何异常都回滚，保证批次原子性。"""
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    @contextmanager
    def read_transaction(self) -> Iterator[sqlite3.Connection]:
        """读事务：查询期间持有同一已提交快照。"""
        conn = self.connect()
        try:
            conn.execute("BEGIN")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def quick_check(self) -> bool:
        with self.read_transaction() as conn:
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return row is not None and row["ok"] == 1
