"""Income goal math: turn a daily ledger into progress and pace over a goal period.

A period is any date range (e.g. 2026-12-01 to 2027-11-30) with a target.
The target is spread evenly over its workdays: Mon–Fri minus days off
(holidays, vacation). Earnings on any day still count. "Pace" compares
earnings so far with what the target calls for through the end of
yesterday, so the status doesn't flip to "behind" every morning.
"""

import datetime as dt
import os
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.getenv("QUESTLOG_TZ", "America/New_York"))
ONE_DAY = dt.timedelta(days=1)


def local_today() -> dt.date:
    return dt.datetime.now(TZ).date()


def week_start(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


def _days(start: dt.date, end: dt.date):
    """Dates in [start, end)."""
    day = start
    while day < end:
        yield day
        day += ONE_DAY


class Workdays:
    """Mon–Fri minus days off, with O(1) counting inside a fixed window."""

    def __init__(self, start: dt.date, end: dt.date, days_off: set[dt.date] = frozenset()):
        self.start, self.end, self.days_off = start, end, set(days_off)
        self._prefix = [0]  # _prefix[i] = workdays in [start, start + i)
        for day in _days(start, end):
            self._prefix.append(self._prefix[-1] + (1 if self.is_workday(day) else 0))

    def is_workday(self, day: dt.date) -> bool:
        return day.weekday() < 5 and day not in self.days_off

    def _index(self, day: dt.date) -> int:
        return min(max((day - self.start).days, 0), len(self._prefix) - 1)

    def between(self, a: dt.date, b: dt.date) -> int:
        """Workdays in [a, b), clipped to the window."""
        if b <= a:
            return 0
        return self._prefix[self._index(b)] - self._prefix[self._index(a)]

    @property
    def total(self) -> int:
        return self._prefix[-1]


def workdays_between(start: dt.date, end: dt.date, days_off: set[dt.date] = frozenset()) -> int:
    """Workdays in [start, end)."""
    return Workdays(start, end, days_off).total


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
        starts = [r[0] for r in self.rates]
        i = bisect_right(starts, day)
        return self.rates[i - 1][1] if i else None


def _r(value: float) -> float:
    return round(value, 2)


def compute_summary(
    start: dt.date,
    end: dt.date,  # inclusive
    target: float,
    streams: list[StreamInfo],
    ledger: list[tuple[int, dt.date, float]],  # (stream_id, day, units)
    today: dt.date,
    days_off: dict[dt.date, str] | None = None,
) -> dict:
    days_off = days_off or {}
    stop = end + ONE_DAY  # exclusive
    # Viewing a finished or future period: clamp "today" into it.
    today = min(max(today, start), end)
    tomorrow = today + ONE_DAY
    wd = Workdays(start, stop, set(days_off))

    by_id = {s.id: s for s in streams}
    amount_by_day: dict[dt.date, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    units_by_day: dict[dt.date, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    missing_rate: set[int] = set()
    for stream_id, day, units in ledger:
        stream = by_id.get(stream_id)
        if stream is None or not (start <= day < stop):
            continue
        rate = stream.rate_on(day)
        if rate is None:
            missing_rate.add(stream_id)
            rate = 0.0
        amount_by_day[day][stream_id] += units * rate
        units_by_day[day][stream_id] += units

    def earned(a: dt.date, b: dt.date, stream_id: int | None = None) -> float:
        total = 0.0
        for day, per_stream in amount_by_day.items():
            if a <= day < b:
                total += per_stream.get(stream_id, 0.0) if stream_id is not None else sum(per_stream.values())
        return total

    def units(a: dt.date, b: dt.date, stream_id: int) -> float:
        return sum(per.get(stream_id, 0.0) for day, per in units_by_day.items() if a <= day < b)

    per_workday = target / wd.total if wd.total else 0.0

    def target_for(a: dt.date, b: dt.date) -> float:
        return per_workday * wd.between(max(a, start), min(b, stop))

    ytd = earned(start, tomorrow)
    ytd_before_today = earned(start, today)
    workdays_before_today = wd.between(start, today)
    workdays_remaining = wd.between(today, stop)  # includes today if it's a workday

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

    def day_target(day: dt.date) -> float:
        return per_workday if start <= day < stop and wd.is_workday(day) else 0.0

    # Week (Mon–Sun) containing today
    wk_start = week_start(today)
    wk_end = wk_start + dt.timedelta(days=7)
    week_days = []
    for day in _days(wk_start, wk_end):
        week_days.append(
            {
                "date": day.isoformat(),
                "earned": _r(sum(amount_by_day.get(day, {}).values())),
                "target": _r(day_target(day)),
                "day_off": days_off.get(day),
                "by_stream": {str(k): _r(v) for k, v in amount_by_day.get(day, {}).items()},
                "future": day > today,
            }
        )

    month_start = today.replace(day=1)
    month_end = (month_start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)

    # Full-period pace curve (expected cumulative at the end of each day) and
    # actual cumulative through today.
    pace = []
    daily = []
    cumulative = 0.0
    for day in _days(start, stop):
        expected = per_workday * wd.between(start, day + ONE_DAY)
        pace.append(_r(expected))
        if day <= today:
            per_stream = amount_by_day.get(day, {})
            total = sum(per_stream.values())
            cumulative += total
            daily.append(
                {
                    "date": day.isoformat(),
                    "total": _r(total),
                    "cumulative": _r(cumulative),
                    "expected": _r(expected),
                    "by_stream": {str(k): _r(v) for k, v in per_stream.items()},
                }
            )

    weeks = []
    for wk in _days(week_start(start), tomorrow):
        if wk.weekday():
            continue
        wk_stop = wk + dt.timedelta(days=7)
        weeks.append(
            {
                "start": wk.isoformat(),
                "earned": _r(earned(max(wk, start), wk_stop)),
                "target": _r(target_for(wk, wk_stop)),
                "current": wk <= today < wk_stop,
                "by_stream": {str(s.id): _r(earned(max(wk, start), wk_stop, s.id)) for s in streams},
            }
        )

    months = []
    month = start.replace(day=1)
    while month < stop:
        nxt = (month.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        if month <= today:
            a = max(month, start)
            b = min(nxt, stop, tomorrow)
            months.append(
                {
                    "start": month.isoformat(),
                    "earned": _r(earned(a, min(nxt, stop))),
                    "target": _r(target_for(month, nxt)),
                    "days_with_income": sum(1 for d in amount_by_day if a <= d < b and sum(amount_by_day[d].values())),
                }
            )
        month = nxt

    stream_rows = []
    for s in streams:
        stream_rows.append(
            {
                "id": s.id,
                "name": s.name,
                "kind": s.kind,
                "unit": s.unit,
                "color": s.color,
                "ytd": _r(earned(start, tomorrow, s.id)),
                "month": _r(earned(month_start, month_end, s.id)),
                "week": _r(earned(wk_start, wk_end, s.id)),
                "today": _r(earned(today, tomorrow, s.id)),
                "ytd_units": _r(units(start, tomorrow, s.id)),
                "week_units": _r(units(wk_start, wk_end, s.id)),
                "today_units": _r(units(today, tomorrow, s.id)),
                "current_rate": s.rate_on(today),
                "missing_rate": s.id in missing_rate,
                "last_synced_at": s.last_synced_at.isoformat() if s.last_synced_at else None,
                "last_error": s.last_error,
            }
        )

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "target": _r(target),
        "date": today.isoformat(),
        "ytd": _r(ytd),
        "pct": _r(ytd / target * 100) if target else 0.0,
        "workdays_total": wd.total,
        "workdays_elapsed": workdays_before_today,
        "workdays_remaining": workdays_remaining,
        "days_off_count": sum(1 for d in days_off if start <= d < stop and d.weekday() < 5),
        "per_workday": _r(per_workday),
        "expected_to_date": _r(expected_to_date),
        "ahead_by": _r(ahead_by),
        "ahead_workdays": _r(ahead_by / per_workday) if per_workday else 0.0,
        "projected": _r(projected),
        "required_per_workday": _r(required_per_workday),
        "today": {
            "earned": _r(earned(today, tomorrow)),
            "target": _r(day_target(today)),
            "workday": wd.is_workday(today),
            "day_off": days_off.get(today),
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
        "days_off": {d.isoformat(): label for d, label in sorted(days_off.items()) if start <= d < stop},
        "streams": stream_rows,
        "pace": pace,
        "daily": daily,
        "weeks": weeks,
        "months": months,
    }
