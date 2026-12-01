import datetime as dt
import logging
import os

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import selectinload

from questlog.database import Metric, MetricSourceOdoo, Quest, SessionLocal
from questlog.routers.events import broadcast_event
from questlog.services.progress import apply_metric_update
from questlog.services.sources import POLLABLE_SOURCES, fetch_raw_value
from questlog.services.transform import apply_transform

log = logging.getLogger(__name__)

scheduler = BackgroundScheduler(daemon=True)

MIN_POLL_INTERVAL_SEC = 10
# Per-source floors, e.g. the GPI Hours API asks for at most one call a minute.
SOURCE_MIN_POLL_SEC = {"gpi": 60}


def _job_id(metric_id: int) -> str:
    return f"metric-{metric_id}"


def _poll_metric(metric_id: int) -> None:
    db = SessionLocal()
    try:
        metric = (
            db.query(Metric)
            .options(
                selectinload(Metric.quest).selectinload(Quest.metrics),
                selectinload(Metric.url_source),
                selectinload(Metric.odoo_source).selectinload(MetricSourceOdoo.connection),
                selectinload(Metric.gpi_source),
            )
            .filter(Metric.id == metric_id)
            .first()
        )
        if not metric:
            unschedule_metric(metric_id)
            return
        if metric.source_type not in POLLABLE_SOURCES:
            return

        raw = fetch_raw_value(metric)

        value = apply_transform(raw, metric.transform_expression)
        progress, _completed = apply_metric_update(db, metric, raw, value)
        db.commit()

        broadcast_event(
            {
                "metric_id": metric.id,
                "raw_value": raw,
                "value": value,
                "quest_id": metric.quest_id,
                "quest_progress": progress,
            }
        )
    except Exception:
        db.rollback()
        log.exception("Polling metric %s failed", metric_id)
    finally:
        db.close()


def schedule_metric(metric: Metric) -> None:
    """Add, update or remove the polling job for a metric to match its current config."""
    # Remove first: replace_existing is ignored for jobs added before the
    # scheduler starts, which would leave a stale duplicate behind.
    unschedule_metric(metric.id)
    interval = metric.poll_interval_sec
    if metric.source_type not in POLLABLE_SOURCES or not interval or interval <= 0:
        return
    scheduler.add_job(
        _poll_metric,
        "interval",
        seconds=max(interval, MIN_POLL_INTERVAL_SEC, SOURCE_MIN_POLL_SEC.get(metric.source_type, 0)),
        id=_job_id(metric.id),
        args=[metric.id],
        replace_existing=True,
    )


def unschedule_metric(metric_id: int) -> None:
    try:
        scheduler.remove_job(_job_id(metric_id))
    except JobLookupError:
        pass


INCOME_SYNC_SEC = int(os.getenv("INCOME_SYNC_SEC", "900"))


def _sync_income() -> None:
    from questlog.services.income_sync import sync_all  # local import: income_sync imports this module's deps

    try:
        sync_all()
    except Exception:
        log.exception("Income sync failed")


def start_scheduler() -> None:
    if not scheduler.running:
        scheduler.start()

    # Income streams sync on a fixed interval, and once right after startup.
    scheduler.add_job(
        _sync_income,
        "interval",
        seconds=max(INCOME_SYNC_SEC, 60),
        id="income-sync",
        replace_existing=True,
        next_run_time=dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=5),
    )

    db = SessionLocal()
    try:
        for metric in db.query(Metric).filter(Metric.poll_interval_sec.is_not(None)).all():
            schedule_metric(metric)
    finally:
        db.close()


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
