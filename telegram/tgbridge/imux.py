"""The `imux` command line, as the bridge uses it.

The bridge runs outside any pane: TMUX_PANE and IMUX_PANE are taken out
of the environment of what it runs, so `imux send` counts it as the
command line (not as a pane sending to itself) and the agent sees
"[from user] …". Nothing secret is in that environment: the token is
read from the settings file, never passed on.
"""

import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

from .util import Error

PANE_VARS = ("TMUX_PANE", "IMUX_PANE", "TMUX")
AGENT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
PANE_RE = re.compile(r"^%[0-9]{1,6}$")
# The keys `imux keys` is asked to press (see README: Limitations).
KEYS = {"1", "2", "3", "4", "5", "6", "7", "8", "9", "y", "n", "a", "Enter", "Escape"}


class Imux:
    def __init__(self, binary: str, timeout: float = 30):
        if not binary:
            raise Error("IMUX_BIN is not known: run Start the bridge from i-mux once")
        self.binary = binary
        self.timeout = timeout
        self._help: Optional[str] = None
        self._help_at = 0.0

    def argv(self, args: List[str]) -> List[str]:
        # A .py "imux" is the tests' stand-in: run it with this Python.
        if self.binary.lower().endswith(".py"):
            return [sys.executable, self.binary] + args
        return [self.binary] + args

    def env(self) -> Dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k.upper() not in PANE_VARS}
        env["IMUX_AGENT"] = ""
        return env

    def run(self, args: List[str], stdin: Optional[str] = None, timeout: Optional[float] = None) -> str:
        kw: Dict[str, Any] = {}
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            p = subprocess.run(self.argv(args), input=stdin.encode("utf-8") if stdin is not None else None,
                               stdin=subprocess.DEVNULL if stdin is None else None,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env(),
                               timeout=timeout or self.timeout, cwd=os.path.expanduser("~"), **kw)
        except subprocess.TimeoutExpired:
            raise Error("imux %s took too long" % args[0]) from None
        except OSError as e:
            raise Error("cannot run imux: %s" % e.strerror) from None
        out = p.stdout.decode("utf-8", "replace")
        if p.returncode != 0:
            err = (p.stderr.decode("utf-8", "replace").strip() or out.strip()).splitlines()
            raise Error("imux %s: %s" % (args[0], (err[-1] if err else "exit %d" % p.returncode)[:300]))
        return out

    def panes(self) -> List[Dict[str, Any]]:
        """The live agents (shells and exited agents left out)."""
        out = self.run(["panes", "--json"])
        try:
            v = json.loads(out or "[]")
        except ValueError:
            raise Error("imux panes: not JSON") from None
        if not isinstance(v, list):
            raise Error("imux panes: not a list")
        res = []
        for p in v:
            if not isinstance(p, dict) or not PANE_RE.match(str(p.get("pane", ""))):
                continue
            if not p.get("agent") or p.get("state") == "exited":
                continue
            res.append(p)
        return res

    def read(self, pane: str, lines: int = 200) -> str:
        return self.run(["read", pane, "-n", str(lines)])

    def send(self, pane: str, text: str, enter: bool = True) -> None:
        # Through stdin: a message may start with "-", and argv has limits.
        args = ["send", pane, "-"]
        if not enter:
            args.append("--no-enter")
        self.run(args, stdin=text)

    def has(self, command: str) -> bool:
        """Whether this i-mux has command (its help lists it); asked again
        every 10 minutes, as i-mux may be updated under the bridge."""
        if self._help is None or time.monotonic() - self._help_at > 600:
            try:
                self._help = self.run(["help"])
            except Error:
                self._help = ""
            self._help_at = time.monotonic()
        return re.search(r"(?m)^\s+%s\s" % re.escape(command), self._help or "") is not None

    def can_press_keys(self) -> bool:
        return self.has("keys")

    def keys(self, pane: str, *keys: str) -> None:
        for k in keys:
            if k not in KEYS:
                raise Error("key not allowed: %r" % k)
        self.run(["keys", pane] + list(keys))

    def tab(self, agent: str, pane: str) -> str:
        if not AGENT_RE.match(agent) or agent == "shell":
            raise Error("not an agent's name: %s" % agent)
        if not PANE_RE.match(pane):
            raise Error("not a pane: %s" % pane)
        return self.run(["tab", agent, "--pane", pane, "--behind"], timeout=60)
