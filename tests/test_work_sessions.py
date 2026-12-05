"""Work sessions: each sync saves the GPI punches and timesheet lines behind hourly streams."""

import datetime as dt

from fastapi.testclient import TestClient

from questlog.database import SessionLocal, WorkSession
from questlog.main import app
from questlog.services import gpi_fetcher, income_sync

from conftest import login
from test_income_records import _row, _times_setup, setup  # noqa: F401 - pytest fixture

client = login(TestClient(app))
D = dt.date


def _sessions(**params):
    return client.get("/income/sessions", params={"start": "2026-11-01", "end": "2026-12-31", **params}).json()


def test_odoo_sync_saves_timesheet_lines(monkeypatch):
    _times_setup(monkeypatch, "datetime", [
        _row(1, "2026-12-01", 2.0, "2026-12-01 14:00:00", "2026-12-01 16:00:00"),
        _row(2, "2026-12-01", 1.0, "2026-12-01 13:00:00", "2026-12-01 14:00:00"),
        _row(3, "2026-12-02", 1.5, "2026-12-02 15:30:00", False),
    ])
    r = _sessions()
    assert r["total_hours"] == 4.5
    assert [(s["source_ref"], s["start"], s["end"], s["open"]) for s in r["sessions"]] == [
        ("2", "2026-12-01T08:00", "2026-12-01T09:00", False),  # oldest first, in time order
        ("1", "2026-12-01T09:00", "2026-12-01T11:00", False),
        ("3", "2026-12-02T10:30", None, True),
    ]
    first = r["sessions"][0]
    assert (first["stream"], first["project"], first["description"]) == ("TS", "Acme", "x")
    assert first["url"] == "https://odoo.example/web#id=2&model=account.analytic.line&view_type=form"


def test_resync_replaces_and_failure_keeps_history(setup, monkeypatch):
    fake, stream = setup
    refs = lambda: {s["source_ref"] for s in _sessions()["sessions"]}  # noqa: E731
    assert refs() == {"14", "11", "12", "13"}
    fake.records[:] = [r for r in fake.records if r["id"] != 12]  # deleted in Odoo
    client.post(f"/income/streams/{stream['id']}/sync")
    assert refs() == {"14", "11", "13"}

    def down(*_a, **_k):
        raise ConnectionError("odoo down")

    monkeypatch.setattr(income_sync, "fetch_odoo_records", down)
    assert client.post(f"/income/streams/{stream['id']}/sync").json()["last_error"] == "odoo down"
    assert len(_sessions()["sessions"]) == 3
    assert _sessions(stream_id=999)["sessions"] == []


def test_gpi_sync_saves_punches(setup, monkeypatch):
    monkeypatch.setattr(gpi_fetcher, "today_eastern", lambda: D(2026, 12, 2))
    monkeypatch.setattr(gpi_fetcher, "month_payload", lambda m, c: {
        "by_day": {"2026-12-01": 8.72, "2026-12-02": 2.0},
        "punches": [
            {"in": "2026-12-01T07:58", "out": "2026-12-01T16:41", "open": False, "hours": 8.72, "work_type": "In Office"},
            {"in": "2026-12-02T08:00", "out": None, "open": True, "hours": 2.0, "work_type": "Remote"},
        ],
    } if m == D(2026, 12, 1) else {"by_day": {}, "punches": []})
    gpi = client.post("/income/streams", json={"name": "GPI", "kind": "gpi", "rates": [{"effective_from": "2026-01-01", "rate": 35}]}).json()
    r = _sessions(stream_id=gpi["id"])
    assert [(s["start"], s["end"], s["open"], s["description"]) for s in r["sessions"]] == [
        ("2026-12-01T07:58", "2026-12-01T16:41", False, "In Office"),
        ("2026-12-02T08:00", None, True, "Remote"),
    ]
    # both jobs in one timeline
    assert {s["stream"] for s in _sessions()["sessions"]} == {"GPI", "Techsystech hourly"}


def test_currency_streams_have_no_sessions_and_delete_cascades(setup):
    fake, stream = setup
    client.post("/income/streams", json={
        "name": "Commissions", "kind": "odoo", "unit": "currency", "connection_id": stream["connection_id"],
        "odoo_model": "account.analytic.line", "odoo_date_field": "date", "odoo_value_field": "unit_amount",
    })
    assert {s["stream"] for s in _sessions()["sessions"]} == {"Techsystech hourly"}
    client.delete(f"/income/streams/{stream['id']}")
    with SessionLocal() as db:
        assert db.query(WorkSession).count() == 0


def test_range_validation():
    assert client.get("/income/sessions", params={"start": "2026-12-02", "end": "2026-12-01"}).status_code == 400
