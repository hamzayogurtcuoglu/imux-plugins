"""The agent the browser works with, through i-mux (IMUX_BIN)."""

import json
import os
import subprocess
import sys
from typing import Dict, List, Optional

TIMEOUT = 15


def imux() -> str:
    return os.environ.get("IMUX_BIN", "")


def _run(args: List[str], stdin: Optional[str] = None) -> subprocess.CompletedProcess:
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run([imux()] + args, input=stdin, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=TIMEOUT, **kw)


def agents() -> List[Dict]:
    """The agents i-mux runs (pane, agent, name, project, state)."""
    if not imux():
        return []
    try:
        p = _run(["panes", "--json"])
    except (OSError, subprocess.SubprocessError):
        return []
    if p.returncode != 0:
        return []
    try:
        data = json.loads(p.stdout or "[]")
    except ValueError:
        return []
    if isinstance(data, dict):
        data = data.get("panes") or data.get("agents") or []
    return [d for d in data if isinstance(d, dict) and d.get("agent") and d.get("state") != "exited"]

