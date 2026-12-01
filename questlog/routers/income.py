import datetime as dt

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from questlog import models as schemas
from questlog.database import IncomeDay, IncomeGoal, IncomeRate, IncomeStream, OdooConnection, get_db
from questlog.services.income import StreamInfo, compute_summary, local_today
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


# ── Goal ───────────────────────────────────────────────────────
@router.get("/goals", response_model=list[schemas.IncomeGoalOut])
def list_goals(db: Session = Depends(get_db)):
    return db.query(IncomeGoal).order_by(IncomeGoal.year).all()


@router.put("/goals/{year}", response_model=schemas.IncomeGoalOut)
def set_goal(year: int, payload: schemas.IncomeGoalIn, db: Session = Depends(get_db)):
    if not 2000 <= year <= 2100:
        raise HTTPException(status_code=400, detail="Year out of range")
    goal = db.query(IncomeGoal).filter(IncomeGoal.year == year).first() or IncomeGoal(year=year)
    goal.target = payload.target
    db.add(goal)
    db.commit()
    return goal


# ── Summary ────────────────────────────────────────────────────
@router.get("/summary")
def summary(year: int | None = None, db: Session = Depends(get_db)):
    year = year or local_today().year
    goal = db.query(IncomeGoal).filter(IncomeGoal.year == year).first()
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
    ledger = (
        db.query(IncomeDay.stream_id, IncomeDay.day, IncomeDay.units)
        .filter(IncomeDay.day >= dt.date(year, 1, 1), IncomeDay.day < dt.date(year + 1, 1, 1))
        .all()
    )
    result = compute_summary(year, goal.target if goal else 0.0, infos, [tuple(row) for row in ledger], local_today())
    result["has_goal"] = goal is not None
    return result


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
