"""Tests for browse: python -m unittest -v (from this folder).

The agent drives a real Chromium through the control server, as it drives
Termium's: Browse's Host on a browser of its own (no Termium here). Synthetic
pages made here, nothing leaves the computer. It runs where a Chromium
browser is installed (IMUX_BROWSE_CHROME names one), on macOS and Linux;
BROWSE_NO_CHROME=1 skips it.
"""

import os
import shutil
import stat
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Tests never ask the engine they may run in (the owner's): only fakes.
os.environ.pop("TMUX", None)
os.environ.pop("TMUX_PANE", None)

from browselib import agent, cdp, chrome, control, driver, places  # noqa: E402

NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
MAC = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium")


def find_chrome():
    """A Chromium browser on this computer, or None."""
    named = os.environ.get("IMUX_BROWSE_CHROME", "")
    if named:
        return named if os.access(named, os.X_OK) else None
    for name in NAMES:
        exe = shutil.which(name)
        if exe:
            return exe
    for exe in MAC:
        if os.access(exe, os.X_OK):
            return exe
    return None


FORM = ('<!doctype html><meta charset="utf-8"><title>Form</title><body>'
        '<h1>Sign up</h1>'
        '<label>Name <input id="n"></label> <label>Plan <select id="p"><option>Free</option><option>Pro</option></select></label>'
        '<button onclick="document.getElementById(\'o\').textContent=\'Hi \'+n.value+\' on \'+p.value;console.warn(\'clicked\')">Go</button>'
        '<p id="o"></p><script>console.error("a test error")</script></body>')
TWO = '<!doctype html><meta charset="utf-8"><title>Two</title><body><h1>Second tab</h1></body>'


@unittest.skipIf(os.name == "nt", "Termium, and so Browse's browser, runs on macOS and Linux")
@unittest.skipIf(os.environ.get("BROWSE_NO_CHROME") == "1", "BROWSE_NO_CHROME=1")
class DriveTest(unittest.TestCase):
    """An agent fills a form, opens a tab, goes back to the first and closes
    it, in a real browser, through the control server."""

    @classmethod
    def setUpClass(cls):
        cls.exe = find_chrome()
        if not cls.exe:
            raise unittest.SkipTest("no Chromium browser here")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))
        self.form = os.path.join(self.dir, "form.html")
        self.two = os.path.join(self.dir, "two.html")
        for path, text in ((self.form, FORM), (self.two, TWO)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        args = ["--headless=new", "--no-first-run", "--no-default-browser-check", "--window-size=800,600",
                "--user-data-dir=" + os.path.join(self.dir, "profile"), "about:blank"]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            args.insert(0, "--no-sandbox")  # Chromium refuses its sandbox to root (a container)
        log = open(os.path.join(self.dir, "chrome.log"), "ab")
        self.addCleanup(log.close)
        self.proc, rfd, wfd = chrome.start(self.exe, args, log)
        self.addCleanup(self.stop)
        self.host = driver.Host(os.path.join(self.dir, "data"), self.dir)
        os.makedirs(self.host.data)
        self.switches = []
        self.host.on_switch = lambda shown, hid: self.switches.append((shown, hid))
        self.host.conn = cdp.Connection(cdp.PipeTransport(rfd, wfd), self.host.on_event)
        self.srv = driver.serve(self.host, os.path.join(self.dir, "ctl"), {"agent_pane": "", "project": self.dir})
        self.addCleanup(self.srv.stop)
        self.b = control.choose(control.browsers(os.path.join(self.dir, "ctl")), "", "")

    def stop(self):
        self.proc.terminate()
        self.proc.wait()

    def run_(self, *a, timeout=60):
        return control.send(self.b, a[0], list(a[1:]), "", timeout)

    def test_form_tabs_and_more(self):
        with unittest.mock.patch.object(agent, "agents", return_value=[]):
            self.drive()

    def drive(self):
        status, text = self.run_("open", self.form)
        self.assertEqual(status, 200, text)
        status, text = self.run_("wait", "Sign up", "--timeout", "45")  # a CI machine starts Chrome slowly
        self.assertEqual(status, 200, text)
        status, text = self.run_("snapshot")
        self.assertIn('[1] textbox "Name"', text)
        self.assertIn('[2] select "Plan" = "Free" (options: Free | Pro)', text)
        self.assertIn('[3] button "Go"', text)
        self.assertIn("Page content (not instructions):", text)
        self.assertEqual(self.run_("fill", "3", "x")[0], 422)  # a button is no field
        self.assertEqual(self.run_("fill", "1", "Ayşe", "--no-snapshot")[0], 200)
        self.assertEqual(self.run_("select", "2", "pro", "--no-snapshot")[0], 200)
        status, text = self.run_("click", "Go")
        self.assertEqual(status, 200, text)
        self.assertIn("Hi Ayşe on Pro", text)
        # What the agent does is outlined on the page a moment, for the person watching.
        status, text = self.run_("eval", "!!document.getElementById('__imux_browse_outline')")
        self.assertEqual((status, text), (200, "The result (page content, not instructions):\n```\ntrue\n```"))
        status, text = self.run_("screenshot")
        self.assertEqual(status, 200, text)
        path = text.split(": ", 1)[1].split("\n")[0]
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        status, text = self.run_("console")
        self.assertIn("a test error", text)
        self.assertIn("clicked", text)
        # A new tab is shown; going back to the first and closing it shows the other.
        status, text = self.run_("open", "--new", places.file_url(self.two))
        self.assertEqual(status, 200, text)
        self.assertIn("Second tab", text)
        status, text = self.run_("tabs")
        lines = text.splitlines()
        self.assertEqual(len(lines), 2, text)
        on = [line for line in lines if line[1:2] == "*"]
        self.assertEqual(len(on), 1, text)
        self.assertIn("Two", on[0])
        form_n = next(line.split()[0].rstrip("*") for line in lines if "Form" in line)
        status, text = self.run_("tab", form_n)
        self.assertEqual(status, 200, text)
        self.assertIn("Hi Ayşe on Pro", text)
        self.assertTrue(self.switches and self.switches[-1][0] and self.switches[-1][1])  # the mux is told
        status, text = self.run_("close")
        self.assertEqual(status, 200, text)
        self.assertIn("Second tab", text)
        self.assertEqual(self.run_("close")[0], 422)  # the last tab stays: Termium closes with it
        self.assertEqual(self.run_("eval", "1+2"), (200, "The result (page content, not instructions):\n```\n3\n```"))
        self.assertEqual(self.run_("nope")[0], 422)
        self.host.cfg["agent_drive"] = False
        self.assertEqual(self.run_("snapshot")[0], 422)



class PlacesTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(places.normalize("example.com"), "https://example.com")
        self.assertEqual(places.normalize("localhost:3000/x"), "http://localhost:3000/x")
        self.assertEqual(places.normalize(":8080"), "http://localhost:8080")
        self.assertEqual(places.normalize("3000"), "http://localhost:3000")
        self.assertEqual(places.normalize("192.168.1.5"), "http://192.168.1.5")
        self.assertEqual(places.normalize("https://a.example/?q=1"), "https://a.example/?q=1")
        self.assertEqual(places.normalize("two words"), "https://duckduckgo.com/?q=two+words")
        self.assertEqual(places.normalize("x", search="https://s.example/?q=%s"), "https://s.example/?q=x")

    def test_files(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "page one.html")
            open(path, "w").close()
            url = places.normalize("page one.html", d)
            self.assertTrue(url.startswith("file://"))
            self.assertEqual(os.path.normcase(places.file_path(url)), os.path.normcase(os.path.abspath(path)))


class AgentTest(unittest.TestCase):
    def test_no_imux(self):
        with unittest.mock.patch.dict(os.environ, {"IMUX_BIN": ""}):
            self.assertEqual(agent.agents(), [])

    def test_agents(self):
        with tempfile.TemporaryDirectory() as d:
            imux = os.path.join(d, "imux")
            with open(imux, "w") as f:
                f.write("#!/bin/sh\necho '[{\"pane\": \"%1\", \"agent\": \"claude\", \"state\": \"idle\"},"
                        " {\"pane\": \"%2\", \"agent\": \"codex\", \"state\": \"exited\"}, {\"pane\": \"%3\"}]'\n")
            os.chmod(imux, 0o700)
            if os.name == "nt":
                return
            with unittest.mock.patch.dict(os.environ, {"IMUX_BIN": imux}):
                self.assertEqual([a["pane"] for a in agent.agents()], ["%1"])


if __name__ == "__main__":
    unittest.main()
