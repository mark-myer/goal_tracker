import datetime as dt
import os

import logging

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Boolean,
    Integer,
    String,
    Text,
    UniqueConstraint,
    TypeDecorator,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.engine import Connection
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

log = logging.getLogger(__name__)


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./questlog.db")


class UTCDateTime(TypeDecorator):
    """Store datetimes as naive UTC and hand them back timezone-aware.

    SQLite has no timezone support, so plain DateTime columns came back naive
    and were serialized without an offset, which browsers read as local time.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value.astimezone(dt.timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=dt.timezone.utc)


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dt.datetime: UTCDateTime}


engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Quest(Base):
    __tablename__ = "quests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String)
    icon: Mapped[str | None] = mapped_column(String)
    deadline: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(String, default="active", nullable=False)
    xp_reward: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # XP actually granted for the current completion; revoked if the quest reopens.
    xp_awarded: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    completed_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)

    metrics: Mapped[list["Metric"]] = relationship(back_populates="quest", cascade="all, delete-orphan")


class Metric(Base):
    __tablename__ = "metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    quest_id: Mapped[int] = mapped_column(ForeignKey("quests.id"), nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)
    current_value: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    target_value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str | None] = mapped_column(String)
    source_type: Mapped[str] = mapped_column(String, default="manual", nullable=False)
    poll_interval_sec: Mapped[int | None] = mapped_column(Integer)
    last_polled_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)
    transform_expression: Mapped[str | None] = mapped_column(String)

    quest: Mapped[Quest] = relationship(back_populates="metrics")
    url_source: Mapped["MetricSourceURL | None"] = relationship(back_populates="metric", uselist=False, cascade="all, delete-orphan")
    odoo_source: Mapped["MetricSourceOdoo | None"] = relationship(back_populates="metric", uselist=False, cascade="all, delete-orphan")
    gpi_source: Mapped["MetricSourceGPI | None"] = relationship(back_populates="metric", uselist=False, cascade="all, delete-orphan")
    history: Mapped[list["MetricHistory"]] = relationship(back_populates="metric", cascade="all, delete-orphan")


class MetricSourceURL(Base):
    __tablename__ = "metric_source_url"

    metric_id: Mapped[int] = mapped_column(ForeignKey("metrics.id"), primary_key=True)
    url: Mapped[str] = mapped_column(String, nullable=False)
    json_path: Mapped[str] = mapped_column(String, nullable=False)
    headers: Mapped[dict | None] = mapped_column(JSON)

    metric: Mapped[Metric] = relationship(back_populates="url_source")


class MetricSourceOdoo(Base):
    __tablename__ = "metric_source_odoo"

    metric_id: Mapped[int] = mapped_column(ForeignKey("metrics.id"), primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("odoo_connections.id"), nullable=False)
    odoo_model: Mapped[str] = mapped_column(String, nullable=False)
    odoo_domain: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    odoo_field: Mapped[str] = mapped_column(String, nullable=False)
    odoo_aggregate: Mapped[str] = mapped_column(String, default="sum", nullable=False)

    metric: Mapped[Metric] = relationship(back_populates="odoo_source")
    connection: Mapped["OdooConnection"] = relationship(back_populates="metric_sources")


class MetricSourceGPI(Base):
    """Hours from the GPI Hours API (Grace Press time clock)."""

    __tablename__ = "metric_source_gpi"

    metric_id: Mapped[int] = mapped_column(ForeignKey("metrics.id"), primary_key=True)
    # "day", "week" or "month" (the current one), or "since" (cumulative from since_date)
    period: Mapped[str] = mapped_column(String, default="month", nullable=False)
    since_date: Mapped[dt.date | None] = mapped_column(Date)

    metric: Mapped[Metric] = relationship(back_populates="gpi_source")


class MetricHistory(Base):
    __tablename__ = "metric_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    metric_id: Mapped[int] = mapped_column(ForeignKey("metrics.id"), nullable=False)
    raw_value: Mapped[float] = mapped_column(Float, nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    recorded_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    metric: Mapped[Metric] = relationship(back_populates="history")


class OdooConnection(Base):
    __tablename__ = "odoo_connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str] = mapped_column(String, nullable=False)
    db: Mapped[str] = mapped_column(String, nullable=False)
    user: Mapped[str] = mapped_column(String, nullable=False)
    api_key: Mapped[str] = mapped_column(String, nullable=False)

    metric_sources: Mapped[list[MetricSourceOdoo]] = relationship(back_populates="connection")


# ── Income tracking ────────────────────────────────────────────
# Each income stream syncs a daily ledger of units (hours, or currency for
# streams that already report money). Dollar amounts are computed at read time
# as units × the rate in effect that day, so editing a rate re-prices history.


class IncomePeriod(Base):
    """An income target over a date range, e.g. $100,000 from 2026-12-01 to 2027-11-30."""

    __tablename__ = "income_periods"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    start_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    end_date: Mapped[dt.date] = mapped_column(Date, nullable=False)  # inclusive
    target: Mapped[float] = mapped_column(Float, nullable=False)


class DayOff(Base):
    """A holiday or vacation day: no target that day; its share moves to the other workdays."""

    __tablename__ = "days_off"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[dt.date] = mapped_column(Date, unique=True, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)


class IncomeStream(Base):
    __tablename__ = "income_streams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # "gpi" | "odoo" | "manual"
    unit: Mapped[str] = mapped_column(String, default="hours", nullable=False)  # "hours" | "currency"
    color: Mapped[str | None] = mapped_column(String)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Odoo streams: sum value_field per day of date_field over records matching domain.
    connection_id: Mapped[int | None] = mapped_column(ForeignKey("odoo_connections.id"))
    odoo_model: Mapped[str | None] = mapped_column(String)
    odoo_date_field: Mapped[str | None] = mapped_column(String)
    odoo_value_field: Mapped[str | None] = mapped_column(String)
    odoo_domain: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    last_synced_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)
    last_error: Mapped[str | None] = mapped_column(Text)

    connection: Mapped["OdooConnection | None"] = relationship()
    rates: Mapped[list["IncomeRate"]] = relationship(
        back_populates="stream", cascade="all, delete-orphan", order_by="IncomeRate.effective_from"
    )
    days: Mapped[list["IncomeDay"]] = relationship(back_populates="stream", cascade="all, delete-orphan")
    sessions: Mapped[list["WorkSession"]] = relationship(back_populates="stream", cascade="all, delete-orphan")


class IncomeRate(Base):
    """Pay per unit from effective_from onward (until the next rate starts)."""

    __tablename__ = "income_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stream_id: Mapped[int] = mapped_column(ForeignKey("income_streams.id"), nullable=False)
    effective_from: Mapped[dt.date] = mapped_column(Date, nullable=False)
    rate: Mapped[float] = mapped_column(Float, nullable=False)

    stream: Mapped[IncomeStream] = relationship(back_populates="rates")


class IncomeDay(Base):
    __tablename__ = "income_days"
    __table_args__ = (UniqueConstraint("stream_id", "day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stream_id: Mapped[int] = mapped_column(ForeignKey("income_streams.id"), nullable=False, index=True)
    day: Mapped[dt.date] = mapped_column(Date, nullable=False)
    units: Mapped[float] = mapped_column(Float, nullable=False)

    stream: Mapped[IncomeStream] = relationship(back_populates="days")


class WorkSession(Base):
    """One block of work from an hourly stream: a GPI punch or an Odoo timesheet line.

    Saved on every sync so work history survives the source being offline and
    can be analyzed later (start times, gaps, overlaps between jobs).
    start/end are naive local wall-clock times (US Eastern for GPI, QUESTLOG_TZ
    for Odoo), the same shape the drill-down shows; either may be empty.
    """

    __tablename__ = "work_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stream_id: Mapped[int] = mapped_column(ForeignKey("income_streams.id"), nullable=False, index=True)
    source_ref: Mapped[str | None] = mapped_column(String)  # Odoo record id, or the GPI punch-in time
    day: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    start: Mapped[dt.datetime | None] = mapped_column(DateTime)
    end: Mapped[dt.datetime | None] = mapped_column(DateTime)
    hours: Mapped[float] = mapped_column(Float, nullable=False)
    open: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # still clocked in / timer running
    project: Mapped[str | None] = mapped_column(String)
    task: Mapped[str | None] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    url: Mapped[str | None] = mapped_column(String)
    synced_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    stream: Mapped[IncomeStream] = relationship(back_populates="sessions")


# ── Streaks ────────────────────────────────────────────────────
# A streak goal is a recurring target ("run 2 times every day"). Each log adds
# to a per-day total in the QUESTLOG_TZ calendar; a period (a day, or a Mon–Sun
# week) counts once its total reaches the target.


class StreakGoal(Base):
    __tablename__ = "streak_goals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    icon: Mapped[str | None] = mapped_column(String)
    target: Mapped[float] = mapped_column(Float, default=1, nullable=False)
    unit: Mapped[str | None] = mapped_column(String)
    period: Mapped[str] = mapped_column(String, default="day", nullable=False)  # "day" | "week"
    start_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    # Weekdays (Mon=0) a daily goal skips without breaking the streak.
    rest_days: Mapped[list] = mapped_column(JSON, default=list, server_default="[]", nullable=False)
    # Earn streak freezes and spend them automatically on missed periods.
    freezes: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    days: Mapped[list["StreakDay"]] = relationship(back_populates="goal", cascade="all, delete-orphan")


class StreakDay(Base):
    __tablename__ = "streak_days"
    __table_args__ = (UniqueConstraint("goal_id", "day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("streak_goals.id"), nullable=False, index=True)
    day: Mapped[dt.date] = mapped_column(Date, nullable=False)
    amount: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)

    goal: Mapped[StreakGoal] = relationship(back_populates="days")


class ConnectorGrant(Base):
    """OAuth state for the Claude connector: registered clients, pending sign-ins, codes and tokens.

    Secrets (codes, tokens) are stored only as SHA-256 hashes; `key` holds the
    hash, or the client_id for kind="client".
    """

    __tablename__ = "connector_grants"
    __table_args__ = (UniqueConstraint("kind", "key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # client | pending | code | access | refresh
    key: Mapped[str] = mapped_column(String, nullable=False)
    client_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    expires_at: Mapped[float | None] = mapped_column(Float)  # unix time
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String, default="adventurer", nullable=False)
    total_xp: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# ── Migrations ─────────────────────────────────────────────────
# create_all() only creates missing tables; it never alters existing ones.
# Each migration upgrades an existing database by one version and must be
# idempotent. Fresh databases are created at the latest version directly.


def _has_column(conn: Connection, table: str, column: str) -> bool:
    return any(col["name"] == column for col in inspect(conn).get_columns(table))


def _m1_quest_xp_awarded(conn: Connection) -> None:
    if not _has_column(conn, "quests", "xp_awarded"):
        conn.execute(text("ALTER TABLE quests ADD COLUMN xp_awarded INTEGER NOT NULL DEFAULT 0"))
    # Quests completed before this column existed already granted their XP.
    conn.execute(text("UPDATE quests SET xp_awarded = xp_reward WHERE status = 'completed'"))


def _m2_income_goals_to_periods(conn: Connection) -> None:
    # Calendar-year goals (income_goals) become date-range periods.
    if not inspect(conn).has_table("income_goals"):
        return
    if conn.execute(text("SELECT COUNT(*) FROM income_periods")).scalar_one():
        return
    for year, target in conn.execute(text("SELECT year, target FROM income_goals")).all():
        conn.execute(
            text("INSERT INTO income_periods (name, start_date, end_date, target) VALUES (:n, :s, :e, :t)"),
            {"n": str(year), "s": f"{year}-01-01", "e": f"{year}-12-31", "t": target},
        )


def _m3_streak_rest_and_freezes(conn: Connection) -> None:
    # Only databases that ran the first streaks release have the table without these columns.
    if not inspect(conn).has_table("streak_goals"):
        return
    if not _has_column(conn, "streak_goals", "rest_days"):
        conn.execute(text("ALTER TABLE streak_goals ADD COLUMN rest_days JSON NOT NULL DEFAULT '[]'"))
    if not _has_column(conn, "streak_goals", "freezes"):
        conn.execute(text("ALTER TABLE streak_goals ADD COLUMN freezes BOOLEAN NOT NULL DEFAULT 1"))


MIGRATIONS = [
    (1, _m1_quest_xp_awarded),
    (2, _m2_income_goals_to_periods),
    (3, _m3_streak_rest_and_freezes),
]
LATEST_VERSION = MIGRATIONS[-1][0] if MIGRATIONS else 0


def init_db(bind=None) -> None:
    bind = bind or engine
    fresh = not inspect(bind).has_table("quests")
    Base.metadata.create_all(bind=bind)

    with bind.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)"))
        row = conn.execute(text("SELECT version FROM schema_version")).first()
        if row is None:
            current = LATEST_VERSION if fresh else 0
            conn.execute(text("INSERT INTO schema_version (version) VALUES (:v)"), {"v": current})
        else:
            current = row[0]

        for version, migrate in MIGRATIONS:
            if version > current:
                log.info("Applying database migration %s (%s)", version, migrate.__name__)
                migrate(conn)
                conn.execute(text("UPDATE schema_version SET version = :v"), {"v": version})


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
