"""Streak goals: period math, at-risk handling, celebrations, and the API."""

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from questlog.database import Base, SessionLocal, StreakDay, StreakGoal, engine
from questlog.main import app
from questlog.services import streak_goals

from conftest import login

client = login(TestClient(app))
D = dt.date
TODAY = D(2026, 12, 9)  # a Wednesday


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr("questlog.routers.streaks.local_today", lambda: TODAY)


def _goal(db, days: dict[dt.date, float], target=2, period="day", start=D(2026, 11, 1), rest=(), freezes=True):
    goal = StreakGoal(title="Run", target=target, unit="runs", period=period, start_date=start, rest_days=list(rest), freezes=freezes)
    db.add(goal)
    db.flush()
    for day, amount in days.items():
        db.add(StreakDay(goal_id=goal.id, day=day, amount=amount))
    db.commit()
    return goal


def _back(n):
    return TODAY - dt.timedelta(days=n)


def test_daily_streak_counts_back_through_today():
    with SessionLocal() as db:
        g = _goal(db, {_back(0): 2, _back(1): 3, _back(2): 2, _back(3): 1, _back(4): 2})
        s = streak_goals.summarize(db, g, TODAY)
    assert s["status"] == "done"
    assert s["streak"] == 3  # day 3 had only 1 of 2
    assert s["best"] == 3
    assert s["total_hits"] == 4


def test_unfinished_today_keeps_streak_alive_but_at_risk():
    with SessionLocal() as db:
        g = _goal(db, {_back(0): 1, _back(1): 2, _back(2): 2})
        s = streak_goals.summarize(db, g, TODAY)
    assert s["status"] == "at_risk"
    assert s["streak"] == 2
    assert s["period_amount"] == 1


def test_missed_yesterday_breaks_streak():
    with SessionLocal() as db:
        g = _goal(db, {_back(2): 2, _back(3): 2})
        s = streak_goals.summarize(db, g, TODAY)
    assert s["status"] == "start"
    assert s["streak"] == 0
    assert s["best"] == 2


def test_weekly_streak_sums_days_into_mon_sun_weeks():
    monday = D(2026, 12, 7)
    with SessionLocal() as db:
        g = _goal(db, {
            monday: 1, TODAY: 1,  # this week: 2 of 3
            monday - dt.timedelta(days=1): 3,  # last Sunday: last week hit
            monday - dt.timedelta(days=10): 2, monday - dt.timedelta(days=12): 1,  # week before: 3
        }, target=3, period="week")
        s = streak_goals.summarize(db, g, TODAY)
    assert s["period_start"] == "2026-12-07"
    assert s["period_amount"] == 2
    assert s["status"] == "at_risk"
    assert s["streak"] == 2
    assert len(s["history"]) == streak_goals.WEEK_HISTORY


def test_period_ends_at_local_midnight():
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, {}), TODAY)
    ends = dt.datetime.fromisoformat(s["period_ends_at"])
    assert ends.date() == D(2026, 12, 10) and ends.time() == dt.time() and ends.tzinfo is not None


def test_log_celebrates_only_the_log_that_completes_the_day():
    gid = client.post("/streaks/goals", json={"title": "Run", "target": 2, "unit": "runs"}).json()["id"]
    first = client.post(f"/streaks/goals/{gid}/log", json={}).json()
    assert first["celebrate"] == {"period_hit": False, "milestone": None, "freeze_earned": False}
    assert first["status"] == "start"
    second = client.post(f"/streaks/goals/{gid}/log", json={}).json()
    assert second["celebrate"]["period_hit"] is True
    assert second["status"] == "done" and second["streak"] == 1
    third = client.post(f"/streaks/goals/{gid}/log", json={}).json()
    assert third["celebrate"]["period_hit"] is False  # already done
    assert third["today_amount"] == 3


def test_milestone_when_streak_reaches_seven_days():
    with SessionLocal() as db:
        gid = _goal(db, {_back(n): 2 for n in range(1, 7)} | {TODAY: 1}).id
    res = client.post(f"/streaks/goals/{gid}/log", json={"amount": 1}).json()
    assert res["streak"] == 7
    assert res["celebrate"] == {"period_hit": True, "milestone": 7, "freeze_earned": True}


def test_backfilling_a_past_day_reconnects_the_streak():
    with SessionLocal() as db:
        gid = _goal(db, {TODAY: 2, _back(2): 2}).id
    assert client.get(f"/streaks/goals/{gid}").json()["streak"] == 1
    res = client.put(f"/streaks/goals/{gid}/days/{_back(1).isoformat()}", json={"amount": 2}).json()
    assert res["streak"] == 3
    assert res["celebrate"] == {"period_hit": True, "milestone": 3, "freeze_earned": False}


def test_undo_never_goes_below_zero_and_future_days_are_rejected():
    gid = client.post("/streaks/goals", json={"title": "Run", "target": 2}).json()["id"]
    client.post(f"/streaks/goals/{gid}/log", json={"amount": 1})
    res = client.post(f"/streaks/goals/{gid}/log", json={"amount": -5}).json()
    assert res["today_amount"] == 0
    future = (TODAY + dt.timedelta(days=1)).isoformat()
    assert client.post(f"/streaks/goals/{gid}/log", json={"day": future}).status_code == 400


def test_logging_before_start_date_extends_history():
    with SessionLocal() as db:
        gid = _goal(db, {}, start=TODAY).id
    res = client.put(f"/streaks/goals/{gid}/days/{_back(1).isoformat()}", json={"amount": 2}).json()
    assert res["first_period"] == _back(1).isoformat()
    assert res["streak"] == 1 and res["status"] == "at_risk"


def test_crud_and_page():
    created = client.post("/streaks/goals", json={"title": "Read", "icon": "📚", "target": 30, "unit": "min", "period": "week"})
    assert created.status_code == 201
    gid = created.json()["id"]
    assert created.json()["start_date"] == TODAY.isoformat()
    updated = client.put(f"/streaks/goals/{gid}", json={"title": "Read more", "target": 45, "period": "week", "active": False}).json()
    assert updated["title"] == "Read more" and updated["active"] is False
    assert [g["id"] for g in client.get("/streaks/goals").json()] == [gid]
    assert client.delete(f"/streaks/goals/{gid}").status_code == 204
    assert client.get(f"/streaks/goals/{gid}").status_code == 404
    page = client.get("/streaks")
    assert page.status_code == 200 and "streaks.js?v=" in page.text


# ── Rest days and freezes ─────────────────────────────────────
def test_missed_rest_day_is_skipped_and_hit_rest_day_still_counts():
    sunday = 6
    rest_day = next(_back(n) for n in range(1, 8) if _back(n).weekday() == sunday)  # Sun Dec 6
    hits = {_back(n): 2 for n in range(1, 6) if _back(n) != rest_day}
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, hits, rest=[sunday], freezes=False), TODAY)
    assert s["streak"] == 4  # Sun skipped, not broken
    assert s["status"] == "at_risk"
    assert next(d for d in s["history"] if d["start"] == rest_day.isoformat())["rest"] is True
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, hits | {rest_day: 2}, rest=[sunday], freezes=False), TODAY)
    assert s["streak"] == 5


def test_today_as_rest_day():
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, {_back(1): 2}, rest=[TODAY.weekday()]), TODAY)
    assert s["status"] == "rest" and s["streak"] == 1


def test_freeze_earned_after_seven_and_spent_on_a_miss():
    # 7 hits (Nov 30–Dec 6), miss Dec 7, hit Dec 8: the freeze covers Dec 7.
    hits = {_back(n): 2 for n in range(3, 10)} | {_back(1): 2}
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, hits), TODAY)
    assert s["streak"] == 8
    assert s["freezes_banked"] == 0 and s["frozen_count"] == 1
    assert next(d for d in s["history"] if d["start"] == _back(2).isoformat())["frozen"] is True
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, hits, freezes=False), TODAY)
    assert s["streak"] == 1  # without freezes the miss breaks it


def test_freeze_bank_caps_and_reports_progress():
    hits = {_back(n): 2 for n in range(1, 25)}  # 24 days in a row: 3 earned, capped at 2
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, hits), TODAY)
    assert s["freezes_banked"] == streak_goals.MAX_FREEZES
    assert s["next_freeze_in"] is None
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, {_back(n): 2 for n in range(1, 4)}), TODAY)
    assert s["freezes_banked"] == 0 and s["next_freeze_in"] == 4


def test_two_misses_with_one_freeze_breaks_the_streak():
    hits = {_back(n): 2 for n in range(4, 11)} | {_back(1): 2}  # 7 hits, miss Dec 6 + Dec 7
    with SessionLocal() as db:
        s = streak_goals.summarize(db, _goal(db, hits), TODAY)
    assert s["streak"] == 1 and s["best"] == 7


def test_api_saves_rest_days_and_rejects_bad_ones():
    res = client.post("/streaks/goals", json={"title": "Run", "rest_days": [6, 5, 6], "freezes": False}).json()
    assert res["rest_days"] == [5, 6] and res["freezes"] is False
    assert client.post("/streaks/goals", json={"title": "x", "rest_days": [7]}).status_code == 422
    assert client.post("/streaks/goals", json={"title": "x", "rest_days": list(range(7))}).status_code == 422
    weekly = client.post("/streaks/goals", json={"title": "Ride", "period": "week", "rest_days": [6]}).json()
    assert weekly["rest_days"] == []  # rest days only apply to daily goals


def test_migration_adds_columns_to_first_release_table(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    from questlog.database import init_db

    old = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE quests (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE schema_version (version INTEGER NOT NULL)"))
        conn.execute(text("INSERT INTO schema_version VALUES (2)"))
        conn.execute(text(
            "CREATE TABLE streak_goals (id INTEGER PRIMARY KEY, title VARCHAR NOT NULL, icon VARCHAR, target FLOAT NOT NULL,"
            " unit VARCHAR, period VARCHAR NOT NULL, start_date DATE NOT NULL, active BOOLEAN NOT NULL,"
            " sort_order INTEGER NOT NULL, created_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO streak_goals VALUES (1, 'Run', NULL, 2, NULL, 'day', '2026-12-01', 1, 0, '2026-12-01')"))
    init_db(old)
    cols = {c["name"] for c in inspect(old).get_columns("streak_goals")}
    assert {"rest_days", "freezes"} <= cols
    with old.connect() as conn:
        assert conn.execute(text("SELECT rest_days, freezes FROM streak_goals")).one() == ("[]", 1)
