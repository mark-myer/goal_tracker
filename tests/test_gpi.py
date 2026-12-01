import datetime as dt

import httpx
import pytest
from fastapi.testclient import TestClient

from questlog.database import Base, engine
from questlog.main import app
from questlog.services import gpi_fetcher, poller

from conftest import login

client = login(TestClient(app))

# Fake GPI Hours API: by_day hours per month, keyed by "YYYY-MM".
MONTHS = {
    "2026-10": {"2026-10-05": 8.0, "2026-10-20": 7.5},
    "2026-11": {"2026-11-03": 8.0, "2026-11-24": 8.72},
    "2026-12": {"2026-12-01": 4.25},
}


class FakeAPI:
    def __init__(self):
        self.calls = []
        self.status = 200

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params))
        assert headers == {"Authorization": "Bearer gpi-token"}
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "Service Unavailable", "message": "Time clock database unreachable"})
        kind = url.rsplit("/", 1)[1]
        if kind == "month":
            by_day = MONTHS.get(params["date"][:7], {})
            return httpx.Response(200, json={"period": "month", "by_day": by_day, "total_hours": round(sum(by_day.values()), 2)})
        return httpx.Response(200, json={"period": kind, "by_day": {}, "total_hours": 12.5})


@pytest.fixture(autouse=True)
def fake_api(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    poller.scheduler.remove_all_jobs()
    gpi_fetcher.clear_cache()
    monkeypatch.setenv("GPI_API_URL", "https://gpi.invalid/")
    monkeypatch.setenv("GPI_API_TOKEN", "gpi-token")
    monkeypatch.setattr(gpi_fetcher, "today_eastern", lambda: dt.date(2026, 12, 1))
    api = FakeAPI()
    monkeypatch.setattr(gpi_fetcher.httpx, "get", api)
    return api


def _earnings_metric(period="since", since_date="2026-10-15", rate=35):
    source = {"period": period, "since_date": since_date}
    quest = client.post(
        "/quests",
        json={
            "title": "Earn",
            "xp_reward": 10,
            "metrics": [
                {
                    "label": "Grace Press earnings",
                    "target_value": 1000,
                    "unit": "$",
                    "source_type": "gpi",
                    "poll_interval_sec": 30,
                    "transform_expression": f"value * {rate}",
                    "source_gpi": source,
                }
            ],
        },
    ).json()
    return quest["id"], quest["metrics"][0]["id"]


def test_cumulative_hours_since_date_become_earnings(fake_api):
    quest_id, metric_id = _earnings_metric()
    r = client.post(f"/metrics/{metric_id}/test").json()
    # Oct 20 (7.5) + all of Nov (16.72) + Dec 1 (4.25); Oct 5 is before the start date.
    assert r["raw_value"] == 28.47
    assert r["transformed_value"] == pytest.approx(28.47 * 35)
    assert [p["date"] for _, p in fake_api.calls] == ["2026-10-01", "2026-11-01", "2026-12-01"]


def test_past_months_are_cached_current_month_is_not(fake_api):
    _, metric_id = _earnings_metric()
    client.post(f"/metrics/{metric_id}/test")
    fake_api.calls.clear()
    client.post(f"/metrics/{metric_id}/test")
    assert [p["date"] for _, p in fake_api.calls] == ["2026-12-01"]


def test_current_period_uses_total_hours(fake_api):
    _, metric_id = _earnings_metric(period="week", since_date=None)
    assert client.post(f"/metrics/{metric_id}/test").json()["raw_value"] == 12.5
    assert fake_api.calls == [("https://gpi.invalid/hours/week", None)]


def test_since_requires_a_date():
    quest_id = client.post("/quests", json={"title": "Q"}).json()["id"]
    r = client.post(
        f"/quests/{quest_id}/metrics",
        json={"label": "m", "target_value": 1, "source_type": "gpi", "source_gpi": {"period": "since"}},
    )
    assert r.status_code == 422


def test_polls_at_most_once_a_minute():
    _, metric_id = _earnings_metric()
    assert poller.scheduler.get_job(f"metric-{metric_id}").trigger.interval.total_seconds() == 60


def test_upstream_error_is_reported(fake_api):
    fake_api.status = 503
    _, metric_id = _earnings_metric(period="day", since_date=None)
    r = client.post(f"/metrics/{metric_id}/test")
    assert r.status_code == 502
    assert "503" in r.json()["detail"] and "unreachable" in r.json()["detail"]


def test_preview_and_status(fake_api, monkeypatch):
    assert client.get("/gpi/status").json() == {"configured": True}
    r = client.get("/gpi/preview", params={"period": "since", "since_date": "2026-11-01"}).json()
    assert r["hours"] == 20.97
    assert client.get("/gpi/preview", params={"period": "since"}).status_code == 422

    monkeypatch.delenv("GPI_API_TOKEN")
    assert client.get("/gpi/status").json() == {"configured": False}
    assert client.get("/gpi/preview").status_code == 400
