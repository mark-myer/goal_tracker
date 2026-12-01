import re

from fastapi.testclient import TestClient

from questlog.assets import asset_url, versioned_html
from questlog.main import app

from conftest import login

client = login(TestClient(app))


def test_pages_reference_versioned_assets_and_are_not_cached():
    for path in ["/", "/new-quest", "/quest/1", "/odoo-settings"]:
        r = client.get(path)
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-cache"
        refs = re.findall(r'(?:href|src)="(/static/[^"]+)"', r.text)
        assert refs, path
        assert all(re.search(r"\?v=[0-9a-f]{12}$", ref) for ref in refs), refs
        for ref in refs:
            assert client.get(ref).status_code == 200, ref


def test_login_page_uses_versioned_stylesheet():
    r = TestClient(app).get("/login")
    assert re.search(r'href="/static/style\.css\?v=[0-9a-f]{12}"', r.text)
    assert r.headers["cache-control"] == "no-cache"


def test_external_and_unknown_assets_untouched():
    html = '<script src="https://cdn.example/x.js"></script><img src="/static/missing.png">'
    assert versioned_html(html) == html
    assert asset_url("../auth.py") == "/static/../auth.py"
