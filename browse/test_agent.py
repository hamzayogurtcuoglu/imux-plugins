"""Tests for D200 and D204 without a browser: the agent's control server,
keys, Termium's install checks, the launcher and the pipe Browse shares with
Termium's server. Standard library only, synthetic data only: no download,
no engine of the owner's, no real Termium."""

import hashlib
import http.client
import io
import json
import os
import select
import shutil
import stat
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Tests never ask the engine they may run in (the owner's): only fakes.
os.environ.pop("TMUX", None)
os.environ.pop("TMUX_PANE", None)

from browselib import chrome, control, driver, engine, launcher, mux, termium  # noqa: E402
from browselib.cdp import Closed  # noqa: E402

POSIX = os.name != "nt"


class KeysTest(unittest.TestCase):
    def test_key_event(self):
        self.assertEqual(driver.key_event("enter"), (0, ("Enter", "Enter", 13, "\r")))
        self.assertEqual(driver.key_event("ctrl+a"), (2, ("a", "KeyA", 65, "")))
        self.assertEqual(driver.key_event("shift+tab")[0], 8)
        self.assertEqual(driver.key_event("b")[1][3], "b")
        for bad in ("hyper+a", "nothing", ""):
            with self.assertRaises(driver.Refused):
                driver.key_event(bad)

    def test_flags(self):
        args, f = driver.flags(["--timeout", "5", "Done", "--gone"], ("--gone",), ("--timeout",))
        self.assertEqual((args, f), (["Done"], {"--timeout": "5", "--gone": True}))

    def test_fence_outlasts_the_text(self):
        self.assertEqual(driver.fence("a"), "```\na\n```")
        self.assertTrue(driver.fence("x ```` y").startswith("`````\n"))

    def test_search(self):
        self.assertEqual(driver.search_of({}), driver.places.DEFAULT_SEARCH)
        self.assertEqual(driver.search_of({"search": "https://s.example/?q=%s"}), "https://s.example/?q=%s")
        self.assertEqual(driver.search_of({"search": "http://evil.example/?q=%s"}), driver.places.DEFAULT_SEARCH)
        self.assertEqual(driver.search_of({"search": "https://no-placeholder.example/"}), driver.places.DEFAULT_SEARCH)


class ControlTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.calls = []

        def handle(action, args, caller):
            self.calls.append((action, args, caller))
            return (action != "bad"), "did %s %s" % (action, " ".join(args))
        self.s = control.Server(os.path.join(self.dir, "ctl"), handle, {"agent_pane": "%5", "project": "/p"})
        self.addCleanup(self.s.stop)

    def test_the_file_and_an_action(self):
        found = control.browsers(os.path.join(self.dir, "ctl"))
        self.assertEqual(len(found), 1)
        d = found[0]
        if POSIX:
            self.assertEqual(stat.S_IMODE(os.stat(d["file"]).st_mode), 0o600)
        self.assertEqual(control.choose(found, "%5", ""), d)
        self.assertEqual(control.send(d, "click", ["3"], "%5", 5), (200, "did click 3"))
        self.assertEqual(self.calls, [("click", ["3"], "%5")])
        self.assertEqual(control.send(d, "bad", [], "", 5)[0], 422)

    def test_show_brings_the_open_one(self):
        """prefix u and the icon: the project's open browser is asked to come
        to the front; with none in the project, a new one opens in a tab."""
        import browse
        env = {"IMUX_PROJECT": "/p", "IMUX_PANE": "%9"}
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch("subprocess.run") as run:
            self.assertEqual(browse.show(self.dir), 0)
            run.assert_not_called()
        self.assertEqual(self.calls, [("front", [], "%9")])
        if not POSIX:
            return
        log = os.path.join(self.dir, "argv")
        imux = os.path.join(self.dir, "imux")
        with open(imux, "w") as f:
            f.write("#!/bin/sh\nprintf '%%s ' \"$@\" > %s\n" % log)
        os.chmod(imux, 0o700)
        with unittest.mock.patch.dict(os.environ, dict(env, IMUX_PROJECT="/other", IMUX_BIN=imux)):
            self.assertEqual(browse.show(self.dir), 0)
        with open(log) as f:
            self.assertEqual(f.read().strip(), "plugin run browse open --pane %9")
        self.assertEqual(len(self.calls), 1)  # the other project's browser was not asked

    def raw(self, headers, body=b'{"action": "snapshot"}'):
        c = http.client.HTTPConnection("127.0.0.1", self.s.port, timeout=5)
        try:
            c.putrequest("POST", "/do", skip_host=True)
            for k, v in headers.items():
                c.putheader(k, v)
            c.putheader("Content-Length", str(len(body)))
            c.endheaders(body)
            return c.getresponse().status
        finally:
            c.close()

    def test_refused(self):
        host = "127.0.0.1:%d" % self.s.port
        ok = {"Host": host, control.HEADER: self.s.token}
        self.assertEqual(self.raw(ok), 200)
        self.assertEqual(self.raw({"Host": host, control.HEADER: "0" * 64}), 403)
        self.assertEqual(self.raw({"Host": host}), 403)
        self.assertEqual(self.raw(dict(ok, Origin="https://evil.example")), 403)
        self.assertEqual(self.raw(dict(ok, Host="evil.example:%d" % self.s.port)), 403)
        self.assertEqual(self.raw(dict(ok, **{"Sec-Fetch-Site": "cross-site"})), 403)
        self.assertEqual(self.raw(ok, b"not json"), 400)
        self.assertEqual(len(self.calls), 1)

    def test_gone_browsers_are_forgotten(self):
        folder = os.path.join(self.dir, "ctl")
        with socketless_port() as port:
            with open(os.path.join(folder, "1.json"), "w") as f:
                json.dump({"port": port, "token": "x", "started": time.time() + 99}, f)
        found = control.browsers(folder)
        self.assertEqual([d["port"] for d in found], [self.s.port])
        self.assertFalse(os.path.exists(os.path.join(folder, "1.json")))

    def test_choose(self):
        a = {"agent_pane": "%1", "project": "/a"}
        b = {"agent_pane": "%2", "project": "/b"}
        self.assertIs(control.choose([a, b], "%2", "/a"), b)
        self.assertIs(control.choose([a, b], "%9", "/b"), b)
        self.assertIs(control.choose([a, b], "%9", "/z"), a)
        self.assertIsNone(control.choose([], "%1", "/a"))


class socketless_port:
    """A port nothing listens on."""

    def __enter__(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        return self.port

    def __exit__(self, *a):
        return False


class ProfileTest(unittest.TestCase):
    """A second browser window gets a profile of its own: Chrome refuses two
    browsers on one profile."""

    def test_pick(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(chrome.pick_profile(d), os.path.join(d, "profile"))
            self.assertEqual(chrome.pick_profile(d, {"profile"}), os.path.join(d, "profile-2"))
            self.assertEqual(chrome.pick_profile(d, {"profile", "profile-2"}), os.path.join(d, "profile-3"))
            with self.assertRaises(chrome.NoProfile):
                chrome.pick_profile(d, {"profile"} | {"profile-%d" % i for i in range(2, chrome.PROFILES + 1)})

    @unittest.skipUnless(POSIX, "Chrome's lock is a link on macOS and Linux")
    def test_lock(self):
        import socket
        with tempfile.TemporaryDirectory() as d:
            prof = os.path.join(d, "profile")
            os.makedirs(prof)
            lock = os.path.join(prof, "SingletonLock")
            os.symlink("%s-%d" % (socket.gethostname(), os.getpid()), lock)  # held by a live process
            self.assertTrue(chrome.profile_locked(prof))
            self.assertEqual(chrome.pick_profile(d), os.path.join(d, "profile-2"))
            os.remove(lock)
            os.symlink("%s-%d" % (socket.gethostname(), 2 ** 22 + 12345), lock)  # left by a gone one
            self.assertFalse(chrome.profile_locked(prof))
            os.remove(lock)
            os.symlink("elsewhere-%d" % os.getpid(), lock)  # another computer's (a shared home)
            self.assertFalse(chrome.profile_locked(prof))

    def test_with_profile(self):
        args = ["--headless=new", "--user-data-dir=/tmp/puppeteer_dev_chrome_profile-x", "--no-first-run"]
        self.assertEqual(chrome.with_profile(args, "/data/profile"),
                         ["--headless=new", "--no-first-run", "--user-data-dir=/data/profile"])


FAKE_CHROME = r'''import json, os, sys
buf = b""
while b"\0" not in buf:
    chunk = os.read(3, 4096)
    if not chunk:
        break
    buf += chunk
stdin = os.read(0, 10)
out = json.dumps({"got": buf.split(b"\0")[0].decode(), "argv": sys.argv[1:], "stdin": stdin.decode()})
os.write(4, out.encode() + b"\0")
print("a line for the log")
'''


_pending = {}


def read_msg(fd, timeout=10.0):
    """One NUL-ended message from fd, or None at its end."""
    buf = _pending.pop(fd, b"")
    end = time.time() + timeout
    while b"\0" not in buf:
        left = end - time.time()
        if left <= 0:
            _pending[fd] = buf
            raise AssertionError("no message in %g s" % timeout)
        r, _, _ = select.select([fd], [], [], left)
        if not r:
            continue
        chunk = os.read(fd, 1 << 16)
        if not chunk:
            return None
        buf += chunk
    msg, rest = buf.split(b"\0", 1)
    if rest:
        _pending[fd] = rest
    return msg


def close_quietly(fd):
    try:
        os.close(fd)
    except OSError:
        pass


@unittest.skipUnless(POSIX, "the launcher runs where Termium does: macOS and Linux")
class StartTest(unittest.TestCase):
    """Chromium gets its pipe on fds 3 and 4, whatever numbers the launcher's
    own ends have (dash, Ubuntu's sh, takes no fd above 9: no shell is used)."""

    def test_pipe_on_3_and_4(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "chrome")
            with open(exe, "w") as f:
                f.write("#!%s\n%s" % (sys.executable, FAKE_CHROME))
            os.chmod(exe, 0o700)
            held = [os.open(os.devnull, os.O_RDONLY) for _ in range(12)]  # the pipes get numbers above 9
            try:
                with open(os.path.join(d, "log"), "ab") as log:
                    proc, rfd, wfd = chrome.start(exe, ["--user-data-dir=" + d, "--remote-debugging-pipe"], log)
                    self.addCleanup(close_quietly, rfd)
                    self.addCleanup(close_quietly, wfd)
                    self.assertGreater(min(rfd, wfd), 9)
                    os.write(wfd, b'{"id":1,"method":"Browser.getVersion"}\0')
                    got = read_msg(rfd)
                    self.assertEqual(proc.wait(), 0)
            finally:
                for fd in held:
                    os.close(fd)
            d2 = json.loads(got)
            self.assertEqual(d2["got"], '{"id":1,"method":"Browser.getVersion"}')
            self.assertEqual(d2["argv"], ["--user-data-dir=" + d, "--remote-debugging-pipe"])
            self.assertEqual(d2["stdin"], "")
            with open(os.path.join(d, "log")) as f:
                self.assertIn("a line for the log", f.read())


@unittest.skipUnless(POSIX, "the launcher runs where Termium does: macOS and Linux")
class MuxTest(unittest.TestCase):
    """One Chromium, two drivers: Puppeteer's messages pass unchanged, Browse's
    are told apart by id and by session."""

    def setUp(self):
        self.p_r, self.p_w = os.pipe()  # Puppeteer -> mux
        self.u_r, self.u_w = os.pipe()  # mux -> Puppeteer
        self.c_r, self.c_w = os.pipe()  # mux -> Chromium
        self.k_r, self.k_w = os.pipe()  # Chromium -> mux
        self.m = mux.Mux(self.p_r, self.u_w, self.k_r, self.c_w)
        self.m.start()
        self.t = self.m.transport()
        for fd in (self.p_w, self.u_r, self.c_r, self.k_w):
            self.addCleanup(close_quietly, fd)

    def chrome_says(self, msg):
        os.write(self.k_w, (msg if isinstance(msg, bytes) else json.dumps(msg, separators=(",", ":")).encode()) + b"\0")

    def puppeteer_gets(self):
        return json.loads(read_msg(self.u_r))

    def browse_gets(self):
        box = []
        th = threading.Thread(target=lambda: box.append(self.t.recv()), daemon=True)
        th.start()
        th.join(10)
        self.assertTrue(box, "Browse got nothing")
        return json.loads(box[0])

    def attach(self):
        """Browse's browser session, as Chromium answers it: the attach event
        comes first, at the top, and is not Termium's."""
        self.t.send('{"id":1,"method":"Target.attachToBrowserTarget"}')
        sent = json.loads(read_msg(self.c_r))
        self.assertEqual(sent["id"], mux.OFFSET + 1)
        self.chrome_says({"method": "Target.attachedToTarget", "params": {"sessionId": "B1", "targetInfo": {"type": "browser"}}})
        self.chrome_says({"method": "Target.attachedToTarget",  # Puppeteer's own, meanwhile
                          "params": {"sessionId": "P7", "targetInfo": {"type": "page"}}})
        self.chrome_says({"id": mux.OFFSET + 1, "result": {"sessionId": "B1"}})
        self.assertEqual(self.browse_gets(), {"id": 1, "result": {"sessionId": "B1"}})

    def test_order_kept_while_browse_attaches(self):
        """Puppeteer attaches its own session as Browse does (Termium starting
        while the agent's first action runs): it gets its answer after its
        attach event, never before (it looks the session up by the event)."""
        self.t.send('{"id":1,"method":"Target.attachToBrowserTarget"}')
        read_msg(self.c_r)
        self.chrome_says({"method": "Target.attachedToTarget", "params": {"sessionId": "P1", "targetInfo": {"type": "browser"}}})
        self.chrome_says({"id": 3, "result": {"sessionId": "P1"}})  # Puppeteer's answer
        self.chrome_says({"method": "Target.attachedToTarget", "params": {"sessionId": "B1", "targetInfo": {"type": "browser"}}})
        self.chrome_says({"id": mux.OFFSET + 1, "result": {"sessionId": "B1"}})
        self.assertEqual(self.browse_gets()["result"]["sessionId"], "B1")
        self.assertEqual(self.puppeteer_gets()["method"], "Target.attachedToTarget")
        self.assertEqual(self.puppeteer_gets(), {"id": 3, "result": {"sessionId": "P1"}})
        self.chrome_says({"method": "Target.targetCreated", "params": {}})
        self.assertEqual(self.puppeteer_gets()["method"], "Target.targetCreated")  # B1's attach was not passed on

    def test_puppeteer_passes_unchanged(self):
        raw = b'{"id":7,"method":"Target.getTargets","params":{"filter":[{"type":"tab"}]}}'
        os.write(self.p_w, raw + b"\0")
        self.assertEqual(read_msg(self.c_r), raw)
        self.chrome_says(b'{"id":7,"result":{"targetInfos":[]}}')
        self.assertEqual(read_msg(self.u_r), b'{"id":7,"result":{"targetInfos":[]}}')

    def test_browse_session_and_events(self):
        self.attach()
        got = self.puppeteer_gets()  # the held attach that was Puppeteer's, not Browse's
        self.assertEqual(got["params"]["sessionId"], "P7")
        # A page Browse attaches from its session is Browse's; its events too.
        self.chrome_says({"method": "Target.attachedToTarget", "params": {"sessionId": "S2", "targetInfo": {"type": "page"}},
                          "sessionId": "B1"})
        self.assertEqual(self.browse_gets()["params"]["sessionId"], "S2")
        self.chrome_says({"method": "Page.loadEventFired", "params": {}, "sessionId": "S2"})
        self.chrome_says({"method": "Page.loadEventFired", "params": {}, "sessionId": "P7"})
        self.assertEqual(self.browse_gets()["sessionId"], "S2")
        self.assertEqual(self.puppeteer_gets()["sessionId"], "P7")
        # A big message (a screenshot) is told by its id or its session without reading it all.
        big = "x" * (mux.SMALL + 10)
        writer = threading.Thread(target=self.chrome_says, daemon=True,  # bigger than a pipe holds: read meanwhile
                                  args=(('{"id":9,"result":{"data":"%s"},"sessionId":"P7"}' % big).encode(),))
        writer.start()
        self.assertEqual(self.puppeteer_gets()["id"], 9)
        writer.join(10)
        self.chrome_says(('{"method":"Page.screencastFrame","params":{"data":"%s"},"sessionId":"S2"}' % big).encode())
        self.chrome_says(('{"id":%d,"result":{"data":"%s"},"sessionId":"S2"}' % (mux.OFFSET + 5, big)).encode())
        self.assertEqual(self.browse_gets()["method"], "Page.screencastFrame")
        self.assertEqual(self.browse_gets()["id"], 5)
        # Browse's browser session ending is not told to Termium.
        self.chrome_says({"method": "Target.detachedFromTarget", "params": {"sessionId": "B1"}})
        self.chrome_says({"method": "Target.targetCreated", "params": {"targetInfo": {"targetId": "T"}}})
        self.assertEqual(self.puppeteer_gets()["method"], "Target.targetCreated")

    def test_capture_of_the_page_browse_hid(self):
        """Termium's next captures go to the page Browse just hid, which
        Chromium may never answer: they are answered as a closed session's."""
        self.chrome_says({"method": "Target.attachedToTarget", "params": {"sessionId": "C1", "targetInfo": {"targetId": "PA", "type": "page"}}})
        self.assertEqual(self.puppeteer_gets()["params"]["sessionId"], "C1")
        capture = b'{"method":"Page.captureScreenshot","params":{"format":"jpeg"},"id":40,"sessionId":"C1"}'
        os.write(self.p_w, capture + b"\0")
        self.assertEqual(read_msg(self.c_r), capture)  # shown: passed on
        self.m.switched("PB", "PA")
        os.write(self.p_w, capture + b"\0")
        os.write(self.p_w, b'{"method":"Target.getTargets","id":41}\0')
        self.assertEqual(self.puppeteer_gets(), {"id": 40, "error": {"code": -32001, "message": mux.CAPTURE_REFUSED}, "sessionId": "C1"})
        self.assertEqual(json.loads(read_msg(self.c_r))["id"], 41)  # Chromium never got the capture
        self.assertIn("Session closed", mux.CAPTURE_REFUSED)  # Termium tries again at once on that
        os.write(self.p_w, b'{"method":"Page.bringToFront","id":42,"sessionId":"C1"}\0')  # Termium shows it again itself
        self.assertEqual(json.loads(read_msg(self.c_r))["id"], 42)
        os.write(self.p_w, capture + b"\0")
        self.assertEqual(read_msg(self.c_r), capture)
        with unittest.mock.patch.object(mux, "HIDDEN_FOR", 0.05):
            self.m.switched("PB", "PA")
        time.sleep(0.1)
        os.write(self.p_w, capture + b"\0")  # only for a moment
        self.assertEqual(read_msg(self.c_r), capture)

    def test_ends_with_chromium(self):
        self.attach()
        os.close(self.k_w)  # Chromium is gone
        with self.assertRaises(Closed):
            self.t.recv()
        self.assertEqual(self.puppeteer_gets()["params"]["sessionId"], "P7")
        self.assertIsNone(read_msg(self.u_r, 5))  # Puppeteer sees the pipe close
        with self.assertRaises(Closed):
            self.t.send('{"id":2,"method":"Browser.getVersion"}')

    def test_ends_with_puppeteer(self):
        os.close(self.p_w)  # Termium's server is gone: so goes the browser
        self.assertIsNone(read_msg(self.c_r, 5))


# --- Termium ---------------------------------------------------------------------------

def fake_install(root, version="v0.2.4"):
    """A whole Termium at root, as its installer leaves it (fakes)."""
    plat = termium.platform()
    manifest = {"version": version, "browser": "browser/chrome"}
    if plat:
        manifest["platform"] = plat
    for rel in (("bin", "termium"), ("runtime", "bin", "node"), ("browser", "chrome")):
        path = os.path.join(root, *rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(path, 0o755)
    server = os.path.join(root, "server", "dist", "src", "server.js")
    os.makedirs(os.path.dirname(server))
    open(server, "w").close()
    with open(os.path.join(root, "bundle.json"), "w") as f:
        json.dump(manifest, f)


def tar_of(members):
    """A .tar.gz of (name, kind, data or link target) in memory."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, kind, extra in members:
            ti = tarfile.TarInfo(name)
            if kind == "dir":
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(ti)
            elif kind == "file":
                data = extra.encode() if isinstance(extra, str) else extra
                ti.size, ti.mode = len(data), 0o755
                tar.addfile(ti, io.BytesIO(data))
            elif kind == "sym":
                ti.type, ti.linkname = tarfile.SYMTYPE, extra
                tar.addfile(ti)
            elif kind == "hard":  # with its file's mode, as tar writes it
                ti.type, ti.linkname, ti.mode = tarfile.LNKTYPE, extra, 0o755
                tar.addfile(ti)
            elif kind == "fifo":
                ti.type = tarfile.FIFOTYPE
                tar.addfile(ti)
    return buf.getvalue()


# Termium's own shape: "./", links that climb then go down, a hard link to a file before it.
GOOD = [(".", "dir", None), ("./bin", "dir", None), ("./bin/termium", "file", "#!/bin/sh\n"), ("./server", "dir", None),
        ("./server/a.js", "file", "x"), ("./node_modules", "dir", None),
        ("./node_modules/termium-server", "sym", "../server"),
        ("./node_modules/.bin", "dir", None), ("./node_modules/.bin/cli", "sym", "../../server/a.js"),
        ("./bin/again", "hard", "./bin/termium")]


class TermiumTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))

    def check(self, members):
        path = os.path.join(self.dir, "t.tar.gz")
        with open(path, "wb") as f:
            f.write(tar_of(members))
        with tarfile.open(path, "r:gz") as tar:
            termium._safe(tar)

    def test_archive_checks(self):
        self.check(GOOD)
        bad = {
            "absolute": [("/etc/passwd", "file", "x")],
            "dotdot": [("a/../../x", "file", "x")],
            "drive": [("C:/x", "file", "x")],
            "twice": [("a", "file", "x"), ("./a", "file", "y")],
            "under a link": [("d", "dir", None), ("d/l", "sym", "."), ("d/l/x", "file", "x")],
            "absolute link": [("l", "sym", "/etc")],
            "link out": [("l", "sym", "../x")],
            "deep link out": [("d", "dir", None), ("d/l", "sym", "../../x")],
            "climbs after going down": [("d", "dir", None), ("d/e", "dir", None), ("d/x", "sym", "e/../../y")],
            "hard link to nothing": [("h", "hard", "missing")],
            "hard link to a link": [("l", "sym", "x"), ("h", "hard", "l")],
            "hard link out": [("h", "hard", "/etc/passwd")],
            "special": [("p", "fifo", None)],
        }
        for why, members in bad.items():
            with self.subTest(why):
                with self.assertRaises(termium.Unavailable):
                    self.check(members)

    @unittest.skipUnless(POSIX, "links in an archive: macOS and Linux")
    def test_extract(self):
        path = os.path.join(self.dir, "t.tar.gz")
        with open(path, "wb") as f:
            f.write(tar_of(GOOD))
        dest = os.path.join(self.dir, "app")
        os.makedirs(dest)
        termium.extract(path, dest)
        self.assertEqual(os.path.realpath(os.path.join(dest, "node_modules", "termium-server")),
                         os.path.realpath(os.path.join(dest, "server")))
        self.assertTrue(os.access(os.path.join(dest, "bin", "termium"), os.X_OK))

    def test_load_and_find(self):
        root = os.path.join(self.dir, "share", "termium", "versions", "v0.2.4")
        fake_install(root)
        t = termium.load(root)
        self.assertIsNotNone(t)
        self.assertEqual(t.version, "v0.2.4")
        self.assertEqual(t.browser, os.path.join(root, "browser", "chrome"))
        if POSIX:
            os.symlink(os.path.join("versions", "v0.2.4"), os.path.join(self.dir, "share", "termium", "current"))
            self.assertEqual(termium.find({"XDG_DATA_HOME": os.path.join(self.dir, "share"), "PATH": ""}).root,
                             os.path.realpath(root))
            bin_dir = os.path.join(self.dir, "bin")
            os.makedirs(bin_dir)
            os.symlink(os.path.join(root, "bin", "termium"), os.path.join(bin_dir, "termium"))
            self.assertEqual(termium.find({"HOME": os.path.join(self.dir, "nowhere"), "PATH": bin_dir}).root,
                             os.path.realpath(root))
        self.assertIsNone(termium.find({"HOME": os.path.join(self.dir, "nowhere"), "PATH": ""}))
        with open(os.path.join(root, "bundle.json"), "w") as f:
            json.dump({"version": "v0.2.4", "browser": "../../elsewhere/chrome"}, f)
        self.assertIsNone(termium.load(root))  # a browser outside Termium's folder is not run
        fake_install(os.path.join(self.dir, "other"))
        os.remove(os.path.join(self.dir, "other", "runtime", "bin", "node"))
        self.assertIsNone(termium.load(os.path.join(self.dir, "other")))

    def test_homes(self):
        self.assertEqual(termium.homes({"TERMIUM_HOME": "/t", "XDG_DATA_HOME": "/x", "HOME": "/h"}), ["/t"])
        self.assertEqual(termium.homes({"XDG_DATA_HOME": "/x", "HOME": "/h"}), [os.path.join("/x", "termium")])
        self.assertEqual(termium.homes({"HOME": "/h"}), [os.path.join("/h", ".local", "share", "termium")])

    def test_glibc_set_aside(self):
        lib = os.path.join(self.dir, "lib")
        os.makedirs(lib)
        for name, data in (("libnew.so.1", b"\x7fELF GLIBC_2.17\0GLIBC_2.36\0"), ("libold.so.2", b"\x7fELF GLIBC_2.2.5\0GLIBC_2.17\0"),
                           ("notes.txt", b"GLIBC_2.99")):
            with open(os.path.join(lib, name), "wb") as f:
                f.write(data)
        self.assertEqual(termium.needs(os.path.join(lib, "libnew.so.1")), (2, 36))
        self.assertEqual(termium.set_aside(lib, (2, 35)), ["libnew.so.1"])
        self.assertEqual(sorted(os.listdir(lib)), ["libold.so.2", "notes.txt"])
        self.assertEqual(termium.set_aside(lib, (2, 40)), [])

    def test_environment_and_args(self):
        root = os.path.join(self.dir, "t")
        fake_install(root)
        t = termium.load(root)
        env = termium.environment(t, "/data/bin/browse-chromium", "/data", {"PATH": "/usr/bin", "HOME": "/h"})
        self.assertEqual(env["TERMIUM_SERVER"], t.server)
        self.assertEqual(env["PATH"], os.path.dirname(t.node) + os.pathsep + "/usr/bin")
        self.assertEqual(env["PUPPETEER_EXECUTABLE_PATH"], "/data/bin/browse-chromium")
        self.assertEqual(env["IMUX_BROWSE_CHROME"], t.browser)
        self.assertEqual(env["IMUX_BROWSE_DATA"], "/data")
        self.assertEqual("LD_LIBRARY_PATH" in env, sys.platform.startswith("linux"))
        home = os.path.join(self.dir, "home")
        self.assertEqual(termium.args(env={"HOME": home}), ["--splash", "NONE", "--homepage", "about:termium"])
        self.assertEqual(termium.args("https://example.com/", {"HOME": home})[-1], "https://example.com/")
        self.assertEqual(termium.args(env={"HOME": home, "TERMIUM_HOMEPAGE": "https://mine.example"}), ["--splash", "NONE"])
        for renderer in ("tcell", "sixel"):
            self.assertEqual(termium.args("https://example.com/", {"HOME": home}, renderer=renderer),
                             ["--splash", "NONE", "--homepage", "about:termium", "--renderer", renderer, "https://example.com/"])
        settings = os.path.join(self.dir, "config", "termium")
        os.makedirs(settings)
        with open(os.path.join(settings, "settings.json"), "w") as f:
            json.dump({"homepage": "https://mine.example"}, f)
        env = {"HOME": home, "XDG_CONFIG_HOME": os.path.join(self.dir, "config")}
        self.assertEqual(termium.args(env=env), ["--splash", "NONE"] if sys.platform != "darwin" else
                         ["--splash", "NONE", "--homepage", "about:termium"])

    def test_https_only(self):
        with self.assertRaises(termium.Unavailable):
            termium.download("http://github.com/x", os.path.join(self.dir, "x"))
        import urllib.request
        req = urllib.request.Request("https://github.com/x")
        with self.assertRaises(termium.Unavailable):
            termium._HTTPSOnly().redirect_request(req, None, 302, "Found", {}, "http://evil.example/x")

    def fake_release(self):
        """A release archive whose installer lays a fake Termium out as the real one does."""
        script = ("#!/bin/sh\n"
                  "[ \"$1\" = --install-bundle ] || exit 2\n"
                  "[ \"$TERMIUM_NO_MODIFY_PATH\" = 1 ] || exit 3\n"
                  "[ -n \"$TERMIUM_INSTALL_SHA256\" ] || exit 4\n"
                  "root=\"$HOME/.local/share/termium/versions/v0.2.4\"\n"
                  "mkdir -p \"$root\" && cp -R \"$(dirname \"$0\")/../payload/.\" \"$root/\" &&"
                  " ln -s versions/v0.2.4 \"$HOME/.local/share/termium/current\"\n")
        payload = os.path.join(self.dir, "payload")
        fake_install(payload)
        members = [(".", "dir", None), ("./bin", "dir", None), ("./bin/termium", "file", script)]
        for base, dirs, files in os.walk(payload):
            rel = os.path.relpath(base, self.dir).replace(os.sep, "/")
            members.append(("./" + rel, "dir", None))
            for name in files:
                with open(os.path.join(base, name), "rb") as f:
                    members.append(("./%s/%s" % (rel, name), "file", f.read()))
        return tar_of(members)

    @unittest.skipUnless(POSIX, "Termium runs on macOS and Linux")
    def test_install(self):
        data = self.fake_release()
        digest = hashlib.sha256(data).hexdigest()
        home = os.path.join(self.dir, "home")
        os.makedirs(home)
        env = {"HOME": home, "PATH": os.environ.get("PATH", "")}

        def fetch(url, path):
            self.assertTrue(url.startswith("https://github.com/codr1/termium/releases/download/v0.2.4/"))
            with open(path, "wb") as f:
                f.write(data)
            return hashlib.sha256(data).hexdigest()
        plat = termium.platform() or "linux-amd64"
        with unittest.mock.patch.object(termium, "platform", return_value=plat), \
                unittest.mock.patch.dict(termium.SHA256, {plat: "0" * 64}):
            with self.assertRaises(termium.Unavailable):  # not the archive Browse pins
                termium.install(lambda s: None, fetch=fetch, env=env)
        self.assertFalse(os.path.exists(os.path.join(home, ".local")))
        with unittest.mock.patch.object(termium, "platform", return_value=plat), \
                unittest.mock.patch.dict(termium.SHA256, {plat: digest}):
            said = []
            t = termium.install(said.append, fetch=fetch, env=env)
        self.assertEqual(t.root, os.path.realpath(os.path.join(home, ".local", "share", "termium", "versions", "v0.2.4")))
        self.assertTrue(any("Checked" in s for s in said))
        self.assertEqual(sorted(os.listdir(home)), [".local"])  # no shell profile was written
        with unittest.mock.patch.object(termium, "platform", return_value=None):
            with self.assertRaises(termium.Unavailable):
                termium.install(lambda s: None, fetch=fetch, env=env)


class LauncherTest(unittest.TestCase):
    def test_script(self):
        with tempfile.TemporaryDirectory() as d:
            path = launcher.script(d, "/usr/bin/python3", "/plugins/browse dir/browse.py")
            self.assertEqual(path, os.path.join(d, "bin", "browse-chromium"))
            with open(path) as f:
                self.assertEqual(f.read(), "#!/bin/sh\nexec /usr/bin/python3 '/plugins/browse dir/browse.py' mux \"$@\"\n")
            if POSIX:
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o700)
            self.assertEqual(launcher.script(d, "/usr/bin/python3", "/b.py"), path)  # written again in place

    def test_refuses_without_termium(self):
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(launcher.run([], {"IMUX_BROWSE_DATA": d}), 2)
            self.assertIn("Termium", err.getvalue())

    def test_config(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(launcher.config(d), {})
            with open(os.path.join(d, "config.json"), "w") as f:
                f.write('{"agent_drive": false}')
            self.assertEqual(launcher.config(d), {"agent_drive": False})


@unittest.skipUnless(POSIX, "a fake engine is a shell script")
class EngineTest(unittest.TestCase):
    def test_keep_title(self):
        self.assertFalse(engine.keep_title({}))
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "argv")
            core = os.path.join(d, "imux-core")
            with open(core, "w") as f:
                f.write("#!/bin/sh\nprintf '%%s ' \"$@\" > %s\n" % log)
            os.chmod(core, 0o700)
            env = {"IMUX_BIN": os.path.join(d, "imux"), "TMUX": "/tmp/fake,1,0", "TMUX_PANE": "%3", "PATH": ""}
            self.assertEqual(engine.engine_bin(env), core)
            self.assertTrue(engine.keep_title(env))
            with open(log) as f:
                self.assertEqual(f.read().strip(), "set-option -p -t %3 allow-set-title off")

    def test_client_sixel(self):
        self.assertIsNone(engine.client_sixel({}))
        with tempfile.TemporaryDirectory() as d:
            log, answer = os.path.join(d, "argv"), os.path.join(d, "answer")
            core = os.path.join(d, "imux-core")
            with open(core, "w") as f:
                f.write("#!/bin/sh\nprintf '%%s|' \"$@\" > %s\ncat %s\n" % (log, answer))
            os.chmod(core, 0o700)
            env = {"IMUX_BIN": os.path.join(d, "imux"), "TMUX": "/tmp/fake,1,0", "TMUX_PANE": "%3", "PATH": ""}
            for features, want in [("256,RGB,sixel,sync,title", True), ("256,RGB,sync,title,extkeys", False),
                                   ("sixelish,RGB", False), ("", None)]:
                with open(answer, "w") as f:
                    f.write(features + "\n")
                self.assertIs(engine.client_sixel(env), want, features)
            with open(log) as f:
                self.assertEqual(f.read(), "display-message|-p|-t|%3|#{client_termfeatures}|")
            with open(core, "w") as f:
                f.write("#!/bin/sh\necho sixel\nexit 1\n")
            self.assertIsNone(engine.client_sixel(env))


class BrowsePyTest(unittest.TestCase):
    def test_windows_says_so(self):
        import browse
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.object(browse.os, "name", "nt"), \
                unittest.mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(browse.open_browser(["browse.py", "open"], d, {}), 1)
        self.assertIn("WSL", out.getvalue())

    def test_agent_before_termium_is_installed(self):
        import browse
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.object(browse.termium, "find", return_value=None), \
                unittest.mock.patch.dict(os.environ, {"IMUX_PANE": "%1", "IMUX_PROJECT": "/p"}), \
                unittest.mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(browse.agent(["browse.py", "agent", "snapshot"], d), 1)
        self.assertIn("WSL" if not POSIX else "not installed yet", err.getvalue())

    def test_help(self):
        import browse
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(browse.agent(["browse.py", "agent", "help"], d), 0)
        self.assertIn("tabs | tab <n> | close", out.getvalue())


if __name__ == "__main__":
    unittest.main()
