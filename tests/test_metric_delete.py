from fastapi.testclient import TestClient

from questlog.database import Base, MetricHistory, SessionLocal, engine
from questlog.main import app
from questlog.services import poller

from conftest import login

client = login(TestClient(app))


def setup_function(test_function):
    del test_function
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    poller.scheduler.remove_all_jobs()


def test_deleting_lagging_metric_completes_quest_and_cleans_up():
    quest = client.post(
        "/quests",
        json={
            "title": "Q",
            "xp_reward": 50,
            "metrics": [
                {"label": "done", "target_value": 10, "current_value": 0},
                {
                    "label": "lagging",
                    "target_value": 10,
                    "source_type": "url",
                    "poll_interval_sec": 60,
                    "source_url": {"url": "https://example.invalid", "json_path": "n"},
                },
            ],
        },
    ).json()
    done_id, lagging_id = (m["id"] for m in quest["metrics"])
    client.post(f"/metrics/{done_id}/log", json={"raw_value": 10})
    client.post(f"/metrics/{lagging_id}/log", json={"raw_value": 1})
    assert client.get(f"/quests/{quest['id']}").json()["status"] == "active"

    assert client.delete(f"/metrics/{lagging_id}").json() == {"deleted": True}

    after = client.get(f"/quests/{quest['id']}").json()
    assert [m["id"] for m in after["metrics"]] == [done_id]
    assert after["status"] == "completed"
    assert client.get("/user/stats").json()["total_xp"] == 50
    assert poller.scheduler.get_job(f"metric-{lagging_id}") is None
    with SessionLocal() as db:
        assert db.query(MetricHistory).filter_by(metric_id=lagging_id).count() == 0
    assert client.delete(f"/metrics/{lagging_id}").status_code == 404
