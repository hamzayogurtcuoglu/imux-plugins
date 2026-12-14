"""Tests for browse: python -m unittest -v (from this folder).

Synthetic only: pages are made here, i-mux is a fake, nothing leaves the
computer. The browser tests run when a Chromium browser is installed.
"""

import base64
import hashlib
import io
import json
import os
import queue
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Tests never ask the engine they may run in (the owner's): only fakes.
os.environ.pop("TMUX", None)
os.environ.pop("TMUX_PANE", None)

from browselib import agent, cdp, chrome, pagejs, places, png, render  # noqa: E402
from browselib.editor import LineEdit  # noqa: E402
from browselib.term import Key, Mouse, Paste, Parser  # noqa: E402


def filtered_png(w, h, rgb, ftype):
    """A PNG whose rows use filter ftype, encoded the way a decoder undoes it."""
    stride = w * 3
    prev = bytearray(stride)
    raw = bytearray()
    for y in range(h):
        line = bytearray(rgb[y * stride:(y + 1) * stride])
        out = bytearray(stride)
        for i in range(stride):
            a = line[i - 3] if i >= 3 else 0
            b = prev[i]
            c = prev[i - 3] if i >= 3 else 0
            if ftype == 0:
                pr = 0
            elif ftype == 1:
                pr = a
            elif ftype == 2:
                pr = b
            elif ftype == 3:
                pr = (a + b) >> 1
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            out[i] = (line[i] - pr) & 0xFF
        raw += bytes([ftype]) + out
        prev = line

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    return png.SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")


class PNGTest(unittest.TestCase):
    def test_every_filter(self):
        w, h = 7, 5
        rgb = bytes((x * 37 + y * 11 + c * 90) & 0xFF for y in range(h) for x in range(w) for c in range(3))
        for f in range(5):
            self.assertEqual(png.decode(filtered_png(w, h, rgb, f)), (w, h, rgb), "filter %d" % f)

    def test_round_trip_and_alpha(self):
        rgb = bytes(range(48))
        self.assertEqual(png.decode(png.encode(4, 4, rgb)), (4, 4, rgb))
        self.assertEqual(png.to_rgb(bytearray([0, 0, 0, 0, 10, 20, 30, 255]), 4), bytes([255, 255, 255, 10, 20, 30]))

    def test_not_a_png(self):
        with self.assertRaises(png.PNGError):
            png.decode(b"GIF89a")


class ParserTest(unittest.TestCase):
    def feed(self, s):
        p = Parser()
        return p.feed(s) + p.flush()

    def test_keys(self):
        self.assertEqual(self.feed("a"), [Key("a", text="a")])
        self.assertEqual(self.feed("ş"), [Key("ş", text="ş")])
        self.assertEqual(self.feed("\x0c"), [Key("l", ctrl=True)])
        self.assertEqual(self.feed("\r"), [Key("enter")])
        self.assertEqual(self.feed("\x7f"), [Key("backspace")])
        self.assertEqual(self.feed("\x1b[A"), [Key("up")])
        self.assertEqual(self.feed("\x1b[1;3D"), [Key("left", alt=True)])
        self.assertEqual(self.feed("\x1b[5;5~"), [Key("pageup", ctrl=True)])
        self.assertEqual(self.feed("\x1b[15~"), [Key("f5")])
        self.assertEqual(self.feed("\x1b[15;2~"), [Key("f5", shift=True)])
        self.assertEqual(self.feed("\x1bOP"), [Key("f1")])
        self.assertEqual(self.feed("\x1b[Z"), [Key("tab", shift=True)])
        self.assertEqual(self.feed("\x1b="), [Key("=", alt=True, text="=")])
        self.assertEqual(self.feed("\x1b1"), [Key("1", alt=True, text="1")])

    def test_escape_alone_waits_for_flush(self):
        p = Parser()
        self.assertEqual(p.feed("\x1b"), [])
        self.assertEqual(p.flush(), [Key("escape")])

    def test_mouse(self):
        self.assertEqual(self.feed("\x1b[<0;10;5M"), [Mouse("press", 0, 9, 4)])
        self.assertEqual(self.feed("\x1b[<0;10;5m"), [Mouse("release", 0, 9, 4)])
        self.assertEqual(self.feed("\x1b[<65;1;1M"), [Mouse("wheel", 1, 0, 0)])
        self.assertEqual(self.feed("\x1b[<64;1;1M"), [Mouse("wheel", -1, 0, 0)])
        self.assertEqual(self.feed("\x1b[<35;3;4M"), [Mouse("move", 3, 2, 3)])
        self.assertEqual(self.feed("\x1b[<32;3;4M"), [Mouse("drag", 0, 2, 3)])
        self.assertEqual(self.feed("\x1b[<16;3;4M"), [Mouse("press", 0, 2, 3, ctrl=True)])

    def test_paste_in_pieces(self):
        p = Parser()
        out = p.feed("\x1b[200~bir ") + p.feed("iki\x1b[20") + p.feed("1~x")
        self.assertEqual(out, [Paste("bir iki"), Key("x", text="x")])

    def test_sequence_cut_in_two(self):
        p = Parser()
        self.assertEqual(p.feed("\x1b[<0;1"), [])
        self.assertEqual(p.feed("0;5M"), [Mouse("press", 0, 9, 4)])


class EditTest(unittest.TestCase):
    def test_typing_replaces_a_selection(self):
        e = LineEdit("https://old.example", select_all=True)
        e.handle(Key("n", text="n"))
        self.assertEqual(e.text, "n")
        e.handle(Paste("ews\n.com"))
        self.assertEqual(e.text, "news .com")

    def test_moving_and_deleting(self):
        e = LineEdit("merhaba dünya")
        e.handle(Key("backspace", ctrl=True))
        self.assertEqual(e.text, "merhaba ")
        e.handle(Key("home"))
        e.handle(Key("delete"))
        self.assertEqual(e.text, "erhaba ")
        self.assertIsNone(e.handle(Key("f9")))

    def test_view_follows_the_cursor(self):
        e = LineEdit("0123456789abcdef")
        shown, cur = e.view(6)
        self.assertEqual(cur, len(shown) if len(shown) < 6 else cur)
        self.assertTrue("f" in shown)


class PlacesTest(unittest.TestCase):
    def test_normalize(self):
        n = places.normalize
        self.assertEqual(n(":3000"), "http://localhost:3000")
        self.assertEqual(n("5173"), "http://localhost:5173")
        self.assertEqual(n("localhost:8080/x"), "http://localhost:8080/x")
        self.assertEqual(n("192.168.1.4:8000"), "http://192.168.1.4:8000")
        self.assertEqual(n("example.com"), "https://example.com")
        self.assertEqual(n("https://a.b/c"), "https://a.b/c")
        self.assertEqual(n("terminal emulator"), "https://duckduckgo.com/?q=terminal+emulator")
        self.assertEqual(n("x", search="https://s.test/?q=%s"), "https://s.test/?q=x")
        self.assertEqual(n(""), "")

    def test_files(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "docs"))
            os.makedirs(os.path.join(d, "node_modules", "x"))
            for f in ("index.html", os.path.join("docs", "plan.html"), os.path.join("node_modules", "x", "a.html")):
                open(os.path.join(d, f), "w").close()
            self.assertEqual(places.normalize("docs/plan.html", d), places.file_url(os.path.join(d, "docs", "plan.html")))
            pages = places.project_pages(d)
            self.assertEqual([os.path.relpath(p, d) for p in pages], ["index.html", os.path.join("docs", "plan.html")])
            url = places.file_url(os.path.join(d, "docs", "plan.html"))
            self.assertEqual(os.path.normcase(places.file_path(url)), os.path.normcase(os.path.join(d, "docs", "plan.html")))

    def test_history(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "history.json")
            h = places.History(path)
            h.visit("https://news.example/a", "Haberler")
            h.visit("https://docs.example/b", "Belgeler")
            h.visit("https://docs.example/b")
            h.visit("about:blank")
            h.save()
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            h2 = places.History(path)
            self.assertEqual([x["url"] for x in h2.match("")], ["https://docs.example/b", "https://news.example/a"])
            self.assertEqual([x["title"] for x in h2.match("haber")], ["Haberler"])
            h2.clear()
            self.assertEqual(places.History(path).match(""), [])


class RenderTest(unittest.TestCase):
    def test_widths(self):
        self.assertEqual(render.text_width("aş"), 2)
        self.assertEqual(render.text_width("日本"), 4)
        self.assertEqual(render.text_width("é"), 1)
        self.assertEqual(render.cut("merhaba", 4), "mer…")

    def test_readable(self):
        self.assertEqual(render.readable((250, 250, 250), (255, 255, 255)), render.BLACK)
        self.assertEqual(render.readable((10, 10, 10), (0, 0, 0)), render.WHITE)
        self.assertEqual(render.readable((200, 0, 0), (255, 255, 255)), (200, 0, 0))

    def snap(self, runs):
        return {"styles": [[0, 0, 0, 1, 0], [0, 0, 200, 1, 2]], "runs": runs}

    def row(self, g, y=0):
        return "".join(c[0] for c in g.cells[y * g.cols:(y + 1) * g.cols]).rstrip()

    def test_text_where_the_page_has_it(self):
        g = render.Grid(40, 3)
        # "Bu bir" then a link right after a space, then a comma touching it.
        render.page_text(g, 0, 3, self.snap([[16, 2, 48, 18, "Bu bir", 0], [68, 2, 64, 18, "bağlantı", 1],
                                             [132, 2, 4, 18, ",", 0], [8, 18, 40, 18, "ikinci", 0]]), 8, 16)
        self.assertEqual(self.row(g, 0), "  Bu bir bağlantı,")
        self.assertEqual(self.row(g, 1), " ikinci")
        link = g.get(9, 0)
        self.assertEqual(link[1], (0, 0, 200))
        self.assertTrue(link[3] & render.UNDERLINE)

    def test_far_column_keeps_its_place(self):
        g = render.Grid(40, 1)
        render.page_text(g, 0, 1, self.snap([[0, 0, 24, 16, "Ad", 0], [160, 0, 40, 16, "Soyad", 0]]), 8, 16)
        self.assertEqual(self.row(g), "Ad                  Soyad")

    def test_cut_where_the_page_hides_it(self):
        g = render.Grid(40, 1)
        render.page_text(g, 0, 1, {"styles": [[0, 0, 0, 1, 0]], "runs": [
            [0, 0, 200, 16, "Notify and Reviewr in collection", 0, 80], [96, 0, 40, 16, "ago", 0, 0]]}, 8, 16)
        self.assertEqual(self.row(g), "Notify an…  ago")

    def test_highlight_marks_the_drawn_letters(self):
        g = render.Grid(30, 2)
        g.text(2, 0, "terminal ve Terminal", None, (255, 255, 255))
        n = render.highlight(g, 0, 2, "terminal", (100, 8), 8, 16, (250, 200, 0), (250, 100, 0))
        self.assertEqual(n, 2)
        self.assertNotEqual(g.get(2, 0)[2], (255, 255, 255))
        self.assertEqual(g.get(12, 0)[2], (255, 255, 255))
        self.assertNotEqual(g.get(14, 0)[2], g.get(2, 0)[2])  # the current one is the nearer

    def test_pixels_to_half_blocks(self):
        rgb = bytes([255, 0, 0] * 4 + [0, 0, 255] * 4)  # 2x4: red on top, blue below
        blocks = render.Pixels(2, 4, rgb).blocks(1, 1)
        self.assertEqual(blocks, [((255, 0, 0), (0, 0, 255))])
        g = render.Grid(1, 1)
        render.page_cells(g, 0, 1, blocks)
        self.assertEqual(g.get(0, 0), ("▀", (255, 0, 0), (0, 0, 255), 0))

    def test_diff_draws_only_changes(self):
        a = render.Grid(10, 2)
        a.text(0, 0, "abc", (0, 0, 0), (255, 255, 255))
        full = render.diff(None, a)
        self.assertIn("abc", full)
        b = render.Grid(10, 2)
        b.cells = list(a.cells)
        self.assertEqual(render.diff(a, b), "")
        b.text(1, 1, "日", (0, 0, 0), (255, 255, 255))
        d = render.diff(a, b)
        self.assertIn("\x1b[2;2H", d)
        self.assertIn("日", d)
        self.assertNotIn("abc", d)


class FakeWS(threading.Thread):
    """A WebSocket server on 127.0.0.1 that echoes text frames back."""

    def __init__(self):
        super().__init__(daemon=True)
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]

    def run(self):
        c, _ = self.srv.accept()
        try:
            self.serve(c)
        except OSError:
            pass  # the client went (Windows says so with an error)
        finally:
            c.close()
            self.srv.close()

    def serve(self, c):
        f = c.makefile("rb")
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += f.read(1)
        key = [l.split(b": ")[1] for l in head.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        c.sendall(b"\x89\x00")  # a ping first
        while True:
            hdr = f.read(2)
            if len(hdr) < 2:
                return  # the client closed the connection
            b0, b1 = hdr
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", f.read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", f.read(8))[0]
            mask = f.read(4)
            data = bytes(x ^ mask[i % 4] for i, x in enumerate(f.read(n)))
            if b0 & 0x0F == 0xA:
                continue  # our pong
            if b0 & 0x0F == 8:
                return
            msg = json.loads(data)
            out = json.dumps({"id": msg["id"], "result": {"echo": msg["params"].get("x", "")}}).encode()
            ev = json.dumps({"method": "Test.event", "params": {"n": len(out)}}).encode()
            for body in (ev, out):
                head = bytes([0x81]) + (bytes([len(body)]) if len(body) < 126 else
                                        (bytes([126]) + struct.pack(">H", len(body)) if len(body) < 65536 else
                                         bytes([127]) + struct.pack(">Q", len(body))))
                c.sendall(head + body)


class CDPTest(unittest.TestCase):
    def test_websocket(self):
        srv = FakeWS()
        srv.start()
        events = queue.Queue()
        t = cdp.WebSocketTransport("ws://127.0.0.1:%d/devtools/browser/x" % srv.port)
        c = cdp.Connection(t, lambda m, p, s: events.put(m))
        self.assertEqual(c.call("A.b", {"x": "merhaba"}), {"echo": "merhaba"})
        big = "ğ" * 70000  # both lengths' long forms
        self.assertEqual(c.call("A.b", {"x": big}), {"echo": big})
        got = queue.Queue()
        c.fire("A.b", {"x": "cb"}, callback=got.put)
        self.assertEqual(got.get(timeout=5)["result"], {"echo": "cb"})
        self.assertEqual(events.get(timeout=5), "Test.event")
        c.close()
        srv.join(5)  # its thread ends here, not as Python shuts down (Windows: a fatal error)
        self.assertFalse(srv.is_alive())

    def test_refuses_other_hosts(self):
        with self.assertRaises(cdp.CDPError):
            cdp.WebSocketTransport("ws://10.0.0.1:9222/devtools/browser/x")

    def test_pipe(self):
        a_r, a_w = os.pipe()
        b_r, b_w = os.pipe()
        ours = cdp.PipeTransport(a_r, b_w)
        theirs = cdp.PipeTransport(b_r, a_w)
        ours.send('{"id": 1}')
        self.assertEqual(theirs.recv(), '{"id": 1}')
        theirs.send("bir")
        theirs.send("iki")
        self.assertEqual((ours.recv(), ours.recv()), ("bir", "iki"))
        theirs.close()
        with self.assertRaises(cdp.Closed):
            ours.recv()
        ours.close()

    def test_closed_answers_the_waiting(self):
        a_r, a_w = os.pipe()
        b_r, b_w = os.pipe()
        closed = queue.Queue()
        c = cdp.Connection(cdp.PipeTransport(a_r, b_w), lambda m, p, s: closed.put(m) if m == "_closed" else None)
        os.close(a_w)  # the browser goes away
        self.assertEqual(closed.get(timeout=5), "_closed")
        with self.assertRaises(cdp.CDPError):
            c.call("X.y", timeout=2)
        os.close(b_r)


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.log = os.path.join(self.dir, "sent.txt")
        fake = os.path.join(self.dir, "fake_imux.py")
        with open(fake, "w") as f:
            f.write("import sys, json\n"
                    "if sys.argv[1] == 'panes':\n"
                    "    print(json.dumps([{'pane': '%%3', 'agent': 'claude', 'project': 'api', 'state': 'idle'},"
                    " {'pane': '%%4', 'agent': 'codex', 'state': 'exited'}, {'pane': '%%5', 'cwd': '/x', 'state': 'idle'}]))\n"
                    "elif sys.argv[1] == 'send':\n"
                    "    open(%r, 'w', encoding='utf-8').write(sys.argv[2] + '\\n' + sys.stdin.read())\n"
                    "else:\n"
                    "    sys.exit(3)\n" % self.log)
        self.patched = None
        if os.name == "nt":
            # A .cmd would treat "%3" as its own; Python runs the fake instead.
            exe = fake
            real = agent._run
            self.patched = real

            def run(args, stdin=None):
                import subprocess
                return subprocess.run([sys.executable, fake] + args, input=stdin, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=agent.TIMEOUT)
            agent._run = run
        else:
            exe = os.path.join(self.dir, "imux")
            with open(exe, "w") as f:
                f.write('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, fake))
            os.chmod(exe, 0o755)
        self.old = os.environ.get("IMUX_BIN")
        os.environ["IMUX_BIN"] = exe

    def tearDown(self):
        if self.patched:
            agent._run = self.patched
        if self.old is None:
            os.environ.pop("IMUX_BIN", None)
        else:
            os.environ["IMUX_BIN"] = self.old

    def test_agents_and_send(self):
        found = agent.agents()
        self.assertEqual([a["pane"] for a in found], ["%3"])
        self.assertEqual(agent.label(found[0]), "claude (%3) · api · idle")
        self.assertEqual(agent.send("%3", "şuna bak\nikinci satır"), "")
        with open(self.log, encoding="utf-8") as f:
            self.assertEqual(f.read(), "%3\nşuna bak\nikinci satır")

    def test_no_imux(self):
        os.environ["IMUX_BIN"] = ""
        self.assertEqual(agent.agents(), [])
        self.assertIn("IMUX_BIN", agent.send("%3", "x"))


class FenceTest(unittest.TestCase):
    def test_fence_outlasts_the_text(self):
        from browselib.app import _fence
        self.assertEqual(_fence("a", "html"), "```html\na\n```")
        self.assertTrue(_fence("x ```` y").startswith("`````\n"))


class DrawTest(unittest.TestCase):
    """Every mode draws without failing, the bars where they belong."""

    def test_modes(self):
        from browselib.app import App, Tab
        with tempfile.TemporaryDirectory() as d:
            a = App({}, d, d)
            a.cols, a.rows = 90, 28
            written = []
            a.term = type("T", (), {"write": lambda self, s: written.append(s)})()
            a.conn = type("C", (), {"fire": lambda *x, **k: None})()
            t = Tab("T1", "S1")
            t.url, t.title, t.loading = "https://example.test/a/b", "Örnek sayfa", True
            t.frame = base64.b64encode(png.encode(180, 92, bytes([240, 244, 255] * 180 * 92))).decode()
            t.snap = {"styles": [[20, 20, 20, 1, 1]], "runs": [[16, 16, 80, 18, "Başlık", 0]], "fields": [
                [16, 40, 160, 18, "input", "ara", 0, 1], [200, 40, 13, 13, "checkbox", "1", 0, 0]],
                "caret": [0, 0, 16, 40, 18, 18], "editable": True, "vh": 400, "sh": 1200, "sy": 400}
            t.console.extend([("10:00:00", "error", "TypeError: x is undefined", "app.js:3"), ("10:00:01", "log", "merhaba", "")])
            t.errors = 1
            a.tabs, a.active = [t, Tab("T2", "S2")], t
            for mode in ("page", "address", "find", "palette", "help", "prompt", "pick", "agents"):
                a.mode = mode
                a.prompt = ("Bir not:", lambda s: None)
                a.find_q = "Baş"
                a.items = [("localhost:3000", "a server", "http://localhost:3000")] if mode != "palette" else a.palette()
                a._agent_items = [("claude (%3)", "", lambda: None)]
                a.console_open = mode in ("page", "help")
                a.dialog = None
                a.screen = None
                a.paint_now()
                g = a.screen
                self.assertEqual(g.cols, 90)
                self.assertIn("Örnek", "".join(c[0] for c in g.cells[:90]))
            a.mode = "dialog"
            a.dialog = {"tab": t, "type": "prompt", "message": "Adın ne?", "url": "https://example.test/"}
            a.paint_now()
            self.assertIn("Adın ne?", "".join(c[0] for c in a.screen.cells))
            row = "".join(c[0] for c in a.screen.cells[2 * 90:3 * 90])
            self.assertIn("Başlık", "".join(c[0] for c in a.screen.cells))


ICON = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='20' height='20'%3E%3Crect width='20' height='20' fill='orange'/%3E%3C/svg%3E"


@unittest.skipUnless(os.environ.get("BROWSE_NO_CHROME") != "1", "browser tests turned off")
class BrowserTest(unittest.TestCase):
    """The real thing: a headless browser, a page made here, its text read back."""

    @classmethod
    def setUpClass(cls):
        try:
            cls.exe = chrome.find(os.environ.get("IMUX_BROWSE_CHROME", ""))
        except chrome.NoBrowser:
            raise unittest.SkipTest("no Chromium browser here")

    def page(self, d):
        p = os.path.join(d, "page.html")
        with open(p, "w", encoding="utf-8") as f:
            f.write('<!doctype html><meta charset="utf-8"><body style="margin:0;background:#103050;font:16px sans-serif">'
                    '<p style="color:#ffcc00;margin:0">Merhaba dünya</p><a href="#x" style="color:#fff">bağlantı</a>'
                    '<div style="width:1px;height:1px;overflow:hidden;position:absolute">gizli</div>'
                    '<input value="yazı" style="margin-top:20px">'
                    '<style>.i{position:absolute;top:180px;width:20px;height:20px}'
                    '.a{left:10px;background-image:url("%s")}.m{left:40px;background:#fff;-webkit-mask-image:url("%s");mask-image:url("%s")}'
                    '.t{left:70px;background-image:url("%s")}.p{left:100px}.p::before{content:"";position:absolute;inset:0;'
                    'background:#fff;-webkit-mask-image:url("%s");mask-image:url("%s")}</style>'
                    '<span class="i a"></span><span class="i m"></span><span class="i t">ab</span><span class="i p"></span>'
                    '<span class="i a" style="left:130px"></span>'
                    '<input type="checkbox" style="position:absolute;left:126px;top:176px;width:28px;height:28px;margin:0;opacity:0">'
                    '</body>' % ((ICON,) * 6))
        return places.file_url(p)

    def drive(self, pipe):
        with tempfile.TemporaryDirectory() as d:
            url = self.page(d)
            b = chrome.Browser(self.exe, os.path.join(d, "profile"), 400, 300, pipe=pipe)
            events = queue.Queue()
            try:
                c = cdp.Connection(b.transport, lambda m, p, s: events.put((m, p)))
                tid = [t for t in c.call("Target.getTargets")["targetInfos"] if t["type"] == "page"][0]["targetId"]
                sid = c.call("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]
                c.call("Page.enable", session=sid)
                c.call("Page.addScriptToEvaluateOnNewDocument", {"source": pagejs.HIDE_TEXT}, session=sid)
                c.call("Emulation.setDeviceMetricsOverride", {"width": 400, "height": 240, "deviceScaleFactor": 1,
                                                              "mobile": False}, session=sid)
                c.call("Page.navigate", {"url": url}, session=sid)
                deadline = time.time() + 20
                while time.time() < deadline:
                    m, p = events.get(timeout=20)
                    if m == "Page.loadEventFired":
                        break
                snap = c.call("Runtime.evaluate", {"expression": pagejs.SNAPSHOT, "returnByValue": True},
                              session=sid)["result"]["value"]
                texts = [r[4] for r in snap["runs"]]
                self.assertIn("Merhaba dünya", texts)
                self.assertIn("bağlantı", texts)
                self.assertNotIn("gizli", texts)  # a label hidden in a 1px box
                first = snap["styles"][snap["runs"][texts.index("Merhaba dünya")][5]]
                self.assertEqual(first[:3], [255, 204, 0])
                link = snap["styles"][snap["runs"][texts.index("bağlantı")][5]]
                self.assertTrue(link[4] & 2)
                self.assertEqual([f[4:6] for f in snap["fields"]], [["input", "yazı"]])
                # Icons drawn by a background or a mask, their own or a ::before's, are pictures; one with words is not.
                # One under a checkbox no one sees (a menu's button) is still seen.
                self.assertEqual(sorted((round(p[0]), p[5]) for p in snap["pics"]),
                                 [(10, "bg"), (40, "bg"), (100, "bg"), (130, "bg")])
                # The pixels carry no text: the page's background colour only.
                c.call("Page.startScreencast", {"format": "png", "maxWidth": 100, "maxHeight": 60}, session=sid)
                while True:
                    m, p = events.get(timeout=20)
                    if m == "Page.screencastFrame":
                        break
                w, h, rgb = png.decode(base64.b64decode(p["data"]))
                top = rgb[:w * 3 * max(h // 8, 1)]
                colours = {tuple(top[i:i + 3]) for i in range(0, len(top), 3)}
                self.assertTrue(all(abs(r - 16) + abs(g - 48) + abs(b2 - 80) < 40 for r, g, b2 in colours), colours)
            finally:
                b.stop()

    def test_default_transport(self):
        self.drive(pipe=None)

    @unittest.skipIf(os.name == "nt", "Windows has the port only")
    def test_port_transport(self):
        self.drive(pipe=False)


if __name__ == "__main__":
    unittest.main()
