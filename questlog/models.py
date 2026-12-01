import datetime as dt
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
