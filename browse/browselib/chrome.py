"""Starting Termium's Chromium on a pipe, with Browse's own profile (D204)."""

import os
import signal
import socket
from typing import IO, List, Optional, Tuple

PROFILES = 8  # browser windows open at once, each with a profile of its own


class NoProfile(Exception):
    pass


def profile_locked(path: str) -> bool:
    """Whether a running Chrome holds the profile at path: its SingletonLock
    is a link to "host-pid"."""
    try:
        target = os.readlink(os.path.join(path, "SingletonLock"))
    except (OSError, AttributeError, NotImplementedError):
        return False
    host, _, pid = target.rpartition("-")
    if not pid.isdigit():
        return False
    if host and host != socket.gethostname():
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # it is there, someone else's
    return True


def pick_profile(data: str, taken=()) -> str:
    """The profile folder for a new browser window: "profile", shared by
    every window one at a time, else profile-2 … when another window holds
    it (Chrome refuses two browsers on one profile)."""
    for i in range(1, PROFILES + 1):
        name = "profile" if i == 1 else "profile-%d" % i
        path = os.path.join(data, name)
        if name not in taken and not profile_locked(path):
            return path
    raise NoProfile("%d browser windows are open already: close one first." % PROFILES)


def with_profile(args: List[str], profile: str) -> List[str]:
    """Chromium's arguments with profile as its profile folder (Puppeteer
    gives a temporary one, gone when it ends)."""
    return [a for a in args if not a.startswith("--user-data-dir=")] + ["--user-data-dir=" + profile]


def _high(fd: int) -> int:
    """fd moved to a number above 4, so moving the pipes to 3 and 4 in the
    child never moves one over the other."""
    if fd > 4:
        return fd
    import fcntl
    new = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 5)
    os.close(fd)
    return new


class Process:
    """A started Chromium."""

    def __init__(self, pid: int):
        self.pid = pid
        self.returncode: Optional[int] = None

    def wait(self) -> int:
        if self.returncode is None:
            while True:
                try:
                    _, status = os.waitpid(self.pid, 0)
                    break
                except InterruptedError:
                    continue
            if os.WIFSIGNALED(status):
                self.returncode = -os.WTERMSIG(status)
            else:
                self.returncode = os.WEXITSTATUS(status)
        return self.returncode

    def terminate(self) -> None:
        if self.returncode is None:
            try:
                os.kill(self.pid, signal.SIGTERM)
            except OSError:
                pass


def start(exe: str, args: List[str], log: Optional[IO] = None) -> Tuple[Process, int, int]:
    """Starts Chromium reading commands on its fd 3 and answering on fd 4:
    (the process, the fd its answers come on, the fd its commands go to).
    posix_spawn moves the pipes there: no shell (dash takes no fd above 9),
    no preexec_fn (threads may be running). Chromium stays in the launcher's
    process group, which Puppeteer ends when it closes the browser."""
    to_r, to_w = os.pipe()
    from_r, from_w = os.pipe()
    to_r, from_w = _high(to_r), _high(from_w)
    args = [a for a in args if a != "--remote-debugging-pipe"] + ["--remote-debugging-pipe"]
    out = log.fileno() if log is not None else os.open(os.devnull, os.O_WRONLY | os.O_CLOEXEC)
    try:
        actions = [(os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
                   (os.POSIX_SPAWN_DUP2, out, 1), (os.POSIX_SPAWN_DUP2, out, 2),
                   (os.POSIX_SPAWN_DUP2, to_r, 3), (os.POSIX_SPAWN_DUP2, from_w, 4)]
        pid = os.posix_spawn(exe, [exe] + args, dict(os.environ), file_actions=actions)
    finally:
        os.close(to_r)
        os.close(from_w)
        if log is None:
            os.close(out)
    return Process(pid), from_r, to_w
