import asyncio
import logging

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import selectinload

from questlog.database import Metric, MetricSourceOdoo, Quest, SessionLocal
from questlog.routers.events import broadcast_event
from questlog.services.odoo_fetcher import fetch_odoo_metric
from questlog.services.progress import apply_metric_update
from questlog.services.transform import apply_transform
from questlog.services.url_fetcher import fetch_url_metric

log = logging.getLogger(__name__)

scheduler = BackgroundScheduler(daemon=True)

POLLABLE_SOURCES = {"url", "odoo"}
MIN_POLL_INTERVAL_SEC = 10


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
            )
            .filter(Metric.id == metric_id)
            .first()
        )
        if not metric:
            unschedule_metric(metric_id)
            return

        if metric.source_type == "url" and metric.url_source:
            raw = asyncio.run(fetch_url_metric(metric.url_source.url, metric.url_source.json_path, metric.url_source.headers))
        elif metric.source_type == "odoo" and metric.odoo_source:
            raw = fetch_odoo_metric(
                metric.odoo_source.connection,
                metric.odoo_source.odoo_model,
                metric.odoo_source.odoo_domain,
                metric.odoo_source.odoo_field,
                metric.odoo_source.odoo_aggregate,
            )
        else:
            return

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
        seconds=max(interval, MIN_POLL_INTERVAL_SEC),
        id=_job_id(metric.id),
        args=[metric.id],
        replace_existing=True,
    )


def unschedule_metric(metric_id: int) -> None:
    try:
        scheduler.remove_job(_job_id(metric_id))
    except JobLookupError:
        pass


def start_scheduler() -> None:
    if not scheduler.running:
        scheduler.start()

    db = SessionLocal()
    try:
        for metric in db.query(Metric).filter(Metric.poll_interval_sec.is_not(None)).all():
            schedule_metric(metric)
    finally:
        db.close()


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
