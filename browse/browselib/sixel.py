"""Pictures as sixel (D200): a page's pictures drawn as pictures in a
terminal that shows sixel, through an engine that keeps them (i-mux-core
C12.19). Pure Python. Each picture gets a palette of its own (M175): its
exact colours when it has 255 or fewer (a logo, a diagram), else 255 found
by median cut on its colours at 5 bits a channel (a photo), every pixel
mapped by a table, not a search. The fixed 252-colour cube with ordered
dithering is kept for tests and as a fallback."""

import re
from collections import Counter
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


COLOURS = 255  # a picture's own palette at most (registers 0..254)


def _pct(v: float) -> int:
    return round(v * 100 / 255)


def quantize(w: int, h: int, rgb: bytes, colours: int = COLOURS) -> Tuple[bytearray, List[Tuple[int, int, int]]]:
    """The picture's own palette (in 0..100) and each pixel's index in it."""
    n = w * h
    rs, gs, bs = rgb[0:3 * n:3], rgb[1:3 * n:3], rgb[2:3 * n:3]
    exact = Counter(zip(rs, gs, bs))
    if len(exact) <= colours:
        cols = list(exact)
        where = {c: i for i, c in enumerate(cols)}
        return bytearray(map(where.__getitem__, zip(rs, gs, bs))), [(_pct(r), _pct(g), _pct(b)) for r, g, b in cols]
    keys = [(r >> 3) << 10 | (g >> 3) << 5 | (b >> 3) for r, g, b in zip(rs, gs, bs)]
    counts = Counter(keys)
    # Boxes of (r5, g5, b5, count); the one to split is the widest weighted by
    # its pixels, cut at its weighted median on its widest channel.
    boxes = [[((k >> 10) & 31, (k >> 5) & 31, k & 31, c) for k, c in counts.items()]]

    def spread(box):
        widths = [max(e[i] for e in box) - min(e[i] for e in box) for i in range(3)]
        ch = max(range(3), key=widths.__getitem__)
        return widths[ch], ch

    info = [spread(boxes[0]) + (sum(e[3] for e in boxes[0]),)]
    while len(boxes) < colours:
        best, score = -1, 0
        for i, (width, _, total) in enumerate(info):
            if width > 0 and width * total > score:
                best, score = i, width * total
        if best < 0:
            break
        box, (_, ch, total) = boxes[best], info[best]
        box.sort(key=lambda e: e[ch])
        half, acc, cut = total / 2, 0, 1
        for j, e in enumerate(box):
            acc += e[3]
            if acc >= half:
                cut = min(max(j + 1, 1), len(box) - 1)
                break
        a, b = box[:cut], box[cut:]
        boxes[best] = a
        info[best] = spread(a) + (sum(e[3] for e in a),)
        boxes.append(b)
        info.append(spread(b) + (sum(e[3] for e in b),))
    lut = bytearray(32768)
    pal = []
    for i, box in enumerate(boxes):
        total = sum(e[3] for e in box)
        r = sum((e[0] * 8 + 4) * e[3] for e in box) / total
        g = sum((e[1] * 8 + 4) * e[3] for e in box) / total
        b = sum((e[2] * 8 + 4) * e[3] for e in box) / total
        pal.append((_pct(r), _pct(g), _pct(b)))
        for e in box:
            lut[e[0] << 10 | e[1] << 5 | e[2]] = i
    return bytearray(map(lut.__getitem__, keys)), pal


def encode(w: int, h: int, rgb: bytes, fixed: bool = False) -> str:
    """The picture (w x h, RGB bytes) as a sixel sequence: DCS q … ST. Raster
    attributes give its size, so the terminal knows it before the data. Its
    own palette, or the fixed cube with dithering (fixed)."""
    if w <= 0 or h <= 0 or w * h > MAX_PIXELS or len(rgb) < w * h * 3:
        raise ValueError("no picture to encode")
    if fixed:
        ix, pal = indices(w, h, rgb), _PALETTE
    else:
        ix, pal = quantize(w, h, rgb)
    used = sorted(set(ix))
    parts = ['\x1bP0;1;0q"1;1;%d;%d' % (w, h)]
    for c in used:
        r, g, b = pal[c]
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
