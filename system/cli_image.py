"""One bounded, in-memory attachment for local vision or reviewed CLI requests."""
import base64
import hashlib
import struct
import zlib
from dataclasses import dataclass


MAX_BYTES = 4 * 1024 * 1024
MAX_BASE64 = ((MAX_BYTES + 2) // 3) * 4
INVALID = "Choose one valid still PNG or JPEG up to 4 MiB and 4096 × 4096 pixels."


@dataclass(frozen=True)
class Image:
    mime: str
    data: bytes

    def encoded(self):
        return base64.b64encode(self.data).decode("ascii")

    def fingerprint(self):
        return [self.mime, hashlib.sha256(self.data).hexdigest()]


def _dimensions(width, height):
    if not (0 < width <= 4096 and 0 < height <= 4096):
        raise ValueError(INVALID)


def _png(raw):
    offset = 8
    pixels = False
    while offset + 12 <= len(raw):
        size, kind = struct.unpack_from(">I4s", raw, offset)
        end = offset + 8 + size
        if end + 4 > len(raw) or zlib.crc32(raw[offset+4:end]) != int.from_bytes(raw[end:end+4], "big"):
            break
        if offset == 8:
            if kind != b"IHDR" or size != 13:
                break
            _dimensions(*struct.unpack_from(">II", raw, offset + 8))
        elif kind in (b"IHDR", b"acTL", b"fcTL", b"fdAT"):
            break
        elif kind == b"IDAT" and size:
            pixels = True
        elif kind == b"IEND":
            if not size and pixels and end + 4 == len(raw):
                return "image/png"
            break
        offset = end + 4
    raise ValueError(INVALID)


def _jpeg(raw):
    # Walk length-prefixed markers, skipping escaped scan bytes and restart markers.
    offset = 2
    frame = scan = False
    while offset + 1 < len(raw):
        if raw[offset] != 0xff:
            break
        offset += 1
        while offset < len(raw) and raw[offset] == 0xff:
            offset += 1
        if offset == len(raw):
            break
        marker = raw[offset]
        offset += 1
        if marker == 0xd9:
            if scan and offset == len(raw):
                return "image/jpeg"
            break
        if scan and (marker == 0 or 0xd0 <= marker <= 0xd7):
            offset = raw.find(b"\xff", offset)
            if offset < 0:
                break
            continue
        size = int.from_bytes(raw[offset:offset+2], "big")
        if size < 2 or offset + size > len(raw):
            break
        if marker in (0xc0, 0xc1, 0xc2):
            if frame or size < 11:
                break
            _dimensions(*struct.unpack_from(">HH", raw, offset + 3))
            frame = True
        elif marker == 0xda:
            if not frame or size < 8:
                break
            scan = True
            offset = raw.find(b"\xff", offset + size)
            if offset < 0:
                break
            continue
        elif marker not in (0xc4, 0xdb, 0xdd, 0xfe) and not 0xe0 <= marker <= 0xef:
            break
        offset += size
    raise ValueError(INVALID)


def parse(value):
    if not isinstance(value, str) or len(value) > MAX_BASE64:
        raise ValueError(INVALID)
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError:
        raise ValueError(INVALID) from None
    if len(raw) > MAX_BYTES or base64.b64encode(raw).decode("ascii") != value:
        raise ValueError(INVALID)
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return Image(_png(raw), raw)
    if raw.startswith(b"\xff\xd8"):
        return Image(_jpeg(raw), raw)
    raise ValueError(INVALID)
