from fastapi.testclient import TestClient

from questlog.database import Base, engine
from questlog.main import app
from questlog.routers import metrics as metrics_router

from conftest import login

client = login(TestClient(app))


def setup_function(test_function):
    del test_function
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _quest_id():
    return client.post("/quests", json={"title": "Q"}).json()["id"]


def test_invalid_transform_rejected_when_saving():
    quest_id = _quest_id()
    r = client.post(
        f"/quests/{quest_id}/metrics",
        json={"label": "m", "target_value": 10, "transform_expression": "value *"},
    )
    assert r.status_code == 422
    assert "Invalid transform expression" in r.text

    ok = client.post(
        f"/quests/{quest_id}/metrics",
        json={"label": "m", "target_value": 10, "transform_expression": "100 / (value - 1)"},
    )
    assert ok.status_code == 200, "division by zero at one sample value must not reject the expression"

    r = client.patch(f"/metrics/{ok.json()['id']}", json={"transform_expression": "unknown_name + 1"})
    assert r.status_code == 422


def test_runtime_transform_error_is_400_not_500():
    quest_id = _quest_id()
    metric = client.post(
        f"/quests/{quest_id}/metrics",
        json={"label": "m", "target_value": 10, "transform_expression": "100 / (value - 1)"},
    ).json()
    r = client.post(f"/metrics/{metric['id']}/log", json={"raw_value": 1})
    assert r.status_code == 400
    assert "division" in r.json()["detail"].lower()


def test_failing_source_returns_502(monkeypatch):
    quest_id = _quest_id()
    metric = client.post(
        f"/quests/{quest_id}/metrics",
        json={
            "label": "m",
            "target_value": 10,
            "source_type": "url",
            "source_url": {"url": "https://example.invalid", "json_path": "n"},
        },
    ).json()

    async def boom(*_args, **_kwargs):
        raise ConnectionError("connection refused")

    monkeypatch.setattr(metrics_router, "fetch_url_metric", boom)
    r = client.post(f"/metrics/{metric['id']}/test")
    assert r.status_code == 502
    assert "connection refused" in r.json()["detail"]


def test_refreshing_webhook_metric_explains_itself():
    quest_id = _quest_id()
    metric = client.post(
        f"/quests/{quest_id}/metrics", json={"label": "m", "target_value": 10, "source_type": "webhook"}
    ).json()
    r = client.post(f"/metrics/{metric['id']}/test")
    assert r.status_code == 400
    assert "webhook" in r.json()["detail"].lower()
