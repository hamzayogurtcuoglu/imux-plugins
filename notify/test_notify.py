"""Tests of notify.py: synthetic events, a local server standing for ntfy."""

import io
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import notify  # noqa: E402


class Ntfy(BaseHTTPRequestHandler):
    """Keeps every request; answers the status the test asks for."""

    status = 200
    got = []

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        Ntfy.got.append((self.path, dict(self.headers), json.loads(self.rfile.read(n))))
        self.send_response(Ntfy.status)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        os.environ["IMUX_PLUGIN_DATA"] = self.data
        os.environ.pop("IMUX_BIN", None)
        Ntfy.got, Ntfy.status = [], 200
        self.httpd = HTTPServer(("127.0.0.1", 0), Ntfy)
        self.server = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def configure(self, **kw):
        cfg = {"server": self.server, "topic": "imux-test", "events": list(notify.EVENTS), "show_project": True, "token": ""}
        cfg.update(kw)
        notify.save(cfg)

    def event(self, **ev):
        return notify.cmd_event(io.StringIO(json.dumps(ev)))

    def test_server(self):
        for ok in ("https://ntfy.sh", "https://ntfy.example.com/", "http://localhost:8080", "http://127.0.0.1"):
            notify.check_server(ok)
        self.assertEqual(notify.check_server(" https://ntfy.sh/ "), "https://ntfy.sh")
        for bad in ("http://ntfy.sh", "ftp://ntfy.sh", "ntfy.sh", "https://ntfy.sh/topic", "https://u:p@ntfy.sh", "https://ntfy.sh?x=1", ""):
            with self.assertRaises(notify.Error, msg=bad):
                notify.check_server(bad)

    def test_topic(self):
        self.assertEqual(notify.check_topic(" imux-a_b9 "), "imux-a_b9")
        for bad in ("", "a b", "a/b", "x" * 65, "ü"):
            with self.assertRaises(notify.Error, msg=bad):
                notify.check_topic(bad)
        a, b = notify.new_topic(), notify.new_topic()
        self.assertNotEqual(a, b)
        self.assertTrue(notify.TOPIC.match(a) and len(a) >= 24, a)

    def test_messages(self):
        ev = {"agent": "claude", "project": "/home/me/code/api/"}
        self.assertEqual(notify.message(dict(ev, kind="agent.needs_you"), True), ("claude needs you", "in api", 4, "raising_hand"))
        self.assertEqual(notify.message(dict(ev, kind="agent.done"), True)[:2], ("claude finished", "in api"))
        self.assertEqual(notify.message(dict(ev, kind="limit.hit", until="15:00"), True)[1], "in api · until 15:00")
        self.assertEqual(notify.message({"kind": "agent.done", "project": "C:\\code\\api"}, True)[:2], ("An agent finished", "in api"))
        hidden = notify.message(dict(ev, kind="agent.needs_you"), False)
        self.assertNotIn("api", hidden[0] + hidden[1])
        self.assertIsNone(notify.message(dict(ev, kind="project.open"), True))

    def test_event_sent(self):
        self.configure(token="tk_secret")
        self.assertEqual(self.event(kind="agent.needs_you", agent="codex", project="/p/shop", pane="%3"), 0)
        self.assertEqual(len(Ntfy.got), 1)
        path, headers, body = Ntfy.got[0]
        self.assertEqual(path, "/")
        self.assertEqual(headers.get("Authorization"), "Bearer tk_secret")
        self.assertEqual(body, {"topic": "imux-test", "title": "codex needs you", "message": "in shop", "priority": 4, "tags": ["raising_hand"]})

    def test_event_filtered(self):
        self.configure(events=["agent.needs_you"])
        self.assertEqual(self.event(kind="agent.done", agent="claude", project="/p/x"), 0)
        self.assertEqual(self.event(kind="project.open", project="/p/x"), 0)
        self.assertEqual(Ntfy.got, [])

    def test_not_set_up(self):
        self.assertEqual(self.event(kind="agent.done", agent="claude"), 0)
        self.assertEqual(Ntfy.got, [])
        self.assertEqual(notify.main(["notify.py", "test"]), 1)

    def test_bad_input(self):
        self.configure()
        self.assertEqual(notify.cmd_event(io.StringIO("not json")), 1)
        self.assertEqual(notify.cmd_event(io.StringIO("[1]")), 1)
        self.assertEqual(Ntfy.got, [])

    def test_server_refuses(self):
        self.configure()
        Ntfy.status = 403
        self.assertEqual(notify.main(["notify.py", "test"]), 1)

    def test_settings(self):
        self.configure(token="tk_secret")
        cfg = notify.load()
        self.assertEqual((cfg["server"], cfg["topic"], cfg["token"]), (self.server, "imux-test", "tk_secret"))
        if os.name != "nt":
            mode = stat.S_IMODE(os.stat(notify.config_path()).st_mode)
            self.assertEqual(mode, 0o600)
        with open(notify.config_path(), "w", encoding="utf-8") as f:
            json.dump({"server": "http://ntfy.sh", "topic": "x"}, f)
        with self.assertRaises(notify.Error):
            notify.load()

    def test_test_command(self):
        self.configure()
        self.assertEqual(notify.main(["notify.py", "test"]), 0)
        self.assertEqual(Ntfy.got[0][2]["title"], "i-mux")


if __name__ == "__main__":
    unittest.main()
