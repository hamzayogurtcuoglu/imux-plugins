#!/usr/bin/env python3
"""browse: a real browser in an i-mux pane, beside your agent.

An i-mux plugin. Chrome (or Chromium, Edge, Brave) runs headless and draws
the page; the pane shows its text as text and its pictures as half blocks,
with tabs, an address bar, find, zoom and a console. What you point at goes
to the agent: an element, a screenshot, the console's errors, the page.

  browse.py open [address]   the browser, in the terminal it runs in
  browse.py show             the project's open browser to the front, else a new one in a tab
  browse.py agent <action>   an agent drives the browser beside it (agent help)
  browse.py doctor           which browser it would use, and the terminal

Settings: IMUX_PLUGIN_DATA/config.json (all optional):
  {"chrome": "/path/to/chrome", "search": "https://duckduckgo.com/?q=%s", "zoom": 3}

Python 3.8 or newer, the standard library only.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from browselib import chrome  # noqa: E402


def data_dir() -> str:
    d = os.environ.get("IMUX_PLUGIN_DATA") or os.path.join(os.path.expanduser("~"), ".imux-browse")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def config(data: str) -> dict:
    try:
        with open(os.path.join(data, "config.json"), encoding="utf-8") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def wait_key() -> None:
    """Keeps a pane's message on screen until a key, when it has a terminal."""
    if os.environ.get("IMUX_PLUGIN_TERM") == "1" and sys.stdin.isatty():
        print("\nPress Enter to close.")
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            pass


def agent(argv, data: str) -> int:
    """An agent's action for the browser beside it (D200), started there
    first when none runs."""
    import subprocess
    import time
    from browselib import control
    args = argv[2:]
    if not args or args[0] in ("help", "-h", "--help"):
        print(control.USAGE)
        return 0
    action, rest = args[0], args[1:]
    caller = os.environ.get("IMUX_PANE", "")
    project = os.environ.get("IMUX_PROJECT", "")
    folder = os.path.join(data, "ctl")
    d = control.choose(control.browsers(folder), caller, project)
    if d is None:
        imux = os.environ.get("IMUX_BIN", "")
        if not imux or not caller:
            print("No browser is open. Open one in i-mux (prefix u, or Plugins… → Browse), then try again.", file=sys.stderr)
            return 1
        print("Opening the browser beside you…", file=sys.stderr)
        r = subprocess.run([imux, "plugin", "run", "browse", "beside", "--pane", caller],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0:
            print("Could not open the browser: %s" % (r.stderr.strip() or "exit %d" % r.returncode), file=sys.stderr)
            return 1
        end = time.time() + 30
        while d is None and time.time() < end:
            time.sleep(0.3)
            d = control.choose(control.browsers(folder), caller, project)
        if d is None:
            print("The browser did not start in 30 s.", file=sys.stderr)
            return 1
    try:
        status, text = control.send(d, action, rest, caller, control.timeout_of(action, rest))
    except OSError as e:
        print("Could not reach the browser: %s" % e, file=sys.stderr)
        return 1
    out = sys.stdout if status == 200 else sys.stderr
    print(text, file=out)
    return 0 if status == 200 else 1


def show(data: str) -> int:
    """prefix u and the rail's icon (in the background): the project's open
    browser brought to the front, or a new one in a tab when none runs."""
    import subprocess
    from browselib import control
    project = os.environ.get("IMUX_PROJECT", "")
    pane = os.environ.get("IMUX_PANE", "")
    for d in control.browsers(os.path.join(data, "ctl")):  # the newest first
        if project and d.get("project") != project:
            continue
        try:
            status, _ = control.send(d, "front", [], pane, 5)
        except OSError:
            continue
        if status == 200:
            return 0
    imux = os.environ.get("IMUX_BIN", "")
    if not imux:
        print("Browse runs in i-mux: open it with prefix u or its icon on the left panel.", file=sys.stderr)
        return 1
    argv = [imux, "plugin", "run", "browse", "open"] + (["--pane", pane] if pane else [])
    return subprocess.run(argv, stdin=subprocess.DEVNULL).returncode


def main(argv) -> int:
    cmd = argv[1] if len(argv) > 1 else "open"
    data = data_dir()
    cfg = config(data)
    if cmd == "agent":
        return agent(argv, data)
    if cmd == "show":
        return show(data)
    if cmd == "doctor":
        try:
            print("browser:", chrome.find(str(cfg.get("chrome") or os.environ.get("IMUX_BROWSE_CHROME", ""))))
        except chrome.NoBrowser as e:
            print(e)
            return 1
        print("data:", data)
        print("terminal:", os.environ.get("TERM", "?"), os.environ.get("COLORTERM", ""))
        print("agent pane:", os.environ.get("IMUX_PANE") or "(none)")
        wait_key()
        return 0
    if cmd != "open":
        print("usage: browse.py open [address] | agent <action> | doctor", file=sys.stderr)
        return 2
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("The browser needs a terminal: run it in a pane or a tab.", file=sys.stderr)
        return 2
    from browselib.app import App
    project = os.environ.get("IMUX_PROJECT") or os.getcwd()
    start = " ".join(argv[2:]).strip()
    try:
        return App(cfg, data, project, start).run()
    except chrome.NoBrowser as e:
        print(e)
        wait_key()
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # said plainly, not as a traceback in the pane
        import traceback
        with open(os.path.join(data, "error.log"), "a", encoding="utf-8") as f:
            traceback.print_exc(file=f)
        print("The browser stopped: %s\n(details in %s)" % (e, os.path.join(data, "error.log")))
        wait_key()
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
