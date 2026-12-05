import datetime as dt
import json
import os
import ssl
import xmlrpc.client
from zoneinfo import ZoneInfo

from questlog.crypto import decrypt_value
from questlog.database import OdooConnection


def _ssl_context() -> ssl.SSLContext | None:
    """Return an SSL context. Certificates are verified unless ODOO_VERIFY_SSL=false
    (only for self-signed test servers: it exposes the API key to interception)."""
    verify = os.getenv("ODOO_VERIFY_SSL", "true").strip().lower() not in ("false", "0", "no")
    if verify:
        return None  # xmlrpc.client default — verifies certs
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _make_proxy(url: str) -> xmlrpc.client.ServerProxy:
    ctx = _ssl_context()
    if ctx is not None:
        return xmlrpc.client.ServerProxy(url, context=ctx)
    return xmlrpc.client.ServerProxy(url)


def _replace_me_with_uid(value, uid):
    if isinstance(value, list):
        return [_replace_me_with_uid(item, uid) for item in value]
    if isinstance(value, str) and value == "me":
        return uid
    return value


def _auth(connection: OdooConnection):
    api_key = decrypt_value(connection.api_key)
    common = _make_proxy(f"{connection.url}/xmlrpc/2/common")
    uid = common.authenticate(connection.db, connection.user, api_key, {})
    if not uid:
        raise ValueError("Unable to authenticate to Odoo")
    models = _make_proxy(f"{connection.url}/xmlrpc/2/object")
    return uid, api_key, common, models


def test_connection(connection: OdooConnection) -> dict:
    uid, _api_key, common, _models = _auth(connection)
    version = common.version()
    return {"uid": uid, "version": version.get("server_version", "unknown")}


def browse_models(connection: OdooConnection) -> list[dict]:
    uid, api_key, _common, models = _auth(connection)
    return models.execute_kw(
        connection.db,
        uid,
        api_key,
        "ir.model",
        "search_read",
        [[]],
        {"fields": ["model", "name"], "limit": 200},
    )


def get_numeric_fields(connection: OdooConnection, model: str) -> list[str]:
    uid, api_key, _common, models = _auth(connection)
    fields = models.execute_kw(connection.db, uid, api_key, model, "fields_get", [], {"attributes": ["type"]})
    return sorted(
        [
            name
            for name, metadata in fields.items()
            if metadata.get("type") in {"integer", "float", "monetary"}
        ]
    )


def fetch_odoo_metric(
    connection: OdooConnection,
    model: str,
    domain_json: str,
    field: str,
    aggregate: str,
) -> float:
    uid, api_key, _common, models = _auth(connection)
    domain = _replace_me_with_uid(json.loads(domain_json or "[]"), uid)

    if aggregate == "count":
        return float(models.execute_kw(connection.db, uid, api_key, model, "search_count", [domain]))

    # For avg/max/min there is no native aggregate in read_group; fall back to search_read + compute.
    if aggregate in ("avg", "max", "min"):
        records = models.execute_kw(
            connection.db, uid, api_key, model, "search_read",
            [domain], {"fields": [field], "limit": False},
        )
        values = [float(r[field]) for r in records if r.get(field) is not None]
        if not values:
            return 0.0
        if aggregate == "avg":
            return sum(values) / len(values)
        if aggregate == "max":
            return max(values)
        return min(values)

    # sum via read_group
    # Odoo 14-16: read_group([domain], ["field:sum"], []) → [{field: <total>, ...}]
    # Odoo 17+:   read_group no longer accepts empty groupby; use the new aggregates API.
    # We try read_group first, then fall back to search_read+sum for compatibility.
    field_spec = f"{field}:sum"
    raw_result = None
    try:
        raw_result = models.execute_kw(
            connection.db, uid, api_key, model, "read_group",
            [domain, [field_spec], []],
        )
    except Exception:
        raw_result = None

    if raw_result:
        row = raw_result[0]
        # Odoo returns the key as the field name itself (not "field_sum")
        if field in row and row[field] is not None:
            return float(row[field])
        # Some versions may use field_sum – check as fallback
        if f"{field}_sum" in row and row[f"{field}_sum"] is not None:
            return float(row[f"{field}_sum"])

    # Fallback: search_read + client-side sum (works on all Odoo versions)
    records = models.execute_kw(
        connection.db, uid, api_key, model, "search_read",
        [domain], {"fields": [field], "limit": False},
    )
    return float(sum(r[field] for r in records if r.get(field) is not None))


def debug_query(
    connection: OdooConnection,
    model: str,
    domain_json: str,
    field: str,
    aggregate: str,
) -> dict:
    """Run the query and return both the raw Odoo response and the computed value for debugging."""
    uid, api_key, _common, models = _auth(connection)
    domain = _replace_me_with_uid(json.loads(domain_json or "[]"), uid)
    resolved_domain = domain  # after "me" substitution

    debug_info: dict = {
        "uid": uid,
        "model": model,
        "domain_resolved": resolved_domain,
        "field": field,
        "aggregate": aggregate,
    }

    if aggregate == "count":
        count = models.execute_kw(connection.db, uid, api_key, model, "search_count", [domain])
        debug_info["method"] = "search_count"
        debug_info["raw_response"] = count
        debug_info["computed_value"] = float(count)
        return debug_info

    # Try read_group
    field_spec = f"{field}:sum" if aggregate == "sum" else field
    rg_result = None
    rg_error = None
    try:
        rg_result = models.execute_kw(
            connection.db, uid, api_key, model, "read_group",
            [domain, [field_spec], []],
        )
    except Exception as exc:
        rg_error = str(exc)

    debug_info["read_group_result"] = rg_result
    debug_info["read_group_error"] = rg_error

    # Sample up to 20 records so the user can see raw data
    sample = models.execute_kw(
        connection.db, uid, api_key, model, "search_read",
        [domain], {"fields": [field], "limit": 20},
    )
    debug_info["sample_records"] = sample
    debug_info["sample_count"] = len(sample)

    # Record count
    total_count = models.execute_kw(connection.db, uid, api_key, model, "search_count", [domain])
    debug_info["total_matching_records"] = total_count

    # Compute the actual value the same way fetch_odoo_metric does
    try:
        debug_info["computed_value"] = fetch_odoo_metric(connection, model, domain_json, field, aggregate)
    except Exception as exc:
        debug_info["computed_value"] = None
        debug_info["compute_error"] = str(exc)

    return debug_info


# Descriptive fields shown when drilling into records, if the model has them.
DETAIL_FIELD_CANDIDATES = (
    "name", "project_id", "task_id", "employee_id", "user_id", "partner_id",
    "product_id", "order_id", "move_id", "invoice_id", "ref", "state",
)
MAX_DETAIL_FIELDS = 6
# Optional start/stop fields (e.g. custom timesheet fields). When present they
# become each record's local start/end, the same shape as GPI punches.
START_FIELD, STOP_FIELD = "start_time", "stop_time"
TIME_FIELD_TYPES = ("datetime", "float", "char")


def _search_period(
    connection: OdooConnection,
    model: str,
    date_field: str,
    value_field: str,
    domain_json: str,
    start: dt.date,
    end: dt.date,
    tz: ZoneInfo,
    detail_fields: bool = False,
    limit: int | bool = False,
) -> tuple[list[dict], dict]:
    """search_read the stream's records in local days [start, end).

    Returns (records, fields_meta); each record gets a "_day" key (local date).
    Both the sync and the drill-down use this, so they always see the same records.
    """
    uid, api_key, _common, models = _auth(connection)
    attrs = {"attributes": ["type", "string"]}
    meta = models.execute_kw(connection.db, uid, api_key, model, "fields_get", [], attrs) if detail_fields else \
        models.execute_kw(connection.db, uid, api_key, model, "fields_get", [[date_field, value_field]], attrs)
    if date_field not in meta:
        raise ValueError(f"{model} has no field '{date_field}'")
    if value_field not in meta:
        raise ValueError(f"{model} has no field '{value_field}'")
    date_type = meta[date_field]["type"]
    if date_type not in ("date", "datetime"):
        raise ValueError(f"'{date_field}' is a {date_type} field, not a date")

    def bound(day: dt.date) -> str:
        if date_type == "date":
            return day.isoformat()
        local_midnight = dt.datetime.combine(day, dt.time(), tzinfo=tz)
        return local_midnight.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    domain = _replace_me_with_uid(json.loads(domain_json or "[]"), uid)
    domain = list(domain) + [[date_field, ">=", bound(start)], [date_field, "<", bound(end)]]
    fields = [date_field, value_field]
    if detail_fields:
        fields += [f for f in DETAIL_FIELD_CANDIDATES if f in meta and f not in fields][:MAX_DETAIL_FIELDS]
        fields += [f for f in (START_FIELD, STOP_FIELD) if meta.get(f, {}).get("type") in TIME_FIELD_TYPES]
    options = {"fields": fields, "limit": limit}
    if detail_fields:
        options["order"] = f"{date_field} desc, id desc"
    records = models.execute_kw(connection.db, uid, api_key, model, "search_read", [domain], options)

    out = []
    for record in records:
        raw_date = record.get(date_field)
        if not raw_date:
            continue
        if date_type == "date":
            record["_day"] = dt.date.fromisoformat(raw_date[:10])
        else:
            utc = dt.datetime.strptime(raw_date[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
            record["_day"] = utc.astimezone(tz).date()
        out.append(record)
    return out, meta


def fetch_odoo_daily(
    connection: OdooConnection,
    model: str,
    date_field: str,
    value_field: str,
    domain_json: str,
    start: dt.date,
    end: dt.date,
    tz: ZoneInfo,
) -> dict[dt.date, float]:
    """Sum value_field per local day of date_field for records in [start, end).

    Works for date and datetime fields; Odoo stores datetimes in UTC, so they're
    converted to `tz` before bucketing. Uses search_read rather than read_group
    because read_group's day labels vary by Odoo version and locale.
    """
    records, _meta = _search_period(connection, model, date_field, value_field, domain_json, start, end, tz)
    totals: dict[dt.date, float] = {}
    for record in records:
        raw_value = record.get(value_field)
        if raw_value in (None, False):
            continue
        totals[record["_day"]] = totals.get(record["_day"], 0.0) + float(raw_value)
    return totals


def _display(value):
    if isinstance(value, list) and len(value) == 2:  # many2one: [id, "Display name"]
        return value[1]
    if value is False or value is None:
        return ""
    return value


def _local_time(value, field_type: str, day: dt.date, tz: ZoneInfo) -> dt.datetime | None:
    """A start/stop value as a naive local datetime.

    datetime: Odoo stores UTC ("YYYY-MM-DD HH:MM:SS"); float: hours after
    midnight on the record's day (Odoo's float_time, 9.5 = 09:30); char: "HH:MM".
    """
    if value in (None, False, ""):
        return None
    try:
        if field_type == "datetime":
            utc = dt.datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
            return utc.astimezone(tz).replace(tzinfo=None)
        if field_type == "float":
            minutes = round(float(value) * 60)
            return dt.datetime.combine(day, dt.time()) + dt.timedelta(minutes=minutes)
        hours, minutes = str(value).strip().split(":")[:2]
        return dt.datetime.combine(day, dt.time(int(hours), int(minutes)))
    except (ValueError, TypeError):
        return None


def fetch_odoo_records(
    connection: OdooConnection,
    model: str,
    date_field: str,
    value_field: str,
    domain_json: str,
    start: dt.date,
    end: dt.date,
    tz: ZoneInfo,
    limit: int | None = 2000,
) -> dict:
    """The individual records behind a stream's totals, with descriptive fields and links.

    limit=None fetches every record (the sync needs all of them).
    """
    records, meta = _search_period(
        connection, model, date_field, value_field, domain_json, start, end, tz,
        detail_fields=True, limit=limit + 1 if limit else False,
    )
    truncated = bool(limit) and len(records) > limit
    records = records[:limit] if limit else records
    detail_fields = [f for f in DETAIL_FIELD_CANDIDATES if f in meta and f not in (date_field, value_field)][:MAX_DETAIL_FIELDS]
    base = connection.url.rstrip("/")
    start_type = meta.get(START_FIELD, {}).get("type")
    stop_type = meta.get(STOP_FIELD, {}).get("type")

    def span(r: dict) -> tuple[str | None, str | None]:
        begin = _local_time(r.get(START_FIELD), start_type, r["_day"], tz) if start_type in TIME_FIELD_TYPES else None
        finish = _local_time(r.get(STOP_FIELD), stop_type, r["_day"], tz) if stop_type in TIME_FIELD_TYPES else None
        if begin and finish and finish < begin and stop_type != "datetime":
            finish += dt.timedelta(days=1)  # time-of-day stop past midnight
        return (
            begin.isoformat(timespec="minutes") if begin else None,
            finish.isoformat(timespec="minutes") if finish else None,
        )

    return {
        "has_times": start_type in TIME_FIELD_TYPES or stop_type in TIME_FIELD_TYPES,
        "columns": [{"key": f, "label": meta[f].get("string") or f} for f in detail_fields],
        "value_label": meta[value_field].get("string") or value_field,
        "truncated": truncated,
        "records": [
            {
                "id": r.get("id"),
                "day": r["_day"],
                "units": float(r.get(value_field) or 0.0),
                "details": {f: _display(r.get(f)) for f in detail_fields},
                "start": begin,
                "end": finish,
                "open": bool(begin) and not finish,
                "url": f"{base}/web#id={r.get('id')}&model={model}&view_type=form" if r.get("id") else None,
            }
            for r in records
            for begin, finish in [span(r)]
        ],
    }
