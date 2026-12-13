"""Safe storage for starting frames and character reference images.

Files live under <data dir>/references/<kind>/<id>.<ext>. Names come from a content hash, never
from the uploaded file name. Images are accepted only if their bytes are a real PNG, JPEG or WebP
(checked by signature and header, no decoding), within size and dimension limits.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import tempfile
import time
from dataclasses import asdict, dataclass
from math import gcd
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .errors import StudioError

KINDS = ("start_frame", "character")
MAX_BYTES = 10 * 1024 * 1024
MIN_DIM, MAX_DIM = 64, 8192
MAX_FILES = {"start_frame": 60, "character": 80}
ID_RE = re.compile(r"^[a-f0-9]{16}$")
MIME = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}
EXT = {"png": "png", "jpeg": "jpg", "webp": "webp"}
_COMMON_RATIOS = {(16, 9): "16:9", (9, 16): "9:16", (1, 1): "1:1", (4, 3): "4:3", (3, 4): "3:4",
                  (3, 2): "3:2", (2, 3): "2:3", (21, 9): "21:9"}


def sniff_image(data: bytes) -> Tuple[str, int, int]:
    """Return (format, width, height) or raise StudioError. Reads headers only."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
            w, h = struct.unpack(">II", data[16:24])
            return "png", w, h
        if data[:3] == b"\xff\xd8\xff":
            return "jpeg", *_jpeg_size(data)
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "webp", *_webp_size(data)
    except (struct.error, IndexError):
        pass
    raise StudioError(415, "unsupported_image", "Only PNG, JPEG and WebP images are accepted.")


def _jpeg_size(data: bytes) -> Tuple[int, int]:
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker == 0xDA:  # start of scan: no size seen
            break
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + length
    raise IndexError("no JPEG frame header")


def _webp_size(data: bytes) -> Tuple[int, int]:
    kind = data[12:16]
    if kind == b"VP8X":
        return (int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1)
    if kind == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if kind == b"VP8 ":
        if data[23:26] != b"\x9d\x01\x2a":
            raise IndexError("bad VP8 start code")
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    raise IndexError("unknown WebP chunk")


def aspect_label(width: int, height: int) -> str:
    g = gcd(width, height) or 1
    ratio = (width // g, height // g)
    if ratio in _COMMON_RATIOS:
        return _COMMON_RATIOS[ratio]
    for (rw, rh), label in _COMMON_RATIOS.items():  # tolerate small rounding, e.g. 1280x721
        if abs(width / height - rw / rh) < 0.012:
            return label
    return f"{width / height:.2f}:1"


def clean_display_name(name: Optional[str]) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    base = re.sub(r"[^\w .\-]", "_", base, flags=re.UNICODE).strip(" .")
    return base[:60] or "image"


@dataclass(frozen=True)
class RefImage:
    id: str
    kind: str
    name: str
    format: str
    width: int
    height: int
    size: int
    aspect: str
    created: int

    def as_dict(self) -> dict:
        d = asdict(self)
        d["url"] = f"/api/studio/references/{self.id}"
        return d


def valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(ID_RE.match(value))


class ReferenceStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._index_path = self.root / "index.json"

    # -- index -------------------------------------------------------------------------
    def _load(self) -> Dict[str, dict]:
        try:
            data = json.loads(self._index_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, index: Dict[str, dict]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".index-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(index, fh, indent=1, sort_keys=True)
        os.replace(tmp, self._index_path)

    def _file(self, ref: dict) -> Path:
        return self.root / ref["kind"] / f"{ref['id']}.{EXT[ref['format']]}"

    # -- operations --------------------------------------------------------------------
    def add(self, kind: str, data: bytes, filename: Optional[str] = None) -> RefImage:
        if kind not in KINDS:
            raise StudioError(400, "bad_kind", f"kind must be one of: {', '.join(KINDS)}.")
        if not data:
            raise StudioError(400, "empty_upload", "The upload is empty.")
        if len(data) > MAX_BYTES:
            raise StudioError(413, "too_large", f"Images may be at most {MAX_BYTES // (1024 * 1024)} MB.")
        fmt, width, height = sniff_image(data)
        if not (MIN_DIM <= width <= MAX_DIM and MIN_DIM <= height <= MAX_DIM):
            raise StudioError(422, "bad_dimensions",
                              f"Image sides must be between {MIN_DIM} and {MAX_DIM} pixels (got {width}x{height}).")
        ref_id = hashlib.sha256(kind.encode() + b"\0" + data).hexdigest()[:16]
        index = self._load()
        if ref_id not in index:
            if sum(1 for r in index.values() if r["kind"] == kind) >= MAX_FILES[kind]:
                raise StudioError(409, "limit_reached", f"At most {MAX_FILES[kind]} {kind.replace('_', ' ')} images can be stored.")
            folder = self.root / kind
            folder.mkdir(exist_ok=True)
            target = folder / f"{ref_id}.{EXT[fmt]}"
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".up-", suffix=".tmp")
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, target)
            index[ref_id] = {"id": ref_id, "kind": kind, "name": clean_display_name(filename), "format": fmt,
                             "width": width, "height": height, "size": len(data),
                             "aspect": aspect_label(width, height), "created": int(time.time())}
            self._save(index)
        return RefImage(**index[ref_id])

    def get(self, ref_id: str) -> RefImage:
        ref = self._load().get(ref_id) if valid_id(ref_id) else None
        if not ref:
            raise StudioError(404, "not_found", "Reference image not found.")
        return RefImage(**ref)

    def exists(self, ref_id: object) -> bool:
        return valid_id(ref_id) and ref_id in self._load()

    def path(self, ref_id: str) -> Path:
        ref = self.get(ref_id)
        path = self._file(asdict(ref)).resolve()
        path.relative_to(self.root.resolve())  # raises if anything ever escaped the store
        if not path.is_file():
            raise StudioError(404, "not_found", "Reference image file is missing.")
        return path

    def read(self, ref_id: str) -> Tuple[bytes, str]:
        ref = self.get(ref_id)
        return self.path(ref_id).read_bytes(), MIME[ref.format]

    def list(self, kind: Optional[str] = None) -> List[RefImage]:
        refs = [RefImage(**r) for r in self._load().values() if kind in (None, r["kind"])]
        return sorted(refs, key=lambda r: (r.created, r.id))

    def delete(self, ref_id: str) -> None:
        ref = self.get(ref_id)
        index = self._load()
        index.pop(ref.id, None)
        self._save(index)
        try:
            self._file(asdict(ref)).unlink()
        except OSError:
            pass
