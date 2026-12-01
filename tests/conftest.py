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
