"""Locate and verify the bundled static FFmpeg (imageio-ffmpeg) before the server starts."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, MutableMapping, Optional, Tuple


@dataclass(frozen=True)
class FfmpegStatus:
    ok: bool
    path: Optional[Path]
    detail: str


def find_bundled_ffmpeg() -> Optional[Path]:
    try:
        import imageio_ffmpeg

        exe = Path(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:  # missing package, missing binary, unsupported platform
        return None
    return exe if exe.is_file() else None


def verify_ffmpeg(path: Path, timeout: float = 15.0) -> Tuple[bool, str]:
    """Run `ffmpeg -version` (argument list, no shell) and check the banner."""
    try:
        done = subprocess.run(
            [str(path), "-version"], capture_output=True, text=True,
            timeout=timeout, shell=False, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"could not execute: {exc}"
    first = (done.stdout or "").splitlines()[0] if done.stdout else ""
    return first.lower().startswith("ffmpeg version"), first or (done.stderr or "")[:200]


def configure_ffmpeg(
    env: MutableMapping[str, str] = os.environ,
    finder: Callable[[], Optional[Path]] = find_bundled_ffmpeg,
    verifier: Callable[[Path], Tuple[bool, str]] = verify_ffmpeg,
) -> FfmpegStatus:
    """Pin moviepy/imageio to the verified bundled binary via IMAGEIO_FFMPEG_EXE."""
    path = finder()
    if path is None:
        return FfmpegStatus(False, None, "bundled ffmpeg (imageio-ffmpeg) not found")
    ok, detail = verifier(path)
    if ok:
        env.setdefault("IMAGEIO_FFMPEG_EXE", str(path))
    return FfmpegStatus(ok, path, detail)
