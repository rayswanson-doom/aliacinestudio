"""AliaCineStudio launcher: starts the vendored upstream app with safe defaults.

    python launcher.py [--lan] [--host IP] [--port N] [--no-browser] [--check]

  --lan   reachable from other devices (phone), protected by an access code
  --check import the app and verify FFmpeg, then exit (used by the build smoke test)
"""
from __future__ import annotations

import argparse
import logging
import multiprocessing
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from studio import __version__, auth, modules, network, paths, pathfix
from studio import ffmpeg as studio_ffmpeg
from studio import ffprobe_shim
from studio import lang as studio_lang

log = logging.getLogger("aliacine.studio")


def _configure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(line_buffering=True, write_through=True)
            except Exception:  # noqa: BLE001
                pass


def _attach_file_logger(log_file: Path) -> None:
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        root_logger = logging.getLogger()
        resolved = str(log_file.resolve())
        for handler in root_logger.handlers:
            base_filename = getattr(handler, "baseFilename", None)
            if base_filename and os.path.abspath(base_filename) == resolved:
                return
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        root_logger.addHandler(file_handler)
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not attach file logger %s: %s", log_file, exc)


def _record_crash(data_dir: Path | None, exc: BaseException) -> None:
    formatted = traceback.format_exc()
    try:
        sys.stderr.write(formatted + "\n")
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    try:
        log.error("Unhandled launcher error (%s): %s\n%s", type(exc).__name__, exc, formatted)
    except Exception:  # noqa: BLE001
        pass
    target_dir = data_dir
    if target_dir is None:
        try:
            target_dir = paths.default_data_dir()
        except Exception:  # noqa: BLE001
            target_dir = None
    if target_dir is not None:
        try:
            crash_path = target_dir / "logs" / "crash.txt"
            crash_path.parent.mkdir(parents=True, exist_ok=True)
            crash_path.write_text(formatted, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


def parse_args(argv):
    p = argparse.ArgumentParser(prog="AliaCineStudio", description=__doc__.split("\n")[0])
    p.add_argument("--lan", action="store_true", help="allow other devices on your network (adds an access code)")
    p.add_argument("--host", help="IP to bind (loopback unless --lan)")
    p.add_argument("--port", type=int, help=f"port (default {network.DEFAULT_PORT})")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    p.add_argument("--studio", action="store_true", help="open the Studio workspace instead of the generator")
    p.add_argument("--check", action="store_true", help="verify install and exit")
    p.add_argument("--version", action="version", version=f"AliaCineStudio {__version__}")
    return p.parse_args(argv)


def prepare_environment(data_dir: Path) -> None:
    """Work from the per-user data dir so upstream's relative .working_dir/.agnes_config land there."""
    paths.ensure_data_dir(data_dir)
    paths.seed_env_file(data_dir, paths.resource_path(".env.template"))
    os.chdir(data_dir)
    log_path = data_dir / "logs" / "studio.log"
    os.environ.setdefault("AGNES_LOG_FILE", str(log_path))
    try:
        from dotenv import load_dotenv

        load_dotenv(data_dir / ".env", override=False)  # real environment variables win
    except ImportError:
        log.warning("python-dotenv missing; .env file ignored")
    _attach_file_logger(Path(os.environ.get("AGNES_LOG_FILE") or log_path))


def add_upstream_to_path() -> None:
    if paths.is_frozen():
        return  # bundled into the executable
    upstream = paths.upstream_dir()
    if not (upstream / "server.py").is_file():
        raise SystemExit(f"{upstream} is missing. Run: python scripts/fetch_upstream.py")
    sys.path.insert(0, str(upstream))


def module_names():
    """Upstream's own modules: from the build-time list when frozen, by walking the tree otherwise."""
    if paths.is_frozen():
        listing = paths.resource_path("upstream_modules.txt")
        if listing.is_file():
            return [ln.strip() for ln in listing.read_text(encoding="utf-8").splitlines() if ln.strip()]
        return []
    return modules.discover_modules(paths.upstream_dir())


def bundle_leaks():
    """Data directories that ended up inside the app bundle (they would be lost or unwritable)."""
    found = []
    for root in pathfix.default_roots():
        for name in pathfix.REDIRECT_NAMES:
            if (root / name).exists():
                found.append(str(root / name))
    return found


def _collect_route_paths(routes_list, prefix: str = "") -> set[str]:
    """Collect full route paths from FastAPI/Starlette routes, including nested mounts."""
    collected: set[str] = set()
    clean_prefix = "" if prefix in ("", "/") else prefix.rstrip("/")

    for route in routes_list or []:
        raw_path = getattr(route, "path", None)
        if not isinstance(raw_path, str):
            raw_path = getattr(route, "path_format", "")
        if not isinstance(raw_path, str):
            raw_path = ""
        full_path = f"{clean_prefix}/{raw_path.lstrip('/')}" if raw_path else (clean_prefix or "/")
        if not full_path.startswith("/"):
            full_path = "/" + full_path
        collected.add(full_path)
        if full_path != "/" and full_path.endswith("/"):
            collected.add(full_path.rstrip("/"))
        elif full_path != "/":
            collected.add(full_path + "/")

        nested = getattr(route, "routes", None)
        if nested:
            collected |= _collect_route_paths(nested, prefix=full_path.rstrip("/"))

    return collected


def _collect_app_routes(app) -> set[str]:
    routes: set[str] = set()
    router = getattr(app, "router", None)
    if router is not None and getattr(router, "routes", None) is not None:
        routes |= _collect_route_paths(router.routes)
    app_routes = getattr(app, "routes", None)
    if app_routes:
        routes |= _collect_route_paths(app_routes)
    return routes


def _has_any_route(routes: set[str], candidates: tuple[str, ...]) -> bool:
    for cand in candidates:
        norm = cand if cand == "/" else cand.rstrip("/")
        if cand in routes or norm in routes or (norm + "/") in routes:
            return True
    return False


def wait_for_health(port: int, timeout: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for path in ("/api/health", "/openapi.json"):
            url = f"http://127.0.0.1:{port}{path}"
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:  # fixed loopback URL
                    if resp.status == 200:
                        return True
            except (urllib.error.URLError, OSError):
                pass
        time.sleep(0.5)
    return False


def open_browser_when_ready(url: str, port: int) -> None:
    if wait_for_health(port):
        webbrowser.open(url)


def print_banner(policy: network.BindPolicy, token: str | None, studio: bool = False, studio_on: bool = True) -> str:
    local = f"http://127.0.0.1:{policy.port}/"
    print(f"\n  AliaCineStudio {__version__}\n  Generator: {local}", flush=True)
    if studio_on:
        print(f"  Studio:    {local}studio/", flush=True)
    if policy.lan:
        ip = network.primary_lan_ip()
        if ip:
            print(f"  Phone:     http://{ip}:{policy.port}/   (access code below)", flush=True)
        print(f"  Access code: {token}", flush=True)
        print("  Anyone with this code can use your API key. Only enable --lan on networks you trust.", flush=True)
    print(f"  Data:      {Path.cwd()}\n", flush=True)
    path = "studio/" if (studio and studio_on) else ""
    return local + path + (f"?token={token}" if token else "")


def _run_main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    data_dir = paths.default_data_dir()
    prepare_environment(data_dir)

    policy = network.resolve_bind(os.environ, lan_flag=args.lan, host_arg=args.host, port_arg=args.port)
    for warning in policy.warnings:
        log.warning(warning)
    os.environ["HOST"], os.environ["PORT"] = policy.host, str(policy.port)  # keep upstream settings consistent

    ff = studio_ffmpeg.configure_ffmpeg()
    log.info("FFmpeg: %s", f"{ff.path} ({ff.detail})" if ff.ok else f"NOT usable - {ff.detail}")

    shim_status = ffprobe_shim.install(data_dir / "bin", ff.path if ff.ok else None)
    log.info("ffprobe: %s", shim_status)

    add_upstream_to_path()
    try:
        from server import app, shutdown_event  # upstream FastAPI app
    except Exception as exc:  # report import-graph problems clearly (e.g. missing bundled module)
        log.exception("Could not import the upstream app")
        print(f"CHECK FAILED: upstream import error: {exc}", flush=True)
        return 1

    # Import every upstream module now, so lazily-imported ones are covered by the path rewrite
    # and missing bundled dependencies surface at start-up rather than mid-render.
    names = module_names()
    imported, missing, other = modules.import_all(names)
    for item in missing:
        log.error("Upstream module needs a package that is not installed/bundled: %s", item)
    for item in other:
        log.warning("Upstream module import problem: %s", item)

    redirected = pathfix.rewrite_constants(data_dir)
    if redirected:
        log.info("Redirected %d upstream path constant(s) into %s", len(redirected), data_dir)

    studio_on = os.environ.get("ALIACINE_STUDIO_UI", "on").strip().lower() not in ("off", "0", "false", "no")
    studio_error = None
    if studio_on:
        try:
            from studio import routes as studio_routes

            studio_routes.mount(app, data_dir)
        except Exception as exc:  # noqa: BLE001 - reported below; the generator keeps working
            studio_error = f"{type(exc).__name__}: {exc}"
            log.error("Studio workspace could not be mounted: %s", studio_error)

    try:
        forced_lang = studio_lang.lang_from_env(os.environ)
    except ValueError as exc:
        raise SystemExit(str(exc))
    if forced_lang:
        if hasattr(app, "add_middleware"):
            app.add_middleware(studio_lang.ForceUiLangMiddleware, lang=forced_lang)
        log.info("Interface language forced to %r for backend messages (set ALIACINE_FORCE_UI_LANG=off to disable)", forced_lang)

    if args.check:
        routes = _collect_app_routes(app)
        problems, notes = [], []
        if not ff.ok:
            problems.append(f"ffmpeg: {ff.detail}")
        if not _has_any_route(routes, ("/api/health", "/health", "/openapi.json")):
            notes.append("INFO upstream health/openapi route not found")
        if studio_on:
            if studio_error:
                problems.append(f"studio: {studio_error}")
            for needed in ("/api/studio/capabilities", "/studio/"):
                if not _has_any_route(routes, (needed,)):
                    problems.append(f"studio route missing: {needed}")
            ui_dir = paths.resource_path("studio/ui")
            problems += [f"studio UI file missing: {n}" for n in
                         ("index.html", "studio.css", "studio.js", "favicon.svg") if not (ui_dir / n).is_file()]
        problems += [f"missing module: {m}" for m in missing]
        notes += [f"WARN import {o}" for o in other]
        if names and imported == 0:
            problems.append("no upstream modules could be imported")
        if ff.ok and shim_status.startswith("active"):
            shim_ok, shim_detail = ffprobe_shim.selftest(ff.path)
            if not shim_ok:
                notes.append(f"WARN ffprobe shim self-test failed: {shim_detail}")
        leaks = bundle_leaks()
        if leaks:
            problems.append("data directories inside the app bundle: " + ", ".join(leaks))
        for note in notes:
            print(note, flush=True)
        if problems:
            print("CHECK FAILED: " + "; ".join(problems), flush=True)
            return 1
        print(f"CHECK OK ({len(routes)} routes, {imported}/{len(names)} modules imported, "
              f"{len(redirected)} path constants redirected, ffprobe {shim_status.split(' (')[0]}, "
              f"studio {'on' if studio_on else 'off'}, ui language {forced_lang or 'unchanged'})", flush=True)
        return 0

    token = None
    if policy.lan or network.env_flag(os.environ, "ALIACINE_STUDIO_REQUIRE_TOKEN"):
        token = auth.load_or_create_token(data_dir)
        if hasattr(app, "add_middleware"):
            app.add_middleware(auth.AccessTokenMiddleware, token=token)

    open_url = print_banner(policy, token, args.studio, studio_on and not studio_error)
    if not args.no_browser:
        threading.Thread(target=open_browser_when_ready, args=(open_url, policy.port), daemon=True).start()

    import uvicorn

    log.info("Starting server on http://%s:%s", policy.host, policy.port)
    server = uvicorn.Server(uvicorn.Config(app, host=policy.host, port=policy.port, log_level="info"))
    original_handle_exit = server.handle_exit

    def handle_exit(sig, frame):  # mirrors upstream's two-stage Ctrl+C shutdown
        if shutdown_event.is_set():
            log.warning("Force exiting...")
            os._exit(1)
        log.info("Shutting down gracefully (Ctrl+C again to force)...")
        shutdown_event.set()
        original_handle_exit(sig, frame)

    server.handle_exit = handle_exit
    server.run()
    return 0


def main(argv=None) -> int:
    multiprocessing.freeze_support()
    _configure_streams()
    data_dir: Path | None = None
    try:
        try:
            data_dir = paths.default_data_dir()
        except Exception:  # noqa: BLE001
            data_dir = None
        return _run_main(argv)
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001
        _record_crash(data_dir, exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
```[cite: 17, 18, 19]

---

### 2. `backend/studio/routes.py`

```python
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
```[cite: 17]

Commit `backend/launcher.py` (and `backend/studio/routes.py` if needed) and re-run the workflow—if `studio route missing` still happens on `analyze`, paste the `analyze` step output or `server.py` so we can see how `app` is constructed in upstream.