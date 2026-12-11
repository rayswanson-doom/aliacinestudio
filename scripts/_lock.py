"""Shared parsing/validation for upstream.lock."""
from __future__ import annotations

import re
from pathlib import Path

ALLOWED_REPO_PREFIX = "https://github.com/"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "upstream.lock"


def parse_lock(text: str) -> dict:
    data = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            data[key.strip()] = value.strip()
    return data


def validate(data: dict, require_sha: bool = True) -> dict:
    repo = data.get("repo", "")
    if not repo.startswith(ALLOWED_REPO_PREFIX) or not repo.endswith(".git") or any(c in repo for c in " \t\n;|&$`"):
        raise ValueError(f"repo must be a plain {ALLOWED_REPO_PREFIX}... .git URL: {repo!r}")
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", data.get("branch", "")):
        raise ValueError("invalid branch name")
    if require_sha and not SHA_RE.match(data.get("sha", "")):
        raise ValueError("upstream.lock is not pinned. Run: python scripts/pin_upstream.py")
    return data


def write_lock(data: dict) -> None:
    LOCK.write_text(
        "# Pinned upstream source (MIT). Update with scripts/pin_upstream.py, review the diff, commit.\n"
        f"repo={data['repo']}\nbranch={data['branch']}\nsha={data['sha']}\n",
        encoding="utf-8",
    )
