"""A page's pictures (D200): as sixel images where the terminal and the engine
show them, else as boxes of their colour with what they show (the text
view), or as half blocks.

Sixel images sit on the screen's cells: writing a cell an image covers
removes the image (the engine keeps them as tmux does), so the cells under
an image are drawn plain and kept, and the image is sent again whenever a
cell under it was written, its picture changed or it moved."""

import base64
import os
import queue
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from . import png, render, sixel, term
from .render import Grid

MODES = ("auto", "boxes", "pixels", "sixel")
MAX_IMAGES = 8
DEFAULT_CELL_PX = (10, 20)
REFRESH = 2.0  # seconds between two captures of a picture that changes
ENGINE_EVERY = 5.0  # seconds between two questions to the engine (another terminal may attach)
SENTINEL = ("\x00", None, None, 0)


class Want:
    """A picture to show as sixel: its cells, the page px it covers."""

    def __init__(self, key, c0: int, r0: int, c1: int, r1: int, clip: Tuple[float, float, float, float], fill):
        self.key, self.c0, self.r0, self.c1, self.r1, self.clip, self.fill = key, c0, r0, c1, r1, clip, fill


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
        self.sixel_cache: Dict[Any, Dict[str, Any]] = {}  # key -> {seq, at, frame}
        self.sixel_shown: Dict[Any, Want] = {}           # on the screen now
        self.sixel_wanted: List[Want] = []
        self.sixel_jobs: "queue.Queue" = queue.Queue()
        self.sixel_pending: set = set()
        self.frame_n = 0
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
        if v.cell and v.cell != self.cell_px:
            self.cell_px = v.cell
            self.sixel_cache.clear()
            self.dirty = True
        if v.sixel != self.sixel_ok:
            self.sixel_ok = v.sixel
            self.dirty = True

    def pic_ask(self) -> None:
        """Asks the terminal whether it shows sixel and how big a cell is."""
        self.term.write("\x1b[c\x1b[16t")

    def pic_reply(self, r) -> None:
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

    def pic_draw(self, g: Grid, top: int, rows: int, snap: Dict, cw: float, ch: float, url: str) -> None:
        """After the page's pixels: boxes, or the cells sixel images go on."""
        mode = self.pic_mode()
        self.sixel_wanted = []
        if mode == "boxes":
            render.page_pictures(g, top, rows, snap, cw, ch)
            return
        if mode != "sixel":
            return
        taken: List[Tuple[int, int, int, int]] = []
        for kind, label, c0, r0, c1, r1 in render.pic_rects(snap, cw, ch, g.cols, rows, inner=True):
            if c1 - c0 < 2 or r1 - r0 < 1 or len(self.sixel_wanted) >= MAX_IMAGES:
                continue
            if any(c0 < b[2] and b[0] < c1 and r0 < b[3] and b[1] < r1 for b in taken):
                continue
            taken.append((c0, r0, c1, r1))
            cells = [render.cell_bg(g, x, top + y) for y in range(r0, r1) for x in range(c0, c1)]
            n = len(cells)
            fill = (sum(c[0] for c in cells) // n, sum(c[1] for c in cells) // n, sum(c[2] for c in cells) // n)
            # Page coordinates: a screenshot's clip is where it is on the page, not in the view.
            clip = (c0 * cw + snap.get("sx", 0), r0 * ch + snap.get("sy", 0), (c1 - c0) * cw, (r1 - r0) * ch)
            key = (url, c0, r0, c1, r1, round(snap.get("sy", 0)))
            self.sixel_wanted.append(Want(key, c0, top + r0, c1, top + r1, clip, fill))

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
        out = []
        for key, w in wanted.items():
            c = self.sixel_cache.get(key)
            if c is None or (self.frame_n > c["frame"] and time.time() - c["at"] > REFRESH):
                self._pic_request(w)
            if c is None:
                continue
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

    # --- the pictures' pixels --------------------------------------------------------

    def _pic_request(self, w: Want) -> None:
        if w.key in self.sixel_pending or not self.active:
            return
        self.sixel_pending.add(w.key)
        cpw, cph = self.cell_px or DEFAULT_CELL_PX
        self.sixel_jobs.put((w.key, self.active.sid, w.clip, (w.c1 - w.c0) * cpw, (w.r1 - w.r0) * cph, self.frame_n))

    def _pic_worker(self) -> None:
        while True:
            key, sid, clip, pw, ph, frame = self.sixel_jobs.get()
            seq = ""
            try:
                x, y, cw, chh = clip
                scale = max(pw / cw, ph / chh) if cw and chh else 1
                r = self.conn.call("Page.captureScreenshot", {
                    "format": "png", "optimizeForSpeed": True, "captureBeyondViewport": False,
                    "clip": {"x": x, "y": y, "width": cw, "height": chh, "scale": min(scale, 4)}}, session=sid, timeout=10)
                w, h, rgb = png.decode(base64.b64decode(r.get("data", "")))
                seq = sixel.encode(pw, ph, resize(w, h, rgb, pw, ph))
            except Exception:
                seq = ""
            self.post("call", self._pic_ready, key, seq, frame)

    def _pic_ready(self, key, seq: str, frame: int) -> None:
        self.sixel_pending.discard(key)
        if seq:
            self.sixel_cache[key] = {"seq": seq, "at": time.time(), "frame": frame, "new": True}
            self.dirty = True
