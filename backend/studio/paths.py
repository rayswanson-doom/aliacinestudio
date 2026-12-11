"""Filesystem locations. Kept separate from upstream code so updates never clash."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Mapping, Optional

APP_NAME = "aliacinestudio"
# Directory names upstream writes to (relative to the working directory).
DATA_SUBDIRS = (".working_dir", ".agnes_config", "logs")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Directory holding the executable (frozen) or the backend/ folder (dev)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def upstream_dir() -> Path:
    """Vendored upstream source. A dev/test override is honoured only outside the frozen exe."""
    override = os.environ.get("ALIACINE_STUDIO_UPSTREAM", "").strip()
    if override and not is_frozen():
        return validate_home(override)
    return app_dir() / "upstream"


def resource_path(name: str) -> Path:
    """Locate a bundled read-only resource, refusing anything outside the bundle."""
    base = Path(getattr(sys, "_MEIPASS", app_dir())).resolve()
    candidate = (base / name).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        raise ValueError(f"resource escapes bundle: {name!r}") from None
    return candidate


def validate_home(value: str) -> Path:
    """Validate a user-supplied ALIACINE_STUDIO_HOME."""
    if "\x00" in value:
        raise ValueError("ALIACINE_STUDIO_HOME contains a NUL byte")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("ALIACINE_STUDIO_HOME must be an absolute path")
    path = path.resolve()
    if path == Path(path.anchor):
        raise ValueError("ALIACINE_STUDIO_HOME must not be a filesystem root")
    return path


def default_data_dir(
    env: Optional[Mapping[str, str]] = None,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
) -> Path:
    """Per-user, writable data directory (config, API keys, outputs, logs)."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else Path(home)

    override = env.get("ALIACINE_STUDIO_HOME", "").strip()
    if override:
        return validate_home(override)
    if platform.startswith("win"):
        base = env.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        return Path(base) / APP_NAME
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    base = env.get("XDG_DATA_HOME") or str(home / ".local" / "share")
    return Path(base) / APP_NAME


def ensure_data_dir(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in DATA_SUBDIRS:
        (data_dir / name).mkdir(exist_ok=True)
    if os.name == "posix":
        try:  # the config folder can hold API keys
            data_dir.chmod(0o700)
        except OSError:
            pass
    return data_dir


def seed_env_file(data_dir: Path, template: Path) -> bool:
    """Copy the .env template on first run. Never overwrites, never contains a key."""
    target = data_dir / ".env"
    if target.exists() or not template.is_file():
        return False
    shutil.copyfile(template, target)
    return True
