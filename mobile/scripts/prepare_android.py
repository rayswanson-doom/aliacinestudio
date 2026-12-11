"""Patch the generated Capacitor Android project (run after `npx cap add android` + `cap sync`).

    python scripts/prepare_android.py [--no-cleartext]

Every change asserts that it applied, so a Capacitor template change fails the build loudly
instead of silently shipping an app without downloads or LAN access.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

PACKAGE_LINE = "package com.aliacinestudio.app;"
MIN_SDK = 29  # Android 10+: DownloadManager can write to Downloads without storage permission


def patch_manifest(text: str, cleartext: bool) -> str:
    if "<application" not in text:
        raise ValueError("AndroidManifest.xml has no <application> element")
    if re.search(r'android:allowBackup="[^"]*"', text):
        text = re.sub(r'android:allowBackup="[^"]*"', 'android:allowBackup="false"', text, count=1)
    else:
        text = text.replace("<application", '<application\n        android:allowBackup="false"', 1)
    if cleartext and "usesCleartextTraffic" not in text:
        text = text.replace("<application", '<application\n        android:usesCleartextTraffic="true"', 1)
    return text


def ensure_permission(text: str, name: str) -> str:
    tag = f'<uses-permission android:name="{name}"'
    if tag in text:
        return text
    if "</manifest>" not in text:
        raise ValueError("AndroidManifest.xml has no </manifest>")
    return text.replace("</manifest>", f'    {tag} />\n</manifest>', 1)


def check_native_sources(native: Path) -> list:
    """Every overlay class must live in the package Capacitor generated, or it will not compile."""
    files = sorted(native.glob("*.java"))
    if not files:
        raise ValueError(f"no .java files in {native}")
    for f in files:
        if PACKAGE_LINE not in f.read_text(encoding="utf-8"):
            raise ValueError(f"{f.name} does not declare '{PACKAGE_LINE}'")
    return files


def patch_min_sdk(text: str, minimum: int = MIN_SDK) -> str:
    match = re.search(r"minSdkVersion\s*=\s*(\d+)", text)
    if not match:
        raise ValueError("minSdkVersion not found in variables.gradle")
    if int(match.group(1)) >= minimum:
        return text
    return text[: match.start(1)] + str(minimum) + text[match.end(1):]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-cleartext", action="store_true", help="HTTPS-only servers")
    args = ap.parse_args()

    mobile = Path(__file__).resolve().parent.parent
    android = mobile / "android"
    manifest = android / "app/src/main/AndroidManifest.xml"
    variables = android / "variables.gradle"
    for needed in (manifest, variables):
        if not needed.is_file():
            raise SystemExit(f"missing {needed}. Run `npx cap add android` first.")

    patched = patch_manifest(manifest.read_text(encoding="utf-8"), not args.no_cleartext)
    manifest.write_text(ensure_permission(patched, "android.permission.INTERNET"), encoding="utf-8")
    variables.write_text(patch_min_sdk(variables.read_text(encoding="utf-8")), encoding="utf-8")

    candidates = list((android / "app/src/main/java").rglob("MainActivity.java"))
    if len(candidates) != 1:
        raise SystemExit(f"expected exactly one MainActivity.java, found {len(candidates)}")
    if PACKAGE_LINE not in candidates[0].read_text(encoding="utf-8"):
        raise SystemExit("generated MainActivity has a different package than capacitor.config.json appId")
    try:
        sources = check_native_sources(mobile / "native")
    except ValueError as exc:
        raise SystemExit(str(exc))
    for src in sources:
        shutil.copyfile(src, candidates[0].parent / src.name)
    print(f"Android project patched: manifest, minSdk, {len(sources)} native classes ({', '.join(f.name for f in sources)}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
