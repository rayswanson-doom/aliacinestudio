# AliaCineStudio

A single-file Windows `.exe` and an Android `.apk` around the free, MIT-licensed
[agnes-video-generator](https://github.com/lcy362/agnes-video-generator).

This repo holds **only the new layer**. The upstream backend and web UI are fetched at a pinned
commit (`upstream.lock`) and bundled at build time, so updating means re-pinning, not re-porting.

| Part | Where | What it does |
|---|---|---|
| Launcher | `backend/launcher.py`, `backend/studio/` | Binds to `127.0.0.1` by default, `--lan` adds an access code, verifies the bundled FFmpeg, keeps data in a per-user folder |
| Windows build | `packaging/windows/` | PyInstaller spec (one self-contained exe), build script, smoke test that runs with nothing on `PATH` |
| Safety nets | `backend/studio/` | `ffprobe` emulation, data-dir redirect, import-everything check, access-code gate |
| Audit | `scripts/audit_upstream.py` | Reads the real upstream source in CI and reports shell use, command construction, path handling |
| Studio workspace | `backend/studio/ui/`, `backend/studio/*.py` | Dark film-studio UI at `/studio/`: storyboard, starting frames, characters, pipeline. Works offline |
| Android app | `mobile/` | Capacitor shell: connect screen (address + access code) that opens your backend, plus saving videos to Downloads |
| CI | `.github/workflows/build.yml` | Builds, smoke-tests and uploads both artifacts |

## Build (nothing to install locally)

All building happens in GitHub Actions: Python, PyInstaller, Node, Capacitor, JDK and Gradle run on GitHub's
machines. Follow `docs/PUSH_TO_GITHUB.md`: push, wait, download `AliaCineStudio.exe` and `AliaCineStudio-debug.apk`.
The first run pins the upstream commit by itself; tag `v*` to publish both files as a GitHub Release.

The Windows exe is built with `--onefile` by default and needs no Python, Node or system FFmpeg on the target PC.
The APK is debug-signed, which is fine for sideloading. For a Play-style release build you would sign with your own keystore.

Only if you ever want to build on your own machine, the same scripts work: `packaging/windows/build.ps1`
(add `-Folder` for a folder build) and the commands in `.github/workflows/build.yml` for Android.

## Use it

**Windows:** run `AliaCineStudio.exe`. Your browser opens the UI; paste your free
[Agnes API key](https://platform.agnes-ai.com) in settings (or put it in
`%LOCALAPPDATA%\AliaCineStudio\.env`). Videos and settings live in that same folder.

**Phone:** start the PC with `AliaCineStudio.exe --lan`, read the *Phone* address and *Access code*
from the console, install the APK (allow "install unknown apps"), enter both, tap Connect.
Both devices need the same network. Android 10+ is required.

## Studio workspace (Multi-Mirror)

Open `http://127.0.0.1:8765/studio/` (or run `AliaCineStudio.exe --studio`; on the phone use "Open studio workspace").
It adds starting frames (film opening, per shot, last-frame chaining) and a character manager with locked
traits and reference images. See `docs/MULTI_MIRROR.md` for what is built and what is still to be wired to the generator.

Keyboard: `Ctrl+Enter` compose, `N` new shot, `[` `]` previous/next, `1`-`4` switch tabs, `I` inspector, `G` generator, `?` help.

## Settings (environment variables or `%LOCALAPPDATA%\AliaCineStudio\.env`)

| Variable | Default | Meaning |
|---|---|---|
| `ALIACINE_STUDIO_HOME` | `%LOCALAPPDATA%\AliaCineStudio` | Data folder (settings, API key, outputs, references) |
| `ALIACINE_STUDIO_LAN` | off | Same as `--lan`: reachable from your phone, protected by an access code |
| `ALIACINE_STUDIO_UI` | on | `off` hides the Studio workspace |
| `ALIACINE_FORCE_UI_LANG` | `en` | Language the backend uses for messages and prompts. `off` leaves it to the page |
| `ALIACINE_MAX_REFS` | 5 | Reference images per shot (8 on the 2.5 model) |

## Update upstream

`python scripts/pin_upstream.py`, review `git diff upstream.lock`, run CI. If upstream renames
`server.py`, `core/` or `web/`, `scripts/fetch_upstream.py` fails with a clear message.

## More

`docs/SOURCE_MAP.md` (what comes from where), `docs/SECURITY.md` (review and open risks),
`docs/CHECKLIST.md` (what is verified and what still needs a real run), `docs/PUSH_TO_GITHUB.md`.
