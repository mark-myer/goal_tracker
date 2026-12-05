import datetime as dt

import pytest
from fastapi.testclient import TestClient

from questlog.database import Base, engine
from questlog.main import app
from questlog.services import gpi_fetcher, income_sync, odoo_fetcher

from conftest import login

client = login(TestClient(app))
D = dt.date


class FakeOdoo:
    """Answers fields_get and search_read like Odoo, filtering by the date bounds in the domain."""

    def __init__(self, records):
        self.records = records
        self.calls = []

    def execute_kw(self, db, uid, key, model, method, args, kwargs=None):
        self.calls.append((method, args, kwargs))
        if method == "fields_get":
            return {
                "date": {"type": "date", "string": "Date"},
                "unit_amount": {"type": "float", "string": "Quantity"},
                "name": {"type": "char", "string": "Description"},
                "project_id": {"type": "many2one", "string": "Project"},
                "employee_id": {"type": "many2one", "string": "Employee"},
                "user_id": {"type": "many2one", "string": "User"},
                "amount": {"type": "monetary", "string": "Amount"},
            }
        if method == "search_read":
            domain = args[0]
            lo = next(c[2] for c in domain if c[0] == "date" and c[1] == ">=")
            hi = next(c[2] for c in domain if c[0] == "date" and c[1] == "<")
            fields = kwargs["fields"]
            rows = [{k: v for k, v in r.items() if k in fields or k == "id"} for r in self.records if lo <= r["date"] < hi]
            rows.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
            limit = kwargs.get("limit")
            return rows[:limit] if limit else rows
        raise AssertionError(method)


TIMESHEETS = [
    {"id": 11, "date": "2026-12-01", "unit_amount": 2.0, "name": "Client call", "project_id": [5, "Acme"], "employee_id": [1, "Marcus"], "user_id": [7, "Marcus"]},
    {"id": 12, "date": "2026-12-01", "unit_amount": 3.0, "name": "Ops shift", "project_id": [6, "Internal"], "employee_id": [2, "Someone Else"], "user_id": [7, "Marcus"]},
    {"id": 13, "date": "2026-12-02", "unit_amount": 1.5, "name": "Fix", "project_id": [5, "Acme"], "employee_id": [1, "Marcus"], "user_id": [7, "Marcus"]},
    {"id": 14, "date": "2026-11-30", "unit_amount": 9.0, "name": "Old", "project_id": [5, "Acme"], "employee_id": [1, "Marcus"], "user_id": [7, "Marcus"]},
]


@pytest.fixture
def setup(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    fake = FakeOdoo([dict(r) for r in TIMESHEETS])
    monkeypatch.setattr(odoo_fetcher, "_auth", lambda c: (7, "k", None, fake))
    monkeypatch.setattr(income_sync, "local_today", lambda: D(2026, 12, 2))
    monkeypatch.setattr("questlog.routers.income.local_today", lambda: D(2026, 12, 2))
    conn = client.post("/odoo/connections", json={"name": "TS", "url": "https://odoo.example/", "db": "db", "user": "u", "api_key": "k"}).json()["id"]
    stream = client.post("/income/streams", json={
        "name": "Techsystech hourly", "kind": "odoo", "unit": "hours", "connection_id": conn,
        "odoo_model": "account.analytic.line", "odoo_date_field": "date", "odoo_value_field": "unit_amount",
        "odoo_domain": '[["user_id","=","me"]]',
        "rates": [{"effective_from": "2026-01-01", "rate": 50}, {"effective_from": "2026-12-02", "rate": 60}],
    }).json()
    assert stream["last_error"] is None
    return fake, stream


def test_odoo_records_match_the_synced_total(setup):
    fake, stream = setup
    r = client.get("/income/records", params={"start": "2026-12-01", "end": "2026-12-02", "stream_id": stream["id"]}).json()
    s = r["streams"][0]
    assert [rec["id"] for rec in s["records"]] == [13, 12, 11]  # newest first; Nov 30 excluded
    assert s["total_units"] == 6.5 == s["synced_units"]
    # priced at the rate in effect each day: 5h × $50 + 1.5h × $60
    assert s["total_amount"] == 340.0
    assert s["records"][0]["rate"] == 60 and s["records"][0]["amount"] == 90.0
    assert [c["label"] for c in s["columns"]] == ["Description", "Project", "Employee", "User"]
    assert s["records"][1]["details"] == {"name": "Ops shift", "project_id": "Internal", "employee_id": "Someone Else", "user_id": "Marcus"}
    assert s["records"][0]["url"] == "https://odoo.example/web#id=13&model=account.analytic.line&view_type=form"
    assert s["value_label"] == "Quantity" and "account.analytic.line" in s["source"]
    # the drill-down used the same domain as the sync ("me" resolved to the uid)
    search = [c for c in fake.calls if c[0] == "search_read"][-1]
    assert search[1][0][0] == ["user_id", "=", 7]


def test_stale_sync_is_visible(setup):
    fake, stream = setup
    fake.records.append({"id": 15, "date": "2026-12-02", "unit_amount": 4.0, "name": "Late entry", "project_id": [5, "Acme"], "employee_id": [1, "Marcus"], "user_id": [7, "Marcus"]})
    s = client.get("/income/records", params={"start": "2026-12-02", "end": "2026-12-02", "stream_id": stream["id"]}).json()["streams"][0]
    assert s["total_units"] == 5.5 and s["synced_units"] == 1.5


def test_all_streams_and_errors_are_reported_per_stream(setup, monkeypatch):
    _, odoo_stream = setup
    bonus = client.post("/income/streams", json={"name": "Bonus", "kind": "manual", "unit": "currency"}).json()
    client.put(f"/income/streams/{bonus['id']}/days/2026-12-01", json={"units": 250})
    monkeypatch.setattr(gpi_fetcher, "month_payload", lambda m, c: {"by_day": {}, "punches": []})
    gpi = client.post("/income/streams", json={"name": "GPI", "kind": "gpi", "rates": [{"effective_from": "2026-01-01", "rate": 35}]}).json()

    def boom(*_a):
        raise ConnectionError("time clock offline")

    monkeypatch.setattr(gpi_fetcher, "punches_between", boom)
    r = client.get("/income/records", params={"start": "2026-12-01", "end": "2026-12-01"}).json()
    by_name = {s["name"]: s for s in r["streams"]}
    assert by_name["Techsystech hourly"]["total_units"] == 5.0
    assert by_name["Bonus"]["total_amount"] == 250 and by_name["Bonus"]["records"][0]["units"] == 250
    assert by_name["GPI"]["error"] == "time clock offline" and by_name["GPI"]["records"] == []


def test_gpi_punches(setup, monkeypatch):
    monkeypatch.setattr(gpi_fetcher, "today_eastern", lambda: D(2026, 12, 2))
    monkeypatch.setattr(gpi_fetcher, "month_payload", lambda m, c: {
        "by_day": {"2026-12-01": 8.72, "2026-12-02": 2.0},
        "punches": [
            {"in": "2026-12-01T07:58", "out": "2026-12-01T16:41", "open": False, "hours": 8.72, "work_type": "In Office"},
            {"in": "2026-12-02T08:00", "out": None, "open": True, "hours": 2.0, "work_type": "Remote"},
        ],
    } if m == D(2026, 12, 1) else {"by_day": {}, "punches": []})
    gpi = client.post("/income/streams", json={"name": "GPI", "kind": "gpi", "rates": [{"effective_from": "2026-01-01", "rate": 35}]}).json()
    s = client.get("/income/records", params={"start": "2026-12-01", "end": "2026-12-02", "stream_id": gpi["id"]}).json()["streams"][0]
    assert [(r["start"], r["end"], r["open"], r["details"]) for r in s["records"]] == [
        ("2026-12-02T08:00", None, True, {"work_type": "Remote"}),
        ("2026-12-01T07:58", "2026-12-01T16:41", False, {"work_type": "In Office"}),
    ]
    assert s["has_times"] is True
    assert s["total_amount"] == pytest.approx(10.72 * 35)


def test_range_validation(setup):
    assert client.get("/income/records", params={"start": "2026-12-02", "end": "2026-12-01"}).status_code == 400
    assert client.get("/income/records", params={"start": "2025-01-01", "end": "2026-12-01"}).status_code == 400
    assert client.get("/income/records", params={"start": "2026-12-01", "end": "2026-12-01", "stream_id": 999}).status_code == 404


def _times_setup(monkeypatch, start_type, rows):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    class Fake(FakeOdoo):
        def execute_kw(self, db, uid, key, model, method, args, kwargs=None):
            if method == "fields_get":
                meta = super().execute_kw(db, uid, key, model, method, args, kwargs)
                meta["start_time"] = {"type": start_type, "string": "Start Time"}
                meta["stop_time"] = {"type": start_type, "string": "Stop Time"}
                return meta
            return super().execute_kw(db, uid, key, model, method, args, kwargs)

    fake = Fake(rows)
    monkeypatch.setattr(odoo_fetcher, "_auth", lambda c: (7, "k", None, fake))
    monkeypatch.setattr(income_sync, "local_today", lambda: D(2026, 12, 2))
    conn = client.post("/odoo/connections", json={"name": "TS", "url": "https://odoo.example", "db": "db", "user": "u", "api_key": "k"}).json()["id"]
    stream = client.post("/income/streams", json={
        "name": "TS", "kind": "odoo", "unit": "hours", "connection_id": conn, "odoo_model": "account.analytic.line",
        "odoo_date_field": "date", "odoo_value_field": "unit_amount", "rates": [{"effective_from": "2026-01-01", "rate": 50}],
    }).json()
    r = client.get("/income/records", params={"start": "2026-12-01", "end": "2026-12-02", "stream_id": stream["id"]}).json()
    return r["streams"][0], fake


def _row(id_, day, hours, start, stop):
    return {"id": id_, "date": day, "unit_amount": hours, "name": "x", "project_id": [5, "Acme"],
            "employee_id": [1, "Marcus"], "user_id": [7, "Marcus"], "start_time": start, "stop_time": stop}


def test_odoo_datetime_start_stop_become_local_times(monkeypatch):
    s, fake = _times_setup(monkeypatch, "datetime", [
        _row(1, "2026-12-01", 2.0, "2026-12-01 14:00:00", "2026-12-01 16:00:00"),  # 09:00–11:00 Eastern
        _row(2, "2026-12-01", 1.0, "2026-12-01 13:00:00", "2026-12-01 14:00:00"),  # 08:00–09:00
        _row(3, "2026-12-02", 1.5, "2026-12-02 15:30:00", False),                    # timer still running
    ])
    assert s["has_times"] is True
    assert [(r["id"], r["start"], r["end"], r["open"]) for r in s["records"]] == [
        (3, "2026-12-02T10:30", None, True),
        (2, "2026-12-01T08:00", "2026-12-01T09:00", False),  # same day: chronological
        (1, "2026-12-01T09:00", "2026-12-01T11:00", False),
    ]
    fields = [c for c in fake.calls if c[0] == "search_read"][-1][2]["fields"]
    assert "start_time" in fields and "stop_time" in fields
    assert all("start_time" not in c["key"] for c in s["columns"])


def test_odoo_float_time_start_stop(monkeypatch):
    s, _ = _times_setup(monkeypatch, "float", [
        _row(1, "2026-12-01", 2.5, 9.5, 12.0),
        _row(2, "2026-12-01", 2.0, 23.0, 1.0),  # past midnight
    ])
    times = {r["id"]: (r["start"], r["end"]) for r in s["records"]}
    assert times[1] == ("2026-12-01T09:30", "2026-12-01T12:00")
    assert times[2] == ("2026-12-01T23:00", "2026-12-02T01:00")


def test_models_without_times_say_so(setup):
    _, stream = setup
    s = client.get("/income/records", params={"start": "2026-12-01", "end": "2026-12-01", "stream_id": stream["id"]}).json()["streams"][0]
    assert s["has_times"] is False and all(r["start"] is None for r in s["records"])
