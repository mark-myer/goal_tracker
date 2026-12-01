"""Cache-busting for static assets.

Cloudflare (and browsers) cache /static/*.js and *.css. Since the URLs never
changed between releases, a deploy could serve new HTML alongside old cached
JS/CSS. Pages are now served with `?v=<content hash>` appended to every local
asset URL, so each release's assets get fresh URLs, and the HTML itself is
marked no-cache.
"""

import hashlib
import re
from functools import cache
from pathlib import Path

from fastapi.responses import HTMLResponse

STATIC_DIR = Path(__file__).parent / "static"
_ASSET_REF = re.compile(r'(?P<attr>href|src)="/static/(?P<path>[^"?#]+)"')
NO_CACHE = {"Cache-Control": "no-cache"}


@cache
def asset_version(path: str) -> str:
    file = (STATIC_DIR / path).resolve()
    if not file.is_relative_to(STATIC_DIR.resolve()) or not file.is_file():
        return ""
    return hashlib.sha256(file.read_bytes()).hexdigest()[:12]


def asset_url(path: str) -> str:
    version = asset_version(path)
    return f"/static/{path}?v={version}" if version else f"/static/{path}"


def versioned_html(html: str) -> str:
    return _ASSET_REF.sub(lambda m: f'{m["attr"]}="{asset_url(m["path"])}"', html)


@cache
def _render(name: str) -> str:
    return versioned_html((STATIC_DIR / name).read_text(encoding="utf-8"))


def page(name: str) -> HTMLResponse:
    return HTMLResponse(_render(name), headers=NO_CACHE)
