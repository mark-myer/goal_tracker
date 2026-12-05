import datetime as dt

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from questlog import models as schemas
from questlog.database import DayOff, IncomeDay, IncomePeriod, IncomeRate, IncomeStream, OdooConnection, WorkSession, get_db
from questlog.services.holidays import us_federal_holidays_between
from questlog.services.income import StreamInfo, Workdays, compute_summary, local_today
from questlog.services.income_records import stream_records
from questlog.services.income_sync import SYNCED_KINDS, fetch_daily_units, sync_all, sync_stream

router = APIRouter(prefix="/income", tags=["income"])

# Categorical series colors (dark-surface steps), assigned in this fixed order so
# each stream keeps its color; order validated for colorblind separation.
DEFAULT_COLORS = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]


def _stream_or_404(db: Session, stream_id: int) -> IncomeStream:
    stream = (
        db.query(IncomeStream)
        .options(selectinload(IncomeStream.rates), selectinload(IncomeStream.connection))
        .filter(IncomeStream.id == stream_id)
        .first()
    )
    if not stream:
        raise HTTPException(status_code=404, detail="Income stream not found")
    return stream


def _next_color(db: Session) -> str:
    """First palette color no stream uses yet, so colors never repeat while slots remain."""
    used = {color for (color,) in db.query(IncomeStream.color).all()}
    free = [c for c in DEFAULT_COLORS if c not in used]
    return free[0] if free else DEFAULT_COLORS[len(used) % len(DEFAULT_COLORS)]


def _apply(db: Session, stream: IncomeStream, payload: schemas.IncomeStreamIn) -> None:
    if payload.connection_id is not None and not db.get(OdooConnection, payload.connection_id):
        raise HTTPException(status_code=400, detail="Odoo connection not found")
    data = payload.model_dump(exclude={"rates"})
    if data["color"] is None:
        data["color"] = stream.color or _next_color(db)
    for field, value in data.items():
        setattr(stream, field, value)
    stream.rates = [IncomeRate(effective_from=r.effective_from, rate=r.rate) for r in sorted(payload.rates, key=lambda r: r.effective_from)]


# ── Goal periods ───────────────────────────────────────────────
def _days_off(db: Session, start: dt.date, end: dt.date) -> dict[dt.date, str]:
    rows = db.query(DayOff).filter(DayOff.day >= start, DayOff.day <= end).all()
    return {row.day: row.label for row in rows}


def _period_out(db: Session, period: IncomePeriod) -> schemas.IncomePeriodOut:
    off = _days_off(db, period.start_date, period.end_date)
    wd = Workdays(period.start_date, period.end_date + dt.timedelta(days=1), set(off))
    return schemas.IncomePeriodOut(
        id=period.id,
        name=period.name,
        start_date=period.start_date,
        end_date=period.end_date,
        target=period.target,
        workdays=wd.total,
        per_workday=round(period.target / wd.total, 2) if wd.total else 0.0,
        days_off=sum(1 for d in off if d.weekday() < 5),
    )


def _period_or_404(db: Session, period_id: int) -> IncomePeriod:
    period = db.get(IncomePeriod, period_id)
    if not period:
        raise HTTPException(status_code=404, detail="Goal period not found")
    return period


def _default_name(payload: schemas.IncomePeriodIn) -> str:
    if payload.name.strip():
        return payload.name.strip()
    s, e = payload.start_date, payload.end_date
    if (s.month, s.day, e.month, e.day) == (1, 1, 12, 31) and s.year == e.year:
        return str(s.year)
    return f"{s:%b %Y} – {e:%b %Y}"


def current_period(db: Session, today: dt.date) -> IncomePeriod | None:
    """The period containing today (latest-starting if several), else the most recent one."""
    periods = db.query(IncomePeriod).order_by(IncomePeriod.start_date.desc()).all()
    active = [p for p in periods if p.start_date <= today <= p.end_date]
    if active:
        return active[0]
    past = [p for p in periods if p.start_date <= today]
    return past[0] if past else (periods[-1] if periods else None)


@router.get("/periods", response_model=list[schemas.IncomePeriodOut])
def list_periods(db: Session = Depends(get_db)):
    periods = db.query(IncomePeriod).order_by(IncomePeriod.start_date.desc()).all()
    return [_period_out(db, p) for p in periods]


@router.post("/periods", response_model=schemas.IncomePeriodOut)
def create_period(payload: schemas.IncomePeriodIn, db: Session = Depends(get_db)):
    period = IncomePeriod(**payload.model_dump(exclude={"name"}), name=_default_name(payload))
    db.add(period)
    db.commit()
    return _period_out(db, period)


@router.put("/periods/{period_id}", response_model=schemas.IncomePeriodOut)
def update_period(period_id: int, payload: schemas.IncomePeriodIn, db: Session = Depends(get_db)):
    period = _period_or_404(db, period_id)
    for key, value in payload.model_dump(exclude={"name"}).items():
        setattr(period, key, value)
    period.name = _default_name(payload)
    db.commit()
    return _period_out(db, period)


@router.delete("/periods/{period_id}")
def delete_period(period_id: int, db: Session = Depends(get_db)):
    db.delete(_period_or_404(db, period_id))
    db.commit()
    return {"deleted": True}


# ── Days off ───────────────────────────────────────────────────
@router.get("/days-off", response_model=list[schemas.DayOffOut])
def list_days_off(start: dt.date | None = None, end: dt.date | None = None, db: Session = Depends(get_db)):
    query = db.query(DayOff)
    if start:
        query = query.filter(DayOff.day >= start)
    if end:
        query = query.filter(DayOff.day <= end)
    return query.order_by(DayOff.day).all()


@router.put("/days-off/{day}", response_model=schemas.DayOffOut)
def set_day_off(day: dt.date, payload: schemas.DayOffIn, db: Session = Depends(get_db)):
    row = db.query(DayOff).filter(DayOff.day == day).first() or DayOff(day=day)
    row.label = payload.label
    db.add(row)
    db.commit()
    return row


@router.delete("/days-off/{day}")
def delete_day_off(day: dt.date, db: Session = Depends(get_db)):
    deleted = db.query(DayOff).filter(DayOff.day == day).delete()
    db.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail="Not a day off")
    return {"deleted": True}


@router.post("/days-off/us-federal", response_model=list[schemas.DayOffOut])
def add_us_federal_holidays(start: dt.date, end: dt.date, db: Session = Depends(get_db)):
    """Add observed US federal holidays in [start, end]; existing days off are left as they are."""
    if end < start or (end - start).days > 3 * 366:
        raise HTTPException(status_code=400, detail="Invalid date range")
    existing = {row.day for row in db.query(DayOff).filter(DayOff.day >= start, DayOff.day <= end)}
    added = [DayOff(day=day, label=name) for day, name in us_federal_holidays_between(start, end) if day not in existing]
    db.add_all(added)
    db.commit()
    return added


# ── Summary ────────────────────────────────────────────────────
@router.get("/summary")
def summary(period_id: int | None = None, db: Session = Depends(get_db)):
    today = local_today()
    period = _period_or_404(db, period_id) if period_id else current_period(db, today)
    streams = (
        db.query(IncomeStream)
        .options(selectinload(IncomeStream.rates))
        .filter(IncomeStream.active.is_(True))
        .order_by(IncomeStream.sort_order, IncomeStream.id)
        .all()
    )
    infos = [
        StreamInfo(
            id=s.id,
            name=s.name,
            kind=s.kind,
            unit=s.unit,
            color=s.color,
            rates=tuple((r.effective_from, r.rate) for r in s.rates),
            last_synced_at=s.last_synced_at,
            last_error=s.last_error,
        )
        for s in streams
    ]
    if period is None:
        # No goal yet: still report streams so the setup screen can say what's missing.
        start, end, target = dt.date(today.year, 1, 1), dt.date(today.year, 12, 31), 0.0
    else:
        start, end, target = period.start_date, period.end_date, period.target
    ledger = (
        db.query(IncomeDay.stream_id, IncomeDay.day, IncomeDay.units)
        .filter(IncomeDay.day >= start, IncomeDay.day <= end)
        .all()
    )
    result = compute_summary(
        start, end, target, infos, [tuple(row) for row in ledger], today, _days_off(db, start, end)
    )
    result["has_goal"] = period is not None
    result["period"] = {"id": period.id, "name": period.name} if period else None
    return result


# ── Drill-down ─────────────────────────────────────────────────
@router.get("/records")
def income_records(start: dt.date, end: dt.date, stream_id: int | None = None, db: Session = Depends(get_db)):
    """The source records (timesheets, punches, commissions…) behind totals for days start..end inclusive."""
    if end < start or (end - start).days > 400:
        raise HTTPException(status_code=400, detail="Pick a range of at most 400 days")
    query = (
        db.query(IncomeStream)
        .options(selectinload(IncomeStream.rates), selectinload(IncomeStream.connection))
        .order_by(IncomeStream.sort_order, IncomeStream.id)
    )
    if stream_id is not None:
        streams = query.filter(IncomeStream.id == stream_id).all()
        if not streams:
            raise HTTPException(status_code=404, detail="Income stream not found")
    else:
        streams = query.filter(IncomeStream.active.is_(True)).all()
    stop = end + dt.timedelta(days=1)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "streams": [stream_records(db, s, start, stop) for s in streams],
    }


# ── Work sessions ──────────────────────────────────────────────
@router.get("/sessions")
def work_sessions(start: dt.date, end: dt.date, stream_id: int | None = None, db: Session = Depends(get_db)):
    """Saved work blocks (GPI punches, timesheet lines) for days start..end inclusive, in time order.

    These come from the last sync, not the live source, so history stays
    available when a source is offline. start/end are local wall-clock times.
    """
    if end < start or (end - start).days > 400:
        raise HTTPException(status_code=400, detail="Pick a range of at most 400 days")
    query = (
        db.query(WorkSession, IncomeStream.name)
        .join(IncomeStream, WorkSession.stream_id == IncomeStream.id)
        .filter(WorkSession.day >= start, WorkSession.day <= end)
    )
    if stream_id is not None:
        query = query.filter(WorkSession.stream_id == stream_id)
    rows = query.all()
    rows.sort(key=lambda row: (row[0].day, row[0].start or dt.datetime.combine(row[0].day, dt.time()), row[0].id))

    def iso(value: dt.datetime | None) -> str | None:
        return value.isoformat(timespec="minutes") if value else None

    sessions = [
        {
            "id": ws.id, "stream_id": ws.stream_id, "stream": name, "day": ws.day.isoformat(),
            "start": iso(ws.start), "end": iso(ws.end), "hours": ws.hours, "open": ws.open,
            "project": ws.project, "task": ws.task, "description": ws.description,
            "source_ref": ws.source_ref, "url": ws.url, "synced_at": ws.synced_at.isoformat(),
        }
        for ws, name in rows
    ]
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "total_hours": round(sum(s["hours"] for s in sessions), 2),
        "sessions": sessions,
    }


# ── Streams ────────────────────────────────────────────────────
@router.get("/streams", response_model=list[schemas.IncomeStreamOut])
def list_streams(db: Session = Depends(get_db)):
    return (
        db.query(IncomeStream)
        .options(selectinload(IncomeStream.rates))
        .order_by(IncomeStream.sort_order, IncomeStream.id)
        .all()
    )


@router.post("/streams", response_model=schemas.IncomeStreamOut)
def create_stream(payload: schemas.IncomeStreamIn, db: Session = Depends(get_db)):
    stream = IncomeStream()
    _apply(db, stream, payload)
    db.add(stream)
    db.commit()
    if stream.kind in SYNCED_KINDS and stream.active:
        sync_stream(db, stream)
    return _stream_or_404(db, stream.id)


@router.put("/streams/{stream_id}", response_model=schemas.IncomeStreamOut)
def update_stream(stream_id: int, payload: schemas.IncomeStreamIn, db: Session = Depends(get_db)):
    stream = _stream_or_404(db, stream_id)
    source_changed = (stream.kind, stream.connection_id, stream.odoo_model, stream.odoo_date_field,
                      stream.odoo_value_field, stream.odoo_domain) != (
        payload.kind, payload.connection_id, payload.odoo_model, payload.odoo_date_field,
        payload.odoo_value_field, payload.odoo_domain)
    _apply(db, stream, payload)
    if source_changed:
        db.query(IncomeDay).filter(IncomeDay.stream_id == stream.id).delete(synchronize_session=False)
    db.commit()
    if source_changed and stream.kind in SYNCED_KINDS and stream.active:
        sync_stream(db, stream)
    return _stream_or_404(db, stream.id)


@router.delete("/streams/{stream_id}")
def delete_stream(stream_id: int, db: Session = Depends(get_db)):
    stream = _stream_or_404(db, stream_id)
    db.delete(stream)
    db.commit()
    return {"deleted": True}


@router.post("/streams/{stream_id}/sync", response_model=schemas.IncomeStreamOut)
def sync_one(stream_id: int, db: Session = Depends(get_db)):
    stream = _stream_or_404(db, stream_id)
    if stream.kind not in SYNCED_KINDS:
        raise HTTPException(status_code=400, detail="Manual streams have nothing to sync")
    sync_stream(db, stream)
    return _stream_or_404(db, stream.id)


@router.post("/sync")
def sync_everything():
    return {"synced": sync_all()}


@router.post("/streams/preview")
def preview_stream(payload: schemas.IncomeStreamIn, db: Session = Depends(get_db)):
    """Fetch the last 30 days for a stream config without saving it."""
    if payload.kind not in SYNCED_KINDS:
        raise HTTPException(status_code=400, detail="Only GPI and Odoo streams can be previewed")
    stream = IncomeStream(**payload.model_dump(exclude={"rates"}))
    if payload.connection_id:
        stream.connection = db.get(OdooConnection, payload.connection_id)
    end = local_today() + dt.timedelta(days=1)
    start = end - dt.timedelta(days=30)
    try:
        units = fetch_daily_units(stream, start, end)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Fetching source failed: {exc}") from exc
    return {
        "start": start.isoformat(),
        "end": (end - dt.timedelta(days=1)).isoformat(),
        "days": {day.isoformat(): round(value, 2) for day, value in sorted(units.items())},
        "total_units": round(sum(units.values()), 2),
    }


@router.put("/streams/{stream_id}/days/{day}")
def set_manual_day(stream_id: int, day: dt.date, payload: schemas.IncomeDayIn, db: Session = Depends(get_db)):
    """Record units for one day on a manual stream (0 clears it)."""
    stream = _stream_or_404(db, stream_id)
    if stream.kind != "manual":
        raise HTTPException(status_code=400, detail="Only manual streams accept entries; synced streams are overwritten")
    row = db.query(IncomeDay).filter(IncomeDay.stream_id == stream_id, IncomeDay.day == day).first()
    if payload.units == 0:
        if row:
            db.delete(row)
    elif row:
        row.units = payload.units
    else:
        db.add(IncomeDay(stream_id=stream_id, day=day, units=payload.units))
    db.commit()
    return {"stream_id": stream_id, "day": day.isoformat(), "units": payload.units}
