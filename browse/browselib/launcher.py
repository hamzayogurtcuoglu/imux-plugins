"""Browse's launcher (D204): Termium's server starts it as its Chromium
(PUPPETEER_EXECUTABLE_PATH). It starts Termium's own Chromium on a pipe of
its own, with Browse's profile, shares that pipe (mux.py) between Termium
(fds 3 and 4, as Puppeteer gave them) and Browse's agent driver, and answers
the agent (D200's control server) while the browser runs."""

import json
import os
import shlex
import signal
import sys
from typing import Dict, List

from . import cdp, chrome, driver, mux

NAME = "browse-chromium"


def script(data: str, python: str, browse_py: str) -> str:
    """Writes the launcher Termium's server starts (only its user can change
    it) and returns its path."""
    folder = os.path.join(data, "bin")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, NAME)
    text = "#!/bin/sh\nexec %s %s mux \"$@\"\n" % (shlex.quote(python), shlex.quote(browse_py))
    tmp = path + ".tmp"
    try:
        os.remove(tmp)
    except OSError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)
    return path


def config(data: str) -> Dict:
    try:
        with open(os.path.join(data, "config.json"), encoding="utf-8") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def run(argv: List[str], env=None) -> int:
    env = os.environ if env is None else env
    exe, data = env.get("IMUX_BROWSE_CHROME", ""), env.get("IMUX_BROWSE_DATA", "")
    if not exe or not os.path.isabs(exe) or not os.access(exe, os.X_OK) or not data or not os.path.isdir(data):
        sys.stderr.write("browse: the launcher is started by Termium's server, from Browse\n")
        return 2
    try:
        os.fstat(3)
        os.fstat(4)
    except OSError:
        sys.stderr.write("browse: no pipe on fds 3 and 4 (Puppeteer gives it)\n")
        return 2
    try:
        profile = chrome.pick_profile(data)
    except chrome.NoProfile as e:
        sys.stderr.write("browse: %s\n" % e)
        return 1
    os.makedirs(profile, mode=0o700, exist_ok=True)
    log = os.fdopen(os.open(os.path.join(data, "chrome.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab")
    proc, chrome_r, chrome_w = chrome.start(exe, chrome.with_profile(argv, profile), log)

    def stop(*_):
        proc.terminate()  # the browser goes with its launcher
        sys.exit(143)
    signal.signal(signal.SIGTERM, stop)
    m = mux.Mux(3, 4, chrome_r, chrome_w)
    project = env.get("IMUX_BROWSE_PROJECT") or env.get("IMUX_PROJECT") or ""
    host = driver.Host(data, project, env.get("IMUX_BROWSE_AGENT_PANE", ""), config(data))
    host.conn = cdp.Connection(m.transport(), host.on_event)
    host.on_switch = m.switched
    m.start()
    srv = driver.serve(host, os.path.join(data, "ctl"), {"pane": env.get("TMUX_PANE", ""), "agent_pane": host.agent_pane,
                                                          "project": project, "profile": os.path.basename(profile)})
    try:
        code = proc.wait()
        return code if code >= 0 else 128 - code
    finally:
        if srv:
            srv.stop()
        log.close()
