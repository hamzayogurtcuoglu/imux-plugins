"""The engine Browse's pane runs in (i-mux-core, or tmux)."""

import os
import shutil
import subprocess
from typing import Optional


def engine_bin(env=None) -> Optional[str]:
    """The engine's binary: imux-core beside i-mux, else on PATH, else tmux."""
    env = os.environ if env is None else env
    exe = "imux-core.exe" if os.name == "nt" else "imux-core"
    imux = env.get("IMUX_BIN") or ""
    if imux:
        near = os.path.join(os.path.dirname(imux), exe)
        if os.path.isfile(near):
            return near
    return shutil.which("imux-core") or shutil.which("tmux")


def keep_title(env=None) -> bool:
    """The pane keeps its title (allow-set-title off): Termium asks whether
    the terminal draws Kitty graphics with an APC string, which tmux and the
    engine take as the pane's title. Whether it was set."""
    env = os.environ if env is None else env
    pane, exe = env.get("TMUX_PANE", ""), engine_bin(env)
    if not pane or not exe or not env.get("TMUX"):
        return False
    try:
        r = subprocess.run([exe, "set-option", "-p", "-t", pane, "allow-set-title", "off"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def client_sixel(env=None) -> Optional[bool]:
    """Whether the terminal showing Browse's pane draws sixel. The engine
    answers a program as a sixel terminal, as tmux built with sixel does, and
    passes no Kitty graphics, so Termium draws sixel in it; a client whose
    terminal has no sixel (Terminal.app, kitty, Ghostty, Alacritty) gets the
    engine's placeholder text instead of the picture. None when it cannot
    tell (not in the engine, no client attached)."""
    env = os.environ if env is None else env
    pane, exe = env.get("TMUX_PANE", ""), engine_bin(env)
    if not pane or not exe or not env.get("TMUX"):
        return None
    try:
        r = subprocess.run([exe, "display-message", "-p", "-t", pane, "#{client_termfeatures}"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, universal_newlines=True)
    except (OSError, subprocess.SubprocessError):
        return None
    features = r.stdout.strip() if r.returncode == 0 else ""
    if not features:
        return None
    return "sixel" in features.split(",")
