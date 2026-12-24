"""Raster images only (PNG, JPEG, GIF, WebP) for uploaded and registered assets.

Uploaded bytes are identified by their magic bytes (plus the fixed header fields that follow), not
by the declared Content-Type or the filename. The detected type decides the stored content type
and the stored file extension, and it is the only type an asset is ever served with.

SVG is refused: it is XML that can carry script, and email clients do not show it reliably.
"""

from __future__ import annotations

import re
import struct
from pathlib import PurePosixPath

# MIME type -> stored extension
ALLOWED = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
ALLOWED_TYPES_TEXT = "PNG, JPEG, GIF or WebP"
HEADER_BYTES = 32  # enough for every check below
# JPEG SOF markers can sit far past the start; local logo files are small (≤2 MB upload cap).
SIZE_READ_BYTES = 65536


def detect_image_type(content: bytes) -> str | None:
    """MIME type of a PNG, JPEG, GIF or WebP file, or None for anything else (SVG, HTML, PDF, …)."""
    head = content[:HEADER_BYTES]
    if head.startswith(b"\x89PNG\r\n\x1a\n") and head[12:16] == b"IHDR":
        return "image/png"
    if head.startswith(b"\xff\xd8\xff") and len(content) >= 4:
        return "image/jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a") and len(content) >= 13:  # header + logical screen descriptor
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP" and head[12:16] in (b"VP8 ", b"VP8L", b"VP8X"):
        return "image/webp"
    return None


def safe_filename(name: str, mime: str) -> str:
    """ASCII-only base name with the extension forced to the detected/declared type."""
    stem = PurePosixPath((name or "").replace("\\", "/")).name
    # drop every extension (logo.html.png -> logo), keep a readable ASCII stem
    stem = stem.split(".", 1)[0]
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")[:100] or "image"
    return stem + ALLOWED[mime]


def read_image_size(content: bytes) -> tuple[int, int] | None:
    """Return ``(width, height)`` in pixels from image headers, or None if unknown."""
    if len(content) < 10:
        return None
    kind = detect_image_type(content)
    if kind == "image/png":
        if len(content) < 24:
            return None
        w, h = struct.unpack(">II", content[16:24])
        return (w, h) if w > 0 and h > 0 else None
    if kind == "image/gif":
        w, h = struct.unpack("<HH", content[6:10])
        return (w, h) if w > 0 and h > 0 else None
    if kind == "image/webp":
        return _webp_size(content)
    if kind == "image/jpeg":
        return _jpeg_size(content)
    return None


def _webp_size(content: bytes) -> tuple[int, int] | None:
    if len(content) < 30 or content[12:16] not in (b"VP8 ", b"VP8L", b"VP8X"):
        return None
    kind = content[12:16]
    if kind == b"VP8X" and len(content) >= 30:
        w = 1 + int.from_bytes(content[24:27], "little")
        h = 1 + int.from_bytes(content[27:30], "little")
        return (w, h) if w > 0 and h > 0 else None
    if kind == b"VP8L" and len(content) >= 25 and content[20] == 0x2F:
        bits = int.from_bytes(content[21:25], "little")
        w = (bits & 0x3FFF) + 1
        h = ((bits >> 14) & 0x3FFF) + 1
        return (w, h) if w > 0 and h > 0 else None
    if kind == b"VP8 " and len(content) >= 30 and content[23] == 0x9D and content[24:27] == b"\x01\x2a":
        w, h = struct.unpack("<HH", content[26:30])
        w &= 0x3FFF
        h &= 0x3FFF
        return (w, h) if w > 0 and h > 0 else None
    return None


def _jpeg_size(content: bytes) -> tuple[int, int] | None:
    """Scan JPEG markers for SOF0/SOF2 (baseline/progressive) width and height."""
    i = 2
    n = len(content)
    while i + 9 < n:
        if content[i] != 0xFF:
            return None
        while i < n and content[i] == 0xFF:
            i += 1
        if i >= n:
            return None
        marker = content[i]
        i += 1
        if marker in (0xD8, 0xD9) or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue  # SOI/EOI/TEM/RSTn — no length
        if i + 1 >= n:
            return None
        length = struct.unpack(">H", content[i : i + 2])[0]
        if length < 2 or i + length > n:
            return None
        if marker in (0xC0, 0xC1, 0xC2) and length >= 7:  # SOF0 / SOF1 / SOF2
            h, w = struct.unpack(">HH", content[i + 3 : i + 7])
            return (w, h) if w > 0 and h > 0 else None
        i += length
    return None
