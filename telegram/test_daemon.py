"""Tests of the daemon: one at a time, the spool, the event entry, and a
whole run: an event starts it detached, it posts, it types, it stops."""

import json
import os
import stat
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import CHAT, FAKE_IMUX, HERE, OPERATOR, Base  # noqa: E402
from tgbridge import daemon, util  # noqa: E402

SCRIPT = os.path.join(HERE, "telegram.py")


class LockTest(Base):
    def test_one_at_a_time(self):
        a, b = daemon.Lock(daemon.lock_file()), daemon.Lock(daemon.lock_file())
        self.assertFalse(daemon.running())
        self.assertTrue(a.acquire())
        self.addCleanup(a.release)
        self.assertFalse(b.acquire())
        self.assertTrue(daemon.running())
        a.release()
        self.assertTrue(b.acquire())
        b.release()
        self.assertFalse(daemon.running())

    def test_second_daemon_exits(self):
        a = daemon.Lock(daemon.lock_file())
        self.assertTrue(a.acquire())
        self.addCleanup(a.release)
        p = subprocess.run([sys.executable, SCRIPT, "daemon"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.tg.calls, [])  # it did nothing


class SpoolTest(Base):
    def test_handoff_and_take(self):
        daemon.handoff({"kind": "agent.done", "pane": "%3", "agent": "claude", "extra": "dropped"})
        daemon.handoff({"kind": "limit.hit", "pane": "%4", "until": "15:00"})
        names = os.listdir(daemon.spool_dir())
        self.assertEqual(len(names), 2)
        self.assertFalse(any(n.startswith(".tmp") for n in names))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(daemon.spool_dir(), names[0])).st_mode), 0o600)
        evs = daemon.take_events(time.time())
        self.assertEqual([e["kind"] for e in evs], ["agent.done", "limit.hit"])
        self.assertNotIn("extra", evs[0])
        self.assertEqual(os.listdir(daemon.spool_dir()), [])

    def test_old_and_bad_events_dropped(self):
        name = daemon.handoff({"kind": "agent.done", "pane": "%3"})
        f = os.path.join(daemon.spool_dir(), name)
        old = time.time() - daemon.EVENT_MAX_AGE - 10
        os.utime(f, (old, old))
        with open(os.path.join(daemon.spool_dir(), "zz.json"), "w") as fh:
            fh.write("not json")
        self.assertEqual(daemon.take_events(time.time()), [])
        self.assertEqual(os.listdir(daemon.spool_dir()), [])

    def test_spool_is_capped(self):
        for i in range(daemon.SPOOL_MAX + 5):
            daemon.handoff({"kind": "agent.done", "pane": "%3"})
        self.assertEqual(len(os.listdir(daemon.spool_dir())), daemon.SPOOL_MAX)

    def test_settings_private(self):
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(util.path("config.json")).st_mode), 0o600)

    def test_event_before_setup(self):
        os.unlink(util.path("config.json"))
        p = subprocess.run([sys.executable, SCRIPT, "event"], input=b'{"kind": "agent.done", "pane": "%3"}',
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(p.returncode, 0)
        self.assertIn(b"not set up", p.stdout)
        self.assertFalse(os.path.exists(daemon.spool_dir()))


class RunTest(Base):
    def run_cmd(self, *args, stdin=b""):
        env = dict(os.environ, IMUX_BIN=FAKE_IMUX)
        start = time.monotonic()
        # Its output is a pipe, as i-mux's: it must close when the entry
        # ends, though the daemon it started runs on.
        p = subprocess.run([sys.executable, SCRIPT] + list(args), input=stdin, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env, timeout=30)
        return p, time.monotonic() - start

    def test_event_starts_daemon_that_posts_types_and_stops(self):
        self.addCleanup(daemon.stop)
        ev = json.dumps({"kind": "agent.done", "pane": "%3", "agent": "claude", "project": "/home/me/code/api"}).encode()
        p, took = self.run_cmd("event", stdin=ev)
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn(b"started it", p.stdout)
        self.assertLess(took, 15)
        self.assertTrue(self.wait_for(daemon.running, 10), "the daemon did not start")
        first_pid = daemon.pid()
        self.assertEqual(util.load_config()["imux_bin"], FAKE_IMUX)

        def posted():
            return any("finished" in t for t in self.tg.sent_texts(CHAT))
        self.assertTrue(self.wait_for(posted), self.log_tail())
        topic = self.tg.calls_of("createForumTopic")
        self.assertEqual(len(topic), 1)
        self.assertTrue(self.tg.calls_of("setMyCommands"))

        # The operator writes in the topic: the daemon types it into the agent.
        thread = [p for p in self.tg.calls_of("sendMessage") if "finished" in p["text"]][0]["message_thread_id"]
        self.tg.add_update(message={"message_id": 50, "date": int(time.time()), "text": "now run the tests",
                                    "message_thread_id": thread, "is_topic_message": True,
                                    "from": {"id": OPERATOR, "is_bot": False, "first_name": "Op"},
                                    "chat": {"id": CHAT, "type": "supergroup", "is_forum": True}})
        self.assertTrue(self.wait_for(lambda: any(c["stdin"] == "now run the tests" for c in self.imux_calls("send"))),
                        self.log_tail())

        # Another event: handed over, no second daemon.
        p, _ = self.run_cmd("event", stdin=json.dumps({"kind": "project.open", "project": "/x", "session": "x"}).encode())
        self.assertNotIn(b"started it", p.stdout)
        self.assertEqual(daemon.pid(), first_pid)

        p, _ = self.run_cmd("stop")
        self.assertIn(b"stopped", p.stdout)
        self.assertFalse(daemon.running())
        self.assertEqual(util.read_json(util.path("state.json"))["offset"], 2)
        log = self.log_tail()
        self.assertNotIn(util.load_config()["token"], log)
        self.assertNotIn("now run the tests", log)  # no message's text in the log

    def log_tail(self) -> str:
        try:
            with open(util.path("daemon.log"), encoding="utf-8") as f:
                return f.read()[-3000:]
        except OSError:
            return "(no daemon.log)"


if __name__ == "__main__":
    import unittest
    unittest.main()
