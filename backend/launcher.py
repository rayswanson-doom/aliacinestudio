"""AliaCineStudio launcher: starts the vendored upstream app with safe defaults.

    python launcher.py [--lan] [--host IP] [--port N] [--no-browser] [--check]

  --lan   reachable from other devices (phone), protected by an access code
  --check import the app and verify FFmpeg, then exit (used by the build smoke test)
"""
from __future__ import annotations

import argparse
import asyncio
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
        file_handler.addFilter(logging.Filter("aliacine"))  # upstream logs its own records to this file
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
    """Work from the per-user data dir and point upstream's settings and output folders into it."""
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
    # Upstream keeps its settings (incl. the API key) and videos in folders next to its own code. In the
    # one-file exe that is a temporary folder Windows deletes on exit, so everything would be lost.
    # Upstream's own override variables (read in core/config.py) point them at the data dir instead.
    # A value you set yourself, in the environment or in .env, wins.
    for name, folder in (("AGNES_CONFIG_DIR", ".agnes_config"), ("AGNES_WORKING_DIR", ".working_dir")):
        if not os.environ.get(name, "").strip():
            os.environ[name] = str(data_dir / folder)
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


def _route_paths(app) -> set:
    """Best-effort list of plain route paths, used only for an informational note.

    Newer FastAPI keeps included routers as opaque entries (path=None), so this can never prove a route
    is missing. Use _asgi_get() to verify behaviour.
    """
    router = getattr(app, "router", app)
    return {p for p in (getattr(r, "path", None) for r in (getattr(router, "routes", None) or [])) if isinstance(p, str)}


def _describe_raw_routes(app) -> list:
    router = getattr(app, "router", None)
    raw = getattr(router, "routes", None) if router is not None else getattr(app, "routes", None)
    return [f"[{i}] {type(r).__name__} path={getattr(r, 'path', None)!r}" for i, r in enumerate(raw or [])][:12]


def _asgi_get(app, path: str, timeout: float = 15.0):
    """Send one in-process GET through the app's whole ASGI stack. Returns (status, headers, body).

    This checks what the server actually answers, whatever FastAPI/Starlette version builds the
    routes. It needs no network and no extra packages.
    """
    async def run():
        sent = []
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
            "path": path, "raw_path": path.encode("ascii"), "query_string": b"", "root_path": "",
            "headers": [(b"host", b"127.0.0.1"), (b"accept", b"*/*")],
            "client": ("127.0.0.1", 0), "server": ("127.0.0.1", 8765),
        }
        delivered = False

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        await asyncio.wait_for(app(scope, receive, send), timeout)
        start = next((m for m in sent if m["type"] == "http.response.start"), None)
        if start is None:
            raise RuntimeError("the app sent no response")
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start.get("headers", [])}
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return start["status"], headers, body

    return asyncio.run(run())


def _mount_studio(app, data_dir: Path) -> None:
    from studio import routes as studio_routes

    studio_routes.mount(app, data_dir)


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


def _check_studio(app, studio_error) -> list:
    """Ask the app for the Studio page and API, exactly as a browser would. Returns problems."""
    problems = []
    if studio_error:
        return [f"studio: {studio_error}"]
    for path in ("/studio/", "/api/studio/capabilities"):
        try:
            status, headers, body = _asgi_get(app, path)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"studio request {path} failed: {type(exc).__name__}: {exc}")
            continue
        if status != 200 or b"AliaCineStudio" not in body:
            problems.append(f"{path} answered {status} and was not the Studio")
        elif path == "/studio/" and "content-security-policy" not in headers:
            problems.append("/studio/ is missing its Content-Security-Policy header")
    ui_dir = paths.resource_path("studio/ui")
    problems += [f"studio UI file missing: {n}" for n in
                 ("index.html", "studio.css", "studio.js", "favicon.svg") if not (ui_dir / n).is_file()]
    return problems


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
            _mount_studio(app, data_dir)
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
        problems, notes = [], []
        if not ff.ok:
            problems.append(f"ffmpeg: {ff.detail}")
        route_paths = _route_paths(app)
        if not ({"/api/health", "/health", "/openapi.json"} & route_paths):
            notes.append("INFO upstream health route not visible in the route list (newer FastAPI hides included routers)")
        if studio_on:
            problems += _check_studio(app, studio_error)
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
            print(f"DEBUG app={type(app).__name__} routes={_describe_raw_routes(app)}", flush=True)
            print("CHECK FAILED: " + "; ".join(problems), flush=True)
            return 1
        print(
            f"CHECK OK ({imported}/{len(names)} modules imported, "
            f"{len(redirected)} path constants redirected, ffprobe {shim_status.split(' (')[0]}, "
            f"studio {'verified' if studio_on else 'off'}, ui language {forced_lang or 'unchanged'})",
            flush=True,
        )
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

    def handle_exit(sig, frame):
        # Mirrors upstream's two-stage Ctrl+C shutdown behavior.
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