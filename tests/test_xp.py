from fastapi.testclient import TestClient

from questlog.database import Base, engine
from questlog.main import app
from questlog.services.progress import level_info

from conftest import login

client = login(TestClient(app))


def setup_function(test_function):
    del test_function
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _quest(xp=100):
    quest = client.post(
        "/quests",
        json={"title": "Q", "xp_reward": xp, "metrics": [{"label": "m", "target_value": 10}]},
    ).json()
    return quest["id"], quest["metrics"][0]["id"]


def _log(metric_id, value):
    assert client.post(f"/metrics/{metric_id}/log", json={"raw_value": value}).status_code == 200


def _xp():
    return client.get("/user/stats").json()["total_xp"]


def test_dipping_and_recompleting_does_not_farm_xp():
    quest_id, metric_id = _quest(xp=100)
    for _ in range(3):
        _log(metric_id, 10)
        assert _xp() == 100
        _log(metric_id, 5)
        assert _xp() == 0
        assert client.get(f"/quests/{quest_id}").json()["status"] == "active"
    _log(metric_id, 10)
    assert _xp() == 100


def test_manual_status_changes_grant_and_revoke_xp():
    quest_id, _ = _quest(xp=40)
    client.patch(f"/quests/{quest_id}", json={"status": "completed"})
    assert _xp() == 40
    client.patch(f"/quests/{quest_id}", json={"status": "completed"})  # no-op
    assert _xp() == 40
    client.patch(f"/quests/{quest_id}", json={"status": "abandoned"})
    assert _xp() == 0
    assert client.patch(f"/quests/{quest_id}", json={"status": "bogus"}).status_code == 422


def test_editing_reward_of_completed_quest_adjusts_xp():
    quest_id, metric_id = _quest(xp=100)
    _log(metric_id, 10)
    quest = client.patch(f"/quests/{quest_id}", json={"xp_reward": 250}).json()
    assert quest["xp_awarded"] == 250
    assert _xp() == 250


def test_abandoned_quest_is_not_auto_completed():
    quest_id, metric_id = _quest(xp=100)
    client.patch(f"/quests/{quest_id}", json={"status": "abandoned"})
    _log(metric_id, 10)
    assert client.get(f"/quests/{quest_id}").json()["status"] == "abandoned"
    assert _xp() == 0


def test_level_thresholds_extend_past_the_table():
    assert level_info(0) == (0, 0, 100)
    assert level_info(100) == (1, 100, 250)
    assert level_info(2500) == (5, 2000, 4000)
    assert level_info(8000) == (7, 8000, 16000)
    assert level_info(20000) == (8, 16000, 32000)


def test_stats_report_level_bounds():
    quest_id, metric_id = _quest(xp=300)
    _log(metric_id, 10)
    stats = client.get("/user/stats").json()
    assert (stats["level"], stats["level_floor_xp"], stats["next_level_xp"]) == (2, 250, 500)
