import time

from fastapi.testclient import TestClient

from questlog import auth
from questlog.database import Base, engine
from questlog.main import app

from conftest import login


def setup_function(test_function):
    del test_function
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    auth._failures.clear()


def _webhook_metric() -> int:
    client = login(TestClient(app))
    quest = client.post("/quests", json={"title": "Q"}).json()
    metric = client.post(
        f"/quests/{quest['id']}/metrics",
        json={"label": "M", "target_value": 10, "source_type": "webhook"},
    ).json()
    return metric["id"]


def test_api_requires_login():
    anon = TestClient(app)
    assert anon.get("/quests").status_code == 401
    assert anon.post("/quests", json={"title": "x"}).status_code == 401
    assert anon.get("/openapi.json").status_code == 401


def test_pages_redirect_to_login():
    anon = TestClient(app)
    r = anon.get("/quest/3", headers={"accept": "text/html"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login?next=/quest/3"


def test_public_paths_stay_open():
    anon = TestClient(app)
    for path in ["/health", "/login", "/favicon.ico", "/static/style.css"]:
        assert anon.get(path).status_code == 200, path


def test_wrong_password_rejected_and_rate_limited(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(auth.asyncio, "sleep", no_sleep)
    anon = TestClient(app)
    for _ in range(auth.MAX_FAILURES):
        r = anon.post("/login", data={"password": "nope"}, follow_redirects=False)
        assert r.status_code == 401
    r = anon.post("/login", data={"password": "test-password"}, follow_redirects=False)
    assert r.status_code == 429
    assert auth.COOKIE_NAME not in r.cookies


def test_login_sets_cookie_and_honours_safe_next_only():
    anon = TestClient(app)
    r = anon.post("/login", data={"password": "test-password", "next": "/quest/1"}, follow_redirects=False)
    assert r.headers["location"] == "/quest/1"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert anon.get("/quests").status_code == 200

    for evil in ["//evil.example", "https://evil.example", "/\\evil.example"]:
        r = TestClient(app).post("/login", data={"password": "test-password", "next": evil}, follow_redirects=False)
        assert r.headers["location"] == "/", evil


def test_logout_clears_session():
    client = login(TestClient(app))
    client.get("/logout", follow_redirects=False)
    assert client.get("/quests").status_code == 401


def test_tampered_or_expired_session_rejected():
    assert not auth.valid_session_token("9999999999.deadbeef")
    expired = str(int(time.time()) - 10)
    assert not auth.valid_session_token(f"{expired}.{auth._sign(expired)}")
    assert auth.valid_session_token(auth.create_session_token())


def test_webhook_accepts_bearer_token_only():
    metric_id = _webhook_metric()
    anon = TestClient(app)
    url = f"/webhook/metric/{metric_id}"

    assert anon.post(url, json={"value": 5}).status_code == 401
    assert anon.post(url, json={"value": 5}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = anon.post(url, json={"value": 5}, headers={"Authorization": "Bearer test-webhook-token"})
    assert r.status_code == 200
    assert r.json()["progress_pct"] == 50

    # The webhook token must not unlock the rest of the API.
    assert anon.get("/quests", headers={"Authorization": "Bearer test-webhook-token"}).status_code == 401
