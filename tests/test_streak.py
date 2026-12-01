import datetime as dt

from questlog.database import Base, Metric, MetricHistory, Quest, SessionLocal, engine
from questlog.services.streak import weekly_streak

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # a Wednesday


def setup_function(test_function):
    del test_function
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _db_with(logs_weeks_ago: list[int], source: str = "manual", completed_weeks_ago: list[int] = ()):
    db = SessionLocal()
    quest = Quest(title="Q", status="active", xp_reward=0)
    db.add(quest)
    db.flush()
    metric = Metric(quest_id=quest.id, label="m", target_value=10, source_type=source)
    db.add(metric)
    db.flush()
    for weeks in logs_weeks_ago:
        db.add(MetricHistory(metric_id=metric.id, raw_value=1, value=1, recorded_at=NOW - dt.timedelta(weeks=weeks)))
    for weeks in completed_weeks_ago:
        db.add(Quest(title="done", status="completed", xp_reward=0, completed_at=NOW - dt.timedelta(weeks=weeks)))
    db.commit()
    return db


def test_counts_consecutive_weeks_including_this_one():
    db = _db_with([0, 1, 2, 4])
    assert weekly_streak(db, NOW) == 3


def test_quiet_current_week_does_not_break_streak_yet():
    db = _db_with([1, 2])
    assert weekly_streak(db, NOW) == 2


def test_gap_resets_streak():
    db = _db_with([2, 3])
    assert weekly_streak(db, NOW) == 0


def test_polled_sources_do_not_count_but_completions_do():
    db = _db_with([0, 1, 2], source="url", completed_weeks_ago=[0])
    assert weekly_streak(db, NOW) == 1
