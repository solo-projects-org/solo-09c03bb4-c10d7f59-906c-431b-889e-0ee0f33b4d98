"""端到端 API 测试：登记 -> 实测 -> 核验 -> 更正 -> 撤回 的完整生命周期，
以及日期范围、完整性、参数校验、原子回滚、读模型约束与持久化。
"""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.repositories import ForecastRepository, SegmentRepository
from tests.conftest import histogram, post_forecast, post_observation


def test_health_and_root(client: TestClient):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert "road_weather" in body["sqlite"] or body["sqlite"].endswith(".db")
    assert client.get("/").json()["docs"] == "/docs"


def test_full_rank_lifecycle_exact_allocation(client: TestClient):
    # 1) 只有预报、没有实测：有效站时为 0，所有桶计数为 0。
    r = post_forecast(client)
    assert r.status_code == 201, r.text
    assert r.json()["accepted"] == 1

    r = histogram(client, buckets=10, station="T1")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["valid_station_hours"] == 0
    assert data["counts"] == [0.0] * 10

    # 2) 补报实测 2.5（传入 08:30，应归一到 08:00 整点）。
    r = post_observation(client, temperature=2.5,
                         hour="2026-12-01T08:30:00+00:00")
    assert r.status_code == 200, r.text
    assert r.json()["detail"]["segments_rebuilt"] == 1

    r = histogram(client, buckets=10, station="T1")
    data = r.json()
    assert data["valid_station_hours"] == 1
    assert data["tie_station_hours"] == 0
    # n=4, l=2, e=0 -> [0.4,0.6]，B=10 时桶 4/5 各 0.5。
    assert data["counts"][4] == pytest.approx(0.5, abs=1e-12)
    assert data["counts"][5] == pytest.approx(0.5, abs=1e-12)
    assert sum(data["counts"]) == pytest.approx(1.0, abs=1e-12)
    assert data["allocated_total"] == pytest.approx(1.0)
    assert data["edges"] == pytest.approx([k / 10 for k in range(11)])
    assert data["buckets"][4]["start"] == pytest.approx(0.4)
    assert data["buckets"][4]["end"] == pytest.approx(0.5)

    # 3) 更正实测为 2.0（与成员相等）：n=4,l=1,e=1 -> [0.2,0.6]，
    #    B=10 下桶 2/3/4/5 各 0.25。
    r = post_observation(client, temperature=2.0)
    assert r.status_code == 200
    data = histogram(client, buckets=10, station="T1").json()
    assert data["valid_station_hours"] == 1
    assert data["tie_station_hours"] == 1
    for k in (2, 3, 4, 5):
        assert data["counts"][k] == pytest.approx(0.25, abs=1e-12), k
    assert sum(data["counts"]) == pytest.approx(1.0, abs=1e-12)

    # 4) 撤回实测：段一并删除，回到“预报-only”。
    r = client.post("/api/v1/observations/withdraw",
                     json={"items": [{"station_id": "T1",
                                      "hour_utc": "2026-12-01T08:00:00Z"}]})
    assert r.status_code == 200, r.text
    assert r.json()["withdrawn_observations"] == 1
    assert r.json()["removed_segments"] == 1

    data = histogram(client, buckets=10, station="T1").json()
    assert data["valid_station_hours"] == 0
    assert sum(data["counts"]) == 0.0

    # 重复撤回是幂等的。
    r = client.post("/api/v1/observations/withdraw",
                     json={"items": [{"station_id": "T1",
                                      "hour_utc": "2026-12-01T08:00:00Z"}]})
    assert r.status_code == 200
    assert r.json()["withdrawn_observations"] == 0
    assert r.json()["removed_segments"] == 0


def test_forecast_immutable_conflict_is_atomic(client: TestClient):
    assert post_forecast(client, members=(1, 2, 3, 4)).status_code == 201

    # 同键不同内容重复登记 -> 409。
    r = post_forecast(client, members=(9, 9, 9))
    assert r.status_code == 409
    body = r.json()["error"]
    assert body["code"] == "forecast_already_registered"
    assert body["details"]["conflicting_keys"] == [["T1", "2026-12-01T08:00:00Z"]]

    # 整批中一个键冲突：另一个新键也不得写入。
    r = client.post("/api/v1/forecasts", json={"forecasts": [
        {"station_id": "T1", "hour_utc": "2026-12-01T08:00:00Z",
         "members": [0.0, 0.0]},
        {"station_id": "T2", "hour_utc": "2026-12-01T09:00:00Z",
         "members": [1.0, 2.0]},
    ]})
    assert r.status_code == 409

    r = client.get("/api/v1/forecasts",
                   params={"start_date": "2026-12-01", "end_date": "2026-12-01",
                           "station_id": "T2"})
    assert r.json() == []

    # 原始预报内容未被尝试覆盖。
    r = client.get("/api/v1/forecasts",
                   params={"start_date": "2026-12-01", "end_date": "2026-12-01",
                           "station_id": "T1"})
    items = r.json()
    assert len(items) == 1
    assert items[0]["members"] == [1.0, 2.0, 3.0, 4.0]
    assert items[0]["member_count"] == 4


def test_date_range_inclusive_and_only_complete_pairs_count(client: TestClient):
    # 两个完整站时，分别落在起止日边界；另有范围外、仅预报、仅实测各一个。
    complete = [
        ("EDGE_START", "2026-12-01T00:00:00Z", [1.0, 2.0]),
        ("EDGE_END", "2026-12-02T23:00:00Z", [1.0, 2.0]),
    ]
    for station, hour, members in complete:
        assert post_forecast(client, station=station, hour=hour,
                             members=members).status_code == 201
        assert post_observation(client, station=station, hour=hour,
                                temperature=1.5).status_code == 200

    # 范围外的完整站时（前一天 23Z 与后一天 00Z）。
    for station, hour in [("BEFORE", "2026-11-30T23:00:00Z"),
                          ("AFTER", "2026-12-03T00:00:00Z")]:
        post_forecast(client, station=station, hour=hour, members=[1.0, 2.0])
        post_observation(client, station=station, hour=hour, temperature=1.5)

    # 仅预报 / 仅实测。
    post_forecast(client, station="FC_ONLY", hour="2026-12-01T12:00:00Z",
                  members=[1.0, 2.0])
    post_observation(client, station="OBS_ONLY", hour="2026-12-01T13:00:00Z",
                     temperature=1.5)

    r = histogram(client, start="2026-12-01", end="2026-12-02", buckets=4)
    data = r.json()
    assert data["valid_station_hours"] == 2
    assert sum(data["counts"]) == pytest.approx(2.0, abs=1e-12)

    # 单天查询只含当天边界。
    r = histogram(client, start="2026-12-01", end="2026-12-01", buckets=4)
    assert r.json()["valid_station_hours"] == 1  # EDGE_START

    # 站号过滤。
    r = histogram(client, start="2026-12-01", end="2026-12-02", buckets=4,
                  station="EDGE_END")
    assert r.json()["valid_station_hours"] == 1


def test_query_parameter_validation(client: TestClient):
    assert client.get("/api/v1/verification/rank-histogram",
                      params={"start_date": "2026-12-01", "end_date": "2026-12-02",
                              "buckets": 0}).status_code == 422
    assert client.get("/api/v1/verification/rank-histogram",
                      params={"start_date": "2026-12-01", "end_date": "2026-12-02",
                              "buckets": 201}).status_code == 422
    assert client.get("/api/v1/verification/rank-histogram",
                      params={"start_date": "2026-12-02", "end_date": "2026-12-01",
                              "buckets": 5}).status_code == 400
    assert client.get("/api/v1/verification/rank-histogram",
                      params={"end_date": "2026-12-02", "buckets": 5}).status_code == 422

    # 空成员 / 非有限温度 / 空白站号 -> 422，且不写库。
    r = client.post("/api/v1/forecasts",
                     json={"forecasts": [{"station_id": "X",
                                          "hour_utc": "2026-12-01T00:00:00Z",
                                          "members": []}]})
    assert r.status_code == 422
    r = client.post("/api/v1/observations",
                    json={"observations": [{"station_id": "X",
                                             "hour_utc": "2026-12-01T00:00:00Z",
                                             "temperature": "not-a-number"}]})
    assert r.status_code == 422
    r = client.post("/api/v1/observations",
                    json={"observations": [{"station_id": "   ",
                                             "hour_utc": "2026-12-01T00:00:00Z",
                                             "temperature": 1.0}]})
    assert r.status_code == 422


def test_observation_batch_failure_rolls_back_all_data_and_results(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    post_forecast(client, station="T9", hour="2026-01-01T00:00:00Z",
                   members=(1.0, 2.0, 3.0))
    post_observation(client, station="T9", hour="2026-01-01T00:00:00Z",
                     temperature=2.0)
    before = histogram(client, start="2026-01-01", end="2026-01-01",
                       buckets=3, station="T9").json()
    assert before["valid_station_hours"] == 1

    # 让派生段写入在批次中途失败（模拟磁盘/约束故障）。
    def boom(self, conn, segments):  # noqa: ANN001
        raise sqlite3.OperationalError("injected segment write failure")

    monkeypatch.setattr(SegmentRepository, "upsert_many", boom)

    r = client.post("/api/v1/observations", json={"observations": [
        {"station_id": "T9", "hour_utc": "2026-01-01T00:00:00Z", "temperature": 99.0},
        {"station_id": "T10", "hour_utc": "2026-01-01T00:00:00Z", "temperature": 5.0},
    ]})
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "database_error"

    # 原始实测保持批次前的值；同批另一个站时也未写入。
    obs_t9 = client.get("/api/v1/observations", params={
        "start_date": "2026-01-01", "end_date": "2026-01-01", "station_id": "T9"}).json()
    assert len(obs_t9) == 1 and obs_t9[0]["temperature"] == 2.0
    obs_t10 = client.get("/api/v1/observations", params={
        "start_date": "2026-01-01", "end_date": "2026-01-01", "station_id": "T10"}).json()
    assert obs_t10 == []

    # 派生结果也保持原样。
    after = histogram(client, start="2026-01-01", end="2026-01-01",
                       buckets=3, station="T9").json()
    assert after["valid_station_hours"] == 1
    assert after["counts"] == before["counts"]


def test_queries_only_touch_segment_read_model(client: TestClient,
                                               monkeypatch: pytest.MonkeyPatch):
    for i in range(3):
        station = f"S{i}"
        post_forecast(client, station=station, hour=f"2026-11-0{i+1}T00:00:00Z",
                      members=(0.0, 1.0, 2.0, 3.0, 4.0))
        post_observation(client, station=station,
                         hour=f"2026-11-0{i+1}T00:00:00Z", temperature=2.5)

    raw_calls = 0
    segment_calls = 0
    original_load = ForecastRepository.load_raw_pairs_for_keys

    def spy_load(self, conn, keys):  # noqa: ANN001
        nonlocal raw_calls
        raw_calls += 1
        return original_load(self, conn, keys)

    original_list = SegmentRepository.list_in_range

    def spy_list(self, conn, lower, upper, station_id=None):  # noqa: ANN001
        nonlocal segment_calls
        segment_calls += 1
        return original_list(self, conn, lower, upper, station_id)

    monkeypatch.setattr(ForecastRepository, "load_raw_pairs_for_keys", spy_load)
    monkeypatch.setattr(SegmentRepository, "list_in_range", spy_list)

    # 换桶数、换日期范围、加站号过滤：都不应回读原始明细。
    r1 = histogram(client, start="2026-11-01", end="2026-11-03", buckets=5)
    r2 = histogram(client, start="2026-11-02", end="2026-11-03", buckets=12)
    r3 = histogram(client, start="2026-11-01", end="2026-11-03", buckets=10,
                   station="S1")
    assert all(r.status_code == 200 for r in (r1, r2, r3))
    assert segment_calls == 3
    assert raw_calls == 0
    assert r1.json()["valid_station_hours"] == 3
    assert r3.json()["valid_station_hours"] == 1


def test_observation_change_rebuilds_only_affected_keys(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    keys = [("K1", "2026-05-01T00:00:00Z"),
            ("K2", "2026-05-01T01:00:00Z"),
            ("K3", "2026-05-01T02:00:00Z")]
    for station, hour in keys:
        post_forecast(client, station=station, hour=hour, members=(1.0, 2.0, 3.0))
        post_observation(client, station=station, hour=hour, temperature=2.0)

    captured: list[list[tuple[str, str]]] = []
    original_load = ForecastRepository.load_raw_pairs_for_keys

    def spy_load(self, conn, queried_keys):  # noqa: ANN001
        captured.append(list(queried_keys))
        return original_load(self, conn, queried_keys)

    monkeypatch.setattr(ForecastRepository, "load_raw_pairs_for_keys", spy_load)

    r = client.post("/api/v1/observations", json={"observations": [
        {"station_id": "K1", "hour_utc": "2026-05-01T00:00:00Z", "temperature": 1.5},
        {"station_id": "K2", "hour_utc": "2026-05-01T01:00:00Z", "temperature": 3.0},
    ]})
    assert r.status_code == 200, r.text
    assert len(captured) == 1
    assert set(captured[0]) == {("K1", "2026-05-01T00:00:00Z"),
                                ("K2", "2026-05-01T01:00:00Z")}


def test_data_persists_across_application_restart(tmp_path):
    db_path = tmp_path / "persist.db"
    app1 = create_app(Settings(db_path=db_path))
    with TestClient(app1) as c1:
        r = c1.post("/api/v1/forecasts", json={"forecasts": [{
            "station_id": "P1", "hour_utc": "2026-06-01T00:00:00Z",
            "members": [0.0, 1.0, 2.0]}]})
        assert r.status_code == 201
        r = c1.post("/api/v1/observations", json={"observations": [{
            "station_id": "P1", "hour_utc": "2026-06-01T00:00:00Z",
            "temperature": 1.0}]})
        assert r.status_code == 200

    app2 = create_app(Settings(db_path=db_path))
    with TestClient(app2) as c2:
        r = c2.get("/api/v1/verification/rank-histogram", params={
            "start_date": "2026-06-01", "end_date": "2026-06-01", "buckets": 3})
        data = r.json()
        assert data["valid_station_hours"] == 1
        # n=3,l=1,e=1 (obs equals middle member 1.0) -> [1/4,3/4] over B=3
        assert sum(data["counts"]) == pytest.approx(1.0)


def test_batch_endpoints_reject_empty_batches(client: TestClient):
    assert client.post("/api/v1/forecasts", json={"forecasts": []}).status_code == 422
    assert client.post("/api/v1/observations", json={"observations": []}).status_code == 422
    assert client.post("/api/v1/observations/withdraw", json={"items": []}).status_code == 422
