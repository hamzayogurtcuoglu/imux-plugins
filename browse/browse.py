#!/usr/bin/env python3
"""browse: a real browser in an i-mux pane, beside your agent.

An i-mux plugin. Chrome (or Chromium, Edge, Brave) runs headless and draws
the page; the pane shows its text as text and its pictures as half blocks,
with tabs, an address bar, find, zoom and a console. What you point at goes
to the agent: an element, a screenshot, the console's errors, the page.

  browse.py open [address]   the browser, in the terminal it runs in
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


def main(argv) -> int:
    cmd = argv[1] if len(argv) > 1 else "open"
    data = data_dir()
    cfg = config(data)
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
        print("usage: browse.py open [address] | doctor", file=sys.stderr)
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
