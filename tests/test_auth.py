import asyncio
import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
from studio import auth

TOKEN = "t" * 43


async def inner_app(scope, receive, send):
    if scope["type"] == "websocket":
        await send({"type": "websocket.accept"})
        return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"inner"})


def call(path="/", method="GET", headers=None, query=b"", scope_type="http"):
    sent = []

    async def receive():
        return {"type": "websocket.connect"} if scope_type == "websocket" else {"type": "http.request"}

    async def send(msg):
        sent.append(msg)

    scope = {"type": scope_type, "path": path, "method": method, "query_string": query,
             "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]}
    asyncio.run(auth.AccessTokenMiddleware(inner_app, TOKEN)(scope, receive, send))
    return sent


def status(sent):
    return sent[0].get("status", sent[0]["type"])


class MiddlewareTests(unittest.TestCase):
    def test_denies_without_credentials(self):
        self.assertEqual(status(call("/api/config/keys")), 401)
        self.assertEqual(status(call("/")), 401)

    def test_denies_wrong_credentials(self):
        self.assertEqual(status(call("/api/x", headers={"X-Studio-Token": "wrong"})), 401)
        self.assertEqual(status(call("/api/x", headers={"Cookie": "studio_token=nope"})), 401)
        self.assertEqual(status(call("/api/x", headers={"Authorization": "Bearer nope"})), 401)

    def test_accepts_header_bearer_cookie(self):
        self.assertEqual(status(call("/api/x", headers={"X-Studio-Token": TOKEN})), 200)
        self.assertEqual(status(call("/api/x", headers={"Authorization": f"Bearer {TOKEN}"})), 200)
        self.assertEqual(status(call("/api/x", headers={"Cookie": f"a=b; studio_token={TOKEN}"})), 200)

    def test_health_is_open_only_for_get(self):
        self.assertEqual(status(call("/api/health")), 200)
        self.assertEqual(status(call("/api/health", method="POST")), 401)
        self.assertEqual(status(call("/api/health/../config")), 401)

    def test_query_token_sets_cookie_and_strips_token(self):
        sent = call("/", query=f"token={TOKEN}&lang=en".encode())
        self.assertEqual(status(sent), 303)
        headers = dict(sent[0]["headers"])
        self.assertEqual(headers[b"location"], b"/?lang=en")
        cookie = headers[b"set-cookie"].decode()
        self.assertIn(f"studio_token={TOKEN}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)

    def test_no_open_redirect(self):
        sent = call("//evil.example/x", query=f"token={TOKEN}".encode())
        self.assertEqual(dict(sent[0]["headers"])[b"location"], b"/evil.example/x")

    def test_query_token_ignored_for_post(self):
        self.assertEqual(status(call("/api/x", method="POST", query=f"token={TOKEN}".encode())), 401)

    def test_websocket_gate(self):
        self.assertEqual(call("/ws", scope_type="websocket")[0]["type"], "websocket.close")
        ok = call("/ws", scope_type="websocket", headers={"X-Studio-Token": TOKEN})
        self.assertEqual(ok[0]["type"], "websocket.accept")

    def test_short_token_rejected(self):
        with self.assertRaises(ValueError):
            auth.AccessTokenMiddleware(inner_app, "short")


class TokenStoreTests(unittest.TestCase):
    def test_persists_and_has_entropy(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = auth.load_or_create_token(Path(tmp))
            self.assertGreaterEqual(len(first), auth.MIN_TOKEN_LEN)
            self.assertEqual(first, auth.load_or_create_token(Path(tmp)))

    def test_replaces_weak_token_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "access_token").write_text("weak")
            self.assertGreaterEqual(len(auth.load_or_create_token(Path(tmp))), auth.MIN_TOKEN_LEN)


if __name__ == "__main__":
    unittest.main()
