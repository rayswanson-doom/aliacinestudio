# Checklist

## Verified in the sandbox (Linux, no network, no browser)
- [x] 121 unit tests pass (8 more need FastAPI and run in CI): bind policy, data-dir rules, access-code middleware, FFmpeg checks, lock/pin logic, Android patch functions, audit and localization scanners, ffprobe shim vs a real ffprobe, path redirect, module discovery
- [x] **English-only sweep of this project**: a regex scan (`[^\x00-\x7F]`) over every file (code, UI, Android, docs) finds no non-ASCII character, enforced by `tests/test_english_localization.py`
- [x] **Reference store** on real PNG/JPEG/WebP files (lossy, lossless, alpha, progressive): dimensions match Pillow; GIF, SVG, truncated and garbage input rejected; size/dimension/count limits; hostile names and ids cannot leave the store
- [x] **Characters and shots**: CRUD and validation, deterministic Character Visual Lock text, name detection, opening/scene/chain starting-frame rules, reference selection and cap, provider capability switches, aspect warnings
- [x] **Last-frame extraction** from a real clip with real ffmpeg returns a PNG of the right size
- [x] **UI integrity**: every element id used by the script exists, no inline script/style, no `innerHTML`, no external URL, JS syntax checked with Node, and the browser's starting-frame rule matches the server's on the same projects
- [x] `launcher.py --check` end to end against a stub upstream and the real ffmpeg

## Your four requests: what is done
| Request | Status |
|---|---|
| 1. English sweep | **Our files: done and tested.** Upstream's `static/`, `web/`, `core/` are not in this sandbox and are not mine to mass-translate: upstream ships 22 interface languages on purpose, so its catalogs must keep non-English text. Done instead: backend language forced to English (`ALIACINE_FORCE_UI_LANG`, header name unverified), plus a CI scan that applies your regex to upstream and lists catalogs vs hard-coded text and how the UI language is chosen. Make the UI itself default to English after reading that report |
| 2. Studio UI/UX | **Built as a new workspace at `/studio/`** (storyboard film strip, starting frames, characters, pipeline, shortcuts, collapsible inspector, sticky mobile action bar), plus a restyled Android connect screen. **Not done: restyling upstream's own generator page**, whose source I cannot see. **No browser here, so the layout has not been looked at on screen** |
| 3. Multi-Mirror starting frames + characters | **Data layer, API, UI and tests done.** **Not done: submitting shots to upstream's pipeline** (needs its real API; the next CI run dumps it). Interim: copy final prompts into the generator |
| 4. Packaging | Spec bundles the Studio UI and fails the build if a file is missing; smoke test now checks `/studio/`, its CSP, the API and a real upload stored under the data dir; Android needs no new assets (the connect screen is one self-contained file) |

## Not verified (no Windows, Android SDK, JDK, PowerShell, FastAPI, browser or network here)
- [ ] PyInstaller build, exe size, `smoke_test.ps1`
- [ ] The 8 FastAPI route tests (they run in the CI analyze job)
- [ ] Gradle `assembleDebug` and compilation of the four Java classes
- [ ] Studio on screen: desktop layout, phone layout, drag and drop, file picker in the Android WebView
- [ ] Whether `X-Agnes-UI-Lang` is the right header and `en` the right value
- [ ] A real video generation, and downloads on a real phone (http, https, blob)
- [ ] Upstream code review: only the CI audit heuristics exist

## After the first CI run
- [ ] Download **upstream-reports**: read `audit-report.md` and `localization-report.md`, send me `upstream-api.openapi.json`
- [ ] If a job is red, send me the `windows-diagnostics` / `android-diagnostics` artifact
- [ ] Run once with **commit_pin** to freeze the upstream commit; pin Actions to SHAs; consider code signing
