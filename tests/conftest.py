"""pytest 公共夹具：每个测试使用独立临时 SQLite 与 FastAPI 应用。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.seed import seed_database


@pytest.fixture()
def settings(tmp_path):
    return Settings(db_path=tmp_path / "test_road_weather.db",
                    seed_on_start=False, max_batch_items=1000, max_buckets=200)


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def seeded_app(app):
    seed_database(app.state.db)
    return app


@pytest.fixture()
def seeded_client(seeded_app):
    with TestClient(seeded_app) as test_client:
        yield test_client


def post_forecast(client, station="T1", hour="2026-12-01T08:00:00Z",
                  members=(1.0, 2.0, 3.0, 4.0)):
    return client.post(
        "/api/v1/forecasts",
        json={"forecasts": [{
            "station_id": station, "hour_utc": hour, "members": list(members),
        }]},
    )


def post_observation(client, station="T1", hour="2026-12-01T08:00:00Z",
                     temperature=2.5):
    return client.post(
        "/api/v1/observations",
        json={"observations": [{
            "station_id": station, "hour_utc": hour, "temperature": temperature,
        }]},
    )


def histogram(client, start="2026-12-01", end="2026-12-01", buckets=10,
              station=None):
    params = {"start_date": start, "end_date": end, "buckets": buckets}
    if station is not None:
        params["station_id"] = station
    return client.get("/api/v1/verification/rank-histogram", params=params)
