import datetime as dt
import json
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from questlog.services.transform import validate_transform


class MetricSourceURLConfig(BaseModel):
    url: str
    json_path: str
    headers: dict | None = None


class MetricSourceOdooConfig(BaseModel):
    connection_id: int
    odoo_model: str
    odoo_domain: str = "[]"
    odoo_field: str
    odoo_aggregate: str = "sum"


class MetricSourceGPIConfig(BaseModel):
    period: Literal["day", "week", "month", "since"] = "month"
    since_date: dt.date | None = None

    @model_validator(mode="after")
    def _since_needs_date(self):
        if self.period == "since" and self.since_date is None:
            raise ValueError("since_date is required when period is 'since'")
        return self


class MetricBase(BaseModel):
    label: str
    target_value: float
    unit: str | None = None
    source_type: str = "manual"
    poll_interval_sec: int | None = None
    transform_expression: str | None = None

    @field_validator("transform_expression")
    @classmethod
    def _check_transform(cls, value: str | None) -> str | None:
        return validate_transform(value)


class MetricCreate(MetricBase):
    current_value: float = 0
    source_url: MetricSourceURLConfig | None = None
    source_odoo: MetricSourceOdooConfig | None = None
    source_gpi: MetricSourceGPIConfig | None = None


class MetricUpdate(BaseModel):
    label: str | None = None
    target_value: float | None = None
    unit: str | None = None
    current_value: float | None = None
    source_type: str | None = None
    poll_interval_sec: int | None = None
    transform_expression: str | None = None

    @field_validator("transform_expression")
    @classmethod
    def _check_transform(cls, value: str | None) -> str | None:
        return validate_transform(value)


class MetricOut(MetricBase):
    id: int
    quest_id: int
    current_value: float
    last_polled_at: dt.datetime | None = None

    model_config = {"from_attributes": True}


class QuestBase(BaseModel):
    title: str
    description: str | None = None
    category: str | None = None
    icon: str | None = None
    deadline: dt.datetime | None = None
    xp_reward: int = Field(default=0, ge=0)


class QuestCreate(QuestBase):
    metrics: list[MetricCreate] = Field(default_factory=list)


class QuestUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    category: str | None = None
    icon: str | None = None
    deadline: dt.datetime | None = None
    status: Literal["active", "completed", "abandoned"] | None = None
    xp_reward: int | None = Field(default=None, ge=0)


class QuestOut(QuestBase):
    id: int
    status: str
    xp_awarded: int = 0
    created_at: dt.datetime
    completed_at: dt.datetime | None = None
    progress_pct: float
    metrics: list[MetricOut]

    model_config = {"from_attributes": True}


class LogValueRequest(BaseModel):
    raw_value: float


class WebhookValueRequest(BaseModel):
    value: float


class SourceTestResponse(BaseModel):
    metric_id: int
    raw_value: float
    transformed_value: float


class WebhookResponse(BaseModel):
    metric_id: int
    raw_value: float
    value: float
    progress_pct: float


class MetricHistoryOut(BaseModel):
    id: int
    metric_id: int
    raw_value: float
    value: float
    recorded_at: dt.datetime

    model_config = {"from_attributes": True}


class OdooConnectionCreate(BaseModel):
    name: str
    url: str
    db: str
    user: str
    api_key: str


class OdooQueryRequest(BaseModel):
    model: str
    domain: str = "[]"
    field: str
    aggregate: str = "sum"


class OdooConnectionOut(BaseModel):
    id: int
    name: str
    url: str
    db: str
    user: str

    model_config = {"from_attributes": True}


class UserStats(BaseModel):
    total_xp: int
    level: int
    level_floor_xp: int
    next_level_xp: int
    streak: int = 0


# ── Income tracking ────────────────────────────────────────────
class IncomePeriodIn(BaseModel):
    name: str = Field(default="", max_length=80)
    start_date: dt.date
    end_date: dt.date  # inclusive
    target: float = Field(gt=0)

    @model_validator(mode="after")
    def _check(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        if (self.end_date - self.start_date).days > 3 * 366:
            raise ValueError("A goal period can be at most three years long")
        return self


class IncomePeriodOut(IncomePeriodIn):
    id: int
    workdays: int = 0
    per_workday: float = 0.0
    days_off: int = 0

    model_config = {"from_attributes": True}


class DayOffIn(BaseModel):
    label: str = Field(default="Day off", min_length=1, max_length=80)


class DayOffOut(DayOffIn):
    day: dt.date

    model_config = {"from_attributes": True}


class IncomeRateIn(BaseModel):
    effective_from: dt.date
    rate: float = Field(ge=0)


class IncomeRateOut(IncomeRateIn):
    model_config = {"from_attributes": True}


class IncomeStreamIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["gpi", "odoo", "manual"]
    unit: Literal["hours", "currency"] = "hours"
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    active: bool = True
    sort_order: int = 0
    connection_id: int | None = None
    odoo_model: str | None = None
    odoo_date_field: str | None = None
    odoo_value_field: str | None = None
    odoo_domain: str = "[]"
    rates: list[IncomeRateIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self):
        if self.kind == "odoo" and not (
            self.connection_id and self.odoo_model and self.odoo_date_field and self.odoo_value_field
        ):
            raise ValueError("Odoo streams need a connection, model, date field and value field")
        if self.kind == "gpi" and self.unit != "hours":
            raise ValueError("GPI streams report hours")
        try:
            if not isinstance(json.loads(self.odoo_domain or "[]"), list):
                raise ValueError
        except ValueError as exc:
            raise ValueError("odoo_domain must be a JSON list") from exc
        dates = [r.effective_from for r in self.rates]
        if len(dates) != len(set(dates)):
            raise ValueError("Two rates start on the same date")
        return self


class IncomeStreamOut(BaseModel):
    id: int
    name: str
    kind: str
    unit: str
    color: str | None
    active: bool
    sort_order: int
    connection_id: int | None
    odoo_model: str | None
    odoo_date_field: str | None
    odoo_value_field: str | None
    odoo_domain: str
    rates: list[IncomeRateOut]
    last_synced_at: dt.datetime | None
    last_error: str | None

    model_config = {"from_attributes": True}


class IncomeDayIn(BaseModel):
    units: float
