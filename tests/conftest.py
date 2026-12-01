"""Test configuration.

Point the app at a throwaway SQLite file *before* anything imports
questlog.database, so tests never touch the real questlog.db (test_api drops
and recreates all tables).
"""

import os
import tempfile

from cryptography.fernet import Fernet

_tmpdir = tempfile.mkdtemp(prefix="questlog-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_tmpdir, 'test.db')}"
os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ["QUESTLOG_PASSWORD"] = "test-password"
os.environ["QUESTLOG_WEBHOOK_TOKEN"] = "test-webhook-token"
os.environ["QUESTLOG_SESSION_SECRET"] = "test-session-secret"


def login(client):
    """Log a TestClient in so it carries a session cookie."""
    response = client.post("/login", data={"password": "test-password"}, follow_redirects=False)
    assert response.status_code == 303, response.text
    return client
