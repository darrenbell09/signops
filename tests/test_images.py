"""Image type detection and header dimension reading."""

import struct
import zlib

from app.images import detect_image_type, read_image_size


def _png(width: int, height: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    # Minimal empty IDAT is enough for header size reads (we only parse IHDR).
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


def _gif(width: int, height: int) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00"


def test_read_png_size():
    raw = _png(256, 256)
    assert detect_image_type(raw) == "image/png"
    assert read_image_size(raw) == (256, 256)
    assert read_image_size(_png(360, 60)) == (360, 60)


def test_read_gif_size():
    raw = _gif(120, 40)
    assert detect_image_type(raw) == "image/gif"
    assert read_image_size(raw) == (120, 40)


def test_read_jpeg_size_sof0():
    # Minimal JPEG with SOF0 (baseline) carrying 200×100.
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 100, 200, 1) + b"\x01\x11\x00"
    raw = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + sof + b"\xff\xd9"
    assert detect_image_type(raw) == "image/jpeg"
    assert read_image_size(raw) == (200, 100)


def test_read_webp_vp8x_size():
    # VP8X extended header: canvas width/height are stored as (value - 1) in 24-bit LE.
    vp8x = (
        b"VP8X"
        + struct.pack("<I", 10)
        + b"\x00\x00\x00\x00"
        + (359).to_bytes(3, "little")
        + (59).to_bytes(3, "little")
    )
    raw = b"RIFF" + struct.pack("<I", 4 + len(vp8x)) + b"WEBP" + vp8x
    assert detect_image_type(raw) == "image/webp"
    assert read_image_size(raw) == (360, 60)


def test_read_size_refuses_garbage():
    assert read_image_size(b"") is None
    assert read_image_size(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>") is None
    assert read_image_size(b"\x89PNG\r\n\x1a\n") is None  # truncated
