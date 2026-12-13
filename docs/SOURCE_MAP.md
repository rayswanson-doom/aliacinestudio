# Source map

Upstream = `lcy362/agnes-video-generator` (MIT), vendored unmodified at the commit in `upstream.lock`.

## What has and has not been read

My tools can only open pages that a search returned or that you linked, and GitHub file/folder pages
beyond the five below were refused. So most upstream source is **unread**; CI reads it for me.

| Upstream item | Status | What I know | How AliaCineStudio handles it |
|---|---|---|---|
| `server.py` | **Read** | FastAPI shell: lifespan, optional CORS, `/static`, 12 routers, startup FFmpeg check, uvicorn on `HOST`/`PORT`, two-stage Ctrl+C | `from server import app, shutdown_event`; launcher replaces the `__main__` block |
| `requirements.txt` | **Read** | FastAPI, uvicorn, moviepy 2.x, edge_tts, srt, Pillow, `imageio-ffmpeg` (declared as the static FFmpeg), Arabic shaping packages, python-dotenv | Installed as-is; spec collects their data files |
| `.env.example` | **Read** | `AGNES_API_KEY[_N]`, `HOST`, `PORT`, rate limits, `AGNES_CORS_ORIGINS`, `AGNES_SUBTITLE_ASS`, log options | `backend/.env.template` (no key, no `HOST`) |
| Release notes, Discussion #7, README tree via forks | **Read** (summaries) | Tree: `core/{config,task_manager,screenwriter}.py`, `core/api/*`, `core/audio/`, `core/compositor/{concatenator,processor}.py`, `core/pipelines/*_video.py`, `models/task.py`, `utils/{image,video}.py`, built-in CJK fonts; data in `.working_dir`/`.agnes_config`; `GET /api/health`; moviepy+ffmpeg do the compositing; Python 3.10+ | Drives the module list, data-dir handling and the health check |
| `bin/cli.js` | **Not read** | Only that it wraps `npx free-short-video` (venv + dependency install, auto-installs ffmpeg) | Replaced by `launcher.py`; its flags were not ported |
| `core/compositor/ffmpeg_tool.py` | **Not read** | Only from `server.py` and log text: PATH first, then `imageio-ffmpeg` | Launcher pins `IMAGEIO_FFMPEG_EXE`; smoke test checks the "ffmpeg resolved" log line |
| `core/*`, `web/routes/*`, `utils/*`, `static/`, `getting-started.md` | **Not read** | n/a | Bundled whole by file-walk; checked at runtime by `--check` (imports every module) and statically by the CI audit |

## What public documentation says about the features this build extends

From upstream's README, FAQ, release notes and discussions (not from source code):

- The Web UI offers **22 languages including English**. Since v7.0.1 all backend user-facing strings live in one bilingual (zh/en) message catalog with CI-enforced parity, and progress and error messages follow a per-request / per-task UI language. So non-English text in upstream is locale data by design, and English is a setting, not a translation job.
- **Six task types**: Simple, Creative (story -> script -> character reference -> scenes -> narration -> subtitles -> stitch), Manuscript, Digital Anchor, Poetry, Simple Image. The multi-shot ones are what this project calls Multi-Mirror.
- Already present upstream: one character reference image, custom start and end frames, i2i end-frame chaining across scenes, first/last frames and up to 5 reference images per clip on Flash (8 on 2.5), stories of 1-30 shots, checkpoint resume.
- Not present upstream (so added here): several named characters with locked traits, per-shot character injection, opening-frame / per-shot starting-frame management, last-frame chaining controls.

## How each unknown is covered without reading the code

| Unknown | Safety net | Who finds out |
|---|---|---|
| Does upstream call `ffprobe`? | `studio/ffprobe_shim.py` answers `subprocess.run([... "ffprobe" ...])` from `ffmpeg -i`; unsupported options fail loudly | Audit report says "ffprobe executed by upstream code: yes/not found" |
| Where does upstream write data? | `chdir` into the data dir, plus `studio/pathfix.py` rewrites module-level absolute paths under the bundle that start with `.working_dir`/`.agnes_config` | `--check` and `smoke_test.ps1` fail if those folders appear inside the bundle or the one-file temp dir |
| Missing hidden imports/assets | Spec collects ~45 packages with data files, bundles `static/`, `resource/` and non-Python files in `core web utils models` | `--check` imports every upstream module inside the frozen exe; a missing package fails the build |
| Which header/key selects the UI language | `ForceUiLangMiddleware` sets upstream's per-request UI-language header to `en` (`ALIACINE_FORCE_UI_LANG`); header name taken from release notes, unverified | Localization report lists where the header, storage keys and `navigator.language` appear in the real source |
| Upstream request format for shots | Compose payloads are provider-neutral; no adapter is written yet | `upstream-api.openapi.json` from CI is the input for the adapter (see `MULTI_MIRROR.md`) |
| Unsafe subprocess/path code | None possible without editing upstream | `scripts/audit_upstream.py` report in every run (set **strict_audit** to fail on `shell=True`/`os.system`) |

## Companion: `lcy362/free-short-video-studio`

Not ported: a Next.js 14 + TypeScript + Tailwind app that stitches video in the browser with ffmpeg.wasm
loaded from a CDN; its README says it is still under construction. It has no Python or UI reusable for the
vendored backend, and the CDN dependency conflicts with an offline-capable build.
