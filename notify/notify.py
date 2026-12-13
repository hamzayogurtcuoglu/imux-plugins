#!/usr/bin/env python3
"""notify: an agent's news on your phone, through ntfy (https://ntfy.sh).

An i-mux plugin. Its commands:

  setup  asks for the ntfy server and topic (a new random topic offered),
         saves them, and sends a test notification. Runs in a popup.
  test   sends a test notification.
  event  reads an i-mux event (JSON) on its standard input and sends it:
         agent.needs_you, agent.done, limit.hit.

What is sent: the agent's name, what happened, and the project folder's
name (not with "show_project": false). Never a screen, a prompt or a file.

The settings are in IMUX_PLUGIN_DATA/config.json, readable by you only.
Python 3.8 or newer, the standard library only.
"""

import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

DEFAULT_SERVER = "https://ntfy.sh"
TOPIC = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
EVENTS = ("agent.needs_you", "agent.done", "limit.hit")
TIMEOUT = 10  # seconds; i-mux stops an event entry after 60
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class Error(Exception):
    """What stops a command, said to the user."""


def config_path() -> str:
    data = os.environ.get("IMUX_PLUGIN_DATA", "")
    if not data:
        raise Error("IMUX_PLUGIN_DATA is not set: run this from i-mux")
    return os.path.join(data, "config.json")


def check_server(server: str) -> str:
    """The server's address without a trailing slash: https, or http to
    this computer only (a topic sent in clear text could be read)."""
    server = server.strip().rstrip("/")
    u = urllib.parse.urlparse(server)
    if not u.hostname or u.path not in ("", "/") or u.query or u.fragment or u.username or u.password:
        raise Error("the server must be an address like https://ntfy.sh")
    if u.scheme == "https" or (u.scheme == "http" and u.hostname in LOCAL_HOSTS):
        return server
    raise Error("the server must use https (http only on this computer)")


def check_topic(topic: str) -> str:
    topic = topic.strip()
    if not TOPIC.match(topic):
        raise Error("a topic is 1 to 64 letters, digits, - or _")
    return topic


def new_topic() -> str:
    """A topic nobody can guess: whoever knows a topic reads it."""
    return "imux-" + secrets.token_hex(12)


def load() -> Optional[Dict[str, Any]]:
    """The settings, or None before setup."""
    try:
        with open(config_path(), encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise Error("cannot read the settings: %s" % e) from e
    if not isinstance(cfg, dict):
        raise Error("the settings are not valid: run Set up notifications again")
    cfg["server"] = check_server(str(cfg.get("server", DEFAULT_SERVER)))
    cfg["topic"] = check_topic(str(cfg.get("topic", "")))
    events = cfg.get("events", list(EVENTS))
    cfg["events"] = [e for e in events if e in EVENTS] if isinstance(events, list) else list(EVENTS)
    cfg["show_project"] = cfg.get("show_project", True) is not False
    token = cfg.get("token", "")
    cfg["token"] = token if isinstance(token, str) else ""
    return cfg


def save(cfg: Dict[str, Any]) -> None:
    """Writes the settings readable by you only (where the system has
    such permissions), in place of the old ones at once."""
    path = config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def message(event: Dict[str, Any], show_project: bool) -> Optional[Tuple[str, str, int, str]]:
    """The notification of an event: title, text, priority (ntfy's 1-5)
    and a tag (an emoji's name); None for an event it does not send."""
    kind = event.get("kind")
    agent = str(event.get("agent") or "An agent")[:40]
    project = re.split(r"[\\/]", str(event.get("project") or "").rstrip("/\\"))[-1][:80]
    where = ("in " + project) if (show_project and project) else ""
    if kind == "agent.needs_you":
        return agent + " needs you", where or "An agent is waiting for you", 4, "raising_hand"
    if kind == "agent.done":
        return agent + " finished", where or "An agent finished its turn", 3, "white_check_mark"
    if kind == "limit.hit":
        text = where or "An agent hit its usage limit"
        until = str(event.get("until") or "")[:40]
        if until:
            text += " · until " + until
        return agent + " hit its limit", text, 3, "hourglass"
    return None


def send(cfg: Dict[str, Any], title: str, text: str, priority: int, tag: str) -> None:
    """Publishes one notification with ntfy's JSON API."""
    body = json.dumps({
        "topic": cfg["topic"], "title": title, "message": text,
        "priority": priority, "tags": [tag],
    }).encode("utf-8")
    req = urllib.request.Request(cfg["server"] + "/", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "imux-notify")
    if cfg.get("token"):
        req.add_header("Authorization", "Bearer " + cfg["token"])
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            resp.read(1024)
    except urllib.error.HTTPError as e:
        raise Error("the server said %d %s" % (e.code, e.reason)) from e
    except (urllib.error.URLError, OSError) as e:
        raise Error("cannot reach the server: %s" % getattr(e, "reason", e)) from e


def subscribe_url(cfg: Dict[str, Any]) -> str:
    return cfg["server"] + "/" + cfg["topic"]


def cmd_event(stdin) -> int:
    try:
        event = json.loads(stdin.read(65536) or "{}")
    except ValueError:
        print("notify: the event is not JSON")
        return 1
    if not isinstance(event, dict):
        print("notify: the event is not an object")
        return 1
    cfg = load()
    if cfg is None:
        print("notify: not set up yet: run Plugins… → Notify → Set up notifications")
        return 0
    if event.get("kind") not in cfg["events"]:
        return 0
    m = message(event, cfg["show_project"])
    if m is None:
        return 0
    send(cfg, *m)
    print("notify: sent %s" % event.get("kind"))
    return 0


def cmd_test() -> int:
    cfg = load()
    if cfg is None:
        raise Error("not set up yet: run Plugins… → Notify → Set up notifications")
    send(cfg, "i-mux", "Notifications from i-mux work", 3, "tada")
    imux_notify("A test notification was sent to " + subscribe_url(cfg))
    return 0


def imux_notify(text: str) -> None:
    """Says text on i-mux's status line, when run from i-mux."""
    imux = os.environ.get("IMUX_BIN")
    if imux:
        import subprocess
        subprocess.run([imux, "notify", "--title", "Notify", text], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ask(prompt: str, default: str) -> str:
    answer = input("%s [%s]: " % (prompt, default)).strip()
    return answer or default


def yes(prompt: str, default: bool) -> bool:
    answer = input("%s [%s]: " % (prompt, "Y/n" if default else "y/N")).strip().lower()
    if not answer:
        return default
    return answer.startswith("y") or answer.startswith("e")  # yes, evet


def cmd_setup() -> int:
    try:
        old = load()
    except Error:
        old = None
    cfg: Dict[str, Any] = dict(old or {})
    print("Notify: an agent's news on your phone, through ntfy (https://ntfy.sh).")
    print("Install the ntfy app on your phone, then subscribe to the topic below.")
    print("Whoever knows the topic can read it: keep the random one, or pick your own.")
    print()
    while True:
        try:
            cfg["server"] = check_server(ask("Server", cfg.get("server", DEFAULT_SERVER)))
            break
        except Error as e:
            print("  " + str(e))
    while True:
        try:
            cfg["topic"] = check_topic(ask("Topic", cfg.get("topic") or new_topic()))
            break
        except Error as e:
            print("  " + str(e))
    events = ["agent.needs_you", "limit.hit"]
    if yes("Also when an agent finishes its turn?", "agent.done" in cfg.get("events", EVENTS)):
        events.insert(1, "agent.done")
    cfg["events"] = events
    cfg["show_project"] = yes("Say the project's folder name?", cfg.get("show_project", True))
    cfg.setdefault("token", "")
    save(cfg)
    print()
    print("Saved. Subscribe in the ntfy app to: " + subscribe_url(cfg))
    try:
        send(cfg, "i-mux", "Notifications from i-mux work", 3, "tada")
        print("A test notification was sent.")
    except Error as e:
        print("The test notification failed: %s" % e)
    input("\nPress Enter to close.")
    return 0


def main(argv) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "event":
            return cmd_event(sys.stdin)
        if cmd == "test":
            return cmd_test()
        if cmd == "setup":
            return cmd_setup()
        print("usage: notify.py setup|test|event")
        return 2
    except Error as e:
        print("notify: %s" % e)
        if cmd == "test":
            imux_notify(str(e))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
