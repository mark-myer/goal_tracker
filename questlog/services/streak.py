import datetime as dt

from sqlalchemy.orm import Session

from questlog.database import Metric, MetricHistory, Quest, utcnow

# Updates that reflect something the user did. Polled sources (url/odoo)
# update on their own, so they would keep a streak alive forever.
ACTIVE_SOURCES = ("manual", "webhook")
LOOKBACK = dt.timedelta(weeks=260)


def _week_start(moment: dt.datetime) -> dt.date:
    day = moment.astimezone(dt.timezone.utc).date()
    return day - dt.timedelta(days=day.weekday())


def weekly_streak(db: Session, now: dt.datetime | None = None) -> int:
    """Consecutive weeks (Mon–Sun, UTC) with a manual/webhook log or a quest completion.

    The current week counts once it has activity; until then the streak runs
    up to last week, so it isn't shown as broken on a Monday morning.
    """
    now = now or utcnow()
    since = now - LOOKBACK

    logged = (
        db.query(MetricHistory.recorded_at)
        .join(Metric, Metric.id == MetricHistory.metric_id)
        .filter(Metric.source_type.in_(ACTIVE_SOURCES), MetricHistory.recorded_at >= since)
        .all()
    )
    completed = db.query(Quest.completed_at).filter(Quest.completed_at.is_not(None), Quest.completed_at >= since).all()
    weeks = {_week_start(row[0]) for row in [*logged, *completed]}

    week = _week_start(now)
    if week not in weeks:
        week -= dt.timedelta(weeks=1)
    streak = 0
    while week in weeks:
        streak += 1
        week -= dt.timedelta(weeks=1)
    return streak
