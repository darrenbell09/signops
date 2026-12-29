"""Minimal 8-bit RGBA PNG writer for dark-mode logo tests."""

from __future__ import annotations

import struct
import zlib


def rgba_png(width: int, height: int, pixel) -> bytes:
    """``pixel(x, y)`` returns ``(r, g, b, a)`` for each coordinate."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(pixel(x, y))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def dark_transparent_png(size: int = 16) -> bytes:
    """Black mark on a transparent canvas."""
    return rgba_png(
        size,
        size,
        lambda x, y: (0, 0, 0, 255) if size // 4 <= x < 3 * size // 4 and size // 4 <= y < 3 * size // 4 else (0, 0, 0, 0),
    )


def light_transparent_png(size: int = 16) -> bytes:
    """White mark on a transparent canvas."""
    return rgba_png(
        size,
        size,
        lambda x, y: (255, 255, 255, 255) if size // 4 <= x < 3 * size // 4 and size // 4 <= y < 3 * size // 4 else (0, 0, 0, 0),
    )


def opaque_dark_on_light_png(size: int = 16) -> bytes:
    """Dark mark on an opaque light background."""
    return rgba_png(
        size,
        size,
        lambda x, y: (10, 10, 10, 255) if size // 4 <= x < 3 * size // 4 and size // 4 <= y < 3 * size // 4 else (245, 245, 245, 255),
    )
