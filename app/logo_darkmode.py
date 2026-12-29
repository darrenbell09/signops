"""Advisory dark-mode check for locally stored PNG logos.

Inspects uploaded PNG bytes only. Never fetches a URL. Decode failures return
False so preview stays available. Pixel count and inflate size are capped
before any full-image analysis; samples are downsampled.
"""

from __future__ import annotations

import struct
import zlib

from app.images import detect_image_type, read_image_size
from app.upload_limit import MAX_UPLOAD_BYTES

# Header dimensions above this skip analysis. Logos are small; a lower cap keeps
# template preview cheap because unfilter is pure Python and runs before downsample.
MAX_PIXELS = 512 * 512
# Analyse at most this many samples on the long edge.
SAMPLE_EDGE = 64
# Alpha below this is treated as transparent.
TRANSPARENT_ALPHA = 32
# Share of sampled pixels that must be transparent to count as a cut-out logo.
MIN_TRANSPARENT_RATIO = 0.08
# Mean Rec. 709 luma (0–255) of visible pixels at or below this is "dark".
DARK_LUMA_MAX = 48.0
# Need some visible ink; a nearly empty canvas is not a logo.
MIN_VISIBLE_RATIO = 0.02

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def png_dark_on_transparent(content: bytes) -> bool:
    """True when a PNG has meaningful transparency and dark visible pixels.

    Any decode error, unsupported layout, or oversize image returns False.
    """
    try:
        return _png_dark_on_transparent(content)
    except Exception:
        return False


def _png_dark_on_transparent(content: bytes) -> bool:
    if not isinstance(content, (bytes, bytearray)):
        return False
    raw = bytes(content)
    if len(raw) > MAX_UPLOAD_BYTES or detect_image_type(raw) != "image/png":
        return False
    size = read_image_size(raw)
    if size is None:
        return False
    width, height = size
    if width * height > MAX_PIXELS:
        return False
    decoded = _decode_png_rgba(raw, width, height)
    if decoded is None:
        return False
    return _samples_dark_on_transparent(decoded, width, height)


def _decode_png_rgba(content: bytes, width: int, height: int) -> bytes | None:
    """Return packed RGBA bytes, or None if the PNG cannot be analysed safely."""
    if not content.startswith(_PNG_SIG):
        return None
    pos = 8
    ihdr = None
    palette = b""
    trns = b""
    idat = bytearray()
    n = len(content)
    while pos + 12 <= n:
        length = struct.unpack(">I", content[pos : pos + 4])[0]
        tag = content[pos + 4 : pos + 8]
        start = pos + 8
        end = start + length
        if length > MAX_UPLOAD_BYTES or end + 4 > n:
            return None
        data = content[start:end]
        crc_got = struct.unpack(">I", content[end : end + 4])[0]
        crc_exp = zlib.crc32(tag + data) & 0xFFFFFFFF
        if crc_got != crc_exp:
            return None
        pos = end + 4
        if tag == b"IHDR":
            if ihdr is not None or length != 13:
                return None
            ihdr = data
        elif tag == b"PLTE":
            palette = data
        elif tag == b"tRNS":
            trns = data
        elif tag == b"IDAT":
            idat.extend(data)
            if len(idat) > MAX_UPLOAD_BYTES:
                return None
        elif tag == b"IEND":
            break
        elif tag[0] & 0x20 == 0:
            # Unknown critical chunk.
            return None
    if ihdr is None or not idat:
        return None
    w, h, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", ihdr)
    if (w, h) != (width, height) or comp != 0 or filt != 0 or interlace != 0:
        return None
    if depth != 8:
        return None
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
    if channels is None:
        return None
    if color == 3 and (not palette or len(palette) % 3 != 0 or len(palette) > 768):
        return None
    stride = width * channels
    expected = height * (1 + stride)
    if expected > MAX_PIXELS * 5:
        return None
    try:
        inflater = zlib.decompressobj()
        inflated = inflater.decompress(bytes(idat), expected + 1)
    except zlib.error:
        return None
    # max_length caps inflate size so a small IDAT cannot expand into a bomb.
    if inflater.unconsumed_tail or inflater.unused_data or len(inflated) != expected:
        return None
    rows = _unfilter(inflated, height, stride, channels)
    if rows is None:
        return None
    return _to_rgba(rows, width, height, color, palette, trns)


def _unfilter(inflated: bytes, height: int, stride: int, bpp: int) -> bytes | None:
    out = bytearray(height * stride)
    prev = bytes(stride)
    src = 0
    for y in range(height):
        ftype = inflated[src]
        src += 1
        row = bytearray(inflated[src : src + stride])
        src += stride
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + left) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) // 2)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                ul = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, up, ul)) & 0xFF
        else:
            return None
        start = y * stride
        out[start : start + stride] = row
        prev = bytes(row)
    return bytes(out)


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _to_rgba(
    rows: bytes,
    width: int,
    height: int,
    color: int,
    palette: bytes,
    trns: bytes,
) -> bytes | None:
    out = bytearray(width * height * 4)
    i = 0
    n = width * height
    if color == 6:
        return rows
    if color == 2:
        key = None
        if len(trns) == 6:
            key = (trns[1], trns[3], trns[5])  # 8-bit: low byte of each 16-bit sample
        for p in range(n):
            r, g, b = rows[p * 3], rows[p * 3 + 1], rows[p * 3 + 2]
            a = 0 if key is not None and (r, g, b) == key else 255
            out[i : i + 4] = bytes((r, g, b, a))
            i += 4
        return bytes(out)
    if color == 0:
        key = trns[1] if len(trns) == 2 else None
        for p in range(n):
            y = rows[p]
            a = 0 if key is not None and y == key else 255
            out[i : i + 4] = bytes((y, y, y, a))
            i += 4
        return bytes(out)
    if color == 4:
        for p in range(n):
            y, a = rows[p * 2], rows[p * 2 + 1]
            out[i : i + 4] = bytes((y, y, y, a))
            i += 4
        return bytes(out)
    if color == 3:
        entries = len(palette) // 3
        for p in range(n):
            idx = rows[p]
            if idx >= entries:
                return None
            r, g, b = palette[idx * 3], palette[idx * 3 + 1], palette[idx * 3 + 2]
            a = trns[idx] if idx < len(trns) else 255
            out[i : i + 4] = bytes((r, g, b, a))
            i += 4
        return bytes(out)
    return None


def _samples_dark_on_transparent(rgba: bytes, width: int, height: int) -> bool:
    step_x = max(1, (width + SAMPLE_EDGE - 1) // SAMPLE_EDGE)
    step_y = max(1, (height + SAMPLE_EDGE - 1) // SAMPLE_EDGE)
    total = 0
    transparent = 0
    visible = 0
    luma_sum = 0.0
    for y in range(0, height, step_y):
        row = y * width * 4
        for x in range(0, width, step_x):
            o = row + x * 4
            r, g, b, a = rgba[o], rgba[o + 1], rgba[o + 2], rgba[o + 3]
            total += 1
            if a < TRANSPARENT_ALPHA:
                transparent += 1
                continue
            visible += 1
            luma_sum += 0.2126 * r + 0.7152 * g + 0.0722 * b
    if total == 0 or visible == 0:
        return False
    if transparent / total < MIN_TRANSPARENT_RATIO:
        return False
    if visible / total < MIN_VISIBLE_RATIO:
        return False
    return (luma_sum / visible) <= DARK_LUMA_MAX
