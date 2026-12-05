"""Single-user authentication.

- The UI and API require a signed session cookie, obtained by POSTing the
  password (QUESTLOG_PASSWORD) to /login.
- Webhooks (/webhook/...) may instead send the webhook token
  (QUESTLOG_WEBHOOK_TOKEN) as `Authorization: Bearer <token>`.

Any secret not set in the environment is generated on first use and saved to
.env, so a fresh install is locked down by default.
"""

import asyncio
import hashlib
import hmac
import logging
import os
import pathlib
import secrets
import time
from collections import defaultdict, deque
from html import escape
from urllib.parse import parse_qs, quote

from dotenv import load_dotenv, set_key
from questlog.assets import NO_CACHE, asset_url
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)

ENV_FILE = pathlib.Path(".env")
COOKIE_NAME = "questlog_session"
SESSION_TTL_SEC = 30 * 24 * 3600
MAX_FAILURES = 10
FAILURE_WINDOW_SEC = 15 * 60

PUBLIC_PATHS = {"/login", "/health", "/favicon.ico", "/static/style.css"}
# Paths that do their own authentication (the Claude connector's OAuth and MCP endpoints).
PUBLIC_PREFIXES: list[str] = []
WEBHOOK_PREFIX = "/webhook/"

_secrets: dict[str, str] = {}
_failures: dict[str, deque] = defaultdict(deque)


# ── Secrets ────────────────────────────────────────────────────
def _secret(name: str) -> str:
    if name in _secrets:
        return _secrets[name]
    load_dotenv(ENV_FILE, override=False)
    value = os.getenv(name)
    if not value:
        value = secrets.token_urlsafe(24)
        try:
            ENV_FILE.touch(exist_ok=True)
            set_key(str(ENV_FILE), name, value)
        except OSError as exc:
            raise RuntimeError(f"{name} is not set and could not be saved to {ENV_FILE}: {exc}") from exc
        os.environ[name] = value
        log.warning("Generated %s and saved it to %s", name, ENV_FILE.resolve())
    _secrets[name] = value
    return value


def password() -> str:
    return _secret("QUESTLOG_PASSWORD")


def webhook_token() -> str:
    return _secret("QUESTLOG_WEBHOOK_TOKEN")


def ensure_secrets() -> None:
    """Resolve (or generate) every secret up front so .env is complete after first boot."""
    for name in ("QUESTLOG_PASSWORD", "QUESTLOG_WEBHOOK_TOKEN", "QUESTLOG_SESSION_SECRET"):
        _secret(name)


def _signing_key() -> bytes:
    # Mixing in the password means changing it logs out every session.
    return hashlib.sha256(f"{_secret('QUESTLOG_SESSION_SECRET')}:{password()}".encode()).digest()


def credential_epoch() -> str:
    """Changes whenever the password or session secret changes; tokens tied to it then stop working."""
    return hashlib.sha256(_signing_key()).hexdigest()[:16]


def _equal(a: str, b: str) -> bool:
    return hmac.compare_digest(hashlib.sha256(a.encode()).digest(), hashlib.sha256(b.encode()).digest())


# ── Sessions ───────────────────────────────────────────────────
def _sign(payload: str) -> str:
    return hmac.new(_signing_key(), payload.encode(), hashlib.sha256).hexdigest()


def create_session_token() -> str:
    expires = str(int(time.time()) + SESSION_TTL_SEC)
    return f"{expires}.{_sign(expires)}"


def valid_session_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    expires, sig = token.split(".", 1)
    if not hmac.compare_digest(sig, _sign(expires)):
        return False
    return expires.isdigit() and int(expires) > time.time()


def has_session(request: Request) -> bool:
    return valid_session_token(request.cookies.get(COOKIE_NAME))


def _has_webhook_token(request: Request) -> bool:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    return scheme.lower() == "bearer" and bool(token) and _equal(token.strip(), webhook_token())


def _is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def _client_id(request: Request) -> str:
    # Behind Cloudflare every request arrives from a proxy IP; use the real one.
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "unknown")


def _safe_next(target: str | None) -> str:
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    return target


# ── Middleware ─────────────────────────────────────────────────
class AuthMiddleware:
    """Pure ASGI middleware so streaming responses (SSE) are passed through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        path = scope["path"]
        if (
            path in PUBLIC_PATHS
            or any(path == p or path.startswith(p + "/") for p in PUBLIC_PREFIXES)
            or has_session(request)
            or (path.startswith(WEBHOOK_PREFIX) and _has_webhook_token(request))
        ):
            await self.app(scope, receive, send)
            return

        response: Response
        if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
            response = RedirectResponse(f"/login?next={quote(path)}", status_code=303)
        else:
            response = JSONResponse({"detail": "Not authenticated"}, status_code=401)
        await response(scope, receive, send)


# ── Login page ─────────────────────────────────────────────────
def _login_page(next_path: str, error: str | None = None, status_code: int = 200) -> HTMLResponse:
    error_html = f'<p class="login-error" role="alert">{escape(error)}</p>' if error else ""
    html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>QuestLog — Sign in</title>
    <link rel="stylesheet" href="{asset_url('style.css')}" />
  </head>
  <body>
    <main class="login-wrap">
      <form class="login-card" method="post" action="/login">
        <div class="sidebar-brand"><span class="brand-icon">⚔️</span><span class="brand-name">QuestLog</span></div>
        <label for="password">Password</label>
        <input id="password" name="password" type="password" autocomplete="current-password" required autofocus />
        <input type="hidden" name="next" value="{escape(next_path)}" />
        {error_html}
        <button type="submit" class="btn amber">Enter</button>
      </form>
    </main>
  </body>
</html>"""
    return HTMLResponse(html, status_code=status_code, headers=NO_CACHE)


async def login_form(request: Request) -> Response:
    if has_session(request):
        return RedirectResponse(_safe_next(request.query_params.get("next")), status_code=303)
    return _login_page(_safe_next(request.query_params.get("next")))


async def check_password(request: Request, submitted: str) -> tuple[str | None, int]:
    """Check a submitted password with per-IP rate limiting. Returns (error, status) or (None, 200)."""
    client = _client_id(request)
    attempts = _failures[client]
    now = time.monotonic()
    while attempts and now - attempts[0] > FAILURE_WINDOW_SEC:
        attempts.popleft()
    if len(attempts) >= MAX_FAILURES:
        return "Too many failed attempts. Try again later.", 429
    if not _equal(submitted, password()):
        attempts.append(now)
        await asyncio.sleep(1)
        return "Incorrect password.", 401
    attempts.clear()
    return None, 200


async def login_submit(request: Request) -> Response:
    form = parse_qs((await request.body()).decode(errors="replace"))
    submitted = form.get("password", [""])[0]
    next_path = _safe_next(form.get("next", ["/"])[0])

    error, status = await check_password(request, submitted)
    if error:
        return _login_page(next_path, error, status_code=status)

    response = RedirectResponse(next_path, status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        create_session_token(),
        max_age=SESSION_TTL_SEC,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )
    return response


async def logout(_request: Request) -> Response:
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME)
    return response
