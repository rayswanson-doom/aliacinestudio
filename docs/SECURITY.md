# Security review

## Mitigated in the new layer (unit-tested unless noted)

| Risk | Mitigation |
|---|---|
| Upstream binds `0.0.0.0` and its `.env.example` ships `HOST=0.0.0.0` | Launcher binds `127.0.0.1`; non-loopback `HOST` is ignored with a warning; LAN needs `--lan` |
| No authentication on the upstream API (including API-key endpoints) once reachable | In LAN mode every request needs the access code (header, bearer or cookie); only `GET /api/health` is open; constant-time compare; 256-bit code stored `0600` |
| Open redirect in the `?token=` hand-off | Redirect target forced to one leading slash, token stripped |
| Host/port/path injection from env or CLI | IP literals or `localhost` only; port range check; `ALIACINE_STUDIO_HOME` must be absolute and not a root; the `ALIACINE_STUDIO_UPSTREAM` dev override is ignored in the frozen exe |
| Command injection in our own code | Only subprocesses: `ffmpeg -version` / `ffmpeg -i <file>` as argument lists with `shell=False`; the pin/fetch scripts use argument lists and a `github.com` allowlist |
| ffprobe emulation accepting odd input | Only handles argument *lists* (never `shell=True` or strings); unsupported options return an error instead of guessing |
| Supply chain | Upstream pinned by 40-hex SHA and verified after checkout; MIT notice shipped in the exe |
| Secrets in git | `.gitignore` covers `.env`, `access_token`, keystores; template has no key |
| Studio uploads (starting frames, character images) | Type decided by file signature and header (PNG/JPEG/WebP only), 10 MB and dimension limits, stored under a content hash inside the data dir, display names sanitized, ids validated against `[a-f0-9]{16}`, deletion refused while an image is in use |
| Studio CSRF / drive-by requests to localhost | Every state-changing call needs the custom `X-AliaCine-Client` header (forces a CORS preflight) and a same-origin `Origin`; SameSite=Lax cookie in LAN mode |
| Studio XSS | The UI never uses `innerHTML`; user text goes through `textContent`. The page is served with `default-src 'none'; script-src 'self'; style-src 'self'; frame-ancestors 'none'` (no inline script or style anywhere) |
| Studio static files | Served from a fixed allow-list of four file names, no path handling |
| Character text injected into prompts | Control characters stripped, length-capped, fixed template; it is prompt text, not code, but it does steer the generator |
| Android: DownloadManager/cleartext, backup | In-app `HttpURLConnection` streaming into MediaStore; `allowBackup=false`; cleartext is an option (`--no-cleartext`) |
| Android: blob bridge abuse | File names sanitized (no separators, control chars or leading dots), media-type allow-list, 4 GiB cap, max 4 files in flight. *Reviewed by hand, not compiled or run here* |

## Not fixable from here: needs the audit report

I could not read `core/`, `web/routes/` or `utils/`, so I cannot say whether upstream uses `shell=True`, builds
FFmpeg commands from user text, or serves files from route parameters. `scripts/audit_upstream.py` scans the
real source on every CI run (`upstream-audit` artifact + run summary). It reports, as heuristics:

- **FAIL**: `shell=True`, `os.system`, `os.popen`, `create_subprocess_shell`
- **WARN**: commands passed as strings, `eval`/`exec`, route parameters reaching `open`/`FileResponse`/`os.path.join` with no validation visible in the same function
- **INFO**: dynamic arguments in FFmpeg lists, `__file__` paths, temp dirs, dynamic imports, ffprobe use

Findings do not block the build by default (the exe only packages upstream's existing behaviour). Tick
**strict_audit** to make FAIL findings fail the run. Fixing a finding means patching the vendored code or
sending a PR upstream; send me the report and I will write the patch.

## Residual risks

0. **Studio on FastAPI is unverified here.** The 8 HTTP tests need FastAPI + httpx and run only in CI. The Studio is mounted at the front of upstream's route list; if upstream registers conflicting paths the CI route tests will show it.

1. **Cleartext HTTP on the LAN** exposes the access code and API key to anyone sniffing that network. Prefer a VPN (e.g. Tailscale) or an HTTPS proxy and build with `android_cleartext` off.
2. **`allowNavigation: ["*"]`**: the app opens whatever address you type, and a page loaded that way can reach Capacitor's core bridge and `window.AliaCineAndroid` (see limits above). Only connect to servers you control.
3. **Analytics** (GA4 per upstream release notes) may be in the vendored UI. Check the Network tab if you need a private build.
4. **SmartScreen/antivirus**: unsigned one-file PyInstaller exes are flagged often. Folder builds are flagged less; code signing is the real fix.
5. **GitHub Actions are pinned to major tags**, not commit SHAs (not resolvable offline). Pin them before relying on this for releases.
6. **ffprobe shim fidelity**: verified against a real ffprobe for JSON, `-show_entries` CSV/default output and durations (FFmpeg 6.1.1 locally), not against whatever upstream actually asks for.
