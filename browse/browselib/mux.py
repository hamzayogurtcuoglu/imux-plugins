"""One Chromium, two drivers (D204): Termium's server (Puppeteer, on the pipe
it gave its "browser": fds 3 and 4) and Browse's agent driver.

Puppeteer's messages pass both ways unchanged. Browse's requests carry ids
from OFFSET up, so their answers are told apart by id; Browse works on a
browser session of its own (Target.attachToBrowserTarget) and the sessions
it attaches from there, so the events of those sessions are Browse's and
every other event is Puppeteer's. The only event Chromium sends at the top
for Browse is the attach of that browser session itself, before its answer:
while that answer is awaited, what goes to Puppeteer is held, in its order,
then passed on without that event.

One exception to "unchanged": for a moment after Browse shows another tab,
Termium's captures of the page it hid are answered here (switched).

A message is read as JSON only when it is small; a big one (a screenshot
Termium asked for) is told by its id at its start or its session at its end,
which is where Chromium writes them."""

import json
import os
import queue
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .cdp import Closed

OFFSET = 1 << 30
SMALL = 64 * 1024
HIDDEN_FOR = 1.5  # seconds: Termium polls the active tab every 250 ms
CAPTURE_REFUSED = "Session closed: Browse showed another tab, this page is hidden"
_ID = re.compile(rb'^\{"id":(\d+)')
_TAIL_SESSION = re.compile(rb'"sessionId":"([^"\\]+)"\}$')
_ATTACH_EVENTS = ("Target.attachedToTarget", "Target.detachedFromTarget")


class _Pipe:
    """NUL-separated messages read from fd."""

    def __init__(self, fd: int):
        self.fd, self.buf = fd, b""

    def read(self) -> Optional[bytes]:
        while True:
            i = self.buf.find(b"\0")
            if i >= 0:
                msg, self.buf = self.buf[:i], self.buf[i + 1:]
                return msg
            try:
                chunk = os.read(self.fd, 1 << 16)
            except OSError:
                return None
            if not chunk:
                return None
            self.buf += chunk


def _write(fd: int, lock: threading.Lock, data: bytes) -> bool:
    data += b"\0"
    with lock:
        try:
            while data:
                n = os.write(fd, data)
                data = data[n:]
        except OSError:
            return False
    return True


class Mux:
    """Puppeteer on (up_r, up_w), Chromium on (chrome_r, chrome_w); Browse's
    side is transport()."""

    def __init__(self, up_r: int, up_w: int, chrome_r: int, chrome_w: int):
        self.up_r, self.up_w, self.chrome_r, self.chrome_w = up_r, up_w, chrome_r, chrome_w
        self.up_lock, self.chrome_lock, self.lock = threading.Lock(), threading.Lock(), threading.Lock()
        self.ours: Set[str] = set()          # Browse's sessions
        self.attaching: Set[int] = set()     # Browse's top-level attaches waiting for their answer
        self.held: List[Tuple[bytes, Optional[Dict[str, Any]]]] = []  # Puppeteer's messages held meanwhile
        self.inbox: "queue.Queue" = queue.Queue()
        self.closed = threading.Event()
        self.on_close: Callable[[], None] = lambda: None
        self.targets: Dict[str, str] = {}    # Puppeteer's sessions -> their target
        self.hidden: Dict[str, float] = {}   # page target Browse just hid -> until when (monotonic)

    def start(self) -> None:
        threading.Thread(target=self._from_puppeteer, name="mux-up", daemon=True).start()
        threading.Thread(target=self._from_chrome, name="mux-chrome", daemon=True).start()

    def transport(self) -> "Transport":
        return Transport(self)

    def switched(self, shown: str, hid: str) -> None:
        """Browse shows page target shown and so hides hid. Termium captures
        the page it last polled as the active one, every few dozen ms, and
        polls every 250 ms: its next captures are of the page now hidden,
        which Chromium may never answer (Termium gives up after 3 s, the page
        blank meanwhile). For HIDDEN_FOR seconds such a capture is answered
        here as one of a closed session, as when the page has gone: Termium
        tries again at once and soon captures the page now shown."""
        with self.lock:
            self.hidden.pop(shown, None)
            if hid and hid != shown:
                self.hidden[hid] = time.monotonic() + HIDDEN_FOR

    # --- Puppeteer -> Chromium ----------------------------------------------------

    def _from_puppeteer(self) -> None:
        pipe = _Pipe(self.up_r)
        while True:
            msg = pipe.read()
            if msg is None:
                break
            if self.hidden and (b'"Page.captureScreenshot"' in msg or b'"Page.bringToFront"' in msg) and self._answered(msg):
                continue
            if not _write(self.chrome_w, self.chrome_lock, msg):
                break
        # Termium's server is gone: so is the browser (it ends when its pipe closes).
        try:
            os.close(self.chrome_w)
        except OSError:
            pass

    def _answered(self, msg: bytes) -> bool:
        """Whether msg, Puppeteer's, was a capture of a page Browse just hid,
        answered here (see switched)."""
        try:
            d = json.loads(msg)
        except ValueError:
            return False
        method, sid = d.get("method"), d.get("sessionId") or ""
        now = time.monotonic()
        with self.lock:
            for gone in [t for t, until in self.hidden.items() if until <= now]:
                del self.hidden[gone]
            target = self.targets.get(sid, "")
            if method == "Page.bringToFront":  # Termium shows that page itself
                self.hidden.pop(target, None)
                return False
            if method != "Page.captureScreenshot" or not target or target not in self.hidden:
                return False
        answer: Dict[str, Any] = {"id": d.get("id"), "error": {"code": -32001, "message": CAPTURE_REFUSED}}
        if sid:
            answer["sessionId"] = sid
        _write(self.up_w, self.up_lock, json.dumps(answer).encode("utf-8"))
        return True

    def _learn(self, method: str, params: Dict[str, Any]) -> None:
        """Puppeteer's sessions and their targets, from the events it gets."""
        if method == "Target.attachedToTarget":
            sid, target = params.get("sessionId"), (params.get("targetInfo") or {}).get("targetId")
            if sid and target:
                with self.lock:
                    self.targets[sid] = target
        elif method == "Target.detachedFromTarget":
            with self.lock:
                self.targets.pop(params.get("sessionId", ""), None)

    # --- Chromium -> its owner ------------------------------------------------------

    def _from_chrome(self) -> None:
        pipe = _Pipe(self.chrome_r)
        while True:
            msg = pipe.read()
            if msg is None:
                break
            try:
                self._route(msg)
            except Exception:  # a message not understood goes to Termium, as if Browse were not there
                _write(self.up_w, self.up_lock, msg)
        self.closed.set()
        self.inbox.put(None)
        try:
            os.close(self.up_w)
        except OSError:
            pass
        self.on_close()

    def _route(self, msg: bytes) -> None:
        """msg, from Chromium, to Browse (its inbox) or to Puppeteer."""
        if len(msg) > SMALL:
            m = _ID.match(msg)
            if m:
                mine = int(m.group(1)) >= OFFSET
            else:
                tail = _TAIL_SESSION.search(msg[-200:])
                with self.lock:
                    mine = bool(tail) and tail.group(1).decode() in self.ours
            if not mine:
                self._up(msg, None)
                return
        d = json.loads(msg)
        mid = d.get("id")
        if mid is not None:
            if mid < OFFSET:
                self._up(msg, d)
            else:
                self._answer(d)
            return
        sid = d.get("sessionId")
        method = d.get("method", "")
        params = d.get("params") or {}
        with self.lock:
            if sid is not None and sid in self.ours:
                if method == "Target.attachedToTarget" and params.get("sessionId"):
                    self.ours.add(params["sessionId"])
                elif method == "Target.detachedFromTarget":
                    self.ours.discard(params.get("sessionId", ""))
                mine = True
            elif sid is None and method == "Target.detachedFromTarget" and params.get("sessionId") in self.ours:
                self.ours.discard(params["sessionId"])
                return  # Browse's browser session ended: Termium never had it
            else:
                mine = False
        if mine:
            self.inbox.put(msg.decode("utf-8", "replace"))
        else:
            self._up(msg, d)

    def _up(self, msg: bytes, d: Optional[Dict[str, Any]]) -> None:
        """msg to Puppeteer, in Chromium's order. While a top-level attach of
        Browse's waits for its answer, everything is held (a few ms, once):
        Chromium sends the attach event of Browse's session before that
        answer, and Puppeteer must get neither it nor its own messages out of
        their order (it looks a session up by its attach event)."""
        with self.lock:
            if self.attaching:
                self.held.append((msg, d))
                return
        if d is not None:
            self._learn(d.get("method", ""), d.get("params") or {})
        _write(self.up_w, self.up_lock, msg)

    def _answer(self, d: dict) -> None:
        mid = d["id"]
        sid = (d.get("result") or {}).get("sessionId")
        release: List[Tuple[bytes, Optional[Dict[str, Any]]]] = []
        with self.lock:
            if sid:
                self.ours.add(sid)
            if mid in self.attaching:
                self.attaching.discard(mid)
                if not self.attaching:
                    release, self.held = self.held, []
        for raw, e in release:
            if e is not None and "sessionId" not in e and e.get("method") in _ATTACH_EVENTS \
                    and (e.get("params") or {}).get("sessionId") in self.ours:
                continue  # the attach of Browse's own session: Browse's business, not Termium's
            if e is not None:
                self._learn(e.get("method", ""), e.get("params") or {})
            _write(self.up_w, self.up_lock, raw)
        d["id"] = mid - OFFSET
        self.inbox.put(json.dumps(d))

    # --- Browse -> Chromium -----------------------------------------------------------

    def send(self, text: str) -> None:
        d = json.loads(text)
        d["id"] = int(d["id"]) + OFFSET
        if d.get("method") in ("Target.attachToBrowserTarget", "Target.attachToTarget") and not d.get("sessionId"):
            with self.lock:
                self.attaching.add(d["id"])
        if self.closed.is_set() or not _write(self.chrome_w, self.chrome_lock, json.dumps(d).encode("utf-8")):
            raise Closed("the browser closed its pipe")


class Transport:
    """Browse's end of the mux, as cdp.Connection wants a transport."""

    def __init__(self, mux: Mux):
        self.mux = mux

    def send(self, text: str) -> None:
        self.mux.send(text)

    def recv(self) -> str:
        msg = self.mux.inbox.get()
        if msg is None:
            self.mux.inbox.put(None)  # every later recv ends too
            raise Closed("the browser closed its pipe")
        return msg

    def close(self) -> None:
        pass  # the pipe is Termium's: it ends with the browser
