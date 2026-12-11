"""Fetch the pinned upstream commit into backend/upstream (idempotent). Needs network + git."""
from __future__ import annotations

import shutil
import subprocess
import sys

from _lock import LOCK, ROOT, parse_lock, validate

TARGET = ROOT / "backend" / "upstream"
REQUIRED = ("server.py", "requirements.txt", "core", "web")


def git(*args, cwd=None) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True, timeout=600
    ).stdout.strip()


def current_sha() -> str:
    try:
        return git("rev-parse", "HEAD", cwd=TARGET)
    except (subprocess.CalledProcessError, OSError):
        return ""


def main() -> int:
    data = validate(parse_lock(LOCK.read_text(encoding="utf-8")))
    sha = data["sha"]
    if current_sha() == sha:
        print(f"backend/upstream already at {sha}")
        return 0

    if TARGET.exists():
        if TARGET.resolve().parent != (ROOT / "backend").resolve() or TARGET.name != "upstream":
            raise SystemExit("refusing to delete unexpected path")
        shutil.rmtree(TARGET)
    TARGET.mkdir(parents=True)
    git("init", "-q", cwd=TARGET)
    git("remote", "add", "origin", data["repo"], cwd=TARGET)
    git("fetch", "--depth", "1", "origin", sha, cwd=TARGET)
    git("checkout", "-q", "--detach", "FETCH_HEAD", cwd=TARGET)

    if current_sha() != sha:
        raise SystemExit("checked-out commit does not match the pin")
    missing = [name for name in REQUIRED if not (TARGET / name).exists()]
    if missing:
        raise SystemExit(f"upstream layout changed, missing: {missing}. Review before re-pinning.")
    if not (TARGET / "LICENSE").is_file():
        print("WARNING: upstream LICENSE not found; do not redistribute binaries until you confirm the license.")
    print(f"Fetched upstream @ {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
