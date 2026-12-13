"""Tiny image builders for tests. PNG needs no libraries; JPEG/WebP/GIF use Pillow when available."""
import io
import struct
import zlib

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def png(w, h, rgb=(245, 165, 36)):
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def pil(fmt, w, h, mode="RGB", **kw):
    if Image is None:
        return None
    buf = io.BytesIO()
    if mode == "RGBA":
        im = Image.new("RGBA", (w, h), (10, 120, 200, 128))
    else:
        im = Image.new("RGB", (w, h), (10, 120, 200))
        if mode != "RGB":
            im = im.convert(mode)
    im.save(buf, fmt, **kw)
    return buf.getvalue()
