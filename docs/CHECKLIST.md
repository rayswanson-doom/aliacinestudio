# Checklist

## Verified in the sandbox (Linux, no network)
- [x] 56 unit tests pass: bind policy, data-dir rules, access-code middleware, FFmpeg verification, lock/pin logic, Android patch functions, native-source consistency, audit heuristics, module discovery, path redirect
- [x] `ffprobe` shim output equals real `ffprobe` (FFmpeg 6.1.1) for JSON streams/format, CSV and default entry queries, durations, missing files
- [x] `launcher.py --check` end to end against a stub upstream and the real `ffmpeg`: imports every module, activates the shim and self-tests it, redirects `__file__`-based data paths, reports a missing dependency
- [x] Audit script flags `shell=True`, `os.system`, string commands, `eval`, unvalidated route params and skips `tests/`
- [x] Workflow YAML, JSON configs and all Python parse

## The four first-run risks: what was done
| Risk | Status |
|---|---|
| Data directory | **Mitigated, not verified against real upstream.** `chdir` + path-constant rewrite + `--check`/smoke-test leak detection (also scans the one-file temp dir) |
| `ffprobe` | **Mitigated.** Shim written and verified against real ffprobe. Whether upstream calls ffprobe at all is unknown until the first audit report; moviepy itself uses `ffmpeg -i` |
| PyInstaller hidden imports/assets | **Broadened, not verified.** ~45 packages collected, `static/` `resource/` and package data bundled, `--check` imports every upstream module in the frozen exe. Default is now `--onefile` |
| Android `blob:` + cleartext downloads | **Implemented, not compiled or run.** DownloadManager removed; MediaStore streaming for http(s) and a chunked bridge for `blob:`. First real test is Gradle in CI, then a phone |

## Not verified (no Windows, Android SDK, JDK, PowerShell, or network here)
- [ ] `pin_upstream.py` / `fetch_upstream.py` against GitHub (CI does this)
- [ ] PyInstaller build, exe size, `smoke_test.ps1`
- [ ] Gradle `assembleDebug` and compilation of the four Java classes
- [ ] A real video generation with your API key; downloads on a real phone (http, https, blob)
- [ ] Upstream code review: only the CI audit heuristics exist so far

## After the first CI run
- [ ] Read the `upstream-audit` artifact; send me any FAIL/WARN items to patch
- [ ] If a job is red, send me the `windows-diagnostics` / `android-diagnostics` artifact
- [ ] Run the workflow once with **commit_pin** to freeze the upstream commit
- [ ] Pin Actions to commit SHAs; consider code signing
