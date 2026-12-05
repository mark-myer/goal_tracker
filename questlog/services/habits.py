"""Work habits: daily stats from saved work sessions, and Claude's read on them.

The numbers (start times, spans, gaps, overlaps) are computed here, exactly,
and handed to the model alongside the raw sessions, so the analysis never
depends on the model doing arithmetic over hundreds of rows.
"""

import datetime as dt
import logging
import os
from collections import defaultdict
from collections.abc import Iterator

from sqlalchemy.orm import Session

from questlog.database import DayOff, IncomeStream, WorkSession

log = logging.getLogger(__name__)

MODEL = os.getenv("QUESTLOG_AI_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("QUESTLOG_AI_EFFORT", "medium")
MAX_RANGE_DAYS = 92
MISMATCH_HOURS = 0.1  # logged hours vs stop − start
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def ai_configured() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def _iso(value: dt.datetime | None) -> str | None:
    return value.isoformat(timespec="minutes") if value else None


def load_sessions(db: Session, start: dt.date, end: dt.date, stream_id: int | None = None) -> list[dict]:
    """Saved sessions for days start..end inclusive, in time order."""
    query = (
        db.query(WorkSession, IncomeStream.name)
        .join(IncomeStream, WorkSession.stream_id == IncomeStream.id)
        .filter(WorkSession.day >= start, WorkSession.day <= end)
    )
    if stream_id is not None:
        query = query.filter(WorkSession.stream_id == stream_id)
    rows = query.all()
    rows.sort(key=lambda row: (row[0].day, row[0].start or dt.datetime.combine(row[0].day, dt.time()), row[0].id))
    return [
        {
            "id": ws.id, "stream_id": ws.stream_id, "stream": name, "day": ws.day.isoformat(),
            "start": _iso(ws.start), "end": _iso(ws.end), "hours": ws.hours, "open": ws.open,
            "project": ws.project, "task": ws.task, "description": ws.description,
            "source_ref": ws.source_ref, "url": ws.url, "synced_at": ws.synced_at.isoformat(),
        }
        for ws, name in rows
    ]


def _merge(intervals: list[tuple[dt.datetime, dt.datetime]]) -> list[tuple[dt.datetime, dt.datetime]]:
    merged: list[list[dt.datetime]] = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def _overlap_hours(by_stream: dict[str, list[tuple[dt.datetime, dt.datetime]]]) -> float:
    """Time clocked on two or more jobs at once."""
    events = []
    for intervals in by_stream.values():
        for a, b in _merge(intervals):  # a job overlapping itself doesn't count
            events += [(a, 1), (b, -1)]
    events.sort(key=lambda e: (e[0], e[1]))
    depth, since, total = 0, None, dt.timedelta()
    for at, step in events:
        if depth >= 2 and since is not None:
            total += at - since
        depth += step
        since = at
    return total.total_seconds() / 3600


def daily_stats(sessions: list[dict], days_off: dict[dt.date, str], start: dt.date, end: dt.date) -> list[dict]:
    """One row per day in start..end (inclusive) with work or a day off."""
    by_day: dict[str, list[dict]] = defaultdict(list)
    for s in sessions:
        by_day[s["day"]].append(s)
    out = []
    day = start
    while day <= end:
        rows = by_day.get(day.isoformat(), [])
        if rows or day in days_off:
            hours: dict[str, float] = defaultdict(float)
            timed: dict[str, list[tuple[dt.datetime, dt.datetime]]] = defaultdict(list)
            starts, ends, mismatched, untimed, open_ = [], [], 0, 0, 0
            for s in rows:
                hours[s["stream"]] += s["hours"]
                a = dt.datetime.fromisoformat(s["start"]) if s["start"] else None
                b = dt.datetime.fromisoformat(s["end"]) if s["end"] else None
                if a:
                    starts.append(a)
                if b:
                    ends.append(b)
                if s["open"]:
                    open_ += 1
                if a and b and b > a:
                    timed[s["stream"]].append((a, b))
                    if abs((b - a).total_seconds() / 3600 - s["hours"]) > MISMATCH_HOURS:
                        mismatched += 1
                elif not s["open"]:
                    untimed += 1
            merged = _merge([iv for ivs in timed.values() for iv in ivs])
            busy = sum(((b - a) for a, b in merged), dt.timedelta())
            gaps = [(merged[i][1], merged[i + 1][0]) for i in range(len(merged) - 1)]
            first, last = (min(starts) if starts else None), (max(ends) if ends else None)
            span = (last - first).total_seconds() / 3600 if first and last and last > first else None
            out.append({
                "date": day.isoformat(),
                "weekday": WEEKDAYS[day.weekday()],
                "day_off": days_off.get(day),
                "sessions": len(rows),
                "hours": {k: round(v, 2) for k, v in hours.items()},
                "total_hours": round(sum(hours.values()), 2),
                "first_start": first.strftime("%H:%M") if first else None,
                "last_stop": (last.strftime("%H:%M") + ("+1d" if last.date() > day else "")) if last else None,
                "span_hours": round(span, 2) if span is not None else None,
                "clocked_hours": round(busy.total_seconds() / 3600, 2),
                "gap_hours": round(sum((b - a).total_seconds() for a, b in gaps) / 3600, 2),
                "longest_gap": round(max(((b - a).total_seconds() for a, b in gaps), default=0) / 3600, 2),
                "overlap_hours": round(_overlap_hours(timed), 2),
                "mismatched": mismatched,
                "untimed": untimed,
                "open": open_,
            })
        day += dt.timedelta(days=1)
    return out


def habits_report(db: Session, start: dt.date, end: dt.date) -> dict:
    sessions = load_sessions(db, start, end)
    days_off = {r.day: r.label for r in db.query(DayOff).filter(DayOff.day >= start, DayOff.day <= end)}
    days = daily_stats(sessions, days_off, start, end)
    worked = [d for d in days if d["sessions"]]
    colors = dict(db.query(IncomeStream.name, IncomeStream.color).all())
    streams = sorted({s["stream"] for s in sessions})
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "streams": [{"name": s, "color": colors.get(s)} for s in streams],
        "days": days,
        "sessions": sessions,
        "totals": {
            "days_worked": len(worked),
            "weekend_days_worked": sum(1 for d in worked if d["weekday"] in ("Sat", "Sun")),
            "days_off_worked": sum(1 for d in worked if d["day_off"]),
            "hours": {s: round(sum(d["hours"].get(s, 0.0) for d in days), 2) for s in streams},
            "total_hours": round(sum(d["total_hours"] for d in days), 2),
            "overlap_hours": round(sum(d["overlap_hours"] for d in days), 2),
            "mismatched": sum(d["mismatched"] for d in days),
            "untimed": sum(d["untimed"] for d in days),
        },
    }


# ── Claude ─────────────────────────────────────────────────────
SYSTEM_PROMPT = """You review someone's work habits from their own time records and talk with them about it.

They have two jobs, each with its own record:
- GPI (Grace Press): time clock punches. Each block is one punch in and punch out; the description is In Office or Remote.
- Techsystech: Odoo timesheet lines with start and stop times, a project, a task and a description. They log hours here by hand, so logged hours can differ from stop − start.
They also earn commissions, which aren't time records and aren't included. They are working toward an income goal, so hours matter, but so does sustaining the pace.

You get a daily summary table computed exactly from the records, then every work block. Use the summary's numbers as given rather than recounting. Times are local wall-clock times. Definitions:
- span: first start to last stop that day. clocked: time covered by at least one block. gaps: time between blocks within the span.
- overlap: time clocked on both jobs at once. Treat it as worth asking about, not as wrongdoing: it can be legitimate (a timer left running, an on-call job) or a logging mistake.
- mismatched: blocks whose logged hours differ from stop − start by more than 6 minutes. untimed: blocks with no start/stop.
- open: still clocked in, or a timer still running at the last sync.

How to answer:
- Ground every observation in the data: cite dates, times and numbers. Say when the records can't answer something (e.g. untimed blocks, days not yet synced) instead of guessing.
- Look for patterns that matter: start and stop times and how consistent they are, long days and late finishes, weekend and day-off work, fragmentation and context switching, overlaps between the jobs, logging gaps or mismatches, trends across weeks.
- Be direct and practical, like a good coach: a few specific observations and concrete suggestions beat a long list. Don't moralize about hours.
- Use short headings and bullets where they help. Keep it readable in a narrow panel; avoid wide tables.
"""


def _fmt_day(d: dict) -> str:
    hours = ", ".join(f"{k} {v:g}h" for k, v in sorted(d["hours"].items())) or "no work"
    parts = [f"{d['date']} {d['weekday']}"]
    if d["day_off"]:
        parts.append(f"DAY OFF ({d['day_off']})")
    parts.append(hours)
    if d["first_start"]:
        parts.append(f"start {d['first_start']}")
    if d["last_stop"]:
        parts.append(f"stop {d['last_stop']}")
    if d["span_hours"] is not None:
        parts.append(f"span {d['span_hours']:g}h, clocked {d['clocked_hours']:g}h, gaps {d['gap_hours']:g}h (longest {d['longest_gap']:g}h)")
    for key, label in (("overlap_hours", "overlap {}h"), ("mismatched", "{} mismatched"), ("untimed", "{} untimed"), ("open", "{} open")):
        if d[key]:
            parts.append(label.format(f"{d[key]:g}" if isinstance(d[key], float) else d[key]))
    return " | ".join(parts)


def _fmt_session(s: dict) -> str:
    def hm(value: str | None) -> str:
        return value[11:16] if value else "?"

    times = f"{hm(s['start'])}–{'running' if s['open'] and not s['end'] else hm(s['end'])}"
    what = " / ".join(x for x in (s["project"], s["task"], s["description"]) if x)
    return f"{s['day']} | {s['stream']} | {times} | {s['hours']:g}h | {what}"


def build_context(report: dict, today: dt.date) -> str:
    t = report["totals"]
    lines = [
        f"Range: {report['start']} to {report['end']} (today is {today.isoformat()}, {WEEKDAYS[today.weekday()]}).",
        f"Totals: {t['total_hours']:g}h over {t['days_worked']} days worked "
        f"({', '.join(f'{k} {v:g}h' for k, v in t['hours'].items()) or 'no sessions'}); "
        f"weekend days worked {t['weekend_days_worked']}, days off worked {t['days_off_worked']}, "
        f"overlap {t['overlap_hours']:g}h, mismatched blocks {t['mismatched']}, untimed blocks {t['untimed']}.",
        "",
        "Daily summary:",
        *(_fmt_day(d) for d in report["days"]),
        "",
        "Work blocks (day | job | start–stop | logged hours | project / task / description):",
        *(_fmt_session(s) for s in report["sessions"]),
    ]
    return "\n".join(lines)


def ask(report: dict, messages: list[dict], today: dt.date) -> Iterator[str]:
    """Stream Claude's answer as text chunks.

    `messages` is the conversation so far (user/assistant text turns), ending
    with the new question. The data goes in a cached system block, so
    follow-up questions on the same range reuse it.
    """
    import anthropic  # imported lazily so the app runs without the SDK installed

    client = anthropic.Anthropic()
    try:
        with client.beta.messages.stream(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if a safety classifier declines, retry on the recommended model
            output_config={"effort": EFFORT},
            system=[
                {"type": "text", "text": SYSTEM_PROMPT},
                {"type": "text", "text": build_context(report, today), "cache_control": {"type": "ephemeral"}},
            ],
            messages=messages,
        ) as stream:
            for text in stream.text_stream:
                yield text
            final = stream.get_final_message()
        if final.stop_reason == "refusal":
            yield "\n\n_Claude declined to answer this one. Try rephrasing the question._"
        elif final.stop_reason == "max_tokens":
            yield "\n\n_The answer was cut off. Ask for a shorter answer or a narrower range._"
    except anthropic.AuthenticationError:
        yield "\n\n**The Anthropic API key was rejected.** Check `ANTHROPIC_API_KEY` in the server's `.env`."
    except anthropic.RateLimitError:
        yield "\n\n**Rate limited by the Anthropic API.** Wait a minute and try again."
    except anthropic.APIStatusError as exc:
        log.warning("Claude request failed: %s", exc)
        yield f"\n\n**The Claude API returned an error ({exc.status_code}).** Try again shortly."
    except anthropic.APIConnectionError:
        yield "\n\n**Couldn't reach the Claude API.** Check the server's internet connection."
