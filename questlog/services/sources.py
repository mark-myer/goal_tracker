"""Fetch the current raw value of a polled metric from its configured source."""

import asyncio

from questlog.database import Metric
from questlog.services.gpi_fetcher import fetch_gpi_hours
from questlog.services.odoo_fetcher import fetch_odoo_metric
from questlog.services.url_fetcher import fetch_url_metric

POLLABLE_SOURCES = {"url", "odoo", "gpi"}


def fetch_raw_value(metric: Metric) -> float:
    """Raises ValueError for missing config; network/upstream errors propagate."""
    if metric.source_type == "url":
        if not metric.url_source:
            raise ValueError("URL source config missing")
        src = metric.url_source
        return asyncio.run(fetch_url_metric(src.url, src.json_path, src.headers))
    if metric.source_type == "odoo":
        if not metric.odoo_source:
            raise ValueError("Odoo source config missing")
        src = metric.odoo_source
        return fetch_odoo_metric(src.connection, src.odoo_model, src.odoo_domain, src.odoo_field, src.odoo_aggregate)
    if metric.source_type == "gpi":
        if not metric.gpi_source:
            raise ValueError("GPI source config missing")
        return fetch_gpi_hours(metric.gpi_source.period, metric.gpi_source.since_date)
    raise ValueError(f"Source type '{metric.source_type}' can't be fetched")
