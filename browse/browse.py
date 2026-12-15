#!/usr/bin/env python3
"""browse: a real browser in an i-mux pane, beside your agent (D204).

Termium (https://github.com/codr1/termium, MIT) draws the page in the pane as
one picture: Chromium, as sharp as on the desktop. Browse installs it when it
is not installed (after asking), runs it, and lets your agent drive the same
browser while you watch: open pages, read them, click, type.

  browse.py open [address]   the browser in this terminal (Termium)
  browse.py show             the project's open browser to the front, else a new one in a tab
  browse.py agent <action>   an agent drives the browser beside it (agent help)
  browse.py doctor           where Termium is, and the terminal
  browse.py mux …            (Termium's server starts it as its Chromium)

Settings: IMUX_PLUGIN_DATA/config.json (all optional):
  {"search": "https://duckduckgo.com/?q=%s", "agent_drive": true}

Python 3.8 or newer, the standard library only.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from browselib import termium  # noqa: E402

NO_WINDOWS = ("Browse draws pages with Termium, which has no Windows build yet (and Windows' console\n"
              "drops the pictures it sends). Run i-mux in WSL (Ubuntu in Windows Terminal) and open\n"
              "Browse there.")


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


def ask_install():
    """Offers to install Termium in the pane; the installed one, or None."""
    plat = termium.platform()
    if plat not in termium.SHA256:
        print("Browse draws pages with Termium, which runs on Linux x86-64 and macOS only.")
        wait_key()
        return None
    print("Browse draws pages with Termium (github.com/codr1/termium, MIT): Chromium in the\n"
          "terminal, as sharp as on the desktop. It is not installed yet.\n\n"
          "Install Termium %s now? It downloads about %d MB from GitHub, then Chromium from\n"
          "Google; each is checked against its SHA-256 before it is used. It goes where\n"
          "Termium's own installer puts it (%s, and ~/.local/bin/termium);\n"
          "no shell profile is changed.\n" % (termium.VERSION, termium.SIZE.get(plat, 100), termium.homes()[0]))
    try:
        answer = input("Press Enter to install, or q and Enter to cancel: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return None
    if answer.startswith(("q", "n")):
        return None
    try:
        t = termium.install(lambda s: print(s, flush=True))
    except termium.Unavailable as e:
        print("\nTermium was not installed: %s" % e)
        wait_key()
        return None
    except OSError as e:
        print("\nTermium was not installed: %s" % e)
        wait_key()
        return None
    print("\nTermium %s is installed." % t.version, flush=True)
    return t


def open_browser(argv, data: str, cfg: dict) -> int:
    if os.name == "nt":
        print(NO_WINDOWS)
        wait_key()
        return 1
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("The browser needs a terminal: run it in a pane or a tab.", file=sys.stderr)
        return 2
    from browselib import driver, engine, launcher, places
    t = termium.find() or ask_install()
    if t is None:
        return 1
    project = os.environ.get("IMUX_PROJECT") or os.getcwd()
    start = " ".join(argv[2:]).strip()
    url = places.normalize(start, project, driver.search_of(cfg)) if start else ""
    env = termium.environment(t, launcher.script(data, sys.executable, os.path.abspath(__file__)), data)
    env["IMUX_BROWSE_PROJECT"] = project
    env["IMUX_BROWSE_AGENT_PANE"] = os.environ.get("IMUX_PANE", "")
    engine.keep_title()
    # In the engine: sixel when the terminal shows it, else characters; elsewhere Termium asks.
    renderer = {True: "sixel", False: "tcell"}.get(engine.client_sixel(), "")
    os.execve(t.client, [t.client] + termium.args(url, renderer=renderer), env)
    return 1  # not reached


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
        if os.name == "nt":
            print(NO_WINDOWS, file=sys.stderr)
            return 1
        if termium.find() is None:
            print("Browse's browser (Termium) is not installed yet: the person opens Browse once (prefix u, or its\n"
                  "icon on the left panel) and installs it there; then try again.", file=sys.stderr)
            return 1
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


def doctor(data: str) -> int:
    t = termium.find()
    print("Termium:", "%s in %s" % (t.version, t.root) if t else "not installed (opening Browse offers to install %s)" % termium.VERSION)
    if t:
        print("Chromium:", t.browser)
    print("system:", termium.platform() or "no Termium build for it")
    g = termium.glibc()
    if g:
        print("glibc: %d.%d%s" % (g + (" (Termium's newer libraries are set aside)" if g < (2, 36) else "",)))
    print("data:", data)
    print("terminal:", os.environ.get("TERM", "?"), os.environ.get("COLORTERM", ""))
    print("agent pane:", os.environ.get("IMUX_PANE") or "(none)")
    wait_key()
    return 0


def main(argv) -> int:
    cmd = argv[1] if len(argv) > 1 else "open"
    if cmd == "mux":  # Termium's server starts this as its Chromium: nothing but the launcher
        from browselib import launcher
        return launcher.run(argv[2:])
    data = data_dir()
    if cmd == "agent":
        return agent(argv, data)
    if cmd == "show":
        return show(data)
    if cmd == "doctor":
        return doctor(data)
    if cmd != "open":
        print("usage: browse.py open [address] | show | agent <action> | doctor", file=sys.stderr)
        return 2
    try:
        return open_browser(argv, data, config(data))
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
