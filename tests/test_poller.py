from fastapi.testclient import TestClient

from questlog.database import Base, engine
from questlog.main import app
from questlog.services import poller, sources

from conftest import login

client = login(TestClient(app))


def setup_function(test_function):
    del test_function
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    poller.scheduler.remove_all_jobs()


def _url_metric(quest_id: int, interval: int | None = 60) -> dict:
    return client.post(
        f"/quests/{quest_id}/metrics",
        json={
            "label": "Followers",
            "target_value": 100,
            "source_type": "url",
            "poll_interval_sec": interval,
            "source_url": {"url": "https://example.invalid/api", "json_path": "data.count"},
        },
    ).json()


def _job(metric_id: int):
    return poller.scheduler.get_job(f"metric-{metric_id}")


def test_new_metric_is_scheduled_without_restart():
    quest = client.post("/quests", json={"title": "Grow"}).json()
    metric = _url_metric(quest["id"])
    job = _job(metric["id"])
    assert job is not None
    assert job.trigger.interval.total_seconds() == 60


def test_metrics_created_with_quest_are_scheduled():
    quest = client.post(
        "/quests",
        json={
            "title": "Grow",
            "metrics": [
                {
                    "label": "Followers",
                    "target_value": 100,
                    "source_type": "url",
                    "poll_interval_sec": 120,
                    "source_url": {"url": "https://example.invalid", "json_path": "n"},
                }
            ],
        },
    ).json()
    assert _job(quest["metrics"][0]["id"]) is not None


def test_interval_change_reschedules_and_clearing_unschedules():
    quest = client.post("/quests", json={"title": "Grow"}).json()
    metric = _url_metric(quest["id"])

    client.patch(f"/metrics/{metric['id']}", json={"poll_interval_sec": 300})
    assert _job(metric["id"]).trigger.interval.total_seconds() == 300

    client.patch(f"/metrics/{metric['id']}", json={"poll_interval_sec": None})
    assert _job(metric["id"]) is None


def test_manual_metrics_are_never_scheduled():
    quest = client.post("/quests", json={"title": "Read"}).json()
    metric = client.post(
        f"/quests/{quest['id']}/metrics",
        json={"label": "Books", "target_value": 12, "source_type": "manual", "poll_interval_sec": 60},
    ).json()
    assert _job(metric["id"]) is None


def test_deleting_quest_unschedules_its_metrics():
    quest = client.post("/quests", json={"title": "Grow"}).json()
    metric = _url_metric(quest["id"])
    client.delete(f"/quests/{quest['id']}")
    assert _job(metric["id"]) is None


def test_poll_updates_value_and_survives_errors(monkeypatch):
    quest = client.post("/quests", json={"title": "Grow"}).json()
    metric = _url_metric(quest["id"])

    async def fake_fetch(url, json_path, headers=None):
        return 42.0

    monkeypatch.setattr(sources, "fetch_url_metric", fake_fetch)
    poller._poll_metric(metric["id"])
    assert client.get(f"/quests/{quest['id']}").json()["metrics"][0]["current_value"] == 42.0

    async def failing_fetch(url, json_path, headers=None):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(sources, "fetch_url_metric", failing_fetch)
    poller._poll_metric(metric["id"])  # must not raise
    assert client.get(f"/quests/{quest['id']}").json()["metrics"][0]["current_value"] == 42.0
