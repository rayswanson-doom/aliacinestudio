"""HTTP-level tests. They need FastAPI + httpx (installed in the CI analyze job) and skip otherwise."""
import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
from tests import _images as img

try:
    from fastapi import FastAPI, Request
    from fastapi.responses import PlainTextResponse
    from fastapi.testclient import TestClient
    from studio import auth, lang, routes
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False

H = {"X-AliaCine-Client": "studio"}
TOKEN = "k" * 43


@unittest.skipUnless(HAVE, "needs fastapi and httpx")
class StudioRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app = FastAPI()

        @app.get("/{path:path}")                     # an upstream-style catch-all registered BEFORE the mount
        async def catch_all(path: str, request: Request):
            return PlainTextResponse("upstream:" + path + ":" + request.headers.get("x-agnes-ui-lang", "-"))

        routes.mount(app, Path(self.tmp.name))
        app.add_middleware(lang.ForceUiLangMiddleware, lang="en")
        self.app = app
        self.client = TestClient(app)

    def tearDown(self):
        self.tmp.cleanup()

    def upload(self, kind="start_frame", data=None, headers=H):
        return self.client.post(f"/api/studio/references/{kind}", content=data or img.png(320, 180),
                                headers={**headers, "Content-Type": "application/octet-stream", "X-Filename": "My%20Frame.png"})

    def test_studio_wins_over_catch_all_and_serves_the_ui(self):
        page = self.client.get("/studio/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("AliaCineStudio", page.text)
        self.assertIn("default-src 'none'", page.headers["content-security-policy"])
        self.assertEqual(page.headers["x-content-type-options"], "nosniff")
        for name, kind in (("studio.css", "text/css"), ("studio.js", "javascript"), ("favicon.svg", "image/svg+xml")):
            r = self.client.get(f"/studio/{name}")
            self.assertEqual(r.status_code, 200, name)
            self.assertIn(kind, r.headers["content-type"])
        self.assertEqual(self.client.get("/studio/secret.txt").status_code, 404)
        escaped = self.client.get("/studio/..%2Fstudio.js")      # no route matches; it must never serve a file
        self.assertNotIn("AliaCine", escaped.text)
        self.assertEqual(self.client.get("/studio", follow_redirects=False).status_code, 307)
        self.assertTrue(self.client.get("/other").text.startswith("upstream:other"))      # upstream untouched

    def test_language_override_reaches_upstream_handlers(self):
        r = self.client.get("/anything", headers={"X-Agnes-UI-Lang": "zh"})
        self.assertTrue(r.text.endswith(":en"), r.text)

    def test_capabilities(self):
        body = self.client.get("/api/studio/capabilities").json()
        self.assertEqual(body["brand"], "AliaCineStudio")
        self.assertEqual(body["limits"]["max_shots"], 30)

    def test_upload_list_fetch_delete(self):
        r = self.upload()
        self.assertEqual(r.status_code, 201, r.text)
        ref = r.json()
        self.assertEqual((ref["width"], ref["height"], ref["aspect"], ref["name"]), (320, 180, "16:9", "My Frame.png"))
        listed = self.client.get("/api/studio/references?kind=start_frame").json()["references"]
        self.assertEqual([x["id"] for x in listed], [ref["id"]])
        got = self.client.get(ref["url"])
        self.assertEqual((got.status_code, got.headers["content-type"]), (200, "image/png"))
        self.assertEqual(got.headers["x-content-type-options"], "nosniff")
        self.assertEqual(self.client.delete(ref["url"], headers=H).status_code, 200)
        self.assertEqual(self.client.get(ref["url"]).status_code, 404)

    def test_upload_rejections(self):
        self.assertEqual(self.upload(data=b"<svg/>").status_code, 415)
        self.assertEqual(self.upload(data=b"x" * (10 * 1024 * 1024 + 5)).status_code, 413)
        self.assertEqual(self.upload(kind="avatar").status_code, 400)
        self.assertEqual(self.upload(headers={}).status_code, 403)
        self.assertEqual(self.upload(headers={**H, "Origin": "https://evil.example"}).status_code, 403)
        probe = self.client.get("/api/studio/references/..%2F..%2Fetc%2Fpasswd")
        self.assertNotIn("image/", probe.headers.get("content-type", ""))
        self.assertNotIn("root:", probe.text)

    def test_error_shape(self):
        err = self.upload(data=b"nope").json()["error"]
        self.assertEqual(err["code"], "unsupported_image")

    def test_character_project_compose_flow(self):
        char_img = self.upload("character", img.png(128, 128, (9, 9, 9))).json()
        frame = self.upload().json()
        c = self.client.post("/api/studio/characters", headers=H, json={
            "name": "Mara", "role": "lead", "traits": "silver hair", "images": [{"ref_id": char_img["id"], "view": "face"}]})
        self.assertEqual(c.status_code, 201, c.text)
        preview = self.client.post("/api/studio/characters/preview", headers=H, json={"name": "Mara", "traits": "silver hair"})
        self.assertIn("[CHARACTER LOCK - Mara]", preview.json()["block"])
        proj = self.client.put("/api/studio/project", headers=H, json={
            "title": "Demo", "aspect": "16:9", "opening_frame": frame["id"], "chain_last_frame": True,
            "shots": [{"title": "", "prompt": "Mara arrives.", "start_frame": None, "characters": [], "seconds": 8},
                      {"title": "", "prompt": "She leaves.", "start_frame": None, "characters": [], "seconds": 6}]})
        self.assertEqual(proj.status_code, 200, proj.text)
        composed = self.client.post("/api/studio/compose", headers=H, json={}).json()
        self.assertEqual([s["start_frame"]["source"] for s in composed["shots"]], ["opening", "chain"])
        self.assertIn("[CHARACTER LOCK - Mara (lead)]", composed["shots"][0]["final_prompt"])
        self.assertEqual(composed["shots"][0]["reference_images"][0]["ref_id"], char_img["id"])
        self.assertEqual(self.client.delete(f"/api/studio/references/{frame['id']}", headers=H).status_code, 409)
        self.assertEqual(self.client.post("/api/studio/compose", json={}).status_code, 403)
        self.assertEqual(self.client.put("/api/studio/project", headers=H, content=b"{bad").status_code, 400)
        self.assertEqual(self.client.put("/api/studio/project", headers=H, json=[1]).status_code, 422)

    def test_access_code_gate_covers_the_studio(self):
        self.app.add_middleware(auth.AccessTokenMiddleware, token=TOKEN)
        client = TestClient(self.app)
        self.assertEqual(client.get("/api/studio/capabilities").status_code, 401)
        self.assertEqual(client.get("/studio/").status_code, 401)
        self.assertEqual(client.get("/api/studio/capabilities", headers={"X-Studio-Token": TOKEN}).status_code, 200)
        r = client.get(f"/studio/?token={TOKEN}", follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/studio/"))
        self.assertIn("studio_token=", r.headers["set-cookie"])


if __name__ == "__main__":
    unittest.main()
