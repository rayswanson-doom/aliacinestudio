"""Pin upstream.lock to a commit. Needs network + git.

    python scripts/pin_upstream.py            # pin the current tip of the lock's branch
    python scripts/pin_upstream.py --sha <40-hex>
    python scripts/pin_upstream.py --if-unpinned   # CI: pin only when the lock is still UNPINNED
"""
from __future__ import annotations

import argparse
import subprocess
import sys

from _lock import LOCK, SHA_RE, parse_lock, validate, write_lock


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sha")
    ap.add_argument("--if-unpinned", action="store_true", help="do nothing when the lock already has a valid SHA")
    args = ap.parse_args()
    data = validate(parse_lock(LOCK.read_text(encoding="utf-8")), require_sha=False)
    if args.if_unpinned and SHA_RE.match(data.get("sha", "")):
        print(f"Already pinned @ {data['sha']}")
        return 0

    if args.sha:
        sha = args.sha.lower()
    else:
        out = subprocess.run(
            ["git", "ls-remote", data["repo"], f"refs/heads/{data['branch']}"],
            capture_output=True, text=True, check=True, timeout=60,
        ).stdout.split()
        sha = out[0] if out else ""
    if not SHA_RE.match(sha):
        print(f"Could not determine a 40-hex commit SHA (got {sha!r})", file=sys.stderr)
        return 1
    data["sha"] = sha
    write_lock(data)
    print(f"Pinned {data['repo']} @ {sha}\nReview upstream changes, then commit upstream.lock.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
