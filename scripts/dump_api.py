"""Dump the vendored upstream's HTTP surface (routes + schemas) so the Multi-Mirror wiring can be written
against the real API. Run in CI after the upstream dependencies are installed.

    python scripts/dump_api.py [--out upstream-api] [--home DIR]
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

KEYWORDS = ("task", "creative", "multi", "shot", "scene", "reference", "frame", "character", "upload",
            "manuscript", "story", "anchor", "poetry", "config", "health", "download", "status")


def render_routes(spec: dict) -> str:
    lines = ["## Upstream HTTP routes", "", "| Method | Path | Summary | Body schema |", "|---|---|---|---|"]
    hits = []
    for path, ops in sorted(spec.get("paths", {}).items()):
        for method, op in sorted(ops.items()):
            if method not in ("get", "post", "put", "delete", "patch"):
                continue
            body = op.get("requestBody", {}).get("content", {})
            schema = ""
            for ctype, meta in body.items():
                ref = (meta.get("schema") or {}).get("$ref", "")
                schema = f"{ctype} {ref.rsplit('/', 1)[-1]}".strip()
            summary = (op.get("summary") or op.get("operationId") or "").replace("|", "/")
            lines.append(f"| {method.upper()} | `{path}` | {summary} | {schema} |")
            if any(k in path.lower() or k in summary.lower() for k in KEYWORDS):
                hits.append(f"{method.upper()} {path}")
    schemas = spec.get("components", {}).get("schemas", {})
    lines += ["", f"{len(schemas)} request/response schemas are in the JSON file.", "",
              "### Routes relevant to multi-shot work", ""] + [f"- `{h}`" for h in hits]
    return "\n".join(lines) + "\n"


def fallback_listing(app) -> dict:
    """Used if OpenAPI generation fails: list routes with their handler signatures."""
    paths = {}
    for r in getattr(app, "routes", []):
        path = getattr(r, "path", None)
        if not path:
            continue
        for method in sorted(getattr(r, "methods", None) or ["GET"]):
            sig = ""
            try:
                sig = str(inspect.signature(r.endpoint))
            except (TypeError, ValueError, AttributeError):
                pass
            paths.setdefault(path, {})[method.lower()] = {"summary": f"{getattr(r, 'name', '')}{sig}"[:160]}
    return {"paths": paths, "components": {"schemas": {}}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="upstream-api")
    ap.add_argument("--home", default=None)
    args = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    home = Path(args.home or tempfile.mkdtemp(prefix="aliacine-api-"))
    home.mkdir(parents=True, exist_ok=True)
    os.environ["ALIACINE_STUDIO_HOME"] = str(home)
    os.chdir(home)
    sys.path.insert(0, str(root / "backend" / "upstream"))
    try:
        from server import app  # type: ignore
    except Exception as exc:  # noqa: BLE001
        print(f"could not import the upstream app: {exc}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out = out if out.is_absolute() else Path(__file__).resolve().parent.parent / out
    try:
        spec = app.openapi()
        note = ""
    except Exception as exc:  # noqa: BLE001
        spec, note = fallback_listing(app), f"\nOpenAPI generation failed ({exc}); showing a route listing instead.\n"
    (out.parent / (out.name + ".openapi.json")).write_text(json.dumps(spec, indent=1), encoding="utf-8")
    report = render_routes(spec) + note
    (out.parent / (out.name + ".md")).write_text(report, encoding="utf-8")
    print(report[:5000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
