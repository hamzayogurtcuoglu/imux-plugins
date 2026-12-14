"""A small PNG decoder: 8-bit RGB, RGBA, grey and grey+alpha, not interlaced.

Chrome's screencast frames are such PNGs; the standard library has zlib but
no image decoder. Pixels come out as RGB bytes (alpha laid over white).
"""

import struct
import zlib
from typing import Optional, Tuple

SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}  # colour type -> channels


class PNGError(ValueError):
    pass


def decode(data: bytes, rows: Optional[int] = None) -> Tuple[int, int, bytes]:
    """(width, height, RGB bytes) of the PNG data; only its first rows when
    rows says how many (the pictures of a screenshot of the whole view are
    seldom at its bottom)."""
    if not data.startswith(SIGNATURE):
        raise PNGError("not a PNG")
    pos = len(SIGNATURE)
    width = height = depth = ctype = interlace = None
    idat = []
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if width is None:
        raise PNGError("no IHDR")
    if depth != 8 or ctype not in CHANNELS or interlace:
        raise PNGError("unsupported PNG (depth %s, colour type %s, interlace %s)" % (depth, ctype, interlace))
    ch = CHANNELS[ctype]
    if rows is not None:
        height = max(min(height, rows), 0)
    stride = width * ch
    need = (stride + 1) * height
    raw = zlib.decompressobj().decompress(b"".join(idat), need) if need else b""
    if len(raw) < need:
        raise PNGError("short image data")
    px = unfilter(raw, width, height, ch)
    return width, height, to_rgb(px, ch)


def unfilter(raw: bytes, width: int, height: int, ch: int) -> bytearray:
    stride = width * ch
    out = bytearray(stride * height)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += stride + 1
        if ftype == 0:
            pass
        elif ftype == 1:  # Sub
            for i in range(ch, stride):
                line[i] = (line[i] + line[i - ch]) & 0xFF
        elif ftype == 2:  # Up
            line = bytearray((a + b) & 0xFF for a, b in zip(line, prev))
        elif ftype == 3:  # Average
            for i in range(stride):
                left = line[i - ch] if i >= ch else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(stride):
                a = line[i - ch] if i >= ch else 0
                b = prev[i]
                c = prev[i - ch] if i >= ch else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = c
                line[i] = (line[i] + pr) & 0xFF
        else:
            raise PNGError("bad filter %d" % ftype)
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return out


def to_rgb(px: bytearray, ch: int) -> bytes:
    if ch == 3:
        return bytes(px)
    n = len(px) // ch
    out = bytearray(n * 3)
    if ch == 4:
        r, g, b, a = px[0::4], px[1::4], px[2::4], px[3::4]
        if all(v == 255 for v in a):
            out[0::3], out[1::3], out[2::3] = r, g, b
            return bytes(out)
        for i in range(n):
            al = a[i]
            out[i * 3] = (r[i] * al + 255 * (255 - al)) // 255
            out[i * 3 + 1] = (g[i] * al + 255 * (255 - al)) // 255
            out[i * 3 + 2] = (b[i] * al + 255 * (255 - al)) // 255
        return bytes(out)
    if ch == 1:
        out[0::3] = out[1::3] = out[2::3] = px
        return bytes(out)
    grey, a = px[0::2], px[1::2]
    for i in range(n):
        v = (grey[i] * a[i] + 255 * (255 - a[i])) // 255
        out[i * 3] = out[i * 3 + 1] = out[i * 3 + 2] = v
    return bytes(out)


def encode(width: int, height: int, rgb: bytes) -> bytes:
    """An RGB PNG (filter None): for tests and a screenshot's fallback."""
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    return SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
