"""Claude connector: a remote MCP server so Claude (claude.ai, desktop, mobile) can read QuestLog.

Turned on by setting QUESTLOG_PUBLIC_URL to the address QuestLog is reachable at
(e.g. https://questlog.example.com). Claude then connects to {PUBLIC_URL}/mcp.

Sign-in is OAuth 2.1, run by the MCP SDK's auth routes (/register, /authorize,
/token, /revoke and the /.well-known metadata) with this module's provider
behind them. /authorize sends you to /connect, which asks for the QuestLog
password before Claude gets a code. Tokens are stored hashed, expire, and stop
working when the QuestLog password changes. Every tool is read-only.
"""

import datetime as dt
import hashlib
import logging
import os
import secrets
import time
from html import escape
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, Request
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from mcp.types import ToolAnnotations
from starlette.responses import HTMLResponse, RedirectResponse, Response

from questlog import auth
from questlog.assets import NO_CACHE, asset_url
from questlog.database import ConnectorGrant, SessionLocal

log = logging.getLogger(__name__)

SCOPE = "questlog.read"
ACCESS_TTL = 3600
REFRESH_TTL = 90 * 24 * 3600
CODE_TTL = 300
PENDING_TTL = 900
MAX_CLIENTS = 50
MAX_RANGE_DAYS = 92
MCP_PATH = "/mcp"
# Public because they authenticate on their own (OAuth, bearer token, or the password form).
PUBLIC_PREFIXES = [MCP_PATH, "/.well-known", "/authorize", "/token", "/register", "/revoke", "/connect"]


def public_url() -> str | None:
    url = (os.getenv("QUESTLOG_PUBLIC_URL") or "").strip().rstrip("/")
    return url or None


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


# ── Grant storage ──────────────────────────────────────────────
def _put(kind: str, key: str, client_id: str, data: dict, ttl: int | None) -> None:
    now = time.time()
    with SessionLocal() as db:
        db.query(ConnectorGrant).filter(ConnectorGrant.expires_at < now).delete(synchronize_session=False)
        db.query(ConnectorGrant).filter_by(kind=kind, key=key).delete(synchronize_session=False)
        db.add(ConnectorGrant(kind=kind, key=key, client_id=client_id, data=data, expires_at=now + ttl if ttl else None))
        db.commit()


def _get(kind: str, key: str) -> ConnectorGrant | None:
    with SessionLocal() as db:
        row = db.query(ConnectorGrant).filter_by(kind=kind, key=key).first()
        if row is None or (row.expires_at is not None and row.expires_at < time.time()):
            return None
        if kind in ("code", "access", "refresh") and row.data.get("epoch") != auth.credential_epoch():
            return None  # the password changed since this was issued
        db.expunge(row)
        return row


def _delete(kind: str, key: str) -> None:
    with SessionLocal() as db:
        db.query(ConnectorGrant).filter_by(kind=kind, key=key).delete(synchronize_session=False)
        db.commit()


def _delete_pair(refresh_hash: str) -> None:
    """Delete a refresh token and every access token issued alongside it."""
    with SessionLocal() as db:
        db.query(ConnectorGrant).filter_by(kind="refresh", key=refresh_hash).delete(synchronize_session=False)
        for row in db.query(ConnectorGrant).filter_by(kind="access").all():
            if row.data.get("refresh") == refresh_hash:
                db.delete(row)
        db.commit()


class QuestLogOAuthProvider:
    """OAuth authorization server for the connector; the resource owner proves themselves with the QuestLog password."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.resource = base_url + MCP_PATH

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        row = _get("client", client_id)
        return OAuthClientInformationFull.model_validate(row.data) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        with SessionLocal() as db:  # keep open registration from growing the table without bound
            rows = db.query(ConnectorGrant).filter_by(kind="client").order_by(ConnectorGrant.created_at).all()
            for row in rows[: max(0, len(rows) - MAX_CLIENTS + 1)]:
                db.delete(row)
            db.commit()
        _put("client", client_info.client_id, client_info.client_id, client_info.model_dump(mode="json"), None)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource and params.resource.rstrip("/") != self.resource:
            raise AuthorizeError("invalid_target", f"This server only issues tokens for {self.resource}")
        request_key = secrets.token_urlsafe(32)
        _put("pending", _hash(request_key), client.client_id, {
            "params": params.model_dump(mode="json"),
            "client_name": client.client_name or "",
        }, PENDING_TTL)
        return f"{self.base_url}/connect?request={request_key}"

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str) -> AuthorizationCode | None:
        row = _get("code", _hash(authorization_code))
        if row is None or row.client_id != client.client_id:
            return None
        return AuthorizationCode(code=authorization_code, **{k: v for k, v in row.data.items() if k != "epoch"})

    def _issue(self, client_id: str, scopes: list[str], resource: str | None) -> OAuthToken:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        epoch = auth.credential_epoch()
        common = {"scopes": scopes, "resource": resource, "epoch": epoch}
        _put("refresh", _hash(refresh), client_id, common, REFRESH_TTL)
        _put("access", _hash(access), client_id, {**common, "refresh": _hash(refresh)}, ACCESS_TTL)
        return OAuthToken(access_token=access, expires_in=ACCESS_TTL, scope=" ".join(scopes), refresh_token=refresh)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode) -> OAuthToken:
        _delete("code", _hash(authorization_code.code))  # single use
        return self._issue(client.client_id, authorization_code.scopes, authorization_code.resource)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = _get("refresh", _hash(refresh_token))
        if row is None or row.client_id != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=row.client_id, scopes=row.data["scopes"],
                            expires_at=int(row.expires_at) if row.expires_at else None, resource=row.data.get("resource"))

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        _delete_pair(_hash(refresh_token.token))  # rotate
        return self._issue(client.client_id, scopes or refresh_token.scopes, refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = _get("access", _hash(token))
        if row is None:
            return None
        return AccessToken(token=token, client_id=row.client_id, scopes=row.data["scopes"],
                           expires_at=int(row.expires_at) if row.expires_at else None, resource=row.data.get("resource"))

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        if isinstance(token, RefreshToken):
            _delete_pair(_hash(token.token))
            return
        row = _get("access", _hash(token.token))
        if row is not None and row.data.get("refresh"):
            _delete_pair(row.data["refresh"])
        _delete("access", _hash(token.token))


# ── /connect: the password step of the OAuth sign-in ───────────
router = APIRouter(include_in_schema=False)


def _connect_page(request_key: str, client_name: str, redirect_host: str, error: str | None = None, status_code: int = 200) -> HTMLResponse:
    error_html = f'<p class="login-error" role="alert">{escape(error)}</p>' if error else ""
    who = escape(client_name or "An app")
    html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>QuestLog — Connect</title>
    <link rel="stylesheet" href="{asset_url('style.css')}" />
  </head>
  <body>
    <main class="login-wrap">
      <form class="login-card connect-card" method="post" action="/connect">
        <div class="sidebar-brand"><span class="brand-icon">⚔️</span><span class="brand-name">QuestLog</span></div>
        <p><strong>{who}</strong> wants <strong>read-only</strong> access to your QuestLog: income progress,
          income streams and rates, and your work sessions (GPI punches and timesheets).</p>
        <p class="inc-note">You'll be sent back to <strong>{escape(redirect_host)}</strong>. Only continue if you started this from Claude.</p>
        <label for="password">QuestLog password</label>
        <input id="password" name="password" type="password" autocomplete="current-password" autofocus />
        <input type="hidden" name="request" value="{escape(request_key)}" />
        {error_html}
        <div class="connect-actions">
          <button type="submit" name="action" value="deny" class="btn ghost" formnovalidate>Cancel</button>
          <button type="submit" name="action" value="allow" class="btn amber">Allow access</button>
        </div>
      </form>
    </main>
  </body>
</html>"""
    return HTMLResponse(html, status_code=status_code, headers={**NO_CACHE, "X-Frame-Options": "DENY"})


def _expired_page() -> HTMLResponse:
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8" /><meta name="viewport" content="width=device-width, initial-scale=1" />
<title>QuestLog — Connect</title><link rel="stylesheet" href="{asset_url('style.css')}" /></head>
<body><main class="login-wrap"><div class="login-card"><div class="sidebar-brand"><span class="brand-icon">⚔️</span><span class="brand-name">QuestLog</span></div>
<p>This sign-in link has expired or was already used. Start connecting again from Claude.</p></div></main></body></html>"""
    return HTMLResponse(html, status_code=400, headers=NO_CACHE)


def _pending(request_key: str) -> tuple[ConnectorGrant, AuthorizationParams] | None:
    row = _get("pending", _hash(request_key)) if request_key else None
    return (row, AuthorizationParams.model_validate(row.data["params"])) if row else None


@router.get("/connect")
async def connect_form(request: Request) -> Response:
    request_key = request.query_params.get("request", "")
    found = _pending(request_key)
    if not found:
        return _expired_page()
    row, params = found
    return _connect_page(request_key, row.data.get("client_name", ""), urlparse(str(params.redirect_uri)).netloc)


@router.post("/connect")
async def connect_submit(request: Request) -> Response:
    form = parse_qs((await request.body()).decode(errors="replace"))
    request_key = form.get("request", [""])[0]
    found = _pending(request_key)
    if not found:
        return _expired_page()
    row, params = found
    redirect = str(params.redirect_uri)

    if form.get("action", [""])[0] != "allow":
        _delete("pending", _hash(request_key))
        return RedirectResponse(construct_redirect_uri(redirect, error="access_denied", state=params.state), status_code=303)

    # Always ask for the password (not just a session cookie), so a page can't
    # trick a signed-in browser into approving someone else's request.
    error, status = await auth.check_password(request, form.get("password", [""])[0])
    if error:
        return _connect_page(request_key, row.data.get("client_name", ""), urlparse(redirect).netloc, error, status)

    _delete("pending", _hash(request_key))
    code = secrets.token_urlsafe(32)
    _put("code", _hash(code), row.client_id, {
        "scopes": [SCOPE],
        "expires_at": time.time() + CODE_TTL,
        "client_id": row.client_id,
        "code_challenge": params.code_challenge,
        "redirect_uri": redirect,
        "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
        "resource": params.resource,
        "subject": "owner",
        "epoch": auth.credential_epoch(),
    }, CODE_TTL)
    log.info("Claude connector authorized for client %s", row.client_id)
    return RedirectResponse(construct_redirect_uri(redirect, code=code, state=params.state), status_code=303)


# ── MCP server and tools ───────────────────────────────────────
INSTRUCTIONS = """QuestLog tracks one person's progress toward an income goal and the work behind it.

Their income comes from:
- GPI (Grace Press): hourly, from time clock punches. Each punch is one work block (In Office or Remote).
- Techsystech: hourly, from Odoo timesheet lines with start/stop times, project, task and description. Hours are logged by hand, so logged hours can differ from stop − start.
- Commissions from Techsystech product sales (money, not time).

Use questlog_income_progress for where they stand on the goal (earned, pace, projection, this week/month).
Use questlog_daily_work_summary for work-habit questions: it has exact per-day numbers (first start, last stop, span, gaps, overlap between the jobs, logging mismatches), so prefer its numbers over recounting.
Use questlog_work_sessions when you need the individual blocks (what was worked on, exact times).
Dates are YYYY-MM-DD in the person's local time zone (US Eastern unless configured otherwise). Data comes from QuestLog's last sync, every 15 minutes."""

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _range(start_date: str | None, end_date: str | None) -> tuple[dt.date, dt.date]:
    from questlog.services.income import local_today

    try:
        end = dt.date.fromisoformat(end_date) if end_date else local_today()
        start = dt.date.fromisoformat(start_date) if start_date else end - dt.timedelta(days=27)
    except ValueError as exc:
        raise ToolError(f"Dates must be YYYY-MM-DD ({exc})") from exc
    if end < start:
        raise ToolError("end_date is before start_date")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise ToolError(f"Pick a range of at most {MAX_RANGE_DAYS} days; ask for longer periods in pieces")
    return start, end


def register_tools(server: MCPServer) -> None:
    from questlog.routers.income import summary as income_summary
    from questlog.services import habits

    @server.tool(title="Income goal progress", annotations=READ_ONLY)
    def questlog_income_progress(period_id: int | None = None) -> dict:
        """Progress toward the income goal: earned so far vs target and pace, projected total, amount needed per
        remaining workday, today/this week/this month vs target, per-income-stream totals, and each month so far.

        Args:
            period_id: A specific goal period; omit for the goal period containing today.
        """
        from fastapi import HTTPException

        with SessionLocal() as db:
            try:
                s = income_summary(period_id, db)
            except HTTPException as exc:
                raise ToolError(f"{exc.detail}. Omit period_id to use the current goal period.") from exc
        drop = {"pace", "daily", "weeks"}
        out = {k: v for k, v in s.items() if k not in drop}
        out["recent_weeks"] = s["weeks"][-8:]
        return out

    @server.tool(title="Daily work summary", annotations=READ_ONLY)
    def questlog_daily_work_summary(start_date: str | None = None, end_date: str | None = None) -> dict:
        """Exact per-day work stats across both jobs: hours per job, first start, last stop (+1d past midnight),
        span, time clocked, gaps between blocks, overlap between the two jobs, timesheets whose logged hours differ
        from stop − start, untimed and still-open blocks, weekends and days off. Plus totals for the range.

        Args:
            start_date: First day, YYYY-MM-DD. Defaults to 27 days before end_date.
            end_date: Last day, YYYY-MM-DD, inclusive. Defaults to today. At most 92 days in total.
        """
        start, end = _range(start_date, end_date)
        with SessionLocal() as db:
            report = habits.habits_report(db, start, end)
        return {k: report[k] for k in ("start", "end", "streams", "totals", "days")}

    @server.tool(title="Work sessions", annotations=READ_ONLY)
    def questlog_work_sessions(start_date: str | None = None, end_date: str | None = None, job: str | None = None) -> dict:
        """Individual work blocks in time order: GPI punches and Techsystech timesheet lines, each with day, job,
        start and stop (local HH:MM, stop may be on the next day), logged hours, whether it's still open, and
        project / task / description.

        Args:
            start_date: First day, YYYY-MM-DD. Defaults to 27 days before end_date.
            end_date: Last day, YYYY-MM-DD, inclusive. Defaults to today. At most 92 days in total.
            job: Only this job, matched case-insensitively against the job name (e.g. "GPI", "Techsystech").
        """
        start, end = _range(start_date, end_date)
        with SessionLocal() as db:
            sessions = habits.load_sessions(db, start, end)
        if job:
            sessions = [s for s in sessions if job.lower() in s["stream"].lower()]
        rows = [
            {
                "day": s["day"], "job": s["stream"],
                "start": s["start"][11:16] if s["start"] else None,
                "stop": (s["end"][11:16] + ("+1d" if s["end"][:10] > s["day"] else "")) if s["end"] else None,
                "hours": s["hours"], "open": s["open"],
                "project": s["project"], "task": s["task"], "description": s["description"],
            }
            for s in sessions
        ]
        return {"start": start.isoformat(), "end": end.isoformat(), "count": len(rows),
                "total_hours": round(sum(r["hours"] for r in rows), 2), "sessions": rows}


_server: MCPServer | None = None


def build():
    """The connector's ASGI app (MCP endpoint + OAuth routes), or None when QUESTLOG_PUBLIC_URL isn't set."""
    global _server
    base = public_url()
    if not base:
        log.info("Claude connector is off: set QUESTLOG_PUBLIC_URL to turn it on")
        return None
    if not base.startswith("https://") and urlparse(base).hostname not in ("localhost", "127.0.0.1"):
        raise RuntimeError("QUESTLOG_PUBLIC_URL must be an https:// address")
    _server = MCPServer(
        name="questlog",
        title="QuestLog",
        instructions=INSTRUCTIONS,
        auth_server_provider=QuestLogOAuthProvider(base),
        auth=AuthSettings(
            issuer_url=base,
            resource_server_url=base + MCP_PATH,
            validate_token_resource=False,  # single-resource server; authorize() rejects other resources
            client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
            revocation_options=RevocationOptions(enabled=True),
        ),
    )
    register_tools(_server)
    host = urlparse(base).netloc
    app = _server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host, "localhost", "127.0.0.1", "localhost:*", "127.0.0.1:*"],
            allowed_origins=[base, "https://claude.ai"],
        ),
    )
    auth.PUBLIC_PREFIXES[:] = PUBLIC_PREFIXES
    log.info("Claude connector on at %s%s", base, MCP_PATH)
    return app


def session_manager():
    return _server.session_manager if _server else None
