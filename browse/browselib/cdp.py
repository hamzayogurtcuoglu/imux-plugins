"""Chrome DevTools Protocol over a pipe or a WebSocket, standard library only.

On macOS and Linux Chrome is driven over a pipe (--remote-debugging-pipe):
no port is opened, so no other program on the computer can reach the
browser and its logins. On Windows, where a pipe cannot be handed to Chrome
from Python, it listens on a random port of 127.0.0.1 only.
"""

import base64
import json
import os
import queue
import socket
import struct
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


class WebSocketTransport:
    """A minimal RFC 6455 client for ws://127.0.0.1 (text frames, no TLS)."""

    def __init__(self, url: str, timeout: float = 10.0):
        if not url.startswith("ws://"):
            raise CDPError("only ws:// is supported")
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.rpartition(":")
        if host not in ("127.0.0.1", "localhost", "[::1]"):
            raise CDPError("the browser must listen on this computer only")
        self.sock = socket.create_connection((host.strip("[]"), int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n") % (path, hostport, key)
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CDPError("the browser closed the connection")
            head += chunk
        head, _, self.buf = head.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise CDPError("the browser refused the connection: %s" % head.split(b"\r\n", 1)[0].decode(errors="replace"))
        self.sock.settimeout(None)
        self.wlock = threading.Lock()

    def send(self, text: str) -> None:
        payload = text.encode("utf-8")
        head = bytearray([0x81])
        n = len(payload)
        if n < 126:
            head.append(0x80 | n)
        elif n < 1 << 16:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload)) if n < 4096 else _mask(payload, mask)
        with self.wlock:
            self.sock.sendall(bytes(head) + masked)

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(1 << 16)
            if not chunk:
                raise Closed("the browser closed the connection")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self) -> str:
        parts = []
        while True:
            b0, b1 = self._read(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            data = self._read(n)
            if mask:
                data = _mask(data, mask)
            if op == 8:
                raise Closed("the browser closed the connection")
            if op == 9:  # ping
                with self.wlock:
                    self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if op in (0, 1, 2):
                parts.append(data)
                if b0 & 0x80:
                    return b"".join(parts).decode("utf-8", "replace")

    def close(self) -> None:
        # shutdown first: closing alone neither wakes a recv waiting in the
        # reader's thread nor tells the browser, while that recv holds it.
        for end in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                end()
            except OSError:
                pass


def _ignore(_msg: Dict[str, Any]) -> None:
    pass


def _mask(data: bytes, mask: bytes) -> bytes:
    n = len(data)
    m = int.from_bytes((mask * (n // 4 + 1))[:n], "big")
    return (int.from_bytes(data, "big") ^ m).to_bytes(n, "big")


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
