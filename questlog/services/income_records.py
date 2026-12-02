"""Drill-down: the individual source records behind an income total."""

import datetime as dt

from sqlalchemy import func
from sqlalchemy.orm import Session

from questlog.database import IncomeDay, IncomeStream
from questlog.services import gpi_fetcher
from questlog.services.income import TZ, StreamInfo
from questlog.services.odoo_fetcher import fetch_odoo_records

MAX_RECORDS = 2000


def stream_info(stream: IncomeStream) -> StreamInfo:
    return StreamInfo(
        id=stream.id, name=stream.name, kind=stream.kind, unit=stream.unit, color=stream.color,
        rates=tuple((r.effective_from, r.rate) for r in stream.rates),
    )


def _source_records(db: Session, stream: IncomeStream, start: dt.date, end: dt.date) -> dict:
    if stream.kind == "odoo":
        if not (stream.connection and stream.odoo_model and stream.odoo_date_field and stream.odoo_value_field):
            raise ValueError("Odoo stream needs a connection, model, date field and value field")
        result = fetch_odoo_records(
            stream.connection, stream.odoo_model, stream.odoo_date_field, stream.odoo_value_field,
            stream.odoo_domain, start, end, TZ, limit=MAX_RECORDS,
        )
        result["source"] = (
            f"{stream.connection.name} · {stream.odoo_model}, sum of {stream.odoo_value_field} "
            f"by {stream.odoo_date_field}, filters {stream.odoo_domain}"
        )
        return result
    if stream.kind == "gpi":
        punches = gpi_fetcher.punches_between(start, end)
        return {
            "source": "GPI time clock punches",
            "value_label": "Hours",
            "has_times": True,
            "columns": [{"key": "work_type", "label": "Type"}],
            "truncated": False,
            "records": [
                {
                    "id": None,
                    "day": p["day"],
                    "units": float(p.get("hours") or 0.0),
                    "details": {"work_type": p.get("work_type") or ""},
                    "start": p.get("in"),
                    "end": p.get("out"),
                    "open": bool(p.get("open")),
                    "url": None,
                }
                for p in punches
            ],
        }
    rows = (
        db.query(IncomeDay)
        .filter(IncomeDay.stream_id == stream.id, IncomeDay.day >= start, IncomeDay.day < end)
        .order_by(IncomeDay.day.desc())
        .all()
    )
    return {
        "source": "Entered by hand",
        "value_label": "Hours" if stream.unit == "hours" else "Amount",
        "columns": [],
        "truncated": False,
        "has_times": False,
        "records": [{"id": None, "day": r.day, "units": r.units, "details": {}, "start": None, "end": None, "open": False, "url": None} for r in rows],
    }


def stream_records(db: Session, stream: IncomeStream, start: dt.date, end: dt.date) -> dict:
    """Records for local days [start, end), priced at the rate in effect each day."""
    info = stream_info(stream)
    synced_units = (
        db.query(func.coalesce(func.sum(IncomeDay.units), 0.0))
        .filter(IncomeDay.stream_id == stream.id, IncomeDay.day >= start, IncomeDay.day < end)
        .scalar()
    )
    out = {
        "stream_id": stream.id, "name": stream.name, "kind": stream.kind, "unit": stream.unit, "color": stream.color,
        "synced_units": round(float(synced_units), 4), "records": [], "columns": [], "truncated": False,
        "total_units": 0.0, "total_amount": 0.0, "error": None, "source": None, "value_label": None, "has_times": False,
    }
    try:
        result = _source_records(db, stream, start, end)
    except Exception as exc:  # noqa: BLE001 - show the source error in the drill-down
        out["error"] = str(exc)[:500]
        return out

    total_units = total_amount = 0.0
    records = []
    for r in result["records"]:
        rate = info.rate_on(r["day"])
        amount = r["units"] * rate if rate is not None else None
        total_units += r["units"]
        total_amount += amount or 0.0
        records.append({**r, "day": r["day"].isoformat(), "rate": rate, "amount": round(amount, 2) if amount is not None else None})
    # Newest day first; within a day, in the order the work happened.
    records.sort(key=lambda r: r["start"] or "")
    records.sort(key=lambda r: r["day"], reverse=True)
    out.update(
        records=records,
        columns=result["columns"],
        truncated=result["truncated"],
        source=result["source"],
        value_label=result["value_label"],
        has_times=result.get("has_times", False),
        total_units=round(total_units, 4),
        total_amount=round(total_amount, 2),
    )
    return out
