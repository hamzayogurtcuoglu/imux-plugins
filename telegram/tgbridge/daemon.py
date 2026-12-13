"""The bridge's long-running process: one at a time (a lock file), started
detached from i-mux, fed i-mux's events through a spool folder, stopped by
a request file.

i-mux stops an event entry after 60 s and waits for its output pipe to
close: the entry only drops the event in IMUX_PLUGIN_DATA/spool, makes
sure the daemon runs, and exits. The daemon has its own session (Unix) or
is detached (Windows), with nothing of the entry's standard streams.
"""

import itertools
import json
import os
import queue
import secrets
import signal
import subprocess
import sys
import threading
import time
import traceback
from typing import Any, Dict, List, Optional

from .api import ApiError, Bot
from .bridge import UPDATES, Bridge, describe
from .imux import Imux
from .util import Error, data_dir, load_config, logger, path, ready, scrub, setup_logging, write_private

SPOOL_MAX = 200         # events kept waiting at most (the daemon cannot start: no pile-up)
EVENT_MAX_AGE = 600     # seconds: an older event in the spool is dropped
EVENT_BYTES = 65536


# ---- the lock: one daemon at a time ----------------------------------------

if os.name == "nt":
    import msvcrt

    def _lock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


class Lock:
    """An exclusive lock on a file, released when its process ends however
    it ends (the system drops it)."""

    def __init__(self, file: str):
        self.file = file
        self.f = None

    def acquire(self) -> bool:
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        f = open(self.file, "a+b")
        try:
            _lock(f)
        except OSError:
            f.close()
            return False
        self.f = f
        return True

    def release(self) -> None:
        if self.f is not None:
            try:
                _unlock(self.f)
            except OSError:
                pass
            self.f.close()
            self.f = None


def lock_file() -> str:
    return path("daemon.lock")


def running() -> bool:
    lk = Lock(lock_file())
    if lk.acquire():
        lk.release()
        return False
    return True


def pid() -> Optional[int]:
    try:
        with open(path("daemon.pid"), encoding="ascii") as f:
            return int(f.read().strip() or "0") or None
    except (OSError, ValueError):
        return None


# ---- starting it detached --------------------------------------------------

def spawn(script: str) -> None:
    """Starts `python script daemon` on its own: no terminal, none of this
    process's standard streams, its own session or process group, the data
    folder as its working folder (no project folder held open)."""
    args = [sys.executable, script, "daemon"]
    cwd = data_dir()
    os.makedirs(cwd, exist_ok=True)
    if os.name == "nt":
        _spawn_windows(args, cwd)
    else:
        _spawn_unix(args, cwd)


def _spawn_windows(args: List[str], cwd: str) -> None:
    base = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    for extra in (0x01000000, 0):   # CREATE_BREAKAWAY_FROM_JOB, refused in some jobs
        try:
            p = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, close_fds=True, creationflags=base | extra)
        except OSError:
            if extra == 0:
                raise
            continue
        p.returncode = 0  # never waited for: it outlives this process on purpose
        return


def _spawn_unix(args: List[str], cwd: str) -> None:
    child = os.fork()
    if child:
        os.waitpid(child, 0)
        return
    try:  # the child: a new session, then a grandchild that can never get a terminal
        os.setsid()
        if os.fork():
            os._exit(0)
        os.chdir(cwd)
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        os.execv(args[0], args)
    finally:
        os._exit(127)


def ensure_running(script: str) -> bool:
    """Starts the daemon unless it runs; True when it was started."""
    if running():
        return False
    spawn(script)
    return True


def wait_running(seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if running():
            return True
        time.sleep(0.1)
    return running()


def stop(timeout: float = 10.0) -> bool:
    """Asks the daemon to stop, then ends it if it does not; True when one
    was running."""
    if not running():
        return False
    req = path("stop.request")
    write_private(req, b"stop\n")
    end = time.monotonic() + timeout
    while time.monotonic() < end and running():
        time.sleep(0.2)
    if running():
        p = pid()
        if p:
            try:
                os.kill(p, signal.SIGTERM)  # TerminateProcess on Windows
            except OSError:
                pass
            end = time.monotonic() + 3
            while time.monotonic() < end and running():
                time.sleep(0.2)
    try:
        os.unlink(req)
    except OSError:
        pass
    return True


# ---- the spool: events from i-mux ------------------------------------------

_seq = itertools.count()


def spool_dir() -> str:
    return path("spool")


def handoff(event: Dict[str, Any]) -> str:
    """Drops event in the spool, whole or not at all."""
    keep = {k: event[k] for k in ("kind", "pane", "agent", "project", "session", "at", "until") if k in event}
    folder = spool_dir()
    # The time, then a count: some systems' clocks tick in 15 ms steps.
    name = "%020d-%06d-%s.json" % (time.time_ns(), next(_seq) % 1000000, secrets.token_hex(4))
    write_private(os.path.join(folder, name), json.dumps(keep).encode("utf-8"))
    files = sorted(f for f in os.listdir(folder) if f.endswith(".json"))
    for old in files[:-SPOOL_MAX]:
        try:
            os.unlink(os.path.join(folder, old))
        except OSError:
            pass
    return name


def take_events(now: float) -> List[Dict[str, Any]]:
    """The spool's events, oldest first, each taken out of it."""
    folder = spool_dir()
    try:
        names = sorted(f for f in os.listdir(folder) if f.endswith(".json") and not f.startswith("."))
    except FileNotFoundError:
        return []
    out = []
    for n in names:
        f = os.path.join(folder, n)
        try:
            old = now - os.path.getmtime(f) > EVENT_MAX_AGE
            with open(f, "rb") as fh:
                raw = fh.read(EVENT_BYTES)
            os.unlink(f)
        except OSError:
            continue
        if old:
            logger().info("dropped an old event")
            continue
        try:
            ev = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


# ---- the daemon --------------------------------------------------------------

class Daemon:
    def __init__(self, bridge: Bridge, script: str, poll_timeout: int = 50):
        self.bridge = bridge
        self.script = script
        self.poll_timeout = poll_timeout
        self.q: "queue.Queue[Any]" = queue.Queue()
        self.stopping = threading.Event()
        self.log = logger()
        self.restart = False
        self.config_mtime = self._config_mtime()

    def _config_mtime(self) -> float:
        try:
            return os.path.getmtime(path("config.json"))
        except OSError:
            return 0.0

    def poll(self) -> None:
        """Reads Telegram's updates (long polling); hands each batch to the
        main loop and waits until it is handled before confirming it."""
        offset = int(self.bridge.state.get("offset") or 0)
        pause = 1.0
        while not self.stopping.is_set():
            try:
                ups = self.bridge.bot.get_updates(offset, timeout=self.poll_timeout, allowed=UPDATES)
                pause = 1.0
            except ApiError as e:
                if e.code == 401:
                    self.log.error("Telegram refuses the token: run Set up again")
                    self.q.put(("fatal", None, None))
                    return
                if e.code == 409:
                    self.log.warning("another program reads this bot's updates (409): waiting")
                    wait = 30.0
                elif e.code == 429:
                    wait = float(max(e.retry_after, 1))
                else:
                    self.log.info("getUpdates: %s (again in %ds)", e.description, pause)
                    wait, pause = pause, min(pause * 2, 60.0)
                self.stopping.wait(wait)
                continue
            if not ups:
                continue
            done = threading.Event()
            self.q.put(("updates", ups, done))
            while not done.wait(1.0):
                if self.stopping.is_set():
                    return
            offset = max(int(u.get("update_id", 0)) for u in ups) + 1

    def should_stop(self) -> bool:
        if os.path.exists(path("stop.request")):
            self.log.info("asked to stop")
            return True
        if not os.path.exists(path("config.json")):
            self.log.info("the settings are gone (the plugin was removed?): stopping")
            return True
        if not os.path.exists(self.script):
            self.log.info("the plugin's files are gone: stopping")
            return True
        m = self._config_mtime()
        if m != self.config_mtime:
            self.config_mtime = m
            try:
                cfg = load_config()
            except Error:
                cfg = None
            if not ready(cfg):
                self.log.info("the settings are not complete any more: stopping")
                return True
            old = self.bridge.cfg
            if any(cfg.get(k) != old.get(k) for k in ("token", "chat_id", "operator_id")):
                self.log.info("the bot, the operator or the group changed: restarting")
                self.restart = True
                return True
            old.update(cfg)
        return False

    def guarded(self, what: str, fn, *args) -> None:
        try:
            fn(*args)
        except Exception:  # one bad update or event never stops the bridge
            self.log.error("%s failed: %s", what, scrub(traceback.format_exc(limit=6), self.bridge.bot.token))

    def run(self) -> None:
        b = self.bridge
        self.log.info("started (pid %d)", os.getpid())
        self.guarded("registering commands", b.register_commands)
        self.guarded("checking the group", b.check_chat)
        self.guarded("listing the agents", b.sync)
        b.save()
        t = threading.Thread(target=self.poll, name="poll", daemon=True)
        t.start()
        next_sync = time.monotonic() + b.cfg.get("poll_seconds", 5)
        next_check = time.monotonic() + 300
        next_stop_check = 0.0
        try:
            while True:
                now = time.monotonic()
                if now >= next_stop_check:
                    if self.should_stop():
                        break
                    next_stop_check = now + 1.0
                for ev in take_events(time.time()):
                    self.log.info("event %s for %s", ev.get("kind"), ev.get("pane", "-"))
                    self.guarded("event", b.on_event, ev)
                    b.save()
                if now >= next_sync:
                    self.guarded("listing the agents", b.sync)
                    b.save()
                    next_sync = time.monotonic() + b.cfg.get("poll_seconds", 5)
                if now >= next_check:
                    if not b.state.get("chat_ok"):
                        self.guarded("checking the group", b.check_chat)
                    next_check = now + 300
                try:
                    kind, items, done = self.q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if kind == "fatal":
                    break
                for u in items:
                    self.log.info("update %s", describe(u))
                    self.guarded("update", b.on_update, u)
                    b.state["offset"] = int(u.get("update_id", 0)) + 1
                b.save()
                done.set()
        finally:
            self.stopping.set()
            b.save()
            self.log.info("stopped")


def run_daemon(script: str) -> int:
    log = setup_logging(path("daemon.log"))
    lk = Lock(lock_file())
    if not lk.acquire():
        return 0  # one runs already
    restart = False
    token = ""
    try:
        write_private(path("daemon.pid"), ("%d\n" % os.getpid()).encode("ascii"))
        try:
            os.unlink(path("stop.request"))
        except OSError:
            pass
        cfg = load_config()
        if not ready(cfg):
            log.info("not set up: run Set up in i-mux first")
            return 1
        token = cfg["token"]
        bot = Bot(token)
        d = Daemon(Bridge(cfg, bot, Imux(cfg.get("imux_bin") or os.environ.get("IMUX_BIN", ""))), script)
        d.run()
        restart = d.restart
        return 0
    except Exception:
        log.error("crashed: %s", scrub(traceback.format_exc(limit=8), token))
        return 1
    finally:
        try:
            os.unlink(path("daemon.pid"))
        except OSError:
            pass
        lk.release()
        if restart:
            spawn(script)
