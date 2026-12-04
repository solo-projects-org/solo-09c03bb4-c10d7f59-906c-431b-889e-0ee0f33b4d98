"""演示种子数据与“扩容前后同一尺度”的测试。"""

from __future__ import annotations

import pytest

from app.seed import (
    PRE_EXPANSION_DAYS,
    STATIONS,
    TOTAL_DAYS,
    build_demo_payloads,
    seed_if_empty,
)


def test_seed_payload_shape():
    forecast_batch, observation_batch = build_demo_payloads()
    expected_hours = len(STATIONS) * TOTAL_DAYS * 4
    assert len(forecast_batch.forecasts) == expected_hours == 160
    assert len(observation_batch.observations) == expected_hours

    # 11-01..11-10（day <= 10）共 10 个日期、每站每天 4 个站时。
    pre_dates = {f.hour_utc.date() for f in forecast_batch.forecasts
                 if f.hour_utc.day <= PRE_EXPANSION_DAYS}
    assert len(pre_dates) == PRE_EXPANSION_DAYS
    for item in forecast_batch.forecasts:
        day_index = item.hour_utc.day - 1  # 11-01 -> 0
        expected_n = 5 if day_index < PRE_EXPANSION_DAYS else 11
        assert len(item.members) == expected_n
        assert len(set(item.members)) == len(item.members)  # 成员互不相同


def test_seeded_histograms_cover_all_station_hours(seeded_client):
    pre = seeded_client.get(
        "/api/v1/verification/rank-histogram",
        params={"start_date": "2026-11-01", "end_date": "2026-11-10",
                "buckets": 10}).json()
    post = seeded_client.get(
        "/api/v1/verification/rank-histogram",
        params={"start_date": "2026-11-11", "end_date": "2026-11-20",
                "buckets": 10}).json()
    full = seeded_client.get(
        "/api/v1/verification/rank-histogram",
        params={"start_date": "2026-11-01", "end_date": "2026-11-20",
                "buckets": 10}).json()

    per_era = len(STATIONS) * PRE_EXPANSION_DAYS * 4  # 80
    assert pre["valid_station_hours"] == per_era
    assert post["valid_station_hours"] == per_era
    assert full["valid_station_hours"] == 160
    assert sum(pre["counts"]) == pytest.approx(per_era, abs=1e-9)
    assert sum(post["counts"]) == pytest.approx(per_era, abs=1e-9)
    assert sum(full["counts"]) == pytest.approx(160.0, abs=1e-9)

    # 两个故意注入的精确并列站时分别落在两个时段；其余站时不应有意外相等。
    assert pre["tie_station_hours"] == 1, pre["tie_station_hours"]
    assert post["tie_station_hours"] == 1, post["tie_station_hours"]
    assert full["tie_station_hours"] == 2, full["tie_station_hours"]

    # 排名槽位循环覆盖整个 [0,1]：首尾桶都应收到非零计数（同一尺度演示）。
    assert pre["counts"][0] > 0 and pre["counts"][-1] > 0
    assert post["counts"][0] > 0 and post["counts"][-1] > 0

    # 同一 [0,1] 尺度：换桶数只改变切分，不改变有效站时数与总量。
    for b in (5, 8, 20):
        other = seeded_client.get(
            "/api/v1/verification/rank-histogram",
            params={"start_date": "2026-11-01", "end_date": "2026-11-20",
                    "buckets": b}).json()
        assert other["bucket_count"] == b
        assert other["valid_station_hours"] == 160
        assert sum(other["counts"]) == pytest.approx(160.0, abs=1e-9)
        assert len(other["counts"]) == b


def test_seed_is_idempotent(seeded_app):
    db = seeded_app.state.db
    assert seed_if_empty(db) is False
    with db.read_transaction() as conn:
        fc = conn.execute("SELECT COUNT(*) AS c FROM forecasts").fetchone()["c"]
        ob = conn.execute("SELECT COUNT(*) AS c FROM observations").fetchone()["c"]
        sg = conn.execute("SELECT COUNT(*) AS c FROM rank_segments").fetchone()["c"]
    assert fc == 160 and ob == 160 and sg == 160
