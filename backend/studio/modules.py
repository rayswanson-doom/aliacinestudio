"""Enumerate and import the vendored upstream's own modules (used by the spec and --check)."""
from __future__ import annotations

import importlib
from pathlib import Path
from typing import Iterable, List, Tuple

DEFAULT_PACKAGES = ("core", "web", "utils", "models")
SKIP_PARTS = frozenset({"tests", "__pycache__", "node_modules"})


def discover_modules(root: Path, packages: Iterable[str] = DEFAULT_PACKAGES, include_server: bool = True) -> List[str]:
    names = []
    if include_server and (root / "server.py").is_file():
        names.append("server")
    for pkg in packages:
        base = root / pkg
        if not base.is_dir():
            continue
        for py in base.rglob("*.py"):
            rel = py.relative_to(root)
            if SKIP_PARTS & set(rel.parts):
                continue
            parts = list(rel.with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            if parts and all(p.isidentifier() for p in parts):
                names.append(".".join(parts))
    return sorted(set(names))


def import_all(names: Iterable[str]) -> Tuple[int, List[str], List[str]]:
    """Import each module. Returns (imported, missing_dependency_errors, other_errors).

    A ModuleNotFoundError means something was not bundled/installed: that is a real failure.
    Other exceptions (side effects, config) are reported as warnings.
    """
    ok, missing, other = 0, [], []
    for name in names:
        try:
            importlib.import_module(name)
            ok += 1
        except ModuleNotFoundError as exc:
            missing.append(f"{name}: {exc}")
        except Exception as exc:  # noqa: BLE001
            other.append(f"{name}: {type(exc).__name__}: {exc}")
    return ok, missing, other
