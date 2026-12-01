"""Client for the GPI Hours API (read-only Grace Press time clock hours).

Configured with environment variables:
  GPI_API_URL    base URL, e.g. https://gpi-hours.example.com
  GPI_API_TOKEN  bearer token issued by the API owner

The API reports hours for one day, week (Mon-Sun) or calendar month, in US
Eastern time. Cumulative totals ("since" a date) are summed month by month;
completed months are cached because they no longer change.
"""

import datetime as dt
import os
import threading
import time
from zoneinfo import ZoneInfo

import httpx

EASTERN = ZoneInfo("America/New_York")
PERIODS = ("day", "week", "month", "since")
TIMEOUT_SEC = 15
PAST_MONTH_TTL_SEC = 6 * 3600

_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_cache_lock = threading.Lock()


class GPIError(ValueError):
    pass


def is_configured() -> bool:
    return bool(os.getenv("GPI_API_URL") and os.getenv("GPI_API_TOKEN"))


def _config() -> tuple[str, str]:
    url = os.getenv("GPI_API_URL", "").strip().rstrip("/")
    token = os.getenv("GPI_API_TOKEN", "").strip()
    if not url or not token:
        raise GPIError("GPI API is not configured: set GPI_API_URL and GPI_API_TOKEN")
    return url, token


def _get(kind: str, on: dt.date | None = None) -> dict:
    url, token = _config()
    params = {"date": on.isoformat()} if on else None
    try:
        response = httpx.get(
            f"{url}/hours/{kind}",
            params=params,
            headers={"Authorization": f"Bearer {token}"},
            timeout=TIMEOUT_SEC,
        )
    except Exception as exc:  # noqa: BLE001 - network errors, bad URL/proxy config, etc.
        raise GPIError(f"GPI API unreachable: {exc}") from exc
    if response.status_code != 200:
        try:
            message = response.json().get("message") or response.json().get("error")
        except ValueError:
            message = response.text[:200]
        raise GPIError(f"GPI API returned {response.status_code}: {message}")
    try:
        return response.json()
    except ValueError as exc:
        raise GPIError("GPI API returned a non-JSON response") from exc


def today_eastern() -> dt.date:
    return dt.datetime.now(EASTERN).date()


def month_payload(month_start: dt.date, current: bool) -> dict:
    """The API's /hours/month response; completed months are cached."""
    if current:
        return _get("month", month_start)
    key = (os.getenv("GPI_API_URL", ""), month_start.isoformat())
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < PAST_MONTH_TTL_SEC:
            return hit[1]
    payload = _get("month", month_start)
    with _cache_lock:
        _cache[key] = (time.monotonic(), payload)
    return payload


def month_by_day(month_start: dt.date, current: bool) -> dict[str, float]:
    return month_payload(month_start, current)["by_day"]


def punches_between(start: dt.date, end: dt.date) -> list[dict]:
    """Individual punches whose clock-in day is in [start, end), newest first."""
    today = today_eastern()
    punches = []
    month = start.replace(day=1)
    while month < end and month <= today:
        current = (month.year, month.month) == (today.year, today.month)
        for punch in month_payload(month, current).get("punches", []):
            day = dt.date.fromisoformat(punch["in"][:10])
            if start <= day < end:
                punches.append({**punch, "day": day})
        month = next_month(month)
    return sorted(punches, key=lambda p: p["in"], reverse=True)


def next_month(d: dt.date) -> dt.date:
    return (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)


def hours_since(since: dt.date, today: dt.date | None = None) -> float:
    today = today or today_eastern()
    total = 0.0
    month = since.replace(day=1)
    while month <= today:
        current = (month.year, month.month) == (today.year, today.month)
        for day, hours in month_by_day(month, current).items():
            if dt.date.fromisoformat(day) >= since:
                total += float(hours)
        month = next_month(month)
    return round(total, 2)


def fetch_gpi_hours(period: str, since: dt.date | None = None) -> float:
    if period in ("day", "week", "month"):
        return float(_get(period)["total_hours"])
    if period == "since":
        if since is None:
            raise GPIError("A start date is required for cumulative hours")
        return hours_since(since)
    raise GPIError(f"Unknown GPI period '{period}'")


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
