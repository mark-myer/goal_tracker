"""Claude connector: OAuth sign-in with the QuestLog password, then read-only MCP tools."""

import base64
import contextlib
import datetime as dt
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from questlog import auth, connector
from questlog.database import Base, IncomeStream, SessionLocal, WorkSession, engine

BASE = "https://ql.test"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture
def c(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("QUESTLOG_PUBLIC_URL", BASE)
    monkeypatch.setattr(auth, "PUBLIC_PREFIXES", [])
    monkeypatch.setattr("questlog.services.income.local_today", lambda: dt.date(2026, 12, 2))
    auth._failures.clear()
    with SessionLocal() as db:
        s = IncomeStream(name="GPI", kind="gpi", color="#338ced")
        db.add(s)
        db.flush()
        db.add(WorkSession(stream_id=s.id, day=dt.date(2026, 12, 1), start=dt.datetime(2026, 12, 1, 8),
                           end=dt.datetime(2026, 12, 1, 16, 30), hours=8.5, description="In Office", details={}))
        db.commit()
    mcp_app = connector.build()

    @contextlib.asynccontextmanager
    async def lifespan(_):
        async with connector.session_manager().run():
            yield

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(auth.AuthMiddleware)
    app.include_router(connector.router)

    @app.get("/private")
    def private():
        return {"ok": True}

    app.mount("/", mcp_app)
    with TestClient(app, base_url=BASE) as client:
        yield client


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _register(c):
    r = c.post("/register", json={
        "redirect_uris": [REDIRECT], "client_name": "Claude", "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
    })
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def _start(c, client_id, challenge):
    r = c.get("/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "code_challenge": challenge,
        "code_challenge_method": "S256", "state": "st8", "resource": BASE + "/mcp",
    }, follow_redirects=False)
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    assert loc.startswith(BASE + "/connect?request=")
    return parse_qs(urlparse(loc).query)["request"][0]


def _sign_in(c):
    client_id = _register(c)
    verifier, challenge = _pkce()
    request_key = _start(c, client_id, challenge)
    page = c.get("/connect", params={"request": request_key})
    assert page.status_code == 200 and "Claude" in page.text and "claude.ai" in page.text

    bad = c.post("/connect", data={"request": request_key, "password": "nope", "action": "allow"}, follow_redirects=False)
    assert bad.status_code == 401
    ok = c.post("/connect", data={"request": request_key, "password": "test-password", "action": "allow"}, follow_redirects=False)
    assert ok.status_code == 303
    q = parse_qs(urlparse(ok.headers["location"]).query)
    assert ok.headers["location"].startswith(REDIRECT) and q["state"] == ["st8"]
    # the sign-in link is single use
    assert c.get("/connect", params={"request": request_key}).status_code == 400

    tok = c.post("/token", data={"grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": REDIRECT,
                                 "client_id": client_id, "code_verifier": verifier})
    assert tok.status_code == 200, tok.text
    # codes are single use too
    again = c.post("/token", data={"grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": REDIRECT,
                                   "client_id": client_id, "code_verifier": verifier})
    assert again.status_code == 400
    return client_id, tok.json()


def _rpc(c, token, method, params=None, id_=1):
    r = c.post("/mcp", headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
               json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})
    return r


def _call(c, token, name, arguments, id_):
    res = _rpc(c, token, "tools/call", {"name": name, "arguments": arguments}, id_=id_).json()["result"]
    return res, (None if res["isError"] else json.loads(res["content"][0]["text"]))


def _init(c, token):
    return _rpc(c, token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                         "clientInfo": {"name": "test", "version": "1"}})


def test_unauthenticated_requests_are_refused(c):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401 and "resource_metadata" in r.headers.get("www-authenticate", "")
    meta = c.get("/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"].rstrip("/") == BASE + "/mcp" and meta["authorization_servers"][0].rstrip("/") == BASE
    assert c.get("/.well-known/oauth-authorization-server").json()["registration_endpoint"] == BASE + "/register"
    assert _rpc(c, "made-up-token", "tools/list").status_code == 401
    # The rest of QuestLog stays behind the login
    assert c.get("/private").status_code == 401


def test_sign_in_then_tools(c):
    _, tok = _sign_in(c)
    assert _init(c, tok["access_token"]).status_code == 200
    tools = _rpc(c, tok["access_token"], "tools/list", id_=2).json()["result"]["tools"]
    assert {t["name"] for t in tools} == {"questlog_income_progress", "questlog_daily_work_summary", "questlog_work_sessions"}
    assert all(t["annotations"]["readOnlyHint"] for t in tools)

    t = tok["access_token"]
    _, data = _call(c, t, "questlog_work_sessions", {"start_date": "2026-11-30", "end_date": "2026-12-02"}, 3)
    assert data["total_hours"] == 8.5 and data["sessions"][0]["start"] == "08:00" and data["sessions"][0]["stop"] == "16:30"

    _, summary = _call(c, t, "questlog_daily_work_summary", {"start_date": "2026-12-01", "end_date": "2026-12-01"}, 4)
    assert summary["days"][0]["first_start"] == "08:00"

    bad, _ = _call(c, t, "questlog_work_sessions", {"start_date": "2026-01-01", "end_date": "2026-12-01"}, 5)
    assert bad["isError"] and "92 days" in json.dumps(bad["content"])

    _, progress = _call(c, t, "questlog_income_progress", {}, 6)
    assert "ytd" in progress and "daily" not in progress


def test_refresh_rotates_and_password_change_revokes(c, monkeypatch):
    client_id, tok = _sign_in(c)
    new = c.post("/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": client_id})
    assert new.status_code == 200, new.text
    new = new.json()
    assert _init(c, tok["access_token"]).status_code == 401  # old access token went with its refresh token
    assert c.post("/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": client_id}).status_code == 400
    assert _init(c, new["access_token"]).status_code == 200

    monkeypatch.setitem(auth._secrets, "QUESTLOG_PASSWORD", "changed")
    assert _init(c, new["access_token"]).status_code == 401
    assert c.post("/token", data={"grant_type": "refresh_token", "refresh_token": new["refresh_token"], "client_id": client_id}).status_code == 400


def test_cancel_and_foreign_resource(c):
    client_id = _register(c)
    _, challenge = _pkce()
    request_key = _start(c, client_id, challenge)
    r = c.post("/connect", data={"request": request_key, "action": "deny"}, follow_redirects=False)
    assert r.status_code == 303 and "error=access_denied" in r.headers["location"]
    r = c.get("/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "code_challenge": challenge,
        "code_challenge_method": "S256", "state": "s", "resource": "https://evil.example/mcp",
    }, follow_redirects=False)
    assert "invalid_target" in r.headers.get("location", "") + r.text
