"""Fill the income ledger (income_days) from each stream's source."""

import datetime as dt
import logging

from sqlalchemy.orm import Session, selectinload

from questlog.database import IncomeDay, IncomePeriod, IncomeStream, SessionLocal, utcnow
from questlog.routers.events import broadcast_event
from questlog.services import gpi_fetcher
from questlog.services.income import TZ, local_today
from questlog.services.odoo_fetcher import fetch_odoo_daily

log = logging.getLogger(__name__)

SYNCED_KINDS = {"gpi", "odoo"}


def fetch_daily_units(stream: IncomeStream, start: dt.date, end: dt.date) -> dict[dt.date, float]:
    """Units per day in [start, end) from the stream's source."""
    if stream.kind == "gpi":
        today = gpi_fetcher.today_eastern()
        totals: dict[dt.date, float] = {}
        month = start.replace(day=1)
        while month < end and month <= today:
            current = (month.year, month.month) == (today.year, today.month)
            for day_str, hours in gpi_fetcher.month_by_day(month, current).items():
                day = dt.date.fromisoformat(day_str)
                if start <= day < end:
                    totals[day] = totals.get(day, 0.0) + float(hours)
            month = gpi_fetcher.next_month(month)
        return totals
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
        units = fetch_daily_units(stream, start, end)
    except Exception as exc:  # noqa: BLE001 - record any source failure on the stream
        log.warning("Income sync failed for stream %s (%s): %s", stream.id, stream.name, exc)
        stream.last_error = str(exc)[:500]
        db.commit()
        return False
    store_daily_units(db, stream, start, end, units)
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
