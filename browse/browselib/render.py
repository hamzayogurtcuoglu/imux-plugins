"""The screen as cells: the page's pixels as half blocks, its text over them as
text, the browser's own bars and panels on top; drawn by changes only."""

import unicodedata
from typing import Dict, List, Optional, Sequence, Tuple

RGB = Tuple[int, int, int]
# A cell: (character, foreground, background, attributes). An empty string
# is the second half of a wide character.
Cell = Tuple[str, Optional[RGB], Optional[RGB], int]

BOLD, ITALIC, UNDERLINE, DIM, REVERSE = 1, 2, 4, 8, 16
WHITE: RGB = (255, 255, 255)
BLACK: RGB = (0, 0, 0)


def width(ch: str) -> int:
    """Cells a character takes: 0 (combining), 1 or 2 (wide)."""
    if not ch:
        return 0
    o = ord(ch[0])
    if o < 0x300:
        return 1
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def text_width(s: str) -> int:
    return sum(width(c) for c in s)


def cut(s: str, n: int, ellipsis: str = "…") -> str:
    """s cut to n cells, an ellipsis at the end when cut."""
    if text_width(s) <= n:
        return s
    out, w = [], 0
    for c in s:
        cw = width(c)
        if w + cw > n - 1:
            break
        out.append(c)
        w += cw
    return "".join(out) + ellipsis


def blend(a: RGB, b: RGB, t: float) -> RGB:
    """a moved toward b by t (0..1)."""
    return (int(a[0] + (b[0] - a[0]) * t), int(a[1] + (b[1] - a[1]) * t), int(a[2] + (b[2] - a[2]) * t))


def luminance(c: RGB) -> float:
    def ch(v: int) -> float:
        v2 = v / 255
        return v2 / 12.92 if v2 <= 0.03928 else ((v2 + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def contrast(a: RGB, b: RGB) -> float:
    la, lb = luminance(a), luminance(b)
    if la < lb:
        la, lb = lb, la
    return (la + 0.05) / (lb + 0.05)


def readable(fg: RGB, bg: RGB, least: float = 2.2) -> RGB:
    """fg, or black or white when fg is too close to bg to be read (text
    drawn over a picture, or over a background the cell averaged away)."""
    if contrast(fg, bg) >= least:
        return fg
    return BLACK if luminance(bg) > 0.4 else WHITE


class Grid:
    def __init__(self, cols: int, rows: int, bg: RGB = WHITE):
        self.cols, self.rows = cols, rows
        self.cells: List[Cell] = [(" ", None, bg, 0)] * (cols * rows)

    def get(self, x: int, y: int) -> Cell:
        return self.cells[y * self.cols + x]

    def set(self, x: int, y: int, cell: Cell) -> None:
        if 0 <= x < self.cols and 0 <= y < self.rows:
            self.cells[y * self.cols + x] = cell

    def fill(self, x: int, y: int, w: int, h: int, bg: RGB, fg: Optional[RGB] = None, attrs: int = 0) -> None:
        for yy in range(max(y, 0), min(y + h, self.rows)):
            row = yy * self.cols
            for xx in range(max(x, 0), min(x + w, self.cols)):
                self.cells[row + xx] = (" ", fg, bg, attrs)

    def text(self, x: int, y: int, s: str, fg: Optional[RGB], bg: Optional[RGB], attrs: int = 0,
             limit: Optional[int] = None) -> int:
        """Writes s from x (cut at limit, a column); returns the column after it."""
        if not 0 <= y < self.rows:
            return x
        end = self.cols if limit is None else min(limit, self.cols)
        for ch in s:
            w = width(ch)
            if w == 0:
                continue
            if ch in "\t\r\n":
                ch, w = " ", 1
            if x + w > end:
                break
            if x >= 0:
                cbg = bg if bg is not None else self.get(x, y)[2]
                self.set(x, y, (ch, fg, cbg, attrs))
                if w == 2 and x + 1 < self.cols:
                    self.set(x + 1, y, ("", fg, cbg, attrs))
            x += w
        return x

    def tint(self, x: int, y: int, w: int, h: int, color: RGB, t: float) -> None:
        for yy in range(max(y, 0), min(y + h, self.rows)):
            for xx in range(max(x, 0), min(x + w, self.cols)):
                ch, fg, bg, a = self.get(xx, yy)
                self.set(xx, yy, (ch, blend(fg, color, t) if fg else fg, blend(bg or WHITE, color, t), a))


class Pixels:
    """A frame's pixels (RGB bytes) read as cells."""

    def __init__(self, w: int, h: int, rgb: bytes):
        self.w, self.h, self.rgb = w, h, rgb

    def blocks(self, cols: int, rows: int) -> List[Tuple[RGB, RGB]]:
        """For each cell, the colours of its top and bottom halves."""
        w, h, px = self.w, self.h, self.rgb
        out: List[Tuple[RGB, RGB]] = []
        if not w or not h or len(px) < w * h * 3:
            return [(WHITE, WHITE)] * (cols * rows)
        xs = [(int(c * w / cols), max(int((c + 1) * w / cols), int(c * w / cols) + 1)) for c in range(cols)]
        for r in range(rows):
            y0 = int(r * h / rows)
            y2 = max(int((r + 1) * h / rows), y0 + 1)
            y1 = max((y0 + y2) // 2, y0 + 1) if y2 - y0 > 1 else y0
            for x0, x1 in xs:
                x1 = min(x1, w)
                out.append((self._avg(px, w, x0, x1, y0, max(y1, y0 + 1)), self._avg(px, w, x0, x1, y1, min(y2, h))))
        return out

    @staticmethod
    def _avg(px: bytes, w: int, x0: int, x1: int, y0: int, y1: int) -> RGB:
        r = g = b = n = 0
        for y in range(y0, y1):
            base = (y * w + x0) * 3
            seg = px[base:base + (x1 - x0) * 3]
            r += sum(seg[0::3])
            g += sum(seg[1::3])
            b += sum(seg[2::3])
            n += x1 - x0
        if not n:
            return WHITE
        return (r // n, g // n, b // n)


def steady(old: Optional[Sequence[Tuple[RGB, RGB]]], new: List[Tuple[RGB, RGB]], tol: int = 9) -> List[Tuple[RGB, RGB]]:
    """new, with each cell whose halves moved no more than tol (over their
    three channels) kept as it was in old: a frame differs a little from the
    one before it (Chrome sends one while a screenshot is taken), and a cell
    written again for nothing is a write, and takes away an image beside it
    (the engine writes again the cells between two it writes)."""
    if not old or len(old) != len(new):
        return new
    out = []
    for o, n in zip(old, new):
        (a, b), (c, d) = o, n
        if (abs(a[0] - c[0]) + abs(a[1] - c[1]) + abs(a[2] - c[2]) <= tol
                and abs(b[0] - d[0]) + abs(b[1] - d[1]) + abs(b[2] - d[2]) <= tol):
            out.append(o)
        else:
            out.append(n)
    return out


def page_cells(grid: Grid, top: int, rows: int, blocks: Sequence[Tuple[RGB, RGB]]) -> None:
    """The page's pixels into rows top.. of grid, a half block a cell."""
    cols = grid.cols
    for r in range(min(rows, grid.rows - top)):
        base = (top + r) * cols
        for c in range(cols):
            t, b = blocks[r * cols + c]
            if t == b or (abs(t[0] - b[0]) + abs(t[1] - b[1]) + abs(t[2] - b[2]) < 12):
                grid.cells[base + c] = (" ", None, t, 0)
            else:
                grid.cells[base + c] = ("▀", t, b, 0)


def cell_bg(grid: Grid, x: int, y: int) -> RGB:
    ch, fg, bg, _ = grid.get(x, y)
    if ch == "▀" and fg and bg:
        return blend(fg, bg, 0.5)
    return bg or WHITE


def style_attrs(flags: int) -> int:
    a = 0
    if flags & 1:
        a |= BOLD
    if flags & 8:
        a |= ITALIC
    if flags & 6:  # a link or underlined
        a |= UNDERLINE
    return a


def page_text(grid: Grid, top: int, rows: int, snap: Dict, cw: float, ch: float) -> None:
    """The snapshot's text over the pixels: each run where it is on the page,
    a run pushed right when it would overwrite the one before it."""
    styles = snap.get("styles") or []
    runs = []
    for r in snap.get("runs") or []:
        x, y, w, h, text, st = r[:6]
        cutx = r[6] if len(r) > 6 else 0
        row = int((y + h / 2) // ch)
        if 0 <= row < rows and text:
            runs.append((row, x, w, text, st, cutx))
    runs.sort(key=lambda r: (r[0], r[1]))
    free: Dict[int, int] = {}
    end_px: Dict[int, float] = {}
    for row, x, w, text, st, cutx in runs:
        col = int(round(x / cw))
        nf = free.get(row, 0)
        if row in end_px:
            # Where it starts from the run before it on the row: touching it
            # (a comma after a link), a word space after it, or further, as
            # far as the page has it (a table's next column).
            gap = x - end_px[row]
            if -cw * max(4, len(text)) < gap < cw * 0.35:
                col = nf
            elif cw * 0.35 <= gap < cw * 2.5:
                col = nf + 1
            elif col <= nf and gap > -cw * max(4, len(text)):
                col = nf + 1
        if col >= grid.cols:
            continue
        s = styles[st] if 0 <= st < len(styles) else (0, 0, 0, 1, 0)
        fg0 = (s[0], s[1], s[2])
        attrs = style_attrs(s[4])
        y = top + row
        cx = max(col, 0)
        end = grid.cols
        if cutx:  # the page hides the rest (an overflow, often with an ellipsis)
            end = min(end, max(int(cutx // cw), col + 1))
            if text_width(text) > end - cx:
                text = cut(text, max(end - cx, 1))
        for chh in text:
            wd = width(chh)
            if wd == 0:
                continue
            if cx + wd > end:
                break
            bg = cell_bg(grid, cx, y)
            fg = fg0 if s[3] >= 0.99 else blend(bg, fg0, max(s[3], 0.3))
            fg = readable(fg, bg)
            grid.set(cx, y, (chh, fg, bg, attrs))
            if wd == 2 and cx + 1 < grid.cols:
                grid.set(cx + 1, y, ("", fg, bg, attrs))
            cx += wd
        if cx >= nf:
            free[row] = cx
            end_px[row] = x + w


def page_fields(grid: Grid, top: int, rows: int, snap: Dict, cw: float, ch: float) -> None:
    styles = snap.get("styles") or []
    for x, y, w, h, kind, text, st, extra in snap.get("fields") or []:
        s = styles[st] if 0 <= st < len(styles) else (0, 0, 0, 1, 0)
        fg0 = (s[0], s[1], s[2])
        col = int(round(x / cw))
        row = int((y + min(h, ch * 1.5) / 2) // ch)
        if kind in ("checkbox", "radio"):
            col = int((x + w / 2) // cw)
            row = int((y + h / 2) // ch)
        if not 0 <= row < rows or col >= grid.cols:
            continue
        yy = top + row
        bg = cell_bg(grid, max(col, 0), yy)
        fg = readable(fg0, bg)
        span = max(int(round(w / cw)), 1)
        if kind == "checkbox":
            grid.text(col, yy, "☑" if text else "☐", fg, bg, BOLD)
        elif kind == "radio":
            grid.text(col, yy, "◉" if text else "○", fg, bg, BOLD)
        elif kind == "button":
            label = cut(text, span)
            off = max((span - text_width(label)) // 2, 0)
            grid.text(col + off, yy, label, fg, None, BOLD, limit=col + span)
        elif kind == "select":
            grid.text(col, yy, cut(text, max(span - 2, 1)), fg, None, 0, limit=col + span)
            if span >= 2:
                grid.text(col + span - 2, yy, " ▾", fg, None, 0, limit=col + span)
        elif kind == "alt":
            grid.text(col, yy, cut("[" + text + "]", span), fg, None, ITALIC, limit=col + span)
        elif kind in ("input", "textarea"):
            color = blend(bg, fg, 0.55) if extra else fg
            lines = text.split("\n") if kind == "textarea" else [text]
            nrows = max(int(h // ch), 1) if kind == "textarea" else 1
            for i, line in enumerate(lines[:nrows]):
                if 0 <= row + i < rows:
                    grid.text(col, yy + i, line if text_width(line) <= span else line[-span:] if not extra else cut(line, span),
                              color, None, ITALIC if extra else 0, limit=col + span)


# Pictures smaller than this (cells) stay pixels in the text view: icons and
# logos, which a box with a cut word would only hide.
PIC_MIN = (12, 4)


def pic_rects(snap: Dict, cw: float, ch: float, cols: int, rows: int):
    """The snapshot's pictures as cell rectangles in the view, biggest first:
    (kind, label, c0, r0, c1, r1), c1 and r1 past the end (the cells mostly
    inside; pictures.sixel_rects is where a sixel image goes)."""
    out = []
    for p in snap.get("pics") or []:
        x, y, w, h, label, kind = p[:6]
        c0, r0 = int(round(x / cw)), int(round(y / ch))
        c1, r1 = int(round((x + w) / cw)), int(round((y + h) / ch))
        c0, r0, c1, r1 = max(c0, 0), max(r0, 0), min(c1, cols), min(r1, rows)
        if c1 > c0 and r1 > r0:
            out.append((kind, label, c0, r0, c1, r1))
    out.sort(key=lambda r: -(r[4] - r[2]) * (r[5] - r[3]))
    return out


def page_pictures(grid: Grid, top: int, rows: int, snap: Dict, cw: float, ch: float, skip=()) -> None:
    """The text view (D200): a picture of the page as a box of its own colour
    with what it shows, not a blur of half blocks; icons, another page in a
    frame and the kinds in skip stay as they are."""
    rects = pic_rects(snap, cw, ch, grid.cols, rows)
    for kind, label, c0, r0, c1, r1 in reversed(rects):  # the small ones over the big
        if kind == "frame" or kind in skip or c1 - c0 < PIC_MIN[0] or r1 - r0 < PIC_MIN[1]:
            continue
        cells = [cell_bg(grid, x, top + y) for y in range(r0, r1) for x in range(c0, c1)]
        n = len(cells)
        avg = (sum(c[0] for c in cells) // n, sum(c[1] for c in cells) // n, sum(c[2] for c in cells) // n)
        bg = blend(avg, (128, 128, 128), 0.15)
        grid.fill(c0, top + r0, c1 - c0, r1 - r0, bg)
        name = {"video": "video", "canvas": "drawing", "svg": "picture", "bg": "picture"}.get(kind, "picture")
        text = cut("▣ " + (label or name), c1 - c0 - (2 if c1 - c0 > 6 else 0))
        x = c0 + (1 if c1 - c0 > 6 else 0)
        y = top + r0 + (r1 - r0 - 1) // 2
        grid.text(x, y, text, readable(blend(bg, BLACK if luminance(bg) > 0.4 else WHITE, 0.7), bg, 3.0), bg, ITALIC)


def page_boxes(grid: Grid, top: int, rows: int, boxes, cw: float, ch: float, color: RGB, t: float) -> None:
    """Rectangles (page px) tinted: find's matches, the element picked."""
    for b in boxes:
        x, y, w, h = b[:4]
        c0, c1 = int(x // cw), int(max((x + w) // cw, x // cw + 1))
        r0, r1 = int(y // ch), int(max((y + h) // ch, y // ch + 1))
        r0, r1 = max(r0, 0), min(r1, rows)
        grid.tint(c0, top + r0, c1 - c0, r1 - r0, color, t)


def highlight(grid: Grid, top: int, rows: int, query: str, current: Optional[Tuple[float, float]],
              cw: float, ch: float, all_color: RGB, on_color: RGB) -> int:
    """Tints every place query is in the text as drawn (so the marks sit on
    the letters); the one nearest current (page px) in its colour. Returns
    how many were marked."""
    q = query.lower()
    if not q:
        return 0
    marks = []
    for r in range(min(rows, grid.rows - top)):
        y = top + r
        cells = grid.cells[y * grid.cols:(y + 1) * grid.cols]
        line = "".join(c[0] if c[0] else "\0" for c in cells).lower()
        i = line.find(q)
        while i >= 0:
            marks.append((r, i))
            i = line.find(q, i + len(q))
    on = None
    if current and marks:
        cr, cc = (current[1] // ch), current[0] / cw
        on = min(marks, key=lambda m: (abs(m[0] - cr) * 1000 + abs(m[1] - cc)))
    for m in marks:
        grid.tint(m[1], top + m[0], len(q), 1, on_color if m == on else all_color, 0.7 if m == on else 0.5)
    return len(marks)


def caret_cell(snap: Dict, cw: float, ch: float) -> Optional[Tuple[int, int]]:
    c = snap.get("caret")
    if not c:
        return None
    chars, line, x, y, lh, _ = c
    if chars < 0:
        return int(round(x / cw)), int((y + lh / 2) // ch)
    return int(round(x / cw)) + chars, int((y + line * lh + lh / 2) // ch)


def sgr(fg: Optional[RGB], bg: Optional[RGB], attrs: int) -> str:
    out = ["0"]
    if attrs & BOLD:
        out.append("1")
    if attrs & DIM:
        out.append("2")
    if attrs & ITALIC:
        out.append("3")
    if attrs & UNDERLINE:
        out.append("4")
    if attrs & REVERSE:
        out.append("7")
    if fg is not None:
        out.append("38;2;%d;%d;%d" % fg)
    if bg is not None:
        out.append("48;2;%d;%d;%d" % bg)
    return "\x1b[" + ";".join(out) + "m"


def diff(old: Optional[Grid], new: Grid) -> str:
    """Escape sequences turning the screen old into new (all of it when old
    is None or of another size), as one synchronized update."""
    out: List[str] = ["\x1b[?2026h"]
    full = old is None or old.cols != new.cols or old.rows != new.rows
    if full:
        out.append("\x1b[0m\x1b[H\x1b[2J")
    cur_style = None
    cx = cy = -1
    cols = new.cols
    for y in range(new.rows):
        base = y * cols
        for x in range(cols):
            cell = new.cells[base + x]
            if not full and old.cells[base + x] == cell:  # type: ignore[union-attr]
                continue
            ch, fg, bg, attrs = cell
            if ch == "":
                continue  # drawn with the wide character before it
            if (cx, cy) != (x, y):
                out.append("\x1b[%d;%dH" % (y + 1, x + 1))
            style = (fg, bg, attrs)
            if style != cur_style:
                out.append(sgr(fg, bg, attrs))
                cur_style = style
            out.append(ch)
            w = width(ch)
            cx, cy = x + w, y
    out.append("\x1b[0m\x1b[?2026l")
    return "".join(out) if len(out) > 2 or full else ""
