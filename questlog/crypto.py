import os
import pathlib

from cryptography.fernet import Fernet
from dotenv import load_dotenv, set_key

_ENV_FILE = pathlib.Path(".env")
_cached_key: bytes | None = None


def _key() -> bytes:
    """Return the Fernet key, generating and persisting one if not already configured."""
    global _cached_key
    if _cached_key is not None:
        return _cached_key

    # Load .env so any previously written key is picked up
    load_dotenv(_ENV_FILE, override=False)
    configured = os.getenv("ENCRYPTION_KEY")

    if configured:
        _cached_key = configured.encode()
        return _cached_key

    # No key anywhere — generate one and persist it to .env so it survives restarts
    new_key = Fernet.generate_key().decode()
    _ENV_FILE.touch(exist_ok=True)
    set_key(str(_ENV_FILE), "ENCRYPTION_KEY", new_key)
    os.environ["ENCRYPTION_KEY"] = new_key
    _cached_key = new_key.encode()
    return _cached_key


def encrypt_value(value: str) -> str:
    return Fernet(_key()).encrypt(value.encode()).decode()


def decrypt_value(value: str) -> str:
    return Fernet(_key()).decrypt(value.encode()).decode()
