"""Access-code gate for LAN mode, as a dependency-free ASGI middleware.

The upstream API has no authentication of its own. Once the server is reachable from
other devices, every request must carry the access code, as one of:
  * X-Studio-Token header, or Authorization: Bearer <code>
  * the studio_token cookie (set after a visit to /?token=<code>)
Only GET /api/health stays open so clients can test reachability.
"""
from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import parse_qsl, urlencode

COOKIE_NAME = "studio_token"
MIN_TOKEN_LEN = 32
DEFAULT_EXEMPT = frozenset({"/api/health"})


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def load_or_create_token(data_dir: Path) -> str:
    """Persist the code so paired phones keep working across restarts."""
    path = data_dir / "access_token"
    if path.is_file():
        existing = path.read_text(encoding="utf-8").strip()
        if len(existing) >= MIN_TOKEN_LEN:
            return existing
    token = generate_token()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token)
    return token


def _parse_cookies(header: str) -> dict:
    jar = {}
    for part in header.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep:
            jar[name] = value
    return jar


class AccessTokenMiddleware:
    def __init__(self, app, token: str, exempt: Iterable[str] = DEFAULT_EXEMPT):
        if len(token) < MIN_TOKEN_LEN:
            raise ValueError("access token too short")
        self.app = app
        self._token = token.encode("utf-8")
        self._exempt = frozenset(exempt)

    def _valid(self, candidate: Optional[object]) -> bool:
        if not candidate:
            return False
        if isinstance(candidate, str):
            candidate = candidate.encode("utf-8")
        return hmac.compare_digest(bytes(candidate), self._token)

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            return await self.app(scope, receive, send)

        path = scope.get("path", "/")
        method = scope.get("method", "GET")
        if kind == "http" and method in ("GET", "HEAD") and path in self._exempt:
            return await self.app(scope, receive, send)

        headers = dict(scope.get("headers", []))
        bearer = headers.get(b"authorization", b"")
        cookies = _parse_cookies(headers.get(b"cookie", b"").decode("latin-1"))
        if (
            self._valid(headers.get(b"x-studio-token"))
            or (bearer[:7].lower() == b"bearer " and self._valid(bearer[7:].strip()))
            or self._valid(cookies.get(COOKIE_NAME))
        ):
            return await self.app(scope, receive, send)

        if kind == "http" and method == "GET":
            pairs = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
            supplied = next((v for k, v in pairs if k == "token"), None)
            if self._valid(supplied):
                return await self._set_cookie_and_redirect(path, pairs, send)

        if kind == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        return await self._deny(path, send)

    async def _set_cookie_and_redirect(self, path, pairs, send):
        rest = [(k, v) for k, v in pairs if k != "token"]
        location = "/" + path.lstrip("/")  # never emit a protocol-relative redirect
        if rest:
            location += "?" + urlencode(rest)
        cookie = f"{COOKIE_NAME}={self._token.decode()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000"
        await send({
            "type": "http.response.start",
            "status": 303,
            "headers": [
                (b"location", location.encode("latin-1")),
                (b"set-cookie", cookie.encode("latin-1")),
                (b"cache-control", b"no-store"),
                (b"content-length", b"0"),
            ],
        })
        await send({"type": "http.response.body", "body": b""})

    async def _deny(self, path, send):
        if path.startswith("/api"):
            body, ctype = b'{"detail":"Access code required"}', b"application/json"
        else:
            body, ctype = b"Access code required. Open the link shown by the server console.", b"text/plain; charset=utf-8"
        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", ctype),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
            ],
        })
        await send({"type": "http.response.body", "body": body})
