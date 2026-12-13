"""Extract the last frame of a rendered clip, to chain it into the next shot."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Union

from .errors import StudioError


def extract_last_frame(ffmpeg: Union[str, Path], video: Union[str, Path], out_png: Union[str, Path],
                       timeout: float = 120.0) -> Path:
    """Write the final frame of `video` to `out_png` (argument list, no shell, absolute paths)."""
    video_path = Path(video).resolve()
    out_path = Path(out_png).resolve()
    if not video_path.is_file():
        raise StudioError(404, "video_missing", "The rendered clip was not found.")
    if out_path.suffix.lower() != ".png" or not out_path.parent.is_dir():
        raise StudioError(400, "bad_output", "The output must be a .png file in an existing folder.")
    cmd = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-sseof", "-0.2",
           "-i", str(video_path), "-frames:v", "1", "-update", "1", str(out_path)]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise StudioError(500, "ffmpeg_failed", f"Could not run ffmpeg: {exc}") from exc
    if done.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        raise StudioError(500, "ffmpeg_failed", f"ffmpeg could not extract a frame: {(done.stderr or '')[:200]}")
    return out_path
