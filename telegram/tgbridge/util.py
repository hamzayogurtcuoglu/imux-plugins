"""Paths, settings, state, the daemon's log and the token scrubber."""

import json
import logging
import logging.handlers
import os
import re
import tempfile
from typing import Any, Dict, Optional

LOG_NAME = "imux-telegram"
LOG_BYTES = 1024 * 1024  # daemon.log is rotated at 1 MB, one old file kept

# The settings a user may change in config.json, with their defaults.
DEFAULTS = {
    "on_gone": "close",       # close | delete: a topic whose agent is gone
    "post_done": True,        # post an agent's reply when it finishes its turn
    "ring": True,             # a private message when an agent needs you or hits its limit
    "ring_on_done": False,    # ... and when it finishes
    "dashboard": True,        # a pinned list of the agents in General
    "screen_lines": 60,       # lines /screen shows
    "max_messages": 3,        # messages one reply may take; the rest goes in a file
    "max_file_mb": 20,        # largest photo or document taken from Telegram
    "poll_seconds": 5,        # how often the agents are listed
    "topic_icons": True,      # a colored icon per agent CLI on new topics
    "title_states": "all",    # all | alerts: busy and idle in topic names, or only 🙋 🚫 ⚫
}

TOKEN_RE = re.compile(r"^[0-9]{5,16}:[A-Za-z0-9_-]{30,64}$")
# A bot token anywhere in a text, and the URL path form "bot<token>".
_TOKEN_ANY = re.compile(r"(?:bot)?[0-9]{5,16}:[A-Za-z0-9_-]{30,64}")


class Error(Exception):
    """What stops a command, said to the user."""


def data_dir() -> str:
    data = os.environ.get("IMUX_PLUGIN_DATA", "")
    if not data:
        raise Error("IMUX_PLUGIN_DATA is not set: run this from i-mux")
    return data


def path(*parts: str) -> str:
    return os.path.join(data_dir(), *parts)


def scrub(text: Any, token: str = "") -> str:
    """text without the bot token: an exception from urllib can hold the
    request's URL, and the token is in its path."""
    s = str(text)
    if token:
        s = s.replace(token, "<token>")
    return _TOKEN_ANY.sub("<token>", s)


def write_private(file: str, data: bytes) -> None:
    """Writes data readable by the user only (0600 where the system has such
    permissions; on Windows the profile's folder is the user's), replacing
    the old file at once."""
    folder = os.path.dirname(file)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, file)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(file: str) -> Optional[Dict[str, Any]]:
    try:
        with open(file, encoding="utf-8") as f:
            v = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise Error("cannot read %s: %s" % (os.path.basename(file), e)) from None
    if not isinstance(v, dict):
        raise Error("%s is not valid" % os.path.basename(file))
    return v


def write_json(file: str, v: Dict[str, Any]) -> None:
    write_private(file, (json.dumps(v, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def load_config() -> Optional[Dict[str, Any]]:
    """The settings (defaults filled in), or None before setup."""
    cfg = read_json(path("config.json"))
    if cfg is None:
        return None
    for k, v in DEFAULTS.items():
        if type(cfg.get(k)) is not type(v):  # a bool is not taken for a number
            cfg[k] = v
    if cfg["on_gone"] not in ("close", "delete"):
        cfg["on_gone"] = "close"
    if cfg["title_states"] not in ("all", "alerts"):
        cfg["title_states"] = "all"
    cfg["screen_lines"] = max(10, min(cfg["screen_lines"], 400))
    cfg["max_messages"] = max(1, min(cfg["max_messages"], 10))
    cfg["max_file_mb"] = max(1, min(cfg["max_file_mb"], 20))  # getFile's own limit
    cfg["poll_seconds"] = max(2, min(cfg["poll_seconds"], 120))
    token = cfg.get("token")
    cfg["token"] = token if isinstance(token, str) and TOKEN_RE.match(token) else ""
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    write_json(path("config.json"), cfg)


def ready(cfg: Optional[Dict[str, Any]]) -> bool:
    """Whether setup was finished: a token, an operator and a group."""
    return bool(cfg and cfg.get("token") and isinstance(cfg.get("operator_id"), int)
                and isinstance(cfg.get("chat_id"), int))


def setup_logging(file: str) -> logging.Logger:
    log = logging.getLogger(LOG_NAME)
    log.setLevel(logging.INFO)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()
    os.makedirs(os.path.dirname(file), exist_ok=True)
    h = logging.handlers.RotatingFileHandler(file, maxBytes=LOG_BYTES, backupCount=1, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    log.propagate = False
    return log


def logger() -> logging.Logger:
    return logging.getLogger(LOG_NAME)


# Silent until setup_logging() gives it the daemon's file: the commands and
# the tests print nothing of the bridge's own log.
logging.getLogger(LOG_NAME).addHandler(logging.NullHandler())
logging.getLogger(LOG_NAME).propagate = False


def project_name(project: str) -> str:
    """The folder's name of a project path, on any system."""
    return re.split(r"[\\/]", str(project or "").rstrip("/\\"))[-1]
