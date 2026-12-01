import datetime as dt

from fastapi import APIRouter, HTTPException
from pydantic import ValidationError

from questlog import models as schemas
from questlog.services import gpi_fetcher

router = APIRouter(prefix="/gpi", tags=["gpi"])


@router.get("/status")
def status():
    return {"configured": gpi_fetcher.is_configured()}


@router.get("/preview")
def preview(period: str = "month", since_date: dt.date | None = None):
    """Fetch hours for a source config without saving a metric, for the new-quest form."""
    try:
        config = schemas.MetricSourceGPIConfig(period=period, since_date=since_date)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"]) from exc
    if not gpi_fetcher.is_configured():
        raise HTTPException(status_code=400, detail="GPI API is not configured: set GPI_API_URL and GPI_API_TOKEN")
    try:
        hours = gpi_fetcher.fetch_gpi_hours(config.period, config.since_date)
    except gpi_fetcher.GPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"period": config.period, "since_date": config.since_date, "hours": hours}
