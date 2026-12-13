"""FastAPI adapter for StudioService. Deliberately no `from __future__ import annotations`:
FastAPI resolves parameter annotations from this module's globals."""
import functools
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from . import paths
from .api import StudioService
from .errors import StudioError
from .references import MAX_BYTES

SECURE = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
UI_FILES = {
    "index.html": "text/html; charset=utf-8",
    "studio.css": "text/css; charset=utf-8",
    "studio.js": "application/javascript; charset=utf-8",
    "favicon.svg": "image/svg+xml",
}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
       "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def _json(payload, status=200):
    return JSONResponse(payload, status_code=status, headers={**SECURE, "Cache-Control": "no-store"})


async def _read_body(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise StudioError(413, "too_large", "The upload is too large.")
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise StudioError(413, "too_large", "The upload is too large.")
        chunks.append(chunk)
    return b"".join(chunks)


async def _json_body(request: Request) -> dict:
    import json
    raw = await _read_body(request, 256 * 1024)
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise StudioError(400, "bad_json", "The request body is not valid JSON.")
    if not isinstance(data, dict):
        raise StudioError(422, "bad_body", "The request body must be a JSON object.")
    return data


def build_routers(svc: StudioService, ui_dir: Path):
    api = APIRouter()
    ui = APIRouter()

    def guarded(fn):
        @functools.wraps(fn)
        async def wrapper(request: Request, *args, **kwargs):
            try:
                svc.check_client(request.method, request.headers)
                return await fn(request, *args, **kwargs)
            except StudioError as exc:
                return _json(exc.as_dict(), exc.status)
        return wrapper

    @api.get("/capabilities")
    @guarded
    async def capabilities(request: Request):
        return _json(svc.capabilities())

    @api.get("/references")
    @guarded
    async def list_references(request: Request, kind: str = ""):
        return _json(svc.list_refs(kind or None))

    @api.post("/references/{kind}")
    @guarded
    async def upload(request: Request, kind: str):
        body = await _read_body(request, MAX_BYTES + 1)
        return _json(svc.upload(kind, body, unquote(request.headers.get("x-filename", ""))[:200]), 201)

    @api.get("/references/{ref_id}")
    @guarded
    async def get_reference(request: Request, ref_id: str):
        data, mime = svc.read_ref(ref_id)
        return Response(data, media_type=mime, headers={**SECURE, "Cache-Control": "private, max-age=3600"})

    @api.delete("/references/{ref_id}")
    @guarded
    async def delete_reference(request: Request, ref_id: str):
        svc.delete_ref(ref_id)
        return _json({"deleted": ref_id})

    @api.get("/characters")
    @guarded
    async def list_characters(request: Request):
        return _json(svc.characters())

    @api.post("/characters")
    @guarded
    async def create_character(request: Request):
        return _json(svc.book.create(await _json_body(request)), 201)

    @api.post("/characters/preview")
    @guarded
    async def preview_lock(request: Request):
        return _json(svc.preview_lock(await _json_body(request)))

    @api.put("/characters/{char_id}")
    @guarded
    async def update_character(request: Request, char_id: str):
        return _json(svc.book.update(char_id, await _json_body(request)))

    @api.delete("/characters/{char_id}")
    @guarded
    async def delete_character(request: Request, char_id: str):
        svc.book.delete(char_id)
        return _json({"deleted": char_id})

    @api.get("/project")
    @guarded
    async def get_project(request: Request):
        return _json(svc.get_project())

    @api.put("/project")
    @guarded
    async def put_project(request: Request):
        return _json(svc.put_project(await _json_body(request)))

    @api.post("/compose")
    @guarded
    async def compose(request: Request):
        raw = await _json_body(request)
        return _json(svc.compose(raw if raw else None))

    @ui.get("/studio")
    async def studio_redirect():
        return RedirectResponse("/studio/")

    @ui.get("/studio/")
    async def studio_index():
        return _ui_file(ui_dir, "index.html")

    @ui.get("/studio/{name}")
    async def studio_asset(name: str):
        return _ui_file(ui_dir, name)

    return api, ui


def _ui_file(ui_dir: Path, name: str) -> Response:
    if name not in UI_FILES:  # fixed allow-list: no path handling at all
        return Response("Not found", status_code=404, media_type="text/plain")
    path = ui_dir / name
    if not path.is_file():
        return Response("Studio UI files are missing from this build.", status_code=500, media_type="text/plain")
    headers = {**SECURE, "Cache-Control": "no-cache"}
    if name == "index.html":
        headers["Content-Security-Policy"] = CSP
    return Response(path.read_bytes(), media_type=UI_FILES[name], headers=headers)


def mount(app, data_dir: Path, ui_dir: Path = None) -> StudioService:
    """Attach /api/studio/* and /studio/ to the upstream app, ahead of any catch-all routes."""
    svc = StudioService(data_dir)
    api, ui = build_routers(svc, ui_dir or paths.resource_path("studio/ui"))
    before = len(app.router.routes)
    app.include_router(api, prefix="/api/studio")
    app.include_router(ui)
    added = app.router.routes[before:]
    del app.router.routes[before:]
    app.router.routes[0:0] = added
    return svc
