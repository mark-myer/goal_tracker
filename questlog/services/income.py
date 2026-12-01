"""Income goal math: turn a daily ledger into year/week/day progress and pace.

Targets are spread evenly over workdays (Mon–Fri); weekends have no target but
earnings on them still count. "Pace" compares year-to-date earnings with what
the target calls for through the end of yesterday, so the status doesn't flip
to "behind" every morning before the day's work is in.
"""

import datetime as dt
import os
from collections import defaultdict
from dataclasses import dataclass
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.getenv("QUESTLOG_TZ", "America/New_York"))
ONE_DAY = dt.timedelta(days=1)


def local_today() -> dt.date:
    return dt.datetime.now(TZ).date()


def is_workday(day: dt.date) -> bool:
    return day.weekday() < 5


def workdays_between(start: dt.date, end: dt.date) -> int:
    """Workdays in [start, end)."""
    if end <= start:
        return 0
    days = (end - start).days
    full_weeks, extra = divmod(days, 7)
    count = full_weeks * 5
    for i in range(extra):
        if is_workday(start + dt.timedelta(days=full_weeks * 7 + i)):
            count += 1
    return count


def week_start(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


@dataclass(frozen=True)
class StreamInfo:
    id: int
    name: str
    unit: str  # "hours" | "currency"
    color: str | None
    rates: tuple[tuple[dt.date, float], ...]  # (effective_from, rate), sorted
    last_synced_at: dt.datetime | None = None
    last_error: str | None = None
    kind: str = ""

    def rate_on(self, day: dt.date) -> float | None:
        if self.unit == "currency":
            return 1.0
        rate = None
        for effective_from, value in self.rates:
            if effective_from <= day:
                rate = value
            else:
                break
        return rate


def _r(value: float) -> float:
    return round(value, 2)


def compute_summary(
    year: int,
    target: float,
    streams: list[StreamInfo],
    ledger: list[tuple[int, dt.date, float]],  # (stream_id, day, units)
    today: dt.date,
) -> dict:
    year_start = dt.date(year, 1, 1)
    year_end = dt.date(year + 1, 1, 1)  # exclusive
    # Viewing a past or future year: clamp "today" into it.
    today = min(max(today, year_start), year_end - ONE_DAY)

    by_id = {s.id: s for s in streams}
    amount_by_day: dict[dt.date, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    units_by_day: dict[dt.date, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    missing_rate: set[int] = set()
    for stream_id, day, units in ledger:
        stream = by_id.get(stream_id)
        if stream is None or not (year_start <= day < year_end):
            continue
        rate = stream.rate_on(day)
        if rate is None:
            missing_rate.add(stream_id)
            rate = 0.0
        amount_by_day[day][stream_id] += units * rate
        units_by_day[day][stream_id] += units

    def earned(start: dt.date, end: dt.date, stream_id: int | None = None) -> float:
        total = 0.0
        for day, per_stream in amount_by_day.items():
            if start <= day < end:
                total += per_stream.get(stream_id, 0.0) if stream_id is not None else sum(per_stream.values())
        return total

    def units(start: dt.date, end: dt.date, stream_id: int) -> float:
        return sum(per.get(stream_id, 0.0) for day, per in units_by_day.items() if start <= day < end)

    tomorrow = today + ONE_DAY
    workdays_total = workdays_between(year_start, year_end)
    per_workday = target / workdays_total if workdays_total else 0.0

    ytd = earned(year_start, tomorrow)
    ytd_before_today = earned(year_start, today)
    workdays_before_today = workdays_between(year_start, today)
    workdays_remaining = workdays_between(today, year_end)  # includes today if it's a workday

    expected_to_date = per_workday * workdays_before_today
    ahead_by = ytd - expected_to_date
    # Project from the average over completed workdays, so the forecast doesn't
    # dip every morning before today's work is in.
    if workdays_before_today:
        projected = max(ytd, ytd_before_today + ytd_before_today / workdays_before_today * workdays_remaining)
    else:
        projected = ytd
    remaining = max(target - ytd, 0.0)
    required_per_workday = remaining / workdays_remaining if workdays_remaining else remaining

    def target_for(start: dt.date, end: dt.date) -> float:
        return per_workday * workdays_between(max(start, year_start), min(end, year_end))

    # Week (Mon–Sun) containing today
    wk_start = week_start(today)
    wk_end = wk_start + dt.timedelta(days=7)
    week_days = []
    for i in range(7):
        day = wk_start + dt.timedelta(days=i)
        in_year = year_start <= day < year_end
        week_days.append(
            {
                "date": day.isoformat(),
                "earned": _r(sum(amount_by_day.get(day, {}).values())),
                "target": _r(per_workday if in_year and is_workday(day) else 0.0),
                "by_stream": {str(k): _r(v) for k, v in amount_by_day.get(day, {}).items()},
                "future": day > today,
            }
        )

    month_start = today.replace(day=1)
    month_end = (month_start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)

    daily = []
    cumulative = 0.0
    day = year_start
    while day <= today:
        per_stream = amount_by_day.get(day, {})
        total = sum(per_stream.values())
        cumulative += total
        daily.append(
            {
                "date": day.isoformat(),
                "total": _r(total),
                "cumulative": _r(cumulative),
                "expected": _r(per_workday * workdays_between(year_start, day + ONE_DAY)),
                "by_stream": {str(k): _r(v) for k, v in per_stream.items()},
            }
        )
        day += ONE_DAY

    weeks = []
    start = week_start(year_start)
    while start <= today:
        end = start + dt.timedelta(days=7)
        weeks.append(
            {
                "start": start.isoformat(),
                "earned": _r(earned(max(start, year_start), end)),
                "target": _r(target_for(start, end)),
                "current": start <= today < end,
                "by_stream": {str(s.id): _r(earned(max(start, year_start), end, s.id)) for s in streams},
            }
        )
        start = end

    stream_rows = []
    for s in streams:
        stream_rows.append(
            {
                "id": s.id,
                "name": s.name,
                "kind": s.kind,
                "unit": s.unit,
                "color": s.color,
                "ytd": _r(earned(year_start, tomorrow, s.id)),
                "month": _r(earned(month_start, month_end, s.id)),
                "week": _r(earned(wk_start, wk_end, s.id)),
                "today": _r(earned(today, tomorrow, s.id)),
                "ytd_units": _r(units(year_start, tomorrow, s.id)),
                "week_units": _r(units(wk_start, wk_end, s.id)),
                "today_units": _r(units(today, tomorrow, s.id)),
                "current_rate": s.rate_on(today),
                "missing_rate": s.id in missing_rate,
                "last_synced_at": s.last_synced_at.isoformat() if s.last_synced_at else None,
                "last_error": s.last_error,
            }
        )

    return {
        "year": year,
        "target": _r(target),
        "date": today.isoformat(),
        "ytd": _r(ytd),
        "pct": _r(ytd / target * 100) if target else 0.0,
        "workdays_total": workdays_total,
        "workdays_elapsed": workdays_before_today,
        "workdays_remaining": workdays_remaining,
        "per_workday": _r(per_workday),
        "expected_to_date": _r(expected_to_date),
        "ahead_by": _r(ahead_by),
        "ahead_workdays": _r(ahead_by / per_workday) if per_workday else 0.0,
        "projected": _r(projected),
        "required_per_workday": _r(required_per_workday),
        "today": {
            "earned": _r(earned(today, tomorrow)),
            "target": _r(per_workday if is_workday(today) else 0.0),
            "workday": is_workday(today),
        },
        "week": {
            "start": wk_start.isoformat(),
            "earned": _r(earned(wk_start, wk_end)),
            "target": _r(target_for(wk_start, wk_end)),
            "days": week_days,
        },
        "month": {
            "start": month_start.isoformat(),
            "earned": _r(earned(month_start, month_end)),
            "target": _r(target_for(month_start, month_end)),
        },
        "streams": stream_rows,
        "daily": daily,
        "weeks": weeks,
    }
