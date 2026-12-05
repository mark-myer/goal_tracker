"""Fill the income ledger (income_days) from each stream's source."""

import datetime as dt
import logging

from sqlalchemy.orm import Session, selectinload

from questlog.database import IncomeDay, IncomePeriod, IncomeStream, SessionLocal, WorkSession, utcnow
from questlog.routers.events import broadcast_event
from questlog.services import gpi_fetcher
from questlog.services.income import TZ, local_today
from questlog.services.odoo_fetcher import fetch_odoo_daily, fetch_odoo_records

log = logging.getLogger(__name__)

SYNCED_KINDS = {"gpi", "odoo"}


def fetch_daily_units(stream: IncomeStream, start: dt.date, end: dt.date) -> dict[dt.date, float]:
    """Units per day in [start, end) from the stream's source."""
    if stream.kind == "gpi":
        return _gpi_units_and_sessions(start, end)[0]
    if stream.kind == "odoo":
        if not (stream.connection and stream.odoo_model and stream.odoo_date_field and stream.odoo_value_field):
            raise ValueError("Odoo stream needs a connection, model, date field and value field")
        return fetch_odoo_daily(
            stream.connection,
            stream.odoo_model,
            stream.odoo_date_field,
            stream.odoo_value_field,
            stream.odoo_domain,
            start,
            end,
            TZ,
        )
    raise ValueError(f"Stream kind '{stream.kind}' is not synced from a source")


def _gpi_units_and_sessions(start: dt.date, end: dt.date) -> tuple[dict[dt.date, float], list[dict]]:
    """Daily hours and punches in [start, end), one API call per month."""
    today = gpi_fetcher.today_eastern()
    totals: dict[dt.date, float] = {}
    sessions: list[dict] = []
    month = start.replace(day=1)
    while month < end and month <= today:
        current = (month.year, month.month) == (today.year, today.month)
        payload = gpi_fetcher.month_payload(month, current)
        for day_str, hours in payload["by_day"].items():
            day = dt.date.fromisoformat(day_str)
            if start <= day < end:
                totals[day] = totals.get(day, 0.0) + float(hours)
        for p in payload.get("punches", []):
            day = dt.date.fromisoformat(p["in"][:10])
            if start <= day < end:
                sessions.append({
                    "source_ref": p["in"], "day": day, "start": p.get("in"), "end": p.get("out"),
                    "hours": float(p.get("hours") or 0.0), "open": bool(p.get("open")),
                    "project": None, "task": None, "description": p.get("work_type") or None,
                    "details": {"work_type": p.get("work_type")}, "url": None,
                })
        month = gpi_fetcher.next_month(month)
    return totals, sessions


def _odoo_units_and_sessions(stream: IncomeStream, start: dt.date, end: dt.date) -> tuple[dict[dt.date, float], list[dict]]:
    """Daily totals and the timesheet lines behind them, from one search_read."""
    result = fetch_odoo_records(
        stream.connection, stream.odoo_model, stream.odoo_date_field, stream.odoo_value_field,
        stream.odoo_domain, start, end, TZ, limit=None,
    )
    totals: dict[dt.date, float] = {}
    sessions = []
    for r in result["records"]:
        totals[r["day"]] = totals.get(r["day"], 0.0) + r["units"]
        d = r["details"]
        sessions.append({
            "source_ref": str(r["id"]) if r["id"] is not None else None, "day": r["day"],
            "start": r["start"], "end": r["end"], "hours": r["units"], "open": r["open"],
            "project": d.get("project_id") or None, "task": d.get("task_id") or None,
            "description": d.get("name") or None, "details": d, "url": r["url"],
        })
    return totals, sessions


def fetch_units_and_sessions(stream: IncomeStream, start: dt.date, end: dt.date) -> tuple[dict[dt.date, float], list[dict] | None]:
    """Daily units in [start, end), plus the work sessions behind them for hourly streams (else None)."""
    if stream.kind == "gpi":
        return _gpi_units_and_sessions(start, end)
    if stream.kind == "odoo" and stream.unit == "hours":
        if not (stream.connection and stream.odoo_model and stream.odoo_date_field and stream.odoo_value_field):
            raise ValueError("Odoo stream needs a connection, model, date field and value field")
        return _odoo_units_and_sessions(stream, start, end)
    return fetch_daily_units(stream, start, end), None


def _parse_local(value: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(value) if value else None


def store_sessions(db: Session, stream: IncomeStream, start: dt.date, end: dt.date, sessions: list[dict]) -> None:
    """Replace the stream's saved work sessions in [start, end); older history is kept."""
    db.query(WorkSession).filter(
        WorkSession.stream_id == stream.id, WorkSession.day >= start, WorkSession.day < end
    ).delete(synchronize_session=False)
    now = utcnow()
    for s in sessions:
        if start <= s["day"] < end:
            db.add(WorkSession(
                stream_id=stream.id, source_ref=s["source_ref"], day=s["day"],
                start=_parse_local(s["start"]), end=_parse_local(s["end"]), hours=round(s["hours"], 4),
                open=s["open"], project=s["project"], task=s["task"], description=s["description"],
                details=s["details"], url=s["url"], synced_at=now,
            ))


def store_daily_units(db: Session, stream: IncomeStream, start: dt.date, end: dt.date, units: dict[dt.date, float]) -> None:
    """Replace the stream's ledger rows in [start, end) with `units`."""
    db.query(IncomeDay).filter(
        IncomeDay.stream_id == stream.id, IncomeDay.day >= start, IncomeDay.day < end
    ).delete(synchronize_session=False)
    for day, value in sorted(units.items()):
        if start <= day < end and value:
            db.add(IncomeDay(stream_id=stream.id, day=day, units=round(value, 4)))


def sync_range_for(db: Session) -> tuple[dt.date, dt.date]:
    """From the earliest goal period that has started (or Jan 1 of this year if none) to today."""
    today = local_today()
    starts = [start for (start,) in db.query(IncomePeriod.start_date).all() if start <= today]
    return min([*starts, dt.date(today.year, 1, 1)]), today + dt.timedelta(days=1)


def sync_stream(db: Session, stream: IncomeStream) -> bool:
    start, end = sync_range_for(db)
    try:
        units, sessions = fetch_units_and_sessions(stream, start, end)
    except Exception as exc:  # noqa: BLE001 - record any source failure on the stream
        log.warning("Income sync failed for stream %s (%s): %s", stream.id, stream.name, exc)
        stream.last_error = str(exc)[:500]
        db.commit()
        return False
    store_daily_units(db, stream, start, end, units)
    if sessions is not None:
        store_sessions(db, stream, start, end, sessions)
    stream.last_synced_at = utcnow()
    stream.last_error = None
    db.commit()
    return True


def sync_all() -> dict[int, bool]:
    db = SessionLocal()
    try:
        streams = (
            db.query(IncomeStream)
            .options(selectinload(IncomeStream.connection))
            .filter(IncomeStream.active.is_(True), IncomeStream.kind.in_(SYNCED_KINDS))
            .all()
        )
        results = {stream.id: sync_stream(db, stream) for stream in streams}
    finally:
        db.close()
    if results:
        broadcast_event({"streams": results}, event="income_update")
    return results
