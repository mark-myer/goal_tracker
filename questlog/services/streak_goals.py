"""Streak goals: "run 2 times every day" style targets that repeat each day or week.

Logs are per-day totals in the QUESTLOG_TZ calendar (the same one income uses).
A period is "hit" once its total reaches the target. While the current period
is still open and not yet hit, the streak runs up to the previous period, so it
isn't shown as broken until the period is actually over ("at risk" instead).

Two things keep a streak alive through a missed period:
- Rest days: weekdays a daily goal skips. Missing one is fine; hitting one
  anyway still counts.
- Freezes: earned automatically, one per FREEZE_EVERY periods hit in a row
  (banked up to MAX_FREEZES), and spent automatically on a missed period while
  there is a streak to protect. A frozen period keeps the streak but doesn't add
  to it.
Everything is recomputed from the log history, so backfilling a day re-plays
which freezes were earned and spent.
"""

import datetime as dt
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from questlog.database import StreakDay, StreakGoal
from questlog.services.income import TZ, local_today, week_start

ONE_DAY = dt.timedelta(days=1)
EPS = 1e-9
DAY_MILESTONES = (3, 7, 14, 21, 30, 50, 75, 100, 150, 200, 250, 300, 365, 500, 730, 1000)
WEEK_MILESTONES = (2, 4, 8, 12, 16, 26, 39, 52, 78, 104, 156, 208)
FREEZE_EVERY = {"day": 7, "week": 4}
MAX_FREEZES = 2
CALENDAR_WEEKS = 18  # days shown in a daily streak's calendar: this many Mon–Sun rows
WEEK_HISTORY = 26  # weeks shown for a weekly streak


@dataclass
class Celebration:
    period_hit: bool  # this change completed the period it fell in
    milestone: int | None  # the current streak just reached a milestone
    streak: int
    freeze_earned: bool = False


@dataclass
class Walk:
    streak: int = 0
    best: int = 0
    banked: int = 0
    toward_freeze: int = 0  # hits in a row since the last freeze was earned
    frozen: set[dt.date] = field(default_factory=set)
    rested: set[dt.date] = field(default_factory=set)


def period_start(goal: StreakGoal, day: dt.date) -> dt.date:
    return week_start(day) if goal.period == "week" else day


def _step(goal: StreakGoal) -> dt.timedelta:
    return dt.timedelta(weeks=1) if goal.period == "week" else ONE_DAY


def milestones(goal: StreakGoal) -> tuple[int, ...]:
    return WEEK_MILESTONES if goal.period == "week" else DAY_MILESTONES


def rest_weekdays(goal: StreakGoal) -> set[int]:
    """Weekdays (Mon=0) a daily goal skips; weekly goals have none."""
    return set(goal.rest_days or []) if goal.period == "day" else set()


def _day_totals(db: Session, goal: StreakGoal) -> dict[dt.date, float]:
    rows = db.query(StreakDay.day, StreakDay.amount).filter(StreakDay.goal_id == goal.id).all()
    return {day: amount for day, amount in rows if amount}


def _period_totals(goal: StreakGoal, days: dict[dt.date, float]) -> dict[dt.date, float]:
    totals: dict[dt.date, float] = {}
    for day, amount in days.items():
        key = period_start(goal, day)
        totals[key] = totals.get(key, 0.0) + amount
    return totals


def _first_period(goal: StreakGoal, days: dict[dt.date, float]) -> dt.date:
    return period_start(goal, min([goal.start_date, *days]))


def _walk(goal: StreakGoal, days: dict[dt.date, float], today: dt.date) -> Walk:
    """Replay every period from the first one through the current one."""
    totals = _period_totals(goal, days)
    step, current = _step(goal), period_start(goal, today)
    rest = rest_weekdays(goal)
    every = FREEZE_EVERY[goal.period]
    w = Walk()
    p = _first_period(goal, days)
    while p <= current:
        if totals.get(p, 0.0) >= goal.target - EPS:
            w.streak += 1
            w.toward_freeze += 1
            if goal.freezes and w.toward_freeze >= every:
                w.toward_freeze = 0
                w.banked = min(MAX_FREEZES, w.banked + 1)
        elif p.weekday() in rest:
            w.rested.add(p)
        elif p == current:
            pass  # still open: not a miss yet
        elif goal.freezes and w.banked and w.streak:
            w.banked -= 1
            w.frozen.add(p)
        else:
            w.streak = 0
            w.toward_freeze = 0
        w.best = max(w.best, w.streak)
        p += step
    return w


def _period_end(goal: StreakGoal, current: dt.date) -> dt.datetime:
    """When the current period closes, as an aware datetime (local midnight)."""
    return dt.datetime.combine(current + _step(goal), dt.time(), tzinfo=TZ)


def summarize(db: Session, goal: StreakGoal, today: dt.date | None = None) -> dict:
    today = today or local_today()
    days = _day_totals(db, goal)
    totals = _period_totals(goal, days)
    current = period_start(goal, today)
    w = _walk(goal, days, today)

    done = totals.get(current, 0.0)
    if done >= goal.target - EPS:
        status = "done"
    elif current in w.rested:
        status = "rest"
    elif w.streak:
        status = "at_risk"  # alive through last period; this one still needs doing
    else:
        status = "start"

    if goal.period == "week":
        cal_start = current - dt.timedelta(weeks=WEEK_HISTORY - 1)
        starts = [cal_start + dt.timedelta(weeks=i) for i in range(WEEK_HISTORY)]
        history = [{"start": s.isoformat(), "amount": totals.get(s, 0.0)} for s in starts]
    else:
        cal_start = week_start(today) - dt.timedelta(weeks=CALENDAR_WEEKS - 1)
        starts = [cal_start + dt.timedelta(days=i) for i in range((today - cal_start).days + 1)]
        history = [{"start": s.isoformat(), "amount": days.get(s, 0.0)} for s in starts]
    for item, s in zip(history, starts):
        item["frozen"] = s in w.frozen
        item["rest"] = s in w.rested

    return {
        "id": goal.id,
        "title": goal.title,
        "icon": goal.icon,
        "target": goal.target,
        "unit": goal.unit,
        "period": goal.period,
        "start_date": goal.start_date.isoformat(),
        "rest_days": sorted(rest_weekdays(goal)),
        "freezes": goal.freezes,
        "active": goal.active,
        "sort_order": goal.sort_order,
        "today": today.isoformat(),
        "period_start": current.isoformat(),
        "period_ends_at": _period_end(goal, current).isoformat(),
        "period_amount": done,
        "today_amount": days.get(today, 0.0),
        "status": status,
        "streak": w.streak,
        "best": w.best,
        "total_hits": sum(1 for p, v in totals.items() if v >= goal.target - EPS and p <= current),
        "next_milestone": next((m for m in milestones(goal) if m > w.streak), None),
        "freezes_banked": w.banked if goal.freezes else 0,
        "freezes_max": MAX_FREEZES,
        # Hits still needed to earn the next freeze (None when the bank is full or freezes are off).
        "next_freeze_in": FREEZE_EVERY[goal.period] - w.toward_freeze if goal.freezes and w.banked < MAX_FREEZES else None,
        "frozen_count": len(w.frozen),
        "first_period": _first_period(goal, days).isoformat(),
        "history": history,
        "days": {d.isoformat(): v for d, v in days.items() if d >= cal_start},
    }


def set_day(db: Session, goal: StreakGoal, day: dt.date, amount: float, today: dt.date | None = None) -> Celebration:
    """Set a day's total and report whether that completed its period, hit a milestone or earned a freeze."""
    today = today or local_today()
    before_days = _day_totals(db, goal)
    key = period_start(goal, day)
    before_period = _period_totals(goal, before_days).get(key, 0.0)
    before = _walk(goal, before_days, today)

    row = db.query(StreakDay).filter(StreakDay.goal_id == goal.id, StreakDay.day == day).first()
    amount = max(0.0, amount)
    if row is None:
        db.add(StreakDay(goal_id=goal.id, day=day, amount=amount))
    else:
        row.amount = amount
    db.flush()

    after_days = _day_totals(db, goal)
    after = _walk(goal, after_days, today)
    target = goal.target - EPS
    period_hit = before_period < target <= _period_totals(goal, after_days).get(key, 0.0)
    crossed = [m for m in milestones(goal) if before.streak < m <= after.streak]
    return Celebration(
        period_hit=period_hit,
        milestone=crossed[-1] if period_hit and crossed else None,
        streak=after.streak,
        freeze_earned=period_hit and after.banked > before.banked,
    )
