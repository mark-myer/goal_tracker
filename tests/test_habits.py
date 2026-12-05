"""Work habits: exact daily stats, the context sent to Claude, and the ask endpoint (Claude faked)."""

import datetime as dt
from types import SimpleNamespace

import anthropic
import pytest
from fastapi.testclient import TestClient

from questlog.database import Base, DayOff, IncomeStream, SessionLocal, WorkSession, engine
from questlog.main import app
from questlog.services import habits

from conftest import login

client = login(TestClient(app))
D, T = dt.date, dt.datetime


@pytest.fixture
def data(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr("questlog.routers.habits.local_today", lambda: D(2026, 12, 2))
    with SessionLocal() as db:
        gpi = IncomeStream(name="GPI", kind="gpi", color="#338ced")
        ts = IncomeStream(name="Techsystech", kind="odoo", color="#e76624")
        db.add_all([gpi, ts])
        db.flush()

        def ws(stream, day, a, b, hours, **kw):
            db.add(WorkSession(stream_id=stream.id, day=day, start=a, end=b, hours=hours, details={}, **kw))

        # Tue Dec 1: GPI 8:00–12:00 and 13:00–17:00; Techsystech 16:30–18:00 (30 min overlap),
        # logged 2h against a 1.5h span; plus one untimed line.
        ws(gpi, D(2026, 12, 1), T(2026, 12, 1, 8), T(2026, 12, 1, 12), 4.0, description="In Office")
        ws(gpi, D(2026, 12, 1), T(2026, 12, 1, 13), T(2026, 12, 1, 17), 4.0, description="In Office")
        ws(ts, D(2026, 12, 1), T(2026, 12, 1, 16, 30), T(2026, 12, 1, 18), 2.0, project="Acme", description="Deploy")
        ws(ts, D(2026, 12, 1), None, None, 0.5, project="Acme", description="Email")
        # Wed Dec 2: late night past midnight, and a timer still running
        ws(ts, D(2026, 12, 2), T(2026, 12, 2, 22), T(2026, 12, 3, 1), 3.0, project="Acme")
        ws(gpi, D(2026, 12, 2), T(2026, 12, 2, 9), None, 1.0, open=True)
        db.add(DayOff(day=D(2026, 12, 3), label="Vacation"))
        db.commit()


def test_daily_stats(data):
    with SessionLocal() as db:
        r = habits.habits_report(db, D(2026, 12, 1), D(2026, 12, 3))
    d1, d2, d3 = r["days"]
    assert d1["hours"] == {"GPI": 8.0, "Techsystech": 2.5} and d1["total_hours"] == 10.5
    assert (d1["first_start"], d1["last_stop"], d1["span_hours"]) == ("08:00", "18:00", 10.0)
    assert d1["clocked_hours"] == 9.0 and d1["gap_hours"] == 1.0 and d1["longest_gap"] == 1.0
    assert d1["overlap_hours"] == 0.5
    assert (d1["mismatched"], d1["untimed"], d1["open"]) == (1, 1, 0)
    assert d2["last_stop"] == "01:00+1d" and d2["open"] == 1 and d2["first_start"] == "09:00"
    assert d3 == {**d3, "day_off": "Vacation", "sessions": 0, "weekday": "Thu"}
    assert r["totals"]["overlap_hours"] == 0.5 and r["totals"]["days_worked"] == 2
    assert r["streams"] == [{"name": "GPI", "color": "#338ced"}, {"name": "Techsystech", "color": "#e76624"}]


def test_context_carries_the_computed_numbers(data):
    with SessionLocal() as db:
        r = habits.habits_report(db, D(2026, 12, 1), D(2026, 12, 3))
    text = habits.build_context(r, D(2026, 12, 2))
    assert "2026-12-01 Tue | GPI 8h, Techsystech 2.5h | start 08:00 | stop 18:00 | span 10h, clocked 9h, gaps 1h (longest 1h) | overlap 0.5h | 1 mismatched | 1 untimed" in text
    assert "2026-12-03 Thu | DAY OFF (Vacation) | no work" in text
    assert "2026-12-02 | Techsystech | 22:00–01:00 | 3h | Acme" in text
    assert "2026-12-02 | GPI | 09:00–running | 1h" in text


def test_report_endpoint(data, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    r = client.get("/habits/report", params={"start": "2026-12-01", "end": "2026-12-03"}).json()
    assert r["ai_configured"] is False and len(r["sessions"]) == 6
    assert client.get("/habits/report", params={"start": "2026-01-01", "end": "2026-12-03"}).status_code == 400
    body = {"start": "2026-12-01", "end": "2026-12-03", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/habits/ask", json=body).status_code == 503
    assert client.get("/habits").status_code == 200


class FakeStream:
    def __init__(self, chunks, stop_reason="end_turn"):
        self.text_stream = iter(chunks)
        self.stop_reason = stop_reason

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return SimpleNamespace(stop_reason=self.stop_reason)


def _fake_claude(monkeypatch, chunks, stop_reason="end_turn"):
    calls = []

    def stream(**kwargs):
        calls.append(kwargs)
        return FakeStream(chunks, stop_reason)

    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    monkeypatch.setattr(anthropic, "Anthropic", lambda: fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    return calls


def test_ask_streams_the_answer_with_cached_data(data, monkeypatch):
    calls = _fake_claude(monkeypatch, ["You start ", "around **8:00**."])
    body = {"start": "2026-12-01", "end": "2026-12-03", "messages": [
        {"role": "user", "content": "When do I start?"},
        {"role": "assistant", "content": "Earlier answer"},
        {"role": "user", "content": "And finish?"},
    ]}
    res = client.post("/habits/ask", json=body)
    assert res.status_code == 200 and res.text == "You start around **8:00**."
    (kw,) = calls
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default"
    assert kw["system"][1]["cache_control"] == {"type": "ephemeral"}
    assert "2026-12-01 Tue" in kw["system"][1]["text"]
    assert kw["messages"][-1] == {"role": "user", "content": "And finish?"}


def test_ask_reports_refusals_and_validates(data, monkeypatch):
    _fake_claude(monkeypatch, [], stop_reason="refusal")
    body = {"start": "2026-12-01", "end": "2026-12-03", "messages": [{"role": "user", "content": "?"}]}
    assert "declined" in client.post("/habits/ask", json=body).text
    body["messages"].append({"role": "assistant", "content": "x"})
    assert client.post("/habits/ask", json=body).status_code == 400
    empty = {"start": "2026-11-01", "end": "2026-11-05", "messages": [{"role": "user", "content": "?"}]}
    assert client.post("/habits/ask", json=empty).status_code == 400
