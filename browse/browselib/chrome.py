"""Finding and starting a Chromium browser (Chrome, Chromium, Edge, Brave), headless."""

import glob
import os
import shutil
import signal
import subprocess
import sys
import time
from typing import List, Optional

from .cdp import PipeTransport, WebSocketTransport, CDPError

WINDOWS = sys.platform == "win32"


class NoBrowser(Exception):
    pass


def candidates() -> List[str]:
    """Where a Chromium browser may be, in the order tried."""
    out: List[str] = []
    if sys.platform == "darwin":
        for root in ("/Applications", os.path.expanduser("~/Applications")):
            for app, exe in (("Google Chrome", "Google Chrome"), ("Chromium", "Chromium"),
                             ("Microsoft Edge", "Microsoft Edge"), ("Brave Browser", "Brave Browser"),
                             ("Google Chrome Canary", "Google Chrome Canary")):
                out.append(os.path.join(root, app + ".app", "Contents", "MacOS", exe))
    elif WINDOWS:
        roots = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")]
        for root in filter(None, roots):
            out += [os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"),
                    os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe"),
                    os.path.join(root, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
                    os.path.join(root, "Chromium", "Application", "chrome.exe")]
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                     "microsoft-edge", "microsoft-edge-stable", "brave-browser"):
            p = shutil.which(name)
            if p:
                out.append(p)
        out += sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")), reverse=True)
    return out


def find(configured: str = "") -> str:
    for p in ([configured] if configured else []) + candidates():
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    raise NoBrowser(
        "no Chrome, Chromium, Edge or Brave was found. Install one, or set its path:\n"
        "  \"chrome\": \"/path/to/chrome\" in %s" % "<plugin data>/config.json")


PROFILES = 8  # browser windows open at once, each with a profile of its own


def profile_locked(path: str) -> bool:
    """Whether a running Chrome holds the profile at path: its SingletonLock
    is a link to "host-pid" (macOS, Linux). Windows' lock is a file Chrome
    keeps open; there the running browsers' own files say it."""
    try:
        target = os.readlink(os.path.join(path, "SingletonLock"))
    except (OSError, AttributeError, NotImplementedError):
        return False
    host, _, pid = target.rpartition("-")
    if not pid.isdigit():
        return False
    import socket
    if host and host != socket.gethostname():
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # it is there, someone else's
    return True


def pick_profile(data: str, taken) -> str:
    """The profile folder for a new browser window: "profile", shared by
    every window one at a time, else profile-2 … when another window holds
    it (Chrome refuses two browsers on one profile)."""
    for i in range(1, PROFILES + 1):
        name = "profile" if i == 1 else "profile-%d" % i
        path = os.path.join(data, name)
        if name not in taken and not profile_locked(path):
            return path
    raise NoBrowser("%d browser windows are open already: close one first." % PROFILES)


def flags(profile: str, width: int, height: int) -> List[str]:
    f = ["--headless=new", "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check",
         "--hide-scrollbars", "--mute-audio", "--disable-background-networking", "--disable-sync",
         "--disable-features=Translate,MediaRouter,OptimizationHints", "--metrics-recording-only",
         "--password-store=basic", "--window-size=%d,%d" % (width, height)]
    if not WINDOWS and hasattr(os, "geteuid") and os.geteuid() == 0:
        f.append("--no-sandbox")  # Chrome refuses to run as root with its sandbox
    return f


class Browser:
    """A running headless browser and the transport to it."""

    def __init__(self, exe: str, profile: str, width: int = 1024, height: int = 768, pipe: Optional[bool] = None):
        os.makedirs(profile, mode=0o700, exist_ok=True)
        self.exe, self.profile = exe, profile
        use_pipe = (not WINDOWS) if pipe is None else pipe
        args = [exe] + flags(profile, width, height)
        self.log = open(os.path.join(os.path.dirname(profile.rstrip("/\\")) or ".", "chrome.log"), "ab")
        if use_pipe:
            # Chrome reads commands on fd 3 and writes answers on fd 4: sh
            # moves the pipes there (no preexec_fn: threads are running).
            to_r, to_w = os.pipe()
            from_r, from_w = os.pipe()
            redirs = "3<&%d 4>&%d" % (to_r, from_w)
            for fd in (to_r, from_w):
                if fd not in (3, 4):
                    redirs += " %d>&-" % fd
            self.proc = subprocess.Popen(["/bin/sh", "-c", 'exec "$@" ' + redirs, "sh"] + args +
                                         ["--remote-debugging-pipe", "about:blank"], stdin=subprocess.DEVNULL,
                                         stdout=self.log, stderr=self.log, pass_fds=(to_r, from_w),
                                         start_new_session=True)
            os.close(to_r)
            os.close(from_w)
            self.transport = PipeTransport(from_r, to_w)
        else:
            port_file = os.path.join(profile, "DevToolsActivePort")
            try:
                os.remove(port_file)
            except OSError:
                pass
            kw = {}
            if WINDOWS:
                kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | 0x08000000  # CREATE_NO_WINDOW
            else:
                kw["start_new_session"] = True
            self.proc = subprocess.Popen(args + ["--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                                                 "about:blank"],
                                         stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log, **kw)
            if WINDOWS:
                self.job = _kill_with_us(self.proc)
            deadline = time.time() + 20
            while True:
                try:
                    with open(port_file) as f:
                        port, path = f.read().split("\n")[:2]
                    if port.strip():
                        break
                except (OSError, ValueError):
                    pass
                if self.proc.poll() is not None or time.time() > deadline:
                    self.stop()
                    raise CDPError("the browser did not start (see %s)" % self.log.name)
                time.sleep(0.05)
            self.transport = WebSocketTransport("ws://127.0.0.1:%s%s" % (port.strip(), path.strip()))

    def stop(self) -> None:
        try:
            self.transport.close()
        except Exception:
            pass
        if self.proc.poll() is None:
            try:
                if WINDOWS:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
                else:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(5)
            except Exception:
                try:
                    if not WINDOWS:
                        os.killpg(self.proc.pid, signal.SIGKILL)
                    else:
                        self.proc.kill()
                    self.proc.wait(5)
                except Exception:
                    pass
        try:
            self.log.close()
        except Exception:
            pass


def _kill_with_us(proc) -> object:
    """Windows: the browser in a job that ends with this process, so closing
    the pane (which ends Python without a word) ends the browser too."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("IoInfo", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        info = Extended()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
        k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(proc._handle)))
        return job  # kept open while we run; Windows closes it when we end
    except Exception:
        return None
