#!/usr/bin/env python3
"""telegram: your i-mux agents in a Telegram group, one forum topic each.

An i-mux plugin. Its commands:

  setup   the bot's token, pairing your Telegram account, binding a group
          with Topics. Runs in a popup.
  start   starts the bridge (a daemon) unless it runs.
  stop    stops it.
  status  says how it is set up and whether it runs. Runs in a popup.
  event   reads an i-mux event (JSON) on its standard input, hands it to
          the bridge and makes sure the bridge runs: agent.done,
          agent.needs_you, limit.hit, project.open.
  daemon  the bridge itself (started by the others, detached).

What leaves the computer: the agents' screens (redacted), names and
project folder names, to Telegram's servers. Only the paired operator, in
the bound group or their private chat, can type into an agent.

The settings are in IMUX_PLUGIN_DATA/config.json, readable by you only.
Python 3.8 or newer, the standard library only.
"""

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tgbridge import daemon, pairing  # noqa: E402
from tgbridge.util import Error, load_config, path, ready, save_config  # noqa: E402

SCRIPT = os.path.abspath(__file__)
EVENTS = ("agent.done", "agent.needs_you", "limit.hit", "project.open")


def imux_notify(text: str) -> None:
    """Says text on i-mux's status line, when run from i-mux."""
    imux = os.environ.get("IMUX_BIN")
    if imux and not imux.lower().endswith(".py"):
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
        subprocess.run([imux, "notify", "--title", "Telegram", text], check=False, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, **kw)


def remember_imux(cfg) -> None:
    """Keeps IMUX_BIN in the settings: the daemon calls this i-mux."""
    imux = os.environ.get("IMUX_BIN", "")
    if imux and cfg.get("imux_bin") != imux:
        cfg["imux_bin"] = imux
        try:
            save_config(cfg)
        except OSError as e:  # Windows: the daemon reading it this very moment
            print("telegram: could not note IMUX_BIN: %s" % e)


def cmd_event(stdin) -> int:
    try:
        event = json.loads(stdin.read(65536) or "{}")
    except ValueError:
        print("telegram: the event is not JSON")
        return 1
    if not isinstance(event, dict) or event.get("kind") not in EVENTS:
        print("telegram: not an event it takes")
        return 0
    cfg = load_config()
    if not ready(cfg):
        print("telegram: not set up yet: run Plugins... > Telegram > Set up")
        return 0
    remember_imux(cfg)
    daemon.handoff(event)
    started = daemon.ensure_running(SCRIPT)
    print("telegram: %s handed to the bridge%s" % (event["kind"], " (started it)" if started else ""))
    return 0


def cmd_start() -> int:
    cfg = load_config()
    if not ready(cfg):
        raise Error("not set up yet: run Plugins... > Telegram > Set up")
    remember_imux(cfg)
    if daemon.ensure_running(SCRIPT):
        ok = daemon.wait_running()
        msg = "The Telegram bridge runs" if ok else "The Telegram bridge did not start: see daemon.log"
    else:
        msg = "The Telegram bridge runs already"
    print("telegram: " + msg)
    imux_notify(msg)
    return 0


def cmd_stop() -> int:
    msg = "The Telegram bridge stopped" if daemon.stop() else "The Telegram bridge was not running"
    print("telegram: " + msg)
    imux_notify(msg)
    return 0


def cmd_status(wait: bool = True) -> int:
    cfg = load_config()
    if not cfg or not cfg.get("token"):
        print("Not set up: run Plugins... > Telegram > Set up.")
    else:
        print("Bot:      @%s" % cfg.get("bot_username", "?"))
        print("Operator: %s (user id %s)" % (cfg.get("operator_name", "-"), cfg.get("operator_id", "-")))
        print("Group:    %s" % (cfg.get("chat_title") or cfg.get("chat_id") or "not bound"))
        print("Topics of gone agents are %s." % ("deleted" if cfg.get("on_gone") == "delete" else "closed"))
    if daemon.running():
        print("Bridge:   running (pid %s)" % (daemon.pid() or "?"))
    else:
        print("Bridge:   not running")
    try:
        with open(path("daemon.log"), encoding="utf-8", errors="replace") as f:
            tail = f.readlines()[-12:]
    except OSError:
        tail = []
    if tail:
        print("\nThe log's last lines (%s):" % path("daemon.log"))
        for line in tail:
            print("  " + line.rstrip())
    if wait:
        input("\nPress Enter to close.")
    return 0


def main(argv) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "event":
            return cmd_event(sys.stdin)
        if cmd == "daemon":
            return daemon.run_daemon(SCRIPT)
        if cmd == "start":
            return cmd_start()
        if cmd == "stop":
            return cmd_stop()
        if cmd == "status":
            return cmd_status(wait=os.environ.get("IMUX_PLUGIN_TERM") == "1")
        if cmd == "setup":
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(errors="replace")
            return pairing.run(SCRIPT)
        print("usage: telegram.py setup|start|stop|status|event|daemon")
        return 2
    except Error as e:
        print("telegram: %s" % e)
        if cmd in ("start", "stop"):
            imux_notify(str(e))
        if cmd == "setup":
            try:
                input("\nPress Enter to close.")
            except (EOFError, KeyboardInterrupt):
                pass
        return 1
    except (KeyboardInterrupt, EOFError):
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
