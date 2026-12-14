"""Pictures as sixel (D200): a page's pictures drawn as pictures in a
terminal that shows sixel, through an engine that keeps them (i-mux-core
C12.19). Pure Python, a fixed palette with ordered dithering: no colour
search per pixel, so a picture the size of a terminal is encoded in a
fraction of a second."""

import re
from typing import List, Tuple

# The palette: 6 levels of red, 7 of green (the eye sees green best), 6 of
# blue: 252 colours, each pixel's index computed, not searched.
R_LEVELS, G_LEVELS, B_LEVELS = 6, 7, 6
COLORS = R_LEVELS * G_LEVELS * B_LEVELS

# A 4x4 Bayer matrix, its thresholds centred on 0 (-0.47 .. 0.47).
_BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5]
_THRESH = [(v + 0.5) / 16 - 0.5 for v in _BAYER]

# Images bigger than this are not encoded (a cap before any work).
MAX_PIXELS = 4096 * 4096


def _level_table(levels: int) -> List[List[int]]:
    """For each dither threshold, each 0..255 value's level index."""
    step = 255 / (levels - 1)
    out = []
    for t in _THRESH:
        row = []
        for v in range(256):
            q = int(v / step + 0.5 + t)
            row.append(min(max(q, 0), levels - 1))
        out.append(row)
    return out


_RT, _GT, _BT = _level_table(R_LEVELS), _level_table(G_LEVELS), _level_table(B_LEVELS)


def palette() -> List[Tuple[int, int, int]]:
    """The palette's colours in 0..100 (sixel's scale), in index order."""
    out = []
    for r in range(R_LEVELS):
        for g in range(G_LEVELS):
            for b in range(B_LEVELS):
                out.append((round(r * 100 / (R_LEVELS - 1)), round(g * 100 / (G_LEVELS - 1)),
                            round(b * 100 / (B_LEVELS - 1))))
    return out


_PALETTE = palette()
_RUN = re.compile(rb"(.)\1{3,}")
_SIX = bytes(63 + (v & 63) for v in range(256))  # a column's bits -> its sixel character


def indices(w: int, h: int, rgb: bytes) -> bytearray:
    """Each pixel's palette index, dithered."""
    out = bytearray(w * h)
    gm, bm = G_LEVELS * B_LEVELS, B_LEVELS
    i = 0
    for y in range(h):
        trow = (y & 3) * 4
        base = y * w * 3
        for x in range(w):
            t = trow + (x & 3)
            o = base + x * 3
            out[i] = _RT[t][rgb[o]] * gm + _GT[t][rgb[o + 1]] * bm + _BT[t][rgb[o + 2]]
            i += 1
    return out


def encode(w: int, h: int, rgb: bytes) -> str:
    """The picture (w x h, RGB bytes) as a sixel sequence: DCS q … ST. Raster
    attributes give its size, so the terminal knows it before the data."""
    if w <= 0 or h <= 0 or w * h > MAX_PIXELS or len(rgb) < w * h * 3:
        raise ValueError("no picture to encode")
    ix = indices(w, h, rgb)
    used = sorted(set(ix))
    parts = ['\x1bP0;1;0q"1;1;%d;%d' % (w, h)]
    for c in used:
        r, g, b = _PALETTE[c]
        parts.append("#%d;2;%d;%d;%d" % (c, r, g, b))
    for band in range(0, h, 6):
        rows = min(6, h - band)
        # For each colour of the band, its columns' bits (a sixel is 63 + them).
        lines = {}
        for dy in range(rows):
            bit = 1 << dy
            start = (band + dy) * w
            row = ix[start:start + w]
            for x in range(w):
                c = row[x]
                line = lines.get(c)
                if line is None:
                    line = lines[c] = bytearray(w)
                line[x] |= bit
        first = True
        for c in sorted(lines):
            data = _RUN.sub(lambda m: b"!%d%s" % (len(m.group(0)), m.group(1)), bytes(lines[c]).translate(_SIX).rstrip(b"?"))
            parts.append(("" if first else "$") + "#%d" % c + data.decode("ascii"))
            first = False
        parts.append("-")
    parts.append("\x1b\\")
    return "".join(parts)
