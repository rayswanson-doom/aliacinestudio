# Get the .exe and .apk without installing anything

The project lives at https://github.com/rayswanson-doom/aliacinestudio and builds entirely on GitHub's
machines. You need no Node.js, Python, JDK, Android Studio or FFmpeg on your PC.

## 1. Run the build
Pushing to `main` starts it. To start it by hand: repo -> **Actions** -> *Build Windows exe and Android apk* ->
**Run workflow** -> leave the defaults -> **Run**. (If Actions shows a green "I understand my workflows"
button, click it once.)

The first run pins the upstream commit automatically. Expect 15-30 minutes.

## 2. Download the results
Open the finished run -> scroll to **Artifacts**:
- `AliaCineStudio-windows` -> zip containing `AliaCineStudio.exe`
- `AliaCineStudio-android` -> zip containing `AliaCineStudio-debug.apk`
- `upstream-reports` -> security audit, localization scan and the upstream API dump (read these; the API dump is what finishes the Multi-Mirror wiring)
- `windows-diagnostics` / `android-diagnostics` appear when a build fails: logs to send back

Artifacts are kept 90 days. For permanent direct download links, publish a Release by tagging:
repo -> **Releases** -> **Draft a new release** -> *Choose a tag* -> type `v0.1.0` -> **Create new tag** -> **Publish**.
The workflow then attaches the `.exe`, `.apk` and `SHA256SUMS.txt` to that release.
(With git: `git tag v0.1.0 && git push origin v0.1.0`.)

## 3. Optional: freeze the upstream version
The run summary shows the pinned upstream commit. To make later builds reproducible, run the workflow once
with **commit_pin** ticked.

## Install
- **Windows:** double-click `AliaCineStudio.exe`. SmartScreen may warn because the file is unsigned: *More info -> Run anyway*.
- **Android:** open the `.apk`, allow "install unknown apps" for your browser/file manager. Android 10 or newer.

## Moving the project to a different repository
Create an empty repo, then either drag the project files (including the hidden `.github` folder) into
**Add file -> Upload files**, or with git:
```powershell
git remote set-url origin https://github.com/<you>/<repo>.git
git push -u origin main
```
