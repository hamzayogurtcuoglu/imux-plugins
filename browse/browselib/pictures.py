"""A page's pictures (D200): as sixel images where the terminal and the engine
show them, else as boxes of their colour with what they show (the text
view), or as half blocks.

Sixel images sit on the screen's cells: writing a cell an image covers
removes the image (the engine keeps them as tmux does), so the cells under
an image are drawn plain and kept, and the image is sent again whenever a
cell under it was written, its picture changed or it moved.

The pixels come from one screenshot of the whole view, at the terminal's
pixels, the pictures cut from it: a screenshot of a part of the page makes
Chrome show the view zoomed to that part while it takes it, and the
screencast sends that zoomed view as a frame (the page drawn in pieces).
An image is made for the cell size the engine sizes it with (a pane's
pixels, as the engine gives them): one made for another size would take
more lines than it covers, and an image that reaches the last line scrolls
the whole pane."""

import base64
import math
import os
import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

from . import png, render, sixel, term
from .render import Grid

MODES = ("auto", "boxes", "pixels", "sixel")
MAX_IMAGES = 12  # a page's images at most: the engine keeps 20 for all its panes, the oldest go
EDGE = 0.15      # how much of an edge cell a picture covers for its image to take that cell
FILL_NOISE = 48  # how far the colour of the cells under a shown image moves and they stay (the
                 # screencast's noise): writing them again removes the image, and it is sent again
DEFAULT_CELL_PX = (10, 20)
REFRESH = 1.0  # seconds between two captures of a picture whose pixels changed
SIG_NOISE = 24  # how far a cell under a picture moves and it is the same picture (the screencast's noise)
RETRY = 1.0    # seconds before a picture that could not be cut is asked again
SCALE = (0.5, 2.0)  # a screenshot's pixels a CSS px: half at least, twice at most
ENGINE_EVERY = 5.0  # seconds between two questions to the engine (another terminal may attach)
SENTINEL = ("\x00", None, None, 0)


def sig_differs(a, b) -> bool:
    """Whether what the screencast shows of a picture changed (sig: its cells'
    colours): a cell moved more than SIG_NOISE. Frames differ a little, one
    made while a screenshot was taken too: noise is not a new picture, or
    each capture would ask for the next one."""
    if not isinstance(a, tuple) or not isinstance(b, tuple) or len(a) != len(b):
        return a != b
    return any(abs(p[0] - q[0]) + abs(p[1] - q[1]) + abs(p[2] - q[2]) > SIG_NOISE for p, q in zip(a, b))


class Want:
    """A picture to show as sixel: its cells, the page px it covers, and what
    the screencast shows of it (sig: when that changes, the picture did)."""

    def __init__(self, key, c0: int, r0: int, c1: int, r1: int, clip: Tuple[float, float, float, float], fill, sig=None):
        self.key, self.c0, self.r0, self.c1, self.r1, self.clip, self.fill = key, c0, r0, c1, r1, clip, fill
        self.sig = sig


class Job:
    """A picture's pixels to get, for the cell size cell (pixels)."""

    def __init__(self, key, sid, clip: Tuple[float, float, float, float], cell: Tuple[int, int], cols: int, rows: int, sig=None):
        self.key, self.sid, self.clip, self.cell, self.cols, self.rows, self.sig = key, sid, clip, cell, cols, rows, sig

    @property
    def size(self) -> Tuple[int, int]:
        return self.cols * self.cell[0], self.rows * self.cell[1]


def crop(w: int, rgb: bytes, x0: int, y0: int, x1: int, y1: int) -> bytes:
    """The part x0..x1, y0..y1 of RGB bytes w pixels wide."""
    stride = w * 3
    return b"".join(rgb[y * stride + x0 * 3:y * stride + x1 * 3] for y in range(y0, y1))


def cut(w: int, h: int, view: Tuple[float, float], scale: float, clip: Tuple[float, float, float, float]):
    """Where a clip (page CSS px) is in a screenshot of the view at page
    position view, scale pixels a CSS px, w x h: (x0, y0, x1, y1), or None
    when it is not all in it (the page scrolled since)."""
    x, y, cw, ch = clip
    fx0, fy0 = (x - view[0]) * scale, (y - view[1]) * scale
    fx1, fy1 = fx0 + cw * scale, fy0 + ch * scale
    if fx0 < -1 or fy0 < -1 or fx1 > w + 1 or fy1 > h + 1:
        return None
    x0, y0 = max(int(round(fx0)), 0), max(int(round(fy0)), 0)
    x1, y1 = min(int(round(fx1)), w), min(int(round(fy1)), h)
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return x0, y0, x1, y1


def sixel_rects(snap: Dict, cw: float, ch: float, cols: int, rows: int,
                text: Callable[[int, int], bool] = lambda c, r: False) -> List[List[Tuple[int, int, int, int]]]:
    """The cells each picture's image may go on, biggest picture first: for
    each, the choices from the most cells to the fewest. The cells wholly
    inside the picture are always its (text drawn there is covered); a cell
    its edge crosses is too where the picture covers enough of it and no text
    is drawn there (text(column, row), of the view's cells, says): the
    screenshot has what is around the picture, so its edges are sharp, not
    half blocks of it. A smaller choice is for when another picture is there."""

    def covers(a0: float, a1: float, lo: float, hi: float) -> float:
        return min(a1, hi) - max(a0, lo)

    out = []
    for p in snap.get("pics") or []:
        x, y, w, h = (float(v) for v in p[:4])
        if w <= 0 or h <= 0:
            continue
        tc0, tr0 = math.floor(x / cw), math.floor(y / ch)  # the cells it touches
        tc1, tr1 = math.ceil((x + w) / cw), math.ceil((y + h) / ch)
        ic0, ir0 = math.ceil(x / cw), math.ceil(y / ch)    # the cells wholly inside
        ic1, ir1 = math.floor((x + w) / cw), math.floor((y + h) / ch)
        sides = (
            [ic0] + ([tc0] if tc0 < ic0 and covers(x, x + w, tc0 * cw, (tc0 + 1) * cw) >= EDGE * cw else []),
            [ir0] + ([tr0] if tr0 < ir0 and covers(y, y + h, tr0 * ch, (tr0 + 1) * ch) >= EDGE * ch else []),
            [ic1] + ([tc1] if tc1 > ic1 and covers(x, x + w, (tc1 - 1) * cw, tc1 * cw) >= EDGE * cw else []),
            [ir1] + ([tr1] if tr1 > ir1 and covers(y, y + h, (tr1 - 1) * ch, tr1 * ch) >= EDGE * ch else []))

        def edges_free(c0: int, r0: int, c1: int, r1: int) -> bool:
            for r in range(r0, r1):
                if ir0 <= r < ir1:  # a row inside: the cells left and right of the inside
                    edge = list(range(c0, min(ic0, c1))) + list(range(max(ic1, c0), c1))
                else:
                    edge = list(range(c0, c1))
                if any(text(c, r) for c in edge):
                    return False
            return True

        choices = set()
        for c0 in sides[0]:
            for r0 in sides[1]:
                for c1 in sides[2]:
                    for r1 in sides[3]:
                        rect = (max(c0, 0), max(r0, 0), min(c1, cols), min(r1, rows))
                        if rect[2] > rect[0] and rect[3] > rect[1] and edges_free(*rect):
                            choices.add(rect)
        if choices:
            out.append(sorted(choices, key=lambda r: (-(r[2] - r[0]) * (r[3] - r[1]), r)))
    out.sort(key=lambda cs: -(cs[0][2] - cs[0][0]) * (cs[0][3] - cs[0][1]))
    return out


def resize(w: int, h: int, rgb: bytes, nw: int, nh: int) -> bytes:
    """Nearest-neighbour resize of RGB bytes."""
    if (w, h) == (nw, nh):
        return rgb
    xs = [min(int((x + 0.5) * w / nw), w - 1) * 3 for x in range(nw)]
    out = bytearray(nw * nh * 3)
    o = 0
    for y in range(nh):
        sy = min(int((y + 0.5) * h / nh), h - 1) * w * 3
        for sx in xs:
            p = sy + sx
            out[o:o + 3] = rgb[p:p + 3]
            o += 3
    return bytes(out)


class Pictures:
    """Mixed into the App."""

    def pic_init(self) -> None:
        mode = str(self.cfg.get("pictures") or "auto")
        self.pictures = mode if mode in MODES else "auto"
        self.sixel_ok = False
        self.cell_px: Optional[Tuple[int, int]] = term.cell_pixels()
        self.sixel_cache: Dict[Any, Dict[str, Any]] = {}  # key -> {seq, at, sig, new}
        self.sixel_shown: Dict[Any, Want] = {}           # on the screen now
        self.sixel_wanted: List[Want] = []
        self.sixel_jobs: "queue.Queue" = queue.Queue()
        self.sixel_pending: set = set()
        self.sixel_wake = 0.0  # when a paint was asked for, to capture a picture again
        self.in_engine = False  # the engine answered: its word decides, not DA1
        threading.Thread(target=self._pic_worker, name="pictures", daemon=True).start()
        threading.Thread(target=self._engine_watch, name="engine", daemon=True).start()

    def _engine_watch(self) -> None:
        """Asks the engine now and then whether the terminal a person looks
        through shows sixel (the engine answers a pane's DA1 for itself)."""
        while not getattr(self, "quit", False):
            v = term.ask_engine()
            if v is not None:
                self.post("call", self._engine_said, v)
            elif not self.in_engine and "TMUX" not in os.environ:
                return  # not in an engine: DA1 is the terminal's own answer
            time.sleep(ENGINE_EVERY)

    def _engine_said(self, v) -> None:
        self.in_engine = True
        if v.cell and not term.cell_pixels():
            self._cell_is(v.cell)  # the pane's own size in pixels decides where it says
        if v.sixel != self.sixel_ok:
            self.sixel_ok = v.sixel
            self.dirty = True

    def _cell_is(self, cell: Tuple[int, int]) -> bool:
        """A cell's size in pixels changed: the images made for the old one go
        (they would take another number of lines). Whether it changed."""
        if cell == self.cell_px:
            return False
        self.cell_px = cell
        self.sixel_cache.clear()
        self.dirty = True
        return True

    def pic_cell_check(self) -> bool:
        """In an engine: a pane's pixels are its cells' times the window's cell,
        the size the engine sizes images with (window_pane_send_resize). Asked
        of the pane itself (a call, no process), so a new size (another font,
        another terminal) is seen before an image is made or sent for the old
        one. Whether it changed."""
        if not (self.in_engine or os.environ.get("TMUX")):
            return False
        cell = term.cell_pixels()
        return bool(cell) and self._cell_is(cast(Tuple[int, int], cell))

    def pic_ask(self) -> None:
        """Asks the terminal whether it shows sixel and how big a cell is."""
        self.term.write("\x1b[c\x1b[16t")

    def pic_reply(self, r) -> None:
        if r.kind == "focus":
            if r.values and r.values[0] and self.sixel_shown:
                # Shown again (another window, a popup gone): the engine may have freed
                # its images (it keeps 20 for all its panes, the oldest go), so all of
                # it is drawn again, after a clear that frees what it still has.
                self.screen = None
                self.sixel_shown.clear()
                self.dirty = True
            return
        if self.in_engine or os.environ.get("TMUX"):
            return  # the engine's own answer, not the terminal's: ask_engine decides
        if r.kind == "da":
            ok = 4 in r.values
            if ok != self.sixel_ok:
                self.sixel_ok = ok
                self.dirty = True
        elif r.kind == "cell" and r.values[0] >= 8 and r.values[1] >= 4:
            self.cell_px = (r.values[1], r.values[0])

    def pic_mode(self) -> str:
        """boxes, pixels or sixel. Without sixel, pixels: a logo or a photo in
        half blocks is still recognisable, a box of one colour is not."""
        if self.pictures == "auto":
            return "sixel" if self.sixel_ok else "pixels"
        return self.pictures

    def cycle_pictures(self) -> None:
        order = ["boxes", "pixels"] + (["sixel"] if self.sixel_ok or self.pictures == "sixel" else [])
        cur = self.pic_mode()
        self.pictures = order[(order.index(cur) + 1) % len(order)] if cur in order else order[0]
        self.cfg["pictures"] = self.pictures
        names = {"boxes": "as boxes (sharp text)", "pixels": "as pixels", "sixel": "as pictures (sixel)"}
        self.say("Pictures %s" % names[self.pictures], self.ACCENT_COLOR)
        self.dirty = True

    # --- drawing ---------------------------------------------------------------------

    def pic_draw(self, g: Grid, top: int, rows: int, snap: Dict, cw: float, ch: float) -> None:
        """Over the page's pixels, under its text: the pictures as boxes."""
        if self.pic_mode() == "boxes":
            render.page_pictures(g, top, rows, snap, cw, ch)

    def pic_place(self, g: Grid, top: int, rows: int, snap: Dict, cw: float, ch: float, url: str) -> None:
        """Over the page's text: the cells sixel images go on, their edges
        only where no text was drawn (a cell of text is neither a space nor a
        half block of the pixels)."""
        self.sixel_wanted = []
        if self.pic_mode() != "sixel":
            return
        text = lambda c, r: g.get(c, top + r)[0] not in (" ", "▀")
        taken: List[Tuple[int, int, int, int]] = []
        for choices in sixel_rects(snap, cw, ch, g.cols, rows, text):
            if len(self.sixel_wanted) >= MAX_IMAGES:
                break
            # The most cells no other picture has: with its edges, else fewer of them.
            fits = [(c0, r0, c1, r1) for c0, r0, c1, r1 in choices if c1 - c0 >= 2 and r1 - r0 >= 1 and not any(
                c0 < b[2] and b[0] < c1 and r0 < b[3] and b[1] < r1 for b in taken)]
            if not fits:
                continue
            c0, r0, c1, r1 = fits[0]
            taken.append((c0, r0, c1, r1))
            cells = [render.cell_bg(g, x, top + y) for y in range(r0, r1) for x in range(c0, c1)]
            n = len(cells)
            fill = (sum(c[0] for c in cells) // n, sum(c[1] for c in cells) // n, sum(c[2] for c in cells) // n)
            # Page coordinates: where it is on the page, not in the view (the page may scroll).
            clip = (c0 * cw + snap.get("sx", 0), r0 * ch + snap.get("sy", 0), (c1 - c0) * cw, (r1 - r0) * ch)
            key = (url, c0, r0, c1, r1, round(snap.get("sy", 0)))
            shown = self.sixel_shown.get(key)
            if shown is not None and sum(abs(a - b) for a, b in zip(shown.fill, fill)) <= FILL_NOISE:
                fill = shown.fill
            self.sixel_wanted.append(Want(key, c0, top + r0, c1, top + r1, clip, fill, tuple(cells)))

    def pic_cover(self, g: Grid) -> None:
        """Plain cells under the sixel images, over any text drawn there."""
        for w in self.sixel_wanted:
            g.fill(w.c0, w.r0, w.c1 - w.c0, w.r1 - w.r0, w.fill)

    def pic_paint(self, old: Optional[Grid], g: Grid) -> Tuple[Optional[Grid], str]:
        """Before the diff: the old screen with the cells of images that go
        marked, so they are written (which removes them). After it: the
        images to send. Returns (the old screen to diff with, the images)."""
        plain = lambda w: all(g.get(x, y) == (" ", None, w.fill, 0) for y in range(w.r0, w.r1) for x in range(w.c0, w.c1))
        wanted = {w.key: w for w in self.sixel_wanted if plain(w)}  # not under a menu or a dialog
        gone = [w for k, w in self.sixel_shown.items() if k not in wanted]
        if gone and old is not None:
            cells = old.cells
            old = Grid(old.cols, old.rows)
            old.cells = list(cells)
            for w in gone:
                for y in range(w.r0, min(w.r1, old.rows)):
                    for x in range(w.c0, min(w.c1, old.cols)):
                        old.set(x, y, SENTINEL)
        for w in gone:
            self.sixel_shown.pop(w.key, None)
        if wanted and self.pic_cell_check():
            return old, ""  # made for another cell size: made again
        out = []
        now = time.time()
        for key, w in wanted.items():
            c = self.sixel_cache.get(key)
            wait = None if c is None else RETRY if not c["seq"] else REFRESH if sig_differs(c["sig"], w.sig) else None
            if c is None or (wait is not None and now - c["at"] > wait):
                self._pic_request(w)
            elif wait is not None:
                self._pic_wake(c["at"] + wait - now + 0.05)
            if c is None or not c["seq"] or w.r1 >= g.rows:
                continue  # nothing to show; or it would reach the last line, which scrolls the pane
            touched = old is None or key not in self.sixel_shown or c.get("new") or any(
                old.get(x, y) != g.get(x, y) for y in range(w.r0, w.r1) for x in range(w.c0, w.c1))
            if touched:
                out.append("\x1b[%d;%dH%s" % (w.r0 + 1, w.c0 + 1, c["seq"]))
                self.sixel_shown[key] = w
                c["new"] = False
        if len(self.sixel_cache) > 64:  # pictures no longer on the screen
            for k in list(self.sixel_cache)[:-32]:
                if k not in wanted:
                    del self.sixel_cache[k]
        return old, "".join(out)

    def _pic_wake(self, delay: float) -> None:
        """A paint in delay seconds, when a picture that changed (an icon loaded
        after it was captured) or could not be cut is due to be captured again:
        a page that keeps still paints nothing else."""
        now = time.time()
        later = getattr(self, "later", None)
        if later is None or getattr(self, "sixel_wake", 0.0) > now:
            return  # one is coming: that paint asks again if it must
        self.sixel_wake = now + delay
        later(delay, self._pic_woken)

    def _pic_woken(self) -> None:
        self.sixel_wake = 0.0
        self.dirty = True

    # --- the pictures' pixels --------------------------------------------------------

    def _pic_request(self, w: Want) -> None:
        if w.key in self.sixel_pending or not self.active:
            return
        self.sixel_pending.add(w.key)
        cell = cast(Tuple[int, int], self.cell_px or DEFAULT_CELL_PX)
        self.sixel_jobs.put(Job(w.key, self.active.sid, w.clip, cell, w.c1 - w.c0, w.r1 - w.r0, w.sig))

    def _pic_worker(self) -> None:
        while True:
            jobs = [self.sixel_jobs.get()]
            while True:  # all that wait: one screenshot for them
                try:
                    jobs.append(self.sixel_jobs.get_nowait())
                except queue.Empty:
                    break
            by_tab: Dict[Any, List[Job]] = {}
            for j in jobs:
                by_tab.setdefault(j.sid, []).append(j)
            for sid, js in by_tab.items():
                for j, seq in self._pic_capture(sid, js):
                    self.post("call", self._pic_ready, j, seq)

    def _pic_capture(self, sid, jobs: List[Job]) -> List[Tuple[Job, str]]:
        """One screenshot of the whole view, as the screencast shows it, and the
        pictures cut from it ("" for one not in the view now)."""
        try:
            vv = self.conn.call("Page.getLayoutMetrics", session=sid, timeout=5).get("cssVisualViewport") or {}
            view = (float(vv.get("pageX", 0)), float(vv.get("pageY", 0)))
            vw, vh = float(vv.get("clientWidth", 0)), float(vv.get("clientHeight", 0))
            if vw < 1 or vh < 1 or abs(float(vv.get("scale", 1)) - 1) > 0.01:
                return [(j, "") for j in jobs]
            scale = max(SCALE[0], min(SCALE[1], max(max(j.size[0] / j.clip[2], j.size[1] / j.clip[3]) for j in jobs)))
            # The whole view, the scale only changes its pixels: what the screencast
            # sends while Chrome takes it is still the view.
            r = self.conn.call("Page.captureScreenshot", {
                "format": "png", "optimizeForSpeed": True, "captureBeyondViewport": False,
                "clip": {"x": view[0], "y": view[1], "width": vw, "height": vh, "scale": scale}}, session=sid, timeout=10)
            bottom = max(j.clip[1] + j.clip[3] for j in jobs) - view[1]
            w, h, rgb = png.decode(base64.b64decode(r.get("data", "")), rows=int(bottom * scale) + 2)
        except Exception:
            return [(j, "") for j in jobs]
        out = []
        for j in jobs:
            part = cut(w, h, view, scale, j.clip)
            seq = ""
            if part:
                x0, y0, x1, y1 = part
                pw, ph = j.size
                try:
                    seq = sixel.encode(pw, ph, resize(x1 - x0, y1 - y0, crop(w, rgb, x0, y0, x1, y1), pw, ph))
                except ValueError:
                    seq = ""
            out.append((j, seq))
        return out

    def _pic_ready(self, j: Job, seq: str) -> None:
        self.sixel_pending.discard(j.key)
        if j.cell != (self.cell_px or DEFAULT_CELL_PX):
            self.dirty = True  # made for the old cell size: asked again
            return
        old = self.sixel_cache.get(j.key)
        same = old is not None and old["seq"] == seq
        self.sixel_cache[j.key] = {"seq": seq, "at": time.time(), "sig": j.sig, "new": old["new"] if same else bool(seq)}
        if not same:
            self.dirty = True
