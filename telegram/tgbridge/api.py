"""The Telegram Bot API client: JSON calls, a document upload, a file
download with a size cap, the rate limiter, retries.

Only https://api.telegram.org is reached. IMUX_TELEGRAM_API points it at
another server, for the tests: https, or http to this computer only.
The token is in every URL's path: no error, exception or log line carries
a URL or the token (scrub()).
"""

import collections
import email.utils
import io
import json
import os
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Deque, Dict, Optional

from .util import Error, logger, scrub

DEFAULT_BASE = "https://api.telegram.org"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
USER_AGENT = "imux-telegram"


class ApiError(Error):
    """Telegram refused a call (code, description), or it could not be made
    (code 0)."""

    def __init__(self, code: int, description: str, retry_after: int = 0, migrate_to: int = 0):
        super().__init__("Telegram: %s%s" % ("%d " % code if code else "", description))
        self.code = code
        self.description = description
        self.retry_after = retry_after
        self.migrate_to = migrate_to

    def says(self, *words: str) -> bool:
        d = self.description.lower()
        return any(w.lower() in d for w in words)


def base_url() -> str:
    base = os.environ.get("IMUX_TELEGRAM_API", "").strip().rstrip("/") or DEFAULT_BASE
    u = urllib.parse.urlparse(base)
    if u.scheme == "https" and u.hostname:
        return base
    if u.scheme == "http" and u.hostname in LOCAL_HOSTS:
        return base
    raise Error("IMUX_TELEGRAM_API must be https (http only to this computer)")


class Limiter:
    """Telegram's limits: about one message a second in a chat, 20 a minute
    in a group, 30 a second in all. acquire() waits for a slot; try_acquire()
    takes one only if the group keeps `reserve` slots of its minute free
    (for edits that can wait: a topic's name, the dashboard)."""

    def __init__(self, per_minute: int = 20, gap: float = 1.05, enabled: bool = True,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.per_minute, self.gap, self.enabled = per_minute, gap, enabled
        self.clock, self.sleep = clock, sleep
        self.sent: Dict[int, Deque[float]] = collections.defaultdict(collections.deque)
        self.lock = threading.Lock()

    def _wait_for(self, chat: int, reserve: int) -> float:
        now = self.clock()
        q = self.sent[chat]
        while q and now - q[0] >= 60:
            q.popleft()
        wait = 0.0
        if q:
            wait = q[-1] + self.gap - now
        allowed = max(1, self.per_minute - reserve)
        if chat < 0 and len(q) >= allowed:  # a group: its minute's slots
            wait = max(wait, q[len(q) - allowed] + 60 - now)
        return wait

    def acquire(self, chat: int) -> None:
        if not self.enabled:
            return
        while True:
            with self.lock:
                wait = self._wait_for(chat, 0)
                if wait <= 0:
                    self.sent[chat].append(self.clock())
                    return
            self.sleep(min(wait, 5.0))

    def try_acquire(self, chat: int, reserve: int = 8) -> bool:
        if not self.enabled:
            return True
        with self.lock:
            if self._wait_for(chat, reserve) > 0:
                return False
            self.sent[chat].append(self.clock())
            return True


# Methods that write to a chat, counted by the limiter.
WRITES = {
    "sendMessage", "sendDocument", "editMessageText", "editMessageReplyMarkup",
    "createForumTopic", "editForumTopic", "closeForumTopic", "reopenForumTopic",
    "deleteForumTopic", "pinChatMessage", "unpinChatMessage",
}


class Bot:
    def __init__(self, token: str, limiter: Optional[Limiter] = None, retries: int = 3,
                 sleep: Callable[[float], None] = time.sleep):
        self.token = token
        self.base = base_url()
        self.limiter = limiter or Limiter()
        self.retries = retries
        self.sleep = sleep
        self.skew = 0.0  # Telegram's clock minus this computer's

    # -- plumbing --

    def _url(self, method: str) -> str:
        return "%s/bot%s/%s" % (self.base, self.token, method)

    def _open(self, req: urllib.request.Request, timeout: float) -> bytes:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                self._note_time(resp.headers.get("Date"))
                return resp.read(8 * 1024 * 1024)
        except urllib.error.HTTPError as e:
            try:
                body = e.read(65536)
            except OSError:
                body = b""
            finally:
                e.close()
            raise self._refusal(e.code, body) from None
        except (urllib.error.URLError, OSError, socket.timeout) as e:
            reason = getattr(e, "reason", e)
            raise ApiError(0, "cannot reach Telegram: %s" % scrub(reason, self.token)) from None

    def _note_time(self, date: Optional[str]) -> None:
        """Keeps how far Telegram's clock is from this computer's: a message's
        date is Telegram's."""
        try:
            server = email.utils.parsedate_to_datetime(date).timestamp() if date else None
        except (TypeError, ValueError, IndexError):
            server = None
        if server is not None:
            self.skew = server - time.time()

    def _refusal(self, code: int, body: bytes) -> ApiError:
        try:
            v = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            v = {}
        if not isinstance(v, dict):
            v = {}
        params = v.get("parameters") if isinstance(v.get("parameters"), dict) else {}
        return ApiError(int(v.get("error_code") or code), scrub(str(v.get("description") or "HTTP %d" % code), self.token)[:300],
                        int(params.get("retry_after") or 0), int(params.get("migrate_to_chat_id") or 0))

    def _result(self, raw: bytes) -> Any:
        try:
            v = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ApiError(0, "Telegram's answer is not JSON") from None
        if not isinstance(v, dict) or not v.get("ok"):
            raise self._refusal(int(v.get("error_code") or 0) if isinstance(v, dict) else 0, raw)
        return v.get("result")

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 30,
             retry: bool = True, limit: bool = True, _body: Optional[bytes] = None,
             _ctype: str = "application/json") -> Any:
        """Calls method; waits out a 429's retry_after and retries a network
        error with a growing pause (retries times) when retry is set. limit
        False: the caller took the limiter's slot (try_acquire)."""
        params = {k: v for k, v in (params or {}).items() if v is not None}
        chat = params.get("chat_id")
        attempt = 0
        while True:
            if method in WRITES and isinstance(chat, int) and (limit or attempt > 0):
                self.limiter.acquire(chat)
            body = _body if _body is not None else json.dumps(params).encode("utf-8")
            req = urllib.request.Request(self._url(method), data=body, method="POST")
            req.add_header("Content-Type", _ctype)
            req.add_header("User-Agent", USER_AGENT)
            try:
                return self._result(self._open(req, timeout))
            except ApiError as e:
                attempt += 1
                if not retry or attempt > self.retries:
                    raise
                if e.code == 429:
                    wait = min(max(e.retry_after, 1), 300)
                    logger().warning("%s: too many requests, waiting %ds", method, wait)
                    self.sleep(wait)
                    continue
                if e.code == 0 or e.code >= 500:
                    self.sleep(min(2 ** attempt, 30))
                    continue
                raise

    # -- the methods used --

    def get_me(self) -> Dict[str, Any]:
        return self.call("getMe")

    def get_updates(self, offset: int, timeout: int = 50, allowed=None) -> list:
        return self.call("getUpdates", {"offset": offset, "timeout": timeout, "allowed_updates": allowed},
                         timeout=timeout + 15, retry=False) or []

    def send(self, chat: int, text: str, thread: Optional[int] = None, markup: Optional[dict] = None,
             silent: bool = False, reply_to: Optional[int] = None) -> Dict[str, Any]:
        return self.call("sendMessage", {
            "chat_id": chat, "text": text, "parse_mode": "HTML", "message_thread_id": thread,
            "reply_markup": markup, "disable_notification": silent or None,
            "link_preview_options": {"is_disabled": True},
            "reply_parameters": {"message_id": reply_to, "allow_sending_without_reply": True} if reply_to else None,
        })

    def edit(self, chat: int, message_id: int, text: str, markup: Optional[dict] = None) -> Any:
        try:
            return self.call("editMessageText", {
                "chat_id": chat, "message_id": message_id, "text": text, "parse_mode": "HTML",
                "reply_markup": markup, "link_preview_options": {"is_disabled": True}})
        except ApiError as e:
            if e.says("message is not modified"):
                return None
            raise

    def send_document(self, chat: int, name: str, data: bytes, caption: str = "",
                      thread: Optional[int] = None, silent: bool = True) -> Any:
        boundary = "imux-" + secrets.token_hex(12)
        fields = {"chat_id": str(chat), "caption": caption, "parse_mode": "HTML",
                  "disable_notification": "true" if silent else "false"}
        if thread:
            fields["message_thread_id"] = str(thread)
        buf = io.BytesIO()
        for k, v in fields.items():
            if v:
                buf.write(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, k, v)).encode("utf-8"))
        safe = "".join(c for c in name if c.isalnum() or c in "._-") or "file.txt"
        buf.write(("--%s\r\nContent-Disposition: form-data; name=\"document\"; filename=\"%s\"\r\n"
                   "Content-Type: text/plain; charset=utf-8\r\n\r\n" % (boundary, safe)).encode("utf-8"))
        buf.write(data)
        buf.write(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
        return self.call("sendDocument", {"chat_id": chat}, timeout=60, _body=buf.getvalue(),
                         _ctype="multipart/form-data; boundary=" + boundary)

    def answer_callback(self, callback_id: str, text: str = "", alert: bool = False) -> Any:
        try:
            return self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190],
                                                     "show_alert": alert or None}, retry=False)
        except ApiError as e:
            logger().info("answerCallbackQuery: %s", e)  # an old query: nothing to do
            return None

    def download(self, file_path: str, dest, cap: int, timeout: float = 120) -> int:
        """Writes the file at file_path (from getFile) to the open binary file
        dest; stops with an error past cap bytes. Returns its size."""
        if not file_path or ".." in file_path.split("/") or file_path.startswith("/") or "\\" in file_path:
            raise ApiError(0, "Telegram gave a strange file path")
        url = "%s/file/bot%s/%s" % (self.base, self.token, urllib.parse.quote(file_path))
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                size = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        return size
                    size += len(chunk)
                    if size > cap:
                        raise ApiError(0, "the file is larger than %d MB" % (cap // (1024 * 1024)))
                    dest.write(chunk)
        except urllib.error.HTTPError as e:
            e.close()
            raise ApiError(e.code, "cannot download the file") from None
        except (urllib.error.URLError, OSError, socket.timeout) as e:
            raise ApiError(0, "cannot download the file: %s" % scrub(getattr(e, "reason", e), self.token)) from None
