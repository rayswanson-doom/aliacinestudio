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

1. **Cleartext HTTP on the LAN** exposes the access code and API key to anyone sniffing that network. Prefer a VPN (e.g. Tailscale) or an HTTPS proxy and build with `android_cleartext` off.
2. **`allowNavigation: ["*"]`**: the app opens whatever address you type, and a page loaded that way can reach Capacitor's core bridge and `window.AliacineAndroid` (see limits above). Only connect to servers you control.
3. **Analytics** (GA4 per upstream release notes) may be in the vendored UI. Check the Network tab if you need a private build.
4. **SmartScreen/antivirus**: unsigned one-file PyInstaller exes are flagged often. Folder builds are flagged less; code signing is the real fix.
5. **GitHub Actions are pinned to major tags**, not commit SHAs (not resolvable offline). Pin them before relying on this for releases.
6. **ffprobe shim fidelity**: verified against a real ffprobe for JSON, `-show_entries` CSV/default output and durations (FFmpeg 6.1.1 locally), not against whatever upstream actually asks for.
