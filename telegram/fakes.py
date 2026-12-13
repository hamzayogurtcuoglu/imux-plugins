"""The tests' stand-ins: a fake Telegram Bot API server on 127.0.0.1, a
fake `imux` (fake_imux.py), a clock, and a base test case that sets up a
paired, bound bridge in a temporary data folder. Nothing real is reached:
no Telegram, no i-mux, no ~/.imux."""

import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

TOKEN = "123456789:AAtestTOKENtestTOKENtestTOKENtest0001"
OPERATOR = 4242
STRANGER = 6666
CHAT = -1001234567890
FAKE_IMUX = os.path.join(HERE, "fake_imux.py")
NOW = 1_800_000_000.0


class FakeTelegram:
    """Records every call; answers like the Bot API; serves the updates
    queued with add_update(); fails a method as told with fail()."""

    def __init__(self, token: str = TOKEN):
        self.token = token
        self.calls: List[Any] = []
        self.updates: List[Dict[str, Any]] = []
        self.failures: Dict[str, List[Any]] = {}
        self.files: Dict[str, bytes] = {}
        self.file_info: Dict[str, Dict[str, Any]] = {}
        self.next_id = 100
        self.next_update = 1
        self.cond = threading.Condition()
        self.me = {"id": 999, "is_bot": True, "first_name": "Bridge", "username": "imux_test_bot"}
        self.member = {"status": "administrator", "can_manage_topics": True, "can_pin_messages": True,
                       "can_delete_messages": True}
        self.webhook = ""
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status: int, body: Any) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                m = re.match(r"^/file/bot([^/]+)/(.+)$", self.path)
                if not m or m.group(1) != fake.token or m.group(2) not in fake.files:
                    self.reply(404, {"ok": False, "error_code": 404, "description": "Not Found"})
                    return
                data = fake.files[m.group(2)]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(n)
                m = re.match(r"^/bot([^/]+)/([A-Za-z]+)$", self.path)
                if not m or m.group(1) != fake.token:
                    self.reply(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
                    return
                method = m.group(2)
                ctype = self.headers.get("Content-Type", "")
                if ctype.startswith("multipart/"):
                    params = {"_multipart": raw.decode("utf-8", "replace")}
                else:
                    params = json.loads(raw.decode("utf-8") or "{}")
                status, body = fake.handle(method, params)
                self.reply(status, body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)

    def start(self) -> "FakeTelegram":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    # -- scripting --

    def add_update(self, **u: Any) -> int:
        with self.cond:
            u["update_id"] = self.next_update
            self.next_update += 1
            self.updates.append(u)
            self.cond.notify_all()
            return u["update_id"]

    def fail(self, method: str, code: int, description: str, **params: Any) -> None:
        self.failures.setdefault(method, []).append((code, description, params))

    def calls_of(self, method: str) -> List[Dict[str, Any]]:
        with self.cond:
            return [p for m, p in self.calls if m == method]

    def sent_texts(self, chat: Any = None) -> List[str]:
        return [p["text"] for p in self.calls_of("sendMessage") if chat is None or p.get("chat_id") == chat]

    def handle(self, method: str, params: Dict[str, Any]):
        with self.cond:
            if method != "getUpdates":
                self.calls.append((method, params))
            f = self.failures.get(method)
            if f:
                code, desc, extra = f.pop(0)
                body: Dict[str, Any] = {"ok": False, "error_code": code, "description": desc}
                if extra:
                    body["parameters"] = extra
                return code, body
            if method == "getUpdates":
                return 200, {"ok": True, "result": self._updates(params)}
            self.next_id += 1
            res: Any = True
            if method == "getMe":
                res = self.me
            elif method in ("sendMessage", "sendDocument"):
                res = {"message_id": self.next_id, "chat": {"id": params.get("chat_id")},
                       "message_thread_id": params.get("message_thread_id")}
            elif method == "createForumTopic":
                res = {"message_thread_id": self.next_id, "name": params.get("name")}
            elif method == "getChatMember":
                res = self.member
            elif method == "getWebhookInfo":
                res = {"url": self.webhook}
            elif method == "getFile":
                res = self.file_info.get(params.get("file_id"), {})
            return 200, {"ok": True, "result": res}

    def _updates(self, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        offset = int(params.get("offset") or 0)
        if offset < 0:
            self.updates = self.updates[offset:]
            return list(self.updates)
        self.updates = [u for u in self.updates if u["update_id"] >= offset]
        if not self.updates:
            self.cond.wait(min(float(params.get("timeout") or 0), 0.3))
        self.calls.append(("getUpdates", params))
        return [u for u in self.updates if u["update_id"] >= offset]


class Clock:
    def __init__(self, t: float = NOW):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


def pane(pane_id: str, agent: str = "claude", project: str = "api", state: str = "idle", name: str = "") -> Dict[str, Any]:
    return {"pane": pane_id, "address": "%s/%s" % (project, name or agent), "project": project, "agent": agent,
            "cwd": "/home/me/code/" + project, "session": project + "-1", "state": state, "idle_seconds": 9}


CLAUDE_DONE = """\
╭───────────────────────────────────────────╮
│ ✻ Welcome to Claude Code!                 │
╰───────────────────────────────────────────╯

> fix the failing test in parser.py

⏺ I'll look at the test first.

⏺ Read(parser.py)
  ⎿  Read 120 lines

⏺ Fixed: the loop now stops at the end of the input.
  The test passes:

      def parse(s):
          return s.split()

╭───────────────────────────────────────────╮
│ >                                         │
╰───────────────────────────────────────────╯
  ? for shortcuts
"""

CLAUDE_ASK = """\
⏺ Bash(rm -rf build)

╭───────────────────────────────────────────────────╮
│ Bash command                                      │
│                                                   │
│   rm -rf build                                    │
│   Remove the build folder                         │
│                                                   │
│ Do you want to proceed?                           │
│ ❯ 1. Yes                                          │
│   2. Yes, and don't ask again for rm commands     │
│   3. No, and tell Claude what to do differently   │
│      (esc)                                        │
╰───────────────────────────────────────────────────╯
"""


class Base(unittest.TestCase):
    """A paired, bound bridge with one agent (%3, claude in api)."""

    keys = True

    def setUp(self):
        from tgbridge import api, bridge, imux, util
        self.api, self.bridge_mod = api, bridge
        self.tmp = tempfile.mkdtemp(prefix="imux-tg-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env("IMUX_PLUGIN_DATA", os.path.join(self.tmp, "data"))
        self.tg = FakeTelegram().start()
        self.addCleanup(self.tg.stop)
        self.env("IMUX_TELEGRAM_API", self.tg.url)
        self.imux_file = os.path.join(self.tmp, "imux.json")
        self.env("FAKE_IMUX", self.imux_file)
        for k in ("TMUX_PANE", "IMUX_PANE"):
            self.env(k, None)
        self.script = {"panes": [pane("%3")], "screens": {"%3": CLAUDE_DONE}, "keys": self.keys}
        self.write_imux()
        self.cfg = {"token": TOKEN, "bot_id": 999, "bot_username": "imux_test_bot", "operator_id": OPERATOR,
                    "operator_name": "Op", "chat_id": CHAT, "chat_title": "Agents", "imux_bin": FAKE_IMUX}
        util.save_config(self.cfg)
        self.clock = Clock()
        self.bot = api.Bot(TOKEN, limiter=api.Limiter(enabled=False), sleep=lambda s: None)
        self.b = bridge.Bridge(util.load_config(), self.bot, imux.Imux(FAKE_IMUX), clock=self.clock)

    def env(self, k: str, v: Any) -> None:
        old = os.environ.get(k)
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
        self.addCleanup(lambda: os.environ.__setitem__(k, old) if old is not None else os.environ.pop(k, None))

    def write_imux(self) -> None:
        with open(self.imux_file, "w", encoding="utf-8") as f:
            json.dump(self.script, f)

    def imux_calls(self, cmd: str = "") -> List[Dict[str, Any]]:
        try:
            with open(self.imux_file + ".log", encoding="utf-8") as f:
                calls = [json.loads(l) for l in f]
        except FileNotFoundError:
            return []
        return [c for c in calls if not cmd or c["argv"][0] == cmd]

    def msg(self, text: str = "", frm: int = OPERATOR, chat: int = CHAT, thread: Any = None, **kw: Any) -> Dict[str, Any]:
        m: Dict[str, Any] = {"message_id": 7000 + len(self.tg.calls), "date": int(self.clock.t),
                             "from": {"id": frm, "is_bot": False, "first_name": "Op" if frm == OPERATOR else "Eve"},
                             "chat": {"id": chat, "type": "supergroup" if chat < 0 else "private", "is_forum": chat < 0}}
        if text:
            m["text"] = text
        if thread:
            m["message_thread_id"] = thread
            m["is_topic_message"] = True
        m.update(kw)
        return {"update_id": 1, "message": m}

    def topic(self, pane_id: str = "%3") -> Dict[str, Any]:
        t = self.b.live_topic(pane_id)
        self.assertIsNotNone(t, pane_id)
        return t

    def wait_for(self, cond, seconds: float = 20.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.1)
        return cond()
