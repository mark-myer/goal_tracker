import datetime as dt

import pytest
from fastapi.testclient import TestClient

from questlog.database import Base, engine
from questlog.main import app
from questlog.services import income_sync, odoo_fetcher
from questlog.services.income import StreamInfo, compute_summary, workdays_between

from conftest import login

client = login(TestClient(app))
D = dt.date


# ── Pace math ──────────────────────────────────────────────────
def test_workdays_between():
    assert workdays_between(D(2026, 1, 1), D(2027, 1, 1)) == 261
    assert workdays_between(D(2026, 11, 30), D(2026, 12, 7)) == 5  # Mon..Sun
    assert workdays_between(D(2026, 12, 5), D(2026, 12, 7)) == 0  # weekend
    assert workdays_between(D(2026, 12, 7), D(2026, 12, 7)) == 0


HOURLY = StreamInfo(id=1, name="GPI", unit="hours", color=None, rates=((D(2026, 1, 1), 30.0), (D(2026, 7, 1), 40.0)))
COMMISSION = StreamInfo(id=2, name="Commission", unit="currency", color=None, rates=())


def test_summary_pace_and_rates():
    # Wed 2026-12-02. 8h/workday at $30 before July and $40 after, plus one $500 commission.
    today = D(2026, 12, 2)
    ledger = []
    day = D(2026, 1, 1)
    while day <= today:
        if day.weekday() < 5:
            ledger.append((1, day, 8.0))
        day += dt.timedelta(days=1)
    ledger.append((2, D(2026, 6, 15), 500.0))

    s = compute_summary(2026, 100_000, [HOURLY, COMMISSION], ledger, today)

    per_workday = 100_000 / 261
    assert s["per_workday"] == round(per_workday, 2)
    first_half = workdays_between(D(2026, 1, 1), D(2026, 7, 1))
    second_half = workdays_between(D(2026, 7, 1), today + dt.timedelta(days=1))
    expected_ytd = first_half * 240 + second_half * 320 + 500
    assert s["ytd"] == pytest.approx(expected_ytd)

    elapsed = workdays_between(D(2026, 1, 1), today)
    assert s["workdays_elapsed"] == elapsed
    assert s["expected_to_date"] == pytest.approx(per_workday * elapsed, abs=0.01)
    assert s["ahead_by"] == pytest.approx(expected_ytd - per_workday * elapsed, abs=0.01)
    assert s["workdays_remaining"] == 261 - elapsed

    assert s["today"] == {"earned": 320.0, "target": round(per_workday, 2), "workday": True}
    assert s["week"]["start"] == "2026-11-30"
    assert s["week"]["earned"] == 960.0  # Mon-Wed
    assert s["week"]["target"] == pytest.approx(per_workday * 5, abs=0.01)
    assert [d["future"] for d in s["week"]["days"]] == [False, False, False, True, True, True, True]

    assert len(s["daily"]) == (today - D(2026, 1, 1)).days + 1
    assert s["daily"][-1]["cumulative"] == pytest.approx(expected_ytd, abs=0.05)
    stream = {row["name"]: row for row in s["streams"]}
    assert stream["GPI"]["current_rate"] == 40.0
    assert stream["Commission"]["ytd"] == 500.0
    assert s["projected"] >= s["ytd"]


def test_hours_without_a_rate_are_flagged_not_priced():
    no_rate = StreamInfo(id=1, name="TS", unit="hours", color=None, rates=())
    s = compute_summary(2026, 1000, [no_rate], [(1, D(2026, 3, 2), 5.0)], D(2026, 3, 3))
    assert s["ytd"] == 0
    assert s["streams"][0]["missing_rate"] is True
    assert s["streams"][0]["ytd_units"] == 5.0


def test_past_year_clamps_today():
    s = compute_summary(2025, 1000, [], [], D(2026, 3, 1))
    assert s["date"] == "2025-12-31"
    assert s["workdays_remaining"] == 1


# ── Odoo daily fetch ───────────────────────────────────────────
class FakeModels:
    def __init__(self, date_type, records):
        self.date_type = date_type
        self.records = records
        self.domain = None

    def execute_kw(self, db, uid, key, model, method, args, kwargs=None):
        if method == "fields_get":
            return {"date": {"type": self.date_type}, "unit_amount": {"type": "float"}}
        if method == "search_read":
            self.domain = args[0]
            return self.records
        raise AssertionError(method)


def test_odoo_daily_buckets_datetimes_in_local_time(monkeypatch):
    from zoneinfo import ZoneInfo

    models = FakeModels("datetime", [
        {"date": "2026-12-02 03:30:00", "unit_amount": 2.0},  # 22:30 Dec 1 Eastern
        {"date": "2026-12-02 15:00:00", "unit_amount": 3.0},
        {"date": False, "unit_amount": 9.0},
    ])
    monkeypatch.setattr(odoo_fetcher, "_auth", lambda c: (7, "k", None, models))
    conn = type("C", (), {"db": "db"})()
    out = odoo_fetcher.fetch_odoo_daily(
        conn, "x", "date", "unit_amount", '[["user_id","=","me"]]', D(2026, 12, 1), D(2026, 12, 3), ZoneInfo("America/New_York")
    )
    assert out == {D(2026, 12, 1): 2.0, D(2026, 12, 2): 3.0}
    assert models.domain[0] == ["user_id", "=", 7]
    assert models.domain[1:] == [["date", ">=", "2026-12-01 05:00:00"], ["date", "<", "2026-12-03 05:00:00"]]


def test_odoo_daily_rejects_non_date_field(monkeypatch):
    from zoneinfo import ZoneInfo

    models = FakeModels("char", [])
    monkeypatch.setattr(odoo_fetcher, "_auth", lambda c: (7, "k", None, models))
    with pytest.raises(ValueError, match="not a date"):
        odoo_fetcher.fetch_odoo_daily(
            type("C", (), {"db": "db"})(), "x", "date", "unit_amount", "[]", D(2026, 1, 1), D(2026, 2, 1), ZoneInfo("UTC")
        )


# ── API ────────────────────────────────────────────────────────
@pytest.fixture
def fresh(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(income_sync, "local_today", lambda: D(2026, 12, 2))
    monkeypatch.setattr("questlog.routers.income.local_today", lambda: D(2026, 12, 2))


def _odoo_connection():
    return client.post(
        "/odoo/connections",
        json={"name": "TS", "url": "https://odoo.invalid", "db": "db", "user": "u", "api_key": "k"},
    ).json()["id"]


def test_income_end_to_end(fresh, monkeypatch):
    fetched = {}

    def fake_odoo_daily(conn, model, date_field, value_field, domain, start, end, tz):
        fetched[model] = (start, end)
        if model == "account.analytic.line":
            return {D(2026, 12, 1): 6.0, D(2026, 12, 2): 2.5, D(2025, 12, 31): 99.0}
        return {D(2026, 11, 20): 1200.0}

    monkeypatch.setattr(income_sync, "fetch_odoo_daily", fake_odoo_daily)

    assert client.put("/income/goals/2026", json={"target": 100000}).json() == {"target": 100000.0, "year": 2026}
    conn_id = _odoo_connection()
    ts = client.post("/income/streams", json={
        "name": "Techsystech hourly", "kind": "odoo", "unit": "hours", "connection_id": conn_id,
        "odoo_model": "account.analytic.line", "odoo_date_field": "date", "odoo_value_field": "unit_amount",
        "odoo_domain": '[["user_id","=","me"]]', "rates": [{"effective_from": "2026-01-01", "rate": 50}],
    })
    assert ts.status_code == 200, ts.text
    assert ts.json()["last_synced_at"] is not None and ts.json()["color"]
    assert fetched["account.analytic.line"] == (D(2026, 1, 1), D(2026, 12, 3))

    client.post("/income/streams", json={
        "name": "Commissions", "kind": "odoo", "unit": "currency", "connection_id": conn_id,
        "odoo_model": "commission.line", "odoo_date_field": "date", "odoo_value_field": "amount",
    })
    bonus = client.post("/income/streams", json={"name": "Bonus", "kind": "manual", "unit": "currency"}).json()
    client.put(f"/income/streams/{bonus['id']}/days/2026-12-02", json={"units": 100})

    s = client.get("/income/summary").json()
    assert s["has_goal"] is True
    # 8.5h × $50 + $1200 + $100; the 2025 row from the source is outside the sync range and dropped
    assert s["ytd"] == 425 + 1200 + 100
    assert s["today"]["earned"] == 125 + 100
    assert {row["name"]: row["ytd"] for row in s["streams"]} == {"Techsystech hourly": 425, "Commissions": 1200, "Bonus": 100}

    # Raising the rate re-prices history without re-syncing
    body = client.get("/income/streams").json()[0]
    body["rates"] = [{"effective_from": "2026-01-01", "rate": 60}]
    for key in ("id", "last_synced_at", "last_error"):
        body.pop(key)
    assert client.put(f"/income/streams/{ts.json()['id']}", json=body).status_code == 200
    assert client.get("/income/summary").json()["streams"][0]["ytd"] == 510

    # Connection in use by a stream can't be deleted
    assert client.delete(f"/odoo/connections/{conn_id}").status_code == 409


def test_sync_failure_is_recorded_and_keeps_old_data(fresh, monkeypatch):
    calls = {"n": 0}

    def flaky(*args):
        calls["n"] += 1
        if calls["n"] > 1:
            raise ConnectionError("odoo down")
        return {D(2026, 12, 1): 4.0}

    monkeypatch.setattr(income_sync, "fetch_odoo_daily", flaky)
    conn_id = _odoo_connection()
    stream = client.post("/income/streams", json={
        "name": "TS", "kind": "odoo", "connection_id": conn_id, "odoo_model": "m",
        "odoo_date_field": "date", "odoo_value_field": "v", "rates": [{"effective_from": "2026-01-01", "rate": 10}],
    }).json()
    synced = client.post(f"/income/streams/{stream['id']}/sync").json()
    assert synced["last_error"] == "odoo down"
    assert client.get("/income/summary").json()["ytd"] == 40


def test_validation(fresh):
    assert client.post("/income/streams", json={"name": "x", "kind": "odoo"}).status_code == 422
    assert client.post("/income/streams", json={"name": "x", "kind": "gpi", "unit": "currency"}).status_code == 422
    assert client.post("/income/streams", json={
        "name": "x", "kind": "manual", "rates": [{"effective_from": "2026-01-01", "rate": 1}, {"effective_from": "2026-01-01", "rate": 2}],
    }).status_code == 422
    assert client.put("/income/goals/2026", json={"target": 0}).status_code == 422
    gpi = client.post("/income/streams", json={"name": "GPI", "kind": "gpi", "active": False}).json()
    assert client.put(f"/income/streams/{gpi['id']}/days/2026-12-01", json={"units": 3}).status_code == 400
    assert client.get("/income/summary").json()["has_goal"] is False


def test_gpi_stream_sync_reads_each_month(fresh, monkeypatch):
    from questlog.services import gpi_fetcher

    months = {
        D(2026, 11, 1): {"2026-11-24": 8.72},
        D(2026, 12, 1): {"2026-12-01": 7.0, "2026-12-02": 3.5},
    }
    seen = []

    def fake_month(month_start, current):
        seen.append((month_start, current))
        return months.get(month_start, {})

    monkeypatch.setattr(gpi_fetcher, "month_by_day", fake_month)
    monkeypatch.setattr(gpi_fetcher, "today_eastern", lambda: D(2026, 12, 2))
    client.put("/income/goals/2026", json={"target": 100000})
    stream = client.post("/income/streams", json={
        "name": "GPI", "kind": "gpi", "rates": [{"effective_from": "2026-01-01", "rate": 35}],
    }).json()
    assert stream["last_error"] is None
    assert len(seen) == 12 and seen[-1] == (D(2026, 12, 1), True) and seen[0] == (D(2026, 1, 1), False)
    s = client.get("/income/summary").json()
    assert s["ytd"] == pytest.approx((8.72 + 7.0 + 3.5) * 35)
    assert s["streams"][0]["today_units"] == 3.5


def test_colors_fill_free_slots_in_order(fresh):
    a = client.post("/income/streams", json={"name": "a", "kind": "manual", "unit": "currency"}).json()
    b = client.post("/income/streams", json={"name": "b", "kind": "manual", "unit": "currency"}).json()
    client.delete(f"/income/streams/{a['id']}")
    c = client.post("/income/streams", json={"name": "c", "kind": "manual", "unit": "currency"}).json()
    assert (a["color"], b["color"]) == ("#338ced", "#e76624")
    assert c["color"] == "#338ced"
