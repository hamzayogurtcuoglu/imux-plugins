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


def label(a: Dict) -> str:
    name = a.get("label") or a.get("agent") or "agent"
    proj = a.get("project") or os.path.basename(str(a.get("cwd") or "").rstrip("/\\"))
    state = a.get("state") or ""
    out = "%s (%s)" % (name, a.get("pane", "?"))
    if proj:
        out += " · " + proj
    if state:
        out += " · " + str(state)
    return out


def send(pane: str, text: str) -> str:
    """Types text into the agent at pane and presses Enter; '' when it went,
    else why not."""
    if not imux():
        return "i-mux is not reachable (IMUX_BIN is not set): run the browser from i-mux"
    try:
        p = _run(["send", pane, "-"], stdin=text)
    except subprocess.TimeoutExpired:
        return "i-mux did not answer"
    except OSError as e:
        return str(e)
    if p.returncode != 0:
        return (p.stderr or p.stdout or "imux send failed").strip().splitlines()[-1]
    return ""


def open_external(url: str) -> str:
    """Opens url in the computer's own browser (imux web open)."""
    if not imux():
        import webbrowser
        return "" if webbrowser.open(url) else "could not open a browser"
    try:
        p = _run(["web", "open", url])
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    return "" if p.returncode == 0 else (p.stderr or "imux web open failed").strip()
