"""ffprobe emulation on top of `ffmpeg -i`, so no separate ffprobe binary is needed.

imageio-ffmpeg ships ffmpeg only. If the vendored code runs `ffprobe`, calls made through
subprocess.run / check_output are answered here from ffmpeg's own banner output. It is inert when
the code never calls ffprobe, and it steps aside when a real ffprobe is on PATH. Unsupported
options (-show_frames, -count_frames, ...) fail loudly instead of returning wrong data.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

_DUR = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_BR = re.compile(r"bitrate:\s*(\d+)\s*kb/s")
_STREAM = re.compile(r"Stream #\d+:(\d+)(?:\[[^\]]*\])?(?:\([^)]*\))?:\s*(\w+):\s*(.*)")
_RES = re.compile(r"(?<![\dA-Za-z])(\d{2,5})x(\d{2,5})(?=[\s,\[])")
_FPS = re.compile(r"([\d.]+)\s*fps")
_TBR = re.compile(r"([\d.]+)(k?)\s*tbr")
_HZ = re.compile(r"(\d+)\s*Hz")
_KBS = re.compile(r"(\d+)\s*kb/s")
_PIX = re.compile(r"\b(yuva?\d+p\w*|rgba?\w*|bgra?\w*|gray\w*|nv12|nv21|pal8|gbr\w*)\b")
_LAYOUTS = {"mono": 1, "stereo": 2, "2.1": 3, "3.0": 3, "4.0": 4, "quad": 4,
            "5.0": 5, "5.1": 6, "6.1": 7, "7.1": 8}
_UNSUPPORTED = {"-show_frames", "-show_packets", "-count_frames", "-count_packets",
                "-show_chapters", "-show_programs", "-show_data", "-read_intervals"}
_VALUE_OPTS = {"-v", "-loglevel", "-analyzeduration", "-probesize", "-f", "-user_agent", "-pix_fmt"}
_KINDS = {"v": "video", "a": "audio", "s": "subtitle", "d": "data", "t": "attachment"}
_MARK = "ALIACINE-FFPROBE-SHIM"


def _frac(value: float) -> str:
    f = Fraction(value).limit_denominator(1001)
    return f"{f.numerator}/{f.denominator}"


def _parse_stream(index: int, kind: str, rest: str) -> dict:
    st = {"index": index, "codec_type": kind, "codec_name": (rest.split() or ["unknown"])[0].rstrip(",")}
    br = _KBS.search(rest)
    if br:
        st["bit_rate"] = int(br.group(1)) * 1000
    if kind == "video":
        m = _RES.search(rest)
        if m:
            st["width"], st["height"] = int(m.group(1)), int(m.group(2))
        pf = _PIX.search(rest)
        if pf:
            st["pix_fmt"] = pf.group(1)
        f = _FPS.search(rest)
        fps = float(f.group(1)) if f else None
        if fps is None:
            t = _TBR.search(rest)
            if t:
                fps = float(t.group(1)) * (1000 if t.group(2) else 1)
        if fps:
            st["avg_frame_rate"] = st["r_frame_rate"] = _frac(fps)
            st["_fps"] = fps
    elif kind == "audio":
        hz = _HZ.search(rest)
        if hz:
            st["sample_rate"] = int(hz.group(1))
        for tok in (t.strip() for t in rest.split(",")):
            if tok in _LAYOUTS:
                st["channel_layout"], st["channels"] = tok, _LAYOUTS[tok]
            else:
                m = re.match(r"(\d+) channels", tok)
                if m:
                    st["channels"] = int(m.group(1))
    return st


def parse_info(banner: str) -> dict:
    info = {"duration": None, "bit_rate": None, "streams": []}
    for line in banner.splitlines():
        m = _DUR.search(line)
        if m:
            info["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            b = _BR.search(line)
            if b:
                info["bit_rate"] = int(b.group(1)) * 1000
            continue
        s = _STREAM.search(line)
        if s:
            info["streams"].append(_parse_stream(int(s.group(1)), s.group(2).lower(), s.group(3)))
    return info


def _stream_dicts(info: dict) -> List[dict]:
    out = []
    for st in info["streams"]:
        d = {k: v for k, v in st.items() if not k.startswith("_")}
        for k in ("bit_rate", "sample_rate"):
            if k in d:
                d[k] = str(d[k])
        if info["duration"] is not None:
            d["duration"] = "%.6f" % info["duration"]
            if st.get("_fps"):
                d["nb_frames"] = str(round(info["duration"] * st["_fps"]))
        out.append(d)
    return out


def _format_dict(path: str, info: dict, nb_streams: int) -> dict:
    fmt = {"filename": path, "nb_streams": nb_streams}
    if info["duration"] is not None:
        fmt["duration"] = "%.6f" % info["duration"]
    if info["bit_rate"]:
        fmt["bit_rate"] = str(info["bit_rate"])
    try:
        fmt["size"] = str(os.path.getsize(path))
    except OSError:
        pass
    return fmt


def _select(streams: List[dict], spec: Optional[str]) -> List[dict]:
    if not spec:
        return streams
    kind, _, idx = spec.partition(":")
    if kind.isdigit():
        sel = [s for s in streams if s["index"] == int(kind)]
    elif kind in _KINDS:
        sel = [s for s in streams if s["codec_type"] == _KINDS[kind]]
    else:
        sel = streams
    if idx.isdigit():
        sel = sel[int(idx):int(idx) + 1]
    return sel


def _kv(spec: str) -> Dict[str, str]:
    out = {}
    for part in spec.split(":"):
        k, _, v = part.partition("=")
        if k:
            out[k] = v
    return out


def emulate(argv: List[str], ffmpeg: str, real_run: Callable = subprocess.run) -> Tuple[int, str, str]:
    """Answer an ffprobe command line. Returns (returncode, stdout, stderr)."""
    show_format = show_streams = False
    of, entries, select, path = "default", None, None, None
    i, args = 1, argv
    while i < len(args):
        a = args[i]
        if a in _UNSUPPORTED:
            return 1, "", f"ffprobe shim: unsupported option {a}\n"
        if a == "-show_format":
            show_format = True
        elif a == "-show_streams":
            show_streams = True
        elif a in ("-print_format", "-of", "-output_format") and i + 1 < len(args):
            of = args[i + 1]; i += 1
        elif a == "-show_entries" and i + 1 < len(args):
            entries = args[i + 1]; i += 1
        elif a == "-select_streams" and i + 1 < len(args):
            select = args[i + 1]; i += 1
        elif a == "-i" and i + 1 < len(args):
            path = args[i + 1]; i += 1
        elif a in _VALUE_OPTS and i + 1 < len(args):
            i += 1
        elif not a.startswith("-"):
            path = a
        i += 1
    if not path:
        return 1, "", "ffprobe shim: no input file\n"

    done = real_run([ffmpeg, "-hide_banner", "-i", path], capture_output=True, text=True,
                    timeout=60, shell=False, check=False, errors="replace")
    info = parse_info(done.stderr or "")
    if not info["streams"] and info["duration"] is None:
        last = (done.stderr or "").strip().splitlines()[-1:] or ["Invalid data found when processing input"]
        return 1, "", f"{path}: {last[0]}\n"

    streams = _select(_stream_dicts(info), select)
    fmt = _format_dict(path, info, len(info["streams"]))

    want: Dict[str, Optional[List[str]]] = {}
    if entries:
        for section in entries.split(":"):
            name, _, keys = section.partition("=")
            want[{"stream": "streams", "format": "format"}.get(name, name)] = keys.split(",") if keys else None
    else:
        if show_streams:
            want["streams"] = None
        if show_format:
            want["format"] = None
    want = {k: v for k, v in want.items() if k in ("streams", "format")}
    if not want:
        return 0, "", ""

    def pick(d: dict, keys: Optional[List[str]]) -> dict:
        return dict(d) if keys is None else {k: d.get(k, "N/A") for k in keys}

    of_name, _, of_opts = of.partition("=")
    opts = _kv(of_opts)
    if of_name == "json":
        obj = {}
        if "streams" in want:
            obj["streams"] = [pick(s, want["streams"]) for s in streams]
        if "format" in want:
            obj["format"] = pick(fmt, want["format"])
        return 0, json.dumps(obj, indent=4) + "\n", ""

    lines = []
    sections = [("STREAM", pick(s, want["streams"])) for s in streams] if "streams" in want else []
    if "format" in want:
        sections.append(("FORMAT", pick(fmt, want["format"])))
    flag = lambda *k: any(opts.get(x, "0") in ("1", "true") for x in k)  # noqa: E731
    if of_name == "csv":
        sep = opts.get("s", opts.get("item_sep", ","))
        for sec, d in sections:
            row = [str(v) for v in d.values()]
            if opts.get("p", opts.get("print_section", "1")) in ("1", "true"):
                row.insert(0, sec.lower())
            lines.append(sep.join(row))
    else:  # default / compact-ish
        for sec, d in sections:
            if not flag("noprint_wrappers", "nw"):
                lines.append(f"[{sec}]")
            for k, v in d.items():
                lines.append(str(v) if flag("nokey", "nk") else f"{k}={v}")
            if not flag("noprint_wrappers", "nw"):
                lines.append(f"[/{sec}]")
    return 0, "\n".join(lines) + ("\n" if lines else ""), ""


def is_ffprobe(arg0: object) -> bool:
    name = re.split(r"[\\/]", os.fspath(arg0))[-1]  # either separator, whatever OS we run on
    return name.lower() in ("ffprobe", "ffprobe.exe")


def _argv(args) -> Optional[List[str]]:
    if isinstance(args, (list, tuple)) and args:
        try:
            return [os.fspath(x) for x in args]
        except TypeError:
            return None
    return None


def make_run(real_run: Callable, ffmpeg: str) -> Callable:
    def run(args, *a, **kw):
        argv = _argv(args)
        if argv is None or not is_ffprobe(argv[0]) or kw.get("shell"):
            return real_run(args, *a, **kw)
        rc, out, err = emulate(argv, ffmpeg, real_run)
        text = any(kw.get(k) for k in ("text", "universal_newlines", "encoding", "errors"))
        cap = bool(kw.get("capture_output"))
        so = (out if text else out.encode()) if cap or kw.get("stdout") == subprocess.PIPE else None
        se = (err if text else err.encode()) if cap or kw.get("stderr") == subprocess.PIPE else None
        if kw.get("check") and rc:
            raise subprocess.CalledProcessError(rc, argv, output=so, stderr=se)
        return subprocess.CompletedProcess(argv, rc, so, se)
    return run


_installed = False


def install(bin_dir: Path, ffmpeg: Optional[Path]) -> str:
    """Activate the shim unless a real ffprobe exists. Returns a short status string."""
    global _installed
    if ffmpeg is None:
        return "disabled (no ffmpeg)"
    if shutil.which("ffprobe"):
        return "not needed (real ffprobe on PATH)"
    bin_dir.mkdir(parents=True, exist_ok=True)
    marker = bin_dir / ("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if not marker.exists():
        marker.write_text(f"#!/bin/sh\necho '{_MARK}: call went around subprocess.run' >&2\nexit 127\n")
        if os.name == "posix":
            marker.chmod(marker.stat().st_mode | stat.S_IXUSR)
    os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + str(bin_dir)  # last: a real one wins
    if not _installed:
        subprocess.run = make_run(subprocess.run, str(ffmpeg))
        _installed = True
    return "active (ffprobe emulated via ffmpeg -i)"


def selftest(ffmpeg: Path) -> Tuple[bool, str]:
    """Make a 1-second clip with the real binary and check that probing it works."""
    with tempfile.TemporaryDirectory() as tmp:
        clip = str(Path(tmp) / "t.mp4")
        made = subprocess.run(
            [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "color=c=black:s=64x48:r=10:d=1", "-pix_fmt", "yuv420p", clip],
            capture_output=True, text=True, timeout=60, shell=False, check=False)
        if made.returncode != 0:
            return False, f"could not create test clip: {made.stderr[:200]}"
        rc, out, err = emulate(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", clip],
                               str(ffmpeg), subprocess.run)
        if rc != 0:
            return False, err
        data = json.loads(out)
        v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
        ok = bool(v) and (v.get("width"), v.get("height")) == (64, 48) and float(data["format"]["duration"]) > 0.5
        return ok, "ok" if ok else f"unexpected probe result: {out[:200]}"
