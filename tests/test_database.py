import datetime as dt

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from questlog.database import LATEST_VERSION, Base, engine, init_db
from questlog.main import app

from conftest import login

client = login(TestClient(app))

# Schema of the quests table before xp_awarded existed.
OLD_QUESTS_DDL = """
CREATE TABLE quests (
    id INTEGER PRIMARY KEY, title VARCHAR NOT NULL, description TEXT, category VARCHAR,
    icon VARCHAR, deadline DATETIME, status VARCHAR NOT NULL, xp_reward INTEGER NOT NULL,
    created_at DATETIME NOT NULL, completed_at DATETIME
)
"""


def test_migrates_existing_database(tmp_path):
    old = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with old.begin() as conn:
        conn.execute(text(OLD_QUESTS_DDL))
        conn.execute(text(
            "INSERT INTO quests (title, status, xp_reward, created_at) VALUES "
            "('done', 'completed', 50, '2026-01-01 00:00:00'), ('open', 'active', 70, '2026-01-01 00:00:00')"
        ))

    init_db(old)
    init_db(old)  # second run is a no-op

    with old.connect() as conn:
        rows = dict(conn.execute(text("SELECT title, xp_awarded FROM quests")).all())
        version = conn.execute(text("SELECT version FROM schema_version")).scalar_one()
    assert rows == {"done": 50, "open": 0}
    assert version == LATEST_VERSION


def test_fresh_database_starts_at_latest_version(tmp_path):
    fresh = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    init_db(fresh)
    with fresh.connect() as conn:
        assert conn.execute(text("SELECT version FROM schema_version")).scalar_one() == LATEST_VERSION


def test_datetimes_round_trip_as_utc():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    quest = client.post(
        "/quests", json={"title": "Deadline", "deadline": "2026-12-31T23:00:00-05:00"}
    ).json()

    fetched = client.get(f"/quests/{quest['id']}").json()
    deadline = dt.datetime.fromisoformat(fetched["deadline"].replace("Z", "+00:00"))
    created = dt.datetime.fromisoformat(fetched["created_at"].replace("Z", "+00:00"))
    assert deadline.tzinfo is not None and created.tzinfo is not None
    assert deadline == dt.datetime(2027, 1, 1, 4, 0, tzinfo=dt.timezone.utc)
