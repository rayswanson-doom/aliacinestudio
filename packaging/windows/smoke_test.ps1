# Launch the built exe the way a user would, with NO ffmpeg/python/node on PATH, and verify it.
param(
  [Parameter(Mandatory = $true)][string]$ExePath,
  [int]$Port = 18765,
  [string]$LogDir = "smoke-logs"
)
$ErrorActionPreference = "Stop"
$ExePath = (Resolve-Path $ExePath).Path
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("aliacine-smoke-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
$failures = @()
function Fail($msg) { $script:failures += $msg; Write-Host "FAIL: $msg" -ForegroundColor Red }

$oldPath = $env:PATH
$oldHome = $env:ALIACINE_STUDIO_HOME
$oldUnbuffered = $env:PYTHONUNBUFFERED
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"   # proves nothing external is needed
$env:ALIACINE_STUDIO_HOME = $tmp
$env:PYTHONUNBUFFERED = "1"
$proc = $null
try {
  # 1. Import graph, bundled ffmpeg, ffprobe shim, every upstream module importable
  $ErrorActionPreference = "Continue"   # PS 5.1 turns native stderr lines into errors otherwise
  & $ExePath --check 2>&1 | Tee-Object -FilePath (Join-Path $tmp "check.txt") | ForEach-Object { Write-Host $_ }
  $checkExit = $LASTEXITCODE
  $ErrorActionPreference = "Stop"
  if ($checkExit -ne 0) { Fail "--check exited with $checkExit" }

  # 2. Real server start
  $out = Join-Path $tmp "out.txt"
  $err = Join-Path $tmp "err.txt"
  $proc = Start-Process -FilePath $ExePath -ArgumentList @("--no-browser", "--port", $Port) `
          -PassThru -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden
  $base = "http://127.0.0.1:$Port"
  $up = $false
  for ($i = 0; $i -lt 120 -and -not $up; $i++) {   # one-file builds unpack first: allow time
    Start-Sleep -Seconds 1
    if ($proc.HasExited) { break }
    foreach ($probe in @("/api/health", "/openapi.json")) {
      try {
        if ((Invoke-WebRequest "$base$probe" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) {
          $up = $true
          break
        }
      } catch {}
    }
  }
  if (-not $up) { Fail "server did not answer /api/health or /openapi.json" }
  else {
    foreach ($p in @("/", "/favicon.ico")) {
      try {
        $r = Invoke-WebRequest "$base$p" -UseBasicParsing -TimeoutSec 10
        if ($r.StatusCode -ne 200) { Fail "GET $p -> $($r.StatusCode)" }
      } catch {
        Fail "GET $p failed: $($_.Exception.Message)"
      }
    }
    # 2b. Studio workspace: page, API, and an upload that must land in the data dir
    try {
      $page = Invoke-WebRequest "$base/studio/" -UseBasicParsing -TimeoutSec 10
      if ($page.StatusCode -ne 200 -or $page.Content -notmatch "AliaCineStudio") {
        Fail "/studio/ did not return the AliaCineStudio page"
      }
      if ($page.Headers["Content-Security-Policy"] -notmatch "default-src 'none'") {
        Fail "/studio/ is missing its Content-Security-Policy"
      }
      foreach ($asset in @("studio.css", "studio.js", "favicon.svg")) {
        $r = Invoke-WebRequest "$base/studio/$asset" -UseBasicParsing -TimeoutSec 10
        if ($r.StatusCode -ne 200) { Fail "GET /studio/$asset -> $($r.StatusCode)" }
      }
      $caps = Invoke-RestMethod "$base/api/studio/capabilities" -TimeoutSec 10
      if ($caps.brand -ne "AliaCineStudio") { Fail "capabilities brand was '$($caps.brand)'" }
      $png = [Convert]::FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAAT0lEQVR42u3PQQkAAAgEsAtjdSP6N4JvYbACy3S9FgEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQUQBNOrnQlzo3ftqm0Jj5Sf9zEHlPApapd-rWsAHREzkweiTw==")
      $hdr = @{ "X-AliaCine-Client" = "studio"; "X-Filename" = "smoke.png" }
      $ref = Invoke-RestMethod "$base/api/studio/references/start_frame" -Method Post -Body $png -ContentType "application/octet-stream" -Headers $hdr -TimeoutSec 15
      if ($ref.width -ne 64 -or $ref.aspect -ne "1:1") {
        Fail "upload metadata wrong: $($ref | ConvertTo-Json -Compress)"
      }
      $denied = $false
      try {
        Invoke-RestMethod "$base/api/studio/references/start_frame" -Method Post -Body $png -ContentType "application/octet-stream" -TimeoutSec 15 | Out-Null
      } catch {
        $denied = $true
      }
      if (-not $denied) { Fail "upload without the X-AliaCine-Client header was accepted" }
      if (-not (Get-ChildItem (Join-Path $tmp "references\start_frame") -Filter *.png -ErrorAction SilentlyContinue)) {
        Fail "uploaded frame not stored under ALIACINE_STUDIO_HOME\references"
      }
    } catch {
      Fail "Studio checks failed: $($_.Exception.Message)"
    }
    # 3. Data must live in the per-user data dir, never inside the app bundle
    foreach ($name in @(".working_dir", ".agnes_config", "references")) {
      if (-not (Test-Path (Join-Path $tmp $name))) { Fail "$name not created under ALIACINE_STUDIO_HOME" }
    }
    $bundles = @((Split-Path $ExePath)) + @(Get-ChildItem $env:TEMP -Directory -Filter "_MEI*" -ErrorAction SilentlyContinue | ForEach-Object FullName)
    foreach ($b in $bundles) {
      $leak = Get-ChildItem $b -Recurse -Force -Directory -ErrorAction SilentlyContinue |
              Where-Object { $_.Name -in @(".working_dir", ".agnes_config") }
      if ($leak) { Fail "data directory created inside the app bundle: $($leak[0].FullName)" }
    }
  }
  # 4. Which ffmpeg did upstream resolve?
  Start-Sleep -Seconds 1
  $logSources = @($out, $err)
  $studioLog = Join-Path $tmp "logs\studio.log"
  if (Test-Path $studioLog) { $logSources += $studioLog }
  $log = ((Get-Content $logSources -Raw -ErrorAction SilentlyContinue) -join "`n")
  if ($log -notmatch "(ffmpeg resolved|FFmpeg:\s+\S+)") { Fail "upstream did not log 'ffmpeg resolved'" }
  if ($log -match "(ffmpeg NOT found|NOT usable)") { Fail "upstream could not find ffmpeg" }
}
finally {
  if ($proc -and -not $proc.HasExited) { & taskkill /PID $proc.Id /T /F | Out-Null }
  $env:PATH = $oldPath
  $env:ALIACINE_STUDIO_HOME = $oldHome
  $env:PYTHONUNBUFFERED = $oldUnbuffered
  New-Item -ItemType Directory -Force $LogDir | Out-Null
  Get-ChildItem $tmp -Filter *.txt -ErrorAction SilentlyContinue | Copy-Item -Destination $LogDir -ErrorAction SilentlyContinue
  $logsSubdir = Join-Path $tmp "logs"
  if (Test-Path $logsSubdir) { Copy-Item (Join-Path $logsSubdir "*") $LogDir -ErrorAction SilentlyContinue }
  foreach ($f in @($out, $err, (Join-Path $logsSubdir "studio.log"))) {
    if ($f -and (Test-Path $f) -and ((Get-Item $f).Length -gt 0)) {
      Write-Host "--- $(Split-Path $f -Leaf) ---"
      Get-Content $f | ForEach-Object { Write-Host $_ }
    }
  }
}
if ($failures.Count -gt 0) {
  Write-Host "`nSMOKE TEST FAILED ($($failures.Count)); logs in $LogDir"; exit 1
}
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "`nSMOKE TEST PASSED"
```[cite: 8, 11]

---

### `backend/launcher.py`

```python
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


def main(argv=None) -> int:
    multiprocessing.freeze_support()
    _configure_streams()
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
        routes = _collect_route_paths(getattr(app, "routes", []))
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


if __name__ == "__main__":
    sys.exit(main())
```[cite: 11, 12]

Commit both updated files and re-run the workflow. If the smoke test still fails, the console will now print any non-empty `out.txt`, `err.txt`, or `studio.log` output so we can see the exact error message.