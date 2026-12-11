"""Redirect upstream's absolute data paths from the app bundle to the per-user data dir.

If upstream computes `<code dir>/.working_dir` from __file__, a frozen build would write inside
the bundle (a temp dir that is deleted on exit for --onefile). Rewriting the module-level
constants after import sends that data to the data dir instead. Paths that are relative to the
current directory need nothing: the launcher already chdir()s into the data dir.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterable, List, Optional

REDIRECT_NAMES = (".working_dir", ".agnes_config")
UPSTREAM_ROOTS = ("server", "core", "web", "utils", "models")


def _redirect(value, roots: List[Path], data_dir: Path):
    if not isinstance(value, (str, os.PathLike)):
        return None
    text = os.fspath(value)
    if not text or not os.path.isabs(text):
        return None
    try:
        path = Path(text)
        for root in roots:
            try:
                rel = path.relative_to(root)
            except ValueError:
                continue
            if rel.parts and rel.parts[0] in REDIRECT_NAMES:
                new = data_dir.joinpath(*rel.parts)
                return str(new) if isinstance(value, str) else type(value)(new)
    except (OSError, ValueError):
        return None
    return None


def default_roots() -> List[Path]:
    roots = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    else:
        from . import paths
        roots.append(paths.upstream_dir())
    return [r.resolve() for r in roots]


def rewrite_constants(
    data_dir: Path,
    roots: Optional[Iterable[Path]] = None,
    top_levels: Iterable[str] = UPSTREAM_ROOTS,
) -> List[str]:
    """Rewrite matching module attributes in already-imported upstream modules."""
    resolved = [Path(r).resolve() for r in (roots if roots is not None else default_roots())]
    tops = set(top_levels)
    changed = []
    for name, module in list(sys.modules.items()):
        if module is None or name.split(".")[0] not in tops:
            continue
        for attr, value in list(vars(module).items()):
            if attr.startswith("__"):
                continue
            new = _redirect(value, resolved, data_dir)
            if new is not None:
                setattr(module, attr, new)
                changed.append(f"{name}.{attr}")
    return changed
