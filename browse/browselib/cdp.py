"""Chrome DevTools Protocol over a pipe, standard library only: no port is
opened, so no other program on the computer can reach the browser and its
logins (D204: Browse shares Termium's pipe, mux.py)."""

import json
import os
import queue
import threading
from typing import Any, Callable, Dict, Optional


class CDPError(Exception):
    pass


class Closed(CDPError):
    pass


class PipeTransport:
    """CDP messages separated by NUL bytes on two pipes."""

    def __init__(self, rfd: int, wfd: int):
        self.rfd, self.wfd = rfd, wfd
        self.buf = b""
        self.wlock = threading.Lock()

    def send(self, text: str) -> None:
        data = text.encode("utf-8") + b"\0"
        with self.wlock:
            while data:
                n = os.write(self.wfd, data)
                data = data[n:]

    def recv(self) -> str:
        while True:
            i = self.buf.find(b"\0")
            if i >= 0:
                msg, self.buf = self.buf[:i], self.buf[i + 1:]
                return msg.decode("utf-8", "replace")
            chunk = os.read(self.rfd, 1 << 16)
            if not chunk:
                raise Closed("the browser closed its pipe")
            self.buf += chunk

    def close(self) -> None:
        for fd in (self.rfd, self.wfd):
            try:
                os.close(fd)
            except OSError:
                pass


def _ignore(_msg: Dict[str, Any]) -> None:
    pass


class Connection:
    """Requests and their answers; events go to on_event(method, params, session)."""

    def __init__(self, transport, on_event: Callable[[str, Dict[str, Any], Optional[str]], None]):
        self.t = transport
        self.on_event = on_event
        self.next_id = 0
        self.lock = threading.Lock()
        self.send_lock = threading.Lock()  # one message at a time, from any thread
        self.waiting: Dict[int, "queue.Queue"] = {}
        self.closed: Optional[Exception] = None
        self.reader = threading.Thread(target=self._read, name="cdp", daemon=True)
        self.reader.start()

    def _read(self) -> None:
        try:
            while True:
                msg = json.loads(self.t.recv())
                if "id" in msg:
                    with self.lock:
                        q = self.waiting.pop(msg["id"], None)
                    if callable(q):
                        try:
                            q(msg)
                        except Exception:
                            pass
                    elif q is not None:
                        q.put(msg)
                elif "method" in msg:
                    self.on_event(msg["method"], msg.get("params", {}), msg.get("sessionId"))
        except Exception as e:  # the browser went away
            self.closed = e if isinstance(e, CDPError) else Closed(str(e))
            with self.lock:
                waiting, self.waiting = self.waiting, {}
            for q in waiting.values():
                if callable(q):
                    try:
                        q({"error": {"message": str(self.closed)}})
                    except Exception:
                        pass
                else:
                    q.put({"error": {"message": str(self.closed)}})
            self.on_event("_closed", {"reason": str(self.closed)}, None)

    def send(self, method: str, params: Optional[Dict[str, Any]] = None, session: Optional[str] = None,
             callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        """Sends a request; its answer arrives on the queue returned, or is
        given to callback (on the reader's thread)."""
        if self.closed:
            raise self.closed
        q = callback if callback is not None else queue.Queue(1)
        with self.lock:
            self.next_id += 1
            mid = self.next_id
            self.waiting[mid] = q
        msg: Dict[str, Any] = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        try:
            with self.send_lock:
                self.t.send(json.dumps(msg))
        except OSError as e:
            with self.lock:
                self.waiting.pop(mid, None)
            raise Closed(str(e))
        return q

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, session: Optional[str] = None,
             timeout: float = 15.0) -> Dict[str, Any]:
        q = self.send(method, params, session)
        try:
            msg = q.get(timeout=timeout)
        except queue.Empty:
            raise CDPError("%s: no answer in %ss" % (method, timeout))
        if "error" in msg:
            raise CDPError("%s: %s" % (method, msg["error"].get("message", msg["error"])))
        return msg.get("result", {})

    def fire(self, method: str, params: Optional[Dict[str, Any]] = None, session: Optional[str] = None,
             callback: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
        """Sends a request without waiting: its answer, if wanted, to callback."""
        try:
            self.send(method, params, session, callback or _ignore)
        except CDPError as e:
            if callback:
                callback({"error": {"message": str(e)}})

    def close(self) -> None:
        self.t.close()
