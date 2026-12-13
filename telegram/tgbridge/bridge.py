"""What the bridge does: a forum topic per agent, an agent's news posted in
its topic, the operator's messages, buttons and files typed into it.

Security: writing to an agent is a shell as the user. Only the operator's
own messages (their user id, never a channel or an anonymous admin), in
the bound group or their private chat with the bot, are acted on;
everything else is dropped with a one-line note in the log. Everything
sent to Telegram goes through redact().
"""

import hashlib
import json
import os
import re
import secrets
import time
import unicodedata
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import screen as scr
from .api import ApiError, Bot
from .imux import AGENT_RE, PANE_RE, Imux
from .redact import redact
from .util import Error, logger, path, project_name, read_json, save_config, write_json

STATUS = {"busy": "⏳", "idle": "💤", "needs": "🙋", "limit": "🚫", "gone": "⚫"}
STATUS_WORD = {"busy": "busy", "idle": "idle", "needs": "needs you", "limit": "at its limit", "gone": "gone"}
ICON_COLORS = {"claude": 16749490, "codex": 9367192, "gemini": 7322096, "copilot": 13338331,
               "opencode": 16766590, "cursor": 16478047}
STALE_MESSAGE = 300         # seconds: an older message (written while the bridge was off) is not typed
SETTLE = 15                 # seconds an event's status (needs you, limit) holds before a busy screen ends it
RENAME_EVERY = 30           # seconds between two renames of one topic, but for urgent states
DASHBOARD_EVERY = 20        # seconds between two edits of the dashboard
KEEP_GONE = 30 * 86400      # a gone topic's record is kept this long (to reuse it)
REUSE_WITHIN = 7 * 86400    # an agent back in its project within this reuses its old topic
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(10)} | {"LPT%d" % i for i in range(10)}
TOPIC_COMMANDS = [("screen", "The agent's screen now"), ("last", "Its latest reply again"),
                  ("wait", "Tell me when it is idle"), ("esc", "Press Esc in it"),
                  ("help", "What this bot does")]
GENERAL_COMMANDS = [("status", "Every agent and its state"), ("new", "/new <agent> [project]: start an agent"),
                    ("help", "What this bot does")]
PRIVATE_COMMANDS = [("status", "Every agent and its state"), ("help", "What this bot does")]
UPDATES = ["message", "callback_query", "my_chat_member"]


def topic_key(session: str, pane: str, agent: str) -> str:
    """A topic is one agent in one pane of one session: a pane id i-mux
    gives again to another agent (or after a restart) is another topic."""
    return "%s|%s|%s" % (session, pane, agent)


def sanitize_filename(name: str) -> str:
    """A safe file name: no folder, no leading dot, letters, digits, ._- and
    spaces only, short, never a Windows device name."""
    name = unicodedata.normalize("NFKC", str(name or "")).replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    name = re.sub(r"_{2,}", "_", name).strip(" .")
    stem, ext = os.path.splitext(name)
    stem, ext = stem.strip(" .")[:80], re.sub(r"[^A-Za-z0-9.]", "", ext)[:12]
    if not stem:
        stem = "file"
    if stem.split(".")[0].upper() in WINDOWS_RESERVED:
        stem = "_" + stem
    return stem + (ext if ext != "." else "")


def create_unique(folder: str, name: str) -> Tuple[int, str]:
    """Creates a new file for name in folder, never over an existing one
    (name-1.ext, name-2.ext … instead); returns its descriptor and path."""
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(name)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    real = os.path.realpath(folder)
    for i in range(1000):
        cand = os.path.join(folder, name if i == 0 else "%s-%d%s" % (stem, i, ext))
        if os.path.dirname(os.path.realpath(cand)) != real:
            raise Error("bad file name")
        try:
            return os.open(cand, flags, 0o600), cand
        except FileExistsError:
            continue
    raise Error("too many files named %s" % name)


def html_name(s: str) -> str:
    return scr.esc(str(s or "")[:60])


class Bridge:
    def __init__(self, cfg: Dict[str, Any], bot: Bot, imux: Imux, clock: Callable[[], float] = time.time):
        self.cfg, self.bot, self.imux, self.clock = cfg, bot, imux, clock
        self.chat: int = cfg["chat_id"]
        self.op: int = cfg["operator_id"]
        self.username = str(cfg.get("bot_username") or "")
        self.log = logger()
        self.state = self.load_state()
        self.qhtml: Dict[str, str] = {}      # a question message's HTML, to edit it (memory only)
        self.last_sync = 0.0
        self.imux_ok = True
        self.imux_error_logged = False
        self.rung_chat_down = False

    # ---- state -----------------------------------------------------------

    def load_state(self) -> Dict[str, Any]:
        try:
            st = read_json(path("state.json")) or {}
        except Error:
            self.log.warning("state.json was not readable: starting afresh")
            st = {}
        if st.get("chat_id") not in (None, self.chat):
            st = {}  # bound to another group since: its topics are not ours
        st["chat_id"] = self.chat
        for k, v in (("offset", 0), ("topics", {}), ("questions", {}), ("dashboard", {}), ("chat_ok", True)):
            if not isinstance(st.get(k), type(v)):
                st[k] = v
        return st

    def save(self) -> None:
        write_json(path("state.json"), self.state)

    @property
    def topics(self) -> Dict[str, Dict[str, Any]]:
        return self.state["topics"]

    def live_topic(self, pane: str) -> Optional[Dict[str, Any]]:
        for t in self.topics.values():
            if t.get("pane") == pane and not t.get("gone"):
                return t
        return None

    def topic_of_thread(self, thread: int) -> Optional[Dict[str, Any]]:
        for t in self.topics.values():
            if t.get("thread") == thread:
                return t
        return None

    # ---- titles and links ------------------------------------------------

    def title(self, t: Dict[str, Any]) -> str:
        name = t.get("label") or t["name"]
        status = t.get("status", "idle")
        mark = STATUS[status]
        if status in ("busy", "idle") and self.cfg.get("title_states") == "alerts":
            mark = "🤖"  # busy and idle left to the pinned list: fewer renames
        return ("%s %s · %s" % (mark, name, t.get("project") or "?"))[:128]

    def link(self, t: Dict[str, Any], message_id: Optional[int] = None) -> str:
        c = str(self.chat)
        if not c.startswith("-100") or not t.get("thread"):
            return ""
        url = "https://t.me/c/%s/%d" % (c[4:], t["thread"])
        return url + ("/%d" % message_id if message_id else "")

    # ---- sending, with the group's failures handled ----------------------

    def chat_failed(self, e: ApiError) -> bool:
        """Handles a failure that means the group is gone for the bot; True
        when it was one."""
        if e.migrate_to:
            self.follow(e.migrate_to)
            return False
        if e.code == 403 or e.says("chat not found", "bot was kicked", "not a member", "bot is not a member",
                                   "not enough rights", "have no rights", "CHAT_ADMIN_REQUIRED"):
            if self.state["chat_ok"]:
                self.log.warning("the group refuses the bot: %s", e.description)
            self.state["chat_ok"] = False
            if not self.rung_chat_down:
                self.rung_chat_down = True
                self.ring("⚠️ I cannot write in the group any more (<i>%s</i>). Add me back as an admin "
                          "with <b>Manage topics</b>, or run <b>Set up</b> in i-mux to bind another group."
                          % scr.esc(e.description[:200]))
            return True
        return False

    def follow(self, chat: int) -> None:
        """The group got a new id (Telegram made it a supergroup)."""
        self.log.info("the group moved to a new id: following it")
        self.chat = self.cfg["chat_id"] = self.state["chat_id"] = int(chat)
        save_config(self.cfg)

    def ring(self, text: str, url: str = "", silent: bool = False) -> None:
        """A private message to the operator (their phone rings)."""
        markup = {"inline_keyboard": [[{"text": "Open the topic", "url": url}]]} if url else None
        try:
            self.bot.send(self.op, text, markup=markup, silent=silent)
        except ApiError as e:
            self.log.warning("cannot write to the operator: %s", e.description)

    def post(self, t: Dict[str, Any], text: str, markup: Optional[dict] = None, silent: bool = False,
             reply_to: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Sends text in t's topic: a topic deleted is made again, a topic
        closed is opened again."""
        if not self.state["chat_ok"]:
            return None
        for attempt in range(2):
            try:
                return self.bot.send(self.chat, text, thread=t["thread"], markup=markup, silent=silent, reply_to=reply_to)
            except ApiError as e:
                if attempt == 0 and e.says("thread not found", "topic_deleted", "topic_id_invalid", "message thread"):
                    self.log.info("topic of %s was deleted: making it again", t["pane"])
                    if not self.create_topic(t):
                        return None
                    continue
                if attempt == 0 and e.says("topic_closed"):
                    try:
                        self.bot.call("reopenForumTopic", {"chat_id": self.chat, "message_thread_id": t["thread"]})
                    except ApiError:
                        pass
                    continue
                if not self.chat_failed(e):
                    self.log.warning("cannot post in the topic of %s: %s", t["pane"], e.description)
                return None
        return None

    def reply(self, msg: Dict[str, Any], text: str, markup: Optional[dict] = None) -> None:
        """Answers a message where it was written (a topic, General, the
        private chat)."""
        chat = msg["chat"]["id"]
        thread = msg.get("message_thread_id") if msg.get("is_topic_message") else None
        try:
            self.bot.send(chat, text, thread=thread, markup=markup, reply_to=msg.get("message_id"), silent=True)
        except ApiError as e:
            if chat != self.chat or not self.chat_failed(e):
                self.log.warning("cannot answer: %s", e.description)

    # ---- topics ------------------------------------------------------------

    def create_topic(self, t: Dict[str, Any]) -> bool:
        params: Dict[str, Any] = {"chat_id": self.chat, "name": self.title(t)}
        if self.cfg.get("topic_icons"):
            params["icon_color"] = ICON_COLORS.get(t["agent"], 7322096)
        try:
            res = self.bot.call("createForumTopic", params)
        except ApiError as e:
            if not self.chat_failed(e):
                self.log.warning("cannot make a topic for %s: %s", t["pane"], e.description)
            return False
        t["thread"] = int(res["message_thread_id"])
        t["title"] = params["name"]
        t["renamed_at"] = self.clock()
        self.log.info("topic %d for %s (%s)", t["thread"], t["pane"], t["agent"])
        return True

    def open_topic(self, key: str, p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        name = str(p.get("address") or "").split("/", 1)[-1] or str(p["agent"])
        t = {"pane": p["pane"], "agent": str(p["agent"]), "name": name[:40], "session": str(p.get("session") or ""),
             "project": str(p.get("project") or project_name(p.get("cwd", "")))[:40], "cwd": str(p.get("cwd") or ""),
             "status": "busy" if p.get("state") == "busy" else "idle", "gone": False, "posted": [],
             "wait": False, "question": None, "created": self.clock()}
        dupes = [o for o in self.topics.values() if not o.get("gone") and o["name"] == t["name"] and o["project"] == t["project"]]
        if dupes:
            t["label"] = "%s %s" % (t["name"], t["pane"])
        old = self.reusable(t)
        if old is not None:
            okey, ot = old
            self.topics.pop(okey)
            ot.update({k: t[k] for k in ("pane", "session", "status", "cwd")})
            ot.update({"gone": False, "question": None, "wait": False, "posted": []})
            ot.pop("gone_at", None)
            self.topics[key] = ot
            try:
                self.bot.call("reopenForumTopic", {"chat_id": self.chat, "message_thread_id": ot["thread"]})
            except ApiError as e:
                if e.says("thread not found", "topic_deleted", "topic_id_invalid"):
                    if not self.create_topic(ot):
                        return None
            self.post(ot, "🔄 <b>%s</b> is back, in pane %s." % (html_name(ot["name"]), scr.esc(ot["pane"])), silent=True)
            self.retitle(ot, urgent=True)
            return ot
        if not self.create_topic(t):
            return None
        self.topics[key] = t
        where = scr.esc(t["cwd"] or t["project"])
        self.post(t, "🆕 <b>%s</b> in <code>%s</code> (pane %s).\nWrite here to type to it. "
                     "/screen shows its screen, /last its latest reply, /wait tells you when it is idle."
                  % (html_name(t["name"]), where, scr.esc(t["pane"])), silent=True)
        return t

    def reusable(self, t: Dict[str, Any]) -> Optional[Tuple[str, Dict[str, Any]]]:
        """The gone topic of the same agent in the same project, gone
        lately: i-mux restarted it in another pane. Only when it is the one."""
        now = self.clock()
        found = [(k, o) for k, o in self.topics.items()
                 if o.get("gone") and o.get("thread") and now - o.get("gone_at", 0) < REUSE_WITHIN
                 and (o["agent"], o["name"], o["project"], o.get("session")) == (t["agent"], t["name"], t["project"], t["session"])]
        return found[0] if len(found) == 1 else None

    def retitle(self, t: Dict[str, Any], urgent: bool = False) -> None:
        """Renames t's topic to its status, at most every RENAME_EVERY
        seconds (urgent states at once), when the group has slots to spare."""
        want = self.title(t)
        now = self.clock()
        if want != t.get("want"):
            t["want"], t["want_since"] = want, now
        if want == t.get("title") or not t.get("thread") or not self.state["chat_ok"]:
            return
        # Telegram shows a line in the topic for each rename: a busy/idle
        # change must hold SETTLE seconds, and renames are RENAME_EVERY apart.
        if not urgent and (now - t["want_since"] < SETTLE or now - t.get("renamed_at", 0) < RENAME_EVERY):
            return
        if not self.bot.limiter.try_acquire(self.chat, reserve=2 if urgent else 8):
            return
        try:
            self.bot.call("editForumTopic", {"chat_id": self.chat, "message_thread_id": t["thread"], "name": want}, limit=False)
        except ApiError as e:
            if not e.says("not_modified", "not modified"):
                if e.says("thread not found", "topic_deleted", "topic_id_invalid"):
                    self.create_topic(t)
                elif not self.chat_failed(e):
                    self.log.info("cannot rename the topic of %s: %s", t["pane"], e.description)
                    return
        t["title"], t["renamed_at"] = want, self.clock()

    def close_topic(self, key: str, t: Dict[str, Any]) -> None:
        t["status"], t["gone"], t["gone_at"], t["question"] = "gone", True, self.clock(), None
        if not t.get("thread") or not self.state["chat_ok"]:
            return
        if self.cfg.get("on_gone") == "delete":
            try:
                self.bot.call("deleteForumTopic", {"chat_id": self.chat, "message_thread_id": t["thread"]})
            except ApiError as e:
                self.log.info("cannot delete the topic of %s: %s", t["pane"], e.description)
            self.topics.pop(key, None)
            return
        self.post(t, "⚫ <b>%s</b> is gone (its pane closed)." % html_name(t["name"]), silent=True)
        try:
            self.bot.call("editForumTopic", {"chat_id": self.chat, "message_thread_id": t["thread"], "name": self.title(t)})
            t["title"] = self.title(t)
            self.bot.call("closeForumTopic", {"chat_id": self.chat, "message_thread_id": t["thread"]})
        except ApiError as e:
            if not e.says("not_modified", "not modified"):
                self.log.info("cannot close the topic of %s: %s", t["pane"], e.description)

    # ---- the agents --------------------------------------------------------

    def sync(self) -> bool:
        """Lists the agents: a topic for each new one, its status, the topics
        of the gone ones closed. Nothing is closed when i-mux cannot be
        asked (it is not running: the agents are not gone)."""
        self.last_sync = self.clock()
        try:
            panes = self.imux.panes()
        except Error as e:
            if not self.imux_error_logged:
                self.log.warning("cannot list the agents: %s", e)
                self.imux_error_logged = True
            self.imux_ok = False
            return False
        self.imux_ok, self.imux_error_logged = True, False
        live = set()
        for p in panes:
            key = topic_key(str(p.get("session") or ""), p["pane"], str(p["agent"]))
            t = self.topics.get(key)
            if t is None or t.get("gone"):
                if not self.state["chat_ok"]:
                    continue
                t = self.open_topic(key, p)
                if t is None:
                    continue
            live.add(key)
            state = "busy" if p.get("state") == "busy" else "idle"
            settled = self.clock() - t.get("status_at", 0) > SETTLE
            if t["status"] in ("needs", "limit") and (state == "idle" or not settled):
                pass  # it still waits: the event's status stays until it works again
            else:
                if t["status"] == "needs":
                    self.expire_question(t, "answered in i-mux")
                t["status"] = state
            if t.get("wait") and state == "idle" and t["status"] != "needs":
                t["wait"] = False
                self.post(t, "💤 <b>%s</b> is idle." % html_name(t["name"]))
            self.retitle(t)
        for key, t in list(self.topics.items()):
            if not t.get("gone") and key not in live:
                self.close_topic(key, t)
        self.prune()
        self.dashboard()
        return True

    def ensure_sync(self, within: float = 2.0) -> None:
        if self.clock() - self.last_sync >= within:
            self.sync()

    def prune(self) -> None:
        now = self.clock()
        for k, t in list(self.topics.items()):
            if t.get("gone") and now - t.get("gone_at", now) > KEEP_GONE:
                self.topics.pop(k)
        for q, v in list(self.state["questions"].items()):
            if now - v.get("at", 0) > 86400:
                self.state["questions"].pop(q)
                self.qhtml.pop(q, None)

    # ---- the dashboard -----------------------------------------------------

    def status_lines(self, links: bool = True) -> List[str]:
        out = []
        live = [t for t in self.topics.values() if not t.get("gone")]
        live.sort(key=lambda t: (t["project"].lower(), t["name"].lower(), t["pane"]))
        for t in live:
            name = html_name(t.get("label") or t["name"])
            url = self.link(t) if links else ""
            if url:
                name = '<a href="%s">%s</a>' % (url, name)
            out.append("%s %s · %s — %s" % (STATUS[t["status"]], name, scr.esc(t["project"]), STATUS_WORD[t["status"]]))
        return out

    def status_text(self) -> str:
        lines = self.status_lines()
        head = "<b>i-mux agents</b>"
        if not self.imux_ok:
            return head + "\n⚠️ i-mux is not answering (is it running?)." + ("\n" + "\n".join(lines) if lines else "")
        if not lines:
            return head + "\nNo agent is running."
        return head + "\n" + "\n".join(lines)

    def dashboard(self, force: bool = False) -> None:
        if not self.cfg.get("dashboard") or not self.state["chat_ok"]:
            return
        body = self.status_text()
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
        d = self.state["dashboard"]
        now = self.clock()
        if not force and d.get("digest") == digest:
            return
        if not force and now - d.get("at", 0) < DASHBOARD_EVERY:
            return
        text = body + "\n<i>updated %s</i>" % time.strftime("%H:%M", time.localtime(now))
        mid = d.get("message_id")
        if mid:
            if not force and not self.bot.limiter.try_acquire(self.chat, reserve=6):
                return
            try:
                self.bot.call("editMessageText", {"chat_id": self.chat, "message_id": mid, "text": text, "parse_mode": "HTML",
                                                  "link_preview_options": {"is_disabled": True}}, limit=force)
            except ApiError as e:
                if e.says("message to edit not found", "message can't be edited", "message_id_invalid"):
                    mid = None
                elif not e.says("not modified"):
                    if not self.chat_failed(e):
                        self.log.info("cannot edit the dashboard: %s", e.description)
                    return
        if not mid:
            try:
                res = self.bot.send(self.chat, text, silent=True)
                mid = res["message_id"]
                self.bot.call("pinChatMessage", {"chat_id": self.chat, "message_id": mid, "disable_notification": True})
            except ApiError as e:
                if not self.chat_failed(e):
                    self.log.info("cannot pin the dashboard: %s", e.description)
                if not mid:
                    return
        d.update({"message_id": mid, "digest": digest, "at": now})

    # ---- events ------------------------------------------------------------

    def on_event(self, ev: Dict[str, Any]) -> None:
        kind = ev.get("kind")
        pane = str(ev.get("pane") or "")
        if kind == "project.open":
            self.sync()
            return
        if kind not in ("agent.done", "agent.needs_you", "limit.hit") or not PANE_RE.match(pane):
            return
        self.ensure_sync()
        t = self.live_topic(pane)
        agent = str(ev.get("agent") or "an agent")[:40]
        proj = project_name(str(ev.get("project") or ""))[:60]
        if t is None:
            self.log.info("%s for %s, which has no topic", kind, pane)
            if kind != "agent.done":
                self.ring("%s <b>%s</b> · %s %s" % (STATUS["needs" if kind == "agent.needs_you" else "limit"],
                                                   html_name(agent), scr.esc(proj),
                                                   "needs you" if kind == "agent.needs_you" else "hit its usage limit"))
            return
        if kind == "agent.done":
            t["status"] = "idle"
            if t.get("question"):
                self.expire_question(t, "the agent went on")
            self.retitle(t)
            if self.cfg.get("post_done"):
                self.post_reply(t, dedupe=True, header="✅ <b>%s</b> finished" % html_name(t["name"]),
                                silent=False)
            if self.cfg.get("ring_on_done"):
                self.ring("✅ <b>%s</b> · %s finished" % (html_name(t["name"]), scr.esc(t["project"])), self.link(t), silent=True)
        elif kind == "agent.needs_you":
            self.post_question(t)
        else:
            until = str(ev.get("until") or "")[:40]
            t["status"], t["status_at"] = "limit", self.clock()
            self.retitle(t, urgent=True)
            text = "🚫 <b>%s</b> hit its usage limit%s." % (html_name(t["name"]), (" until <b>%s</b>" % scr.esc(until)) if until else "")
            m = self.post(t, text)
            self.ring("🚫 <b>%s</b> · %s hit its usage limit%s." % (html_name(t["name"]), scr.esc(t["project"]),
                                                                   (" until " + scr.esc(until)) if until else ""),
                      self.link(t, m["message_id"] if m else None))

    def secrets_extra(self) -> Tuple[str, ...]:
        return (self.bot.token,)

    def post_reply(self, t: Dict[str, Any], dedupe: bool, header: str, silent: bool = True) -> bool:
        """Posts the agent's latest reply in its topic; with dedupe only what
        was not posted yet. False when there was nothing to post."""
        try:
            text = self.imux.read(t["pane"], 200)
        except Error as e:
            self.post(t, "⚠️ Cannot read its screen: %s" % scr.esc(redact(str(e))), silent=True)
            return False
        lines = scr.last_reply(text)
        new = scr.new_part(lines, t.get("posted") or []) if dedupe else lines
        t["posted"] = scr.line_hashes(lines)[-60:]
        if not new:
            if not dedupe:
                self.post(t, "(no reply on its screen)", silent=True)
            self.log.info("%s: nothing new to post", t["pane"])
            return False
        clean = redact("\n".join(new), self.secrets_extra()).split("\n")
        parts = scr.render(clean)
        msgs, trimmed = scr.pack(header, parts, self.cfg.get("max_messages", 3))
        for i, m in enumerate(msgs):
            self.post(t, m, silent=silent or i > 0)
        if trimmed:
            data = "\n".join(clean).encode("utf-8")
            try:
                self.bot.send_document(self.chat, "reply-%s-%s.txt" % (t["name"], time.strftime("%H%M%S", time.localtime(self.clock()))),
                                       data, caption="The whole reply (%d lines)" % len(clean), thread=t["thread"])
            except ApiError as e:
                self.log.info("cannot send the whole reply: %s", e.description)
                self.post(t, "<i>… trimmed: /screen shows the screen.</i>", silent=True)
        self.log.info("%s: posted a reply (%d lines, %d messages%s)", t["pane"], len(clean), len(msgs), ", trimmed" if trimmed else "")
        return True

    # ---- questions ---------------------------------------------------------

    def question_on_screen(self, t: Dict[str, Any]) -> Tuple[Optional[scr.Question], str]:
        text = self.imux.read(t["pane"], 80)
        return scr.find_question(text), text

    def post_question(self, t: Dict[str, Any]) -> None:
        try:
            q, text = self.question_on_screen(t)
        except Error as e:
            q, text = None, ""
            self.log.info("%s: cannot read its screen: %s", t["pane"], e)
        old = self.state["questions"].get(t.get("question") or "")
        if q and old and not old.get("done") and old.get("digest") == q.digest:
            return  # the same question again
        t["status"], t["status_at"] = "needs", self.clock()
        self.retitle(t, urgent=True)
        if old and not old.get("done"):
            self.expire_question(t, "a newer question came")
        name = html_name(t["name"])
        keys = self.imux.can_press_keys()
        if q:
            excerpt = q.above[-15:]
        else:
            excerpt = scr.strip_bottom(scr.clean_lines(text))[-20:] if text else []
        body = redact("\n".join(scr.squeeze(excerpt)), self.secrets_extra())
        html = "🙋 <b>%s needs you</b>" % name
        if body.strip():
            html += "\n<pre>%s</pre>" % scr.esc(body[-2500:])
        markup = None
        qid = secrets.token_hex(4)
        if q:
            html += "\n" + "\n".join("%s %d. %s" % ("▸" if o.selected else "  ", o.n, scr.esc(redact(o.label)[:100])) for o in q.options)
            if keys:
                rows = [[{"text": ("%d. %s" % (o.n, redact(o.label)))[:60], "callback_data": "a:%s:%d" % (qid, o.n)}] for o in q.options]
                rows.append([{"text": "⎋ Esc", "callback_data": "a:%s:esc" % qid},
                             {"text": "🖥 Screen", "callback_data": "s:%d" % t["thread"]}])
                markup = {"inline_keyboard": rows}
            else:
                html += "\n<i>Answer it in i-mux: this i-mux has no way yet for a plugin to press a key.</i>"
        else:
            html += "\n<i>Reply here to answer it.</i>"
        m = self.post(t, html, markup=markup)
        if q and m:
            self.state["questions"][qid] = {"topic": self.key_of(t), "pane": t["pane"], "digest": q.digest,
                                            "options": [[o.n, o.label, o.key] for o in q.options],
                                            "message_id": m["message_id"], "at": self.clock(), "done": False}
            self.qhtml[qid] = html
            t["question"] = qid
        self.ring("🙋 <b>%s</b> · %s needs you" % (name, scr.esc(t["project"])), self.link(t, m["message_id"] if m else None))

    def key_of(self, t: Dict[str, Any]) -> str:
        for k, v in self.topics.items():
            if v is t:
                return k
        return ""

    def expire_question(self, t: Dict[str, Any], why: str) -> None:
        qid = t.get("question")
        t["question"] = None
        q = self.state["questions"].get(qid or "")
        if not q or q.get("done"):
            return
        q["done"] = True
        self.close_question(qid, q, "⌛ <i>No longer waiting: %s.</i>" % scr.esc(why))

    def close_question(self, qid: str, q: Dict[str, Any], note: str) -> None:
        """Takes the buttons off a question's message and says why."""
        html = self.qhtml.pop(qid, None)
        try:
            if html:
                self.bot.edit(self.chat, q["message_id"], html + "\n\n" + note)
                return
            # Its text was not kept (the bridge restarted since): the buttons
            # go, and the note is a reply to it.
            self.bot.call("editMessageReplyMarkup", {"chat_id": self.chat, "message_id": q["message_id"],
                                                     "reply_markup": {"inline_keyboard": []}})
        except ApiError as e:
            self.log.info("cannot edit a question: %s", e.description)
        t = self.topics.get(q.get("topic") or "")
        if t is not None and not html:
            self.post(t, note, silent=True, reply_to=q["message_id"])

    def answer(self, t: Dict[str, Any], choice: str, who: str) -> Tuple[bool, str]:
        """Answers t's waiting question with choice (a digit, "esc",
        "enter", "y", "n"), when it is still the one on its screen. Returns
        whether it was sent and what to say."""
        qid = t.get("question")
        q = self.state["questions"].get(qid or "")
        if not q or q.get("done"):
            return False, "No question is waiting."
        if not self.imux.can_press_keys():
            return False, "This i-mux cannot press keys for a plugin yet: answer it in i-mux."
        try:
            now_q, _ = self.question_on_screen(t)
        except Error as e:
            return False, "Cannot read its screen: %s" % e
        if not now_q or now_q.digest != q["digest"]:
            self.expire_question(t, "its screen changed")
            return False, "The agent is no longer waiting for this answer."
        opts = [(int(n), str(label), str(key)) for n, label, key in q["options"]]
        key, label = "", ""
        c = choice.strip().lower()
        if c.isdigit():
            for n, lab, k in opts:
                if str(n) == c:
                    key, label = k, "%d. %s" % (n, lab)
        elif c in ("y", "yes"):
            for n, lab, k in opts:
                if lab.lower().startswith("yes"):
                    key, label = k, "%d. %s" % (n, lab)
                    break
        elif c in ("n", "no"):
            for n, lab, k in opts:
                if lab.lower().startswith("no"):
                    key, label = k, "%d. %s" % (n, lab)
                    break
            if not key:
                key, label = "Escape", "Esc"
        elif c in ("esc", "escape"):
            key, label = "Escape", "Esc"
        elif c == "enter":
            sel = [o for o in now_q.options if o.selected]
            key, label = "Enter", ("%d. %s" % (sel[0].n, sel[0].label)) if sel else "Enter"
        if not key:
            return False, "Not one of its choices."
        try:
            self.imux.keys(t["pane"], key)
        except Error as e:
            return False, "Not sent: %s" % e
        q["done"] = True
        t["question"] = None
        t["status"] = "busy"
        self.retitle(t, urgent=True)
        when = time.strftime("%H:%M", time.localtime(self.clock()))
        self.close_question(qid, q, "➡️ <b>%s</b> · chosen by %s at %s" % (scr.esc(redact(label)[:200]), html_name(who), when))
        self.log.info("%s: answered a question (%s)", t["pane"], key)
        return True, "Sent: %s" % label[:150]

    # ---- updates -----------------------------------------------------------

    def authorized(self, u: Dict[str, Any]) -> Optional[str]:
        """"group", "private" or "callback" for an update to act on, None to
        drop (with a note in the log)."""
        if "callback_query" in u:
            cq = u["callback_query"]
            frm = cq.get("from") or {}
            chat = ((cq.get("message") or {}).get("chat") or {}).get("id")
            if frm.get("id") == self.op and chat in (self.chat, self.op):
                return "callback"
            self.log.info("ignored a button from user %s", frm.get("id"))
            return None
        m = u.get("message")
        if not isinstance(m, dict):
            return None  # edited messages, channel posts: never acted on
        frm = m.get("from") or {}
        chat = m.get("chat") or {}
        if m.get("sender_chat") or frm.get("is_bot") or frm.get("id") != self.op:
            if chat.get("id") in (self.chat, self.op) or chat.get("type") == "private":
                self.log.info("ignored a message from user %s in chat %s", frm.get("id"), chat.get("id"))
            return None
        if chat.get("id") == self.chat:
            return "group"
        if chat.get("type") == "private" and chat.get("id") == self.op:
            return "private"
        self.log.info("ignored a message from the operator in chat %s", chat.get("id"))
        return None

    def on_update(self, u: Dict[str, Any]) -> None:
        if "my_chat_member" in u:
            self.on_member(u["my_chat_member"])
            return
        kind = self.authorized(u)
        if kind is None:
            return
        if kind == "callback":
            self.on_callback(u["callback_query"])
            return
        m = u["message"]
        if m.get("migrate_to_chat_id") and kind == "group":
            self.follow(m["migrate_to_chat_id"])
            return
        if self.clock() + self.bot.skew - float(m.get("date") or 0) > STALE_MESSAGE:
            if m.get("text") or m.get("photo") or m.get("document"):
                self.reply(m, "⏱ Not delivered: written at %s, while the bridge was not running. Send it again if it still holds."
                           % time.strftime("%H:%M", time.localtime(float(m.get("date") or 0))))
            return
        if kind == "private":
            self.on_private(m)
            return
        if m.get("is_topic_message") and m.get("message_thread_id"):
            t = self.topic_of_thread(int(m["message_thread_id"]))
            if t is None:
                return  # a topic of your own: not the bridge's
            if t.get("gone"):
                if (m.get("text") or "").strip() or m.get("photo") or m.get("document"):
                    self.reply(m, "This topic has no agent any more.")
                return
            self.on_topic_message(m, t)
        else:
            self.on_general(m)

    def on_member(self, cm: Dict[str, Any]) -> None:
        chat = (cm.get("chat") or {}).get("id")
        status = (cm.get("new_chat_member") or {}).get("status")
        if chat == self.chat:
            if status in ("left", "kicked"):
                self.log.warning("the bot was removed from the group")
                self.state["chat_ok"] = False
                self.ring("⚠️ I was removed from the group. Add me back as an admin with <b>Manage topics</b>, "
                          "or run <b>Set up</b> in i-mux to bind another group.")
            elif status in ("administrator", "member") and not self.state["chat_ok"]:
                self.state["chat_ok"] = True
                self.rung_chat_down = False
                self.log.info("the bot is back in the group")
            return
        if status in ("member", "administrator") and (cm.get("chat") or {}).get("type") != "private":
            # Someone added the bot to another chat: it serves one group only.
            self.log.info("the bot was added to chat %s by user %s: leaving it", chat, (cm.get("from") or {}).get("id"))
            try:
                self.bot.call("leaveChat", {"chat_id": chat}, retry=False)
            except ApiError:
                pass

    def command(self, text: str) -> Tuple[str, str]:
        """("cmd", "args") of a command for this bot, ("", "") otherwise."""
        m = re.match(r"^/([A-Za-z0-9_]{1,32})(?:@([A-Za-z0-9_]{3,64}))?(?:\s+(.*))?$", text.strip(), re.S)
        if not m:
            return "", ""
        if m.group(2) and m.group(2).lower() != self.username.lower():
            return "", ""
        return m.group(1).lower(), (m.group(3) or "").strip()

    def help_text(self, where: str) -> str:
        if where == "topic":
            cmds = TOPIC_COMMANDS
            intro = ("Write here to type to this agent (it gets <code>[from user] …</code>). A photo or a file is "
                     "saved on the computer and its path sent to the agent. 1-9, y, n, esc and enter answer a waiting question.")
        elif where == "general":
            cmds, intro = GENERAL_COMMANDS, "Each agent has its own topic here: write in it to type to the agent."
        else:
            cmds, intro = PRIVATE_COMMANDS, "I ring you here when an agent needs you. The agents' topics are in the group."
        return intro + "\n\n" + "\n".join("/%s · %s" % (c, scr.esc(d)) for c, d in cmds)

    def on_private(self, m: Dict[str, Any]) -> None:
        cmd, _ = self.command(m.get("text") or "")
        if cmd == "status":
            self.ensure_sync()
            self.reply(m, self.status_text())
        elif cmd in ("help", "start"):
            self.reply(m, self.help_text("private"))
        elif m.get("text") or m.get("photo") or m.get("document"):
            self.reply(m, "Write in an agent's topic in the group to reach it. /status lists them.")

    def on_general(self, m: Dict[str, Any]) -> None:
        text = m.get("text") or ""
        cmd, args = self.command(text)
        if cmd == "status":
            self.ensure_sync()
            self.reply(m, self.status_text())
        elif cmd == "help":
            self.reply(m, self.help_text("general"))
        elif cmd == "new":
            self.cmd_new(m, args)
        elif cmd == "bind":
            self.reply(m, "This group is already bound.")
        elif text and not cmd:
            self.reply(m, "Write in an agent's topic to reach it. /status lists them, /help says more.")

    def cmd_new(self, m: Dict[str, Any], args: str) -> None:
        words = args.split()
        if not words or not AGENT_RE.match(words[0]) or words[0] == "shell":
            self.reply(m, "Usage: <code>/new &lt;agent&gt; [project]</code>, e.g. <code>/new claude api</code>.")
            return
        agent = words[0]
        self.ensure_sync(0)
        projects: Dict[str, str] = {}
        for t in self.topics.values():
            if not t.get("gone"):
                projects.setdefault(t["project"].lower(), t["pane"])
        if not projects:
            self.reply(m, "No project is open in i-mux: open one there first.")
            return
        if len(words) > 1:
            pane = projects.get(words[1].lower())
            if not pane:
                self.reply(m, "No open project is called %s. Open: %s" % (scr.esc(words[1]), scr.esc(", ".join(sorted(projects)))))
                return
        elif len(projects) == 1:
            pane = next(iter(projects.values()))
        else:
            self.reply(m, "Which project? %s" % scr.esc(", ".join(sorted(projects))))
            return
        try:
            self.imux.tab(agent, pane)
        except Error as e:
            self.reply(m, "⚠️ %s" % scr.esc(redact(str(e))))
            return
        self.reply(m, "🆕 Starting %s in a new tab: its topic comes in a few seconds." % scr.esc(agent))
        self.log.info("started %s beside %s", agent, pane)

    def on_topic_message(self, m: Dict[str, Any], t: Dict[str, Any]) -> None:
        text = m.get("text") or ""
        cmd, _ = self.command(text) if text.startswith("/") else ("", "")
        if cmd == "screen":
            self.cmd_screen(t, m)
            return
        if cmd == "last":
            self.post_reply(t, dedupe=False, header="↩️ <b>%s</b>, latest reply" % html_name(t["name"]))
            return
        if cmd == "wait":
            self.ensure_sync(0)
            if t["status"] == "idle":
                self.reply(m, "💤 It is idle already.")
            else:
                t["wait"] = True
                self.reply(m, "👍 I'll say when it is idle.")
            return
        if cmd in ("esc", "enter"):
            ok, said = self.answer(t, cmd, self.who(m)) if t.get("question") else self.press(t, cmd)
            self.reply(m, scr.esc(said))
            return
        if cmd == "help":
            self.reply(m, self.help_text("topic"))
            return
        if text.startswith("/") and cmd:
            self.reply(m, "Unknown command. /help lists them.")
            return
        short = text.strip().lower()
        if t.get("question") and re.match(r"^(?:[1-9]|y|yes|n|no|esc|enter)$", short):
            ok, said = self.answer(t, short, self.who(m))
            self.reply(m, scr.esc(said))
            return
        if text.strip():
            self.type_to(t, m, text)
            return
        for k in ("photo", "document", "audio", "video", "voice", "animation"):
            if m.get(k):
                self.on_file(m, t, k)
                return

    def who(self, m: Dict[str, Any]) -> str:
        frm = m.get("from") or {}
        return str(frm.get("first_name") or frm.get("username") or "you")

    def press(self, t: Dict[str, Any], cmd: str) -> Tuple[bool, str]:
        if not self.imux.can_press_keys():
            return False, "This i-mux cannot press keys for a plugin yet."
        try:
            self.imux.keys(t["pane"], "Escape" if cmd == "esc" else "Enter")
        except Error as e:
            return False, "Not sent: %s" % e
        return True, "Pressed %s." % ("Esc" if cmd == "esc" else "Enter")

    def menu_up(self, t: Dict[str, Any], m: Dict[str, Any]) -> bool:
        """Whether a numbered question ends the agent's screen: text typed
        then would land in the menu, and the Enter after it would pick its
        highlighted choice. Said to the operator when it does."""
        try:
            text = self.imux.read(t["pane"], 80)
        except Error:
            return False
        if not scr.menu_like(text):
            return False
        self.reply(m, "✋ Not typed: the agent is waiting on a choice. Pick one with the buttons, or send its number, "
                      "y, n or esc.")
        return True

    def type_to(self, t: Dict[str, Any], m: Dict[str, Any], text: str) -> None:
        if self.menu_up(t, m):
            return
        try:
            self.imux.send(t["pane"], text)
        except Error as e:
            self.reply(m, "⚠️ Not typed: %s" % scr.esc(redact(str(e))))
            return
        t["status"] = "busy"
        self.log.info("%s: typed a message (%d characters)", t["pane"], len(text))
        try:
            self.bot.call("setMessageReaction", {"chat_id": self.chat, "message_id": m["message_id"],
                                                 "reaction": [{"type": "emoji", "emoji": "👍"}]}, retry=False)
        except ApiError:
            pass

    def cmd_screen(self, t: Dict[str, Any], m: Optional[Dict[str, Any]] = None) -> None:
        try:
            text = self.imux.read(t["pane"], self.cfg.get("screen_lines", 60))
        except Error as e:
            self.post(t, "⚠️ Cannot read its screen: %s" % scr.esc(redact(str(e))), silent=True)
            return
        lines = redact("\n".join(scr.screen_tail(text, self.cfg.get("screen_lines", 60))), self.secrets_extra()).split("\n")
        parts = scr.render(lines, style="pre")
        msgs, _ = scr.pack("🖥 <b>%s</b>, its screen" % html_name(t["name"]), parts, 2)
        for i, msg in enumerate(msgs):
            self.post(t, msg, silent=True)

    def on_file(self, m: Dict[str, Any], t: Dict[str, Any], kind: str) -> None:
        obj = m[kind][-1] if kind == "photo" else m[kind]
        cap = self.cfg.get("max_file_mb", 20) * 1024 * 1024
        if int(obj.get("file_size") or 0) > cap:
            self.reply(m, "⚠️ Too large: files up to %d MB are taken." % (cap // (1024 * 1024)))
            return
        day = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
        if kind == "photo":
            name = "photo-%s-%s.jpg" % (time.strftime("%H%M%S", time.localtime(self.clock())),
                                        re.sub(r"[^A-Za-z0-9]", "", str(obj.get("file_unique_id") or ""))[:10])
        else:
            name = obj.get("file_name") or "%s-%s" % (kind, time.strftime("%H%M%S", time.localtime(self.clock())))
        name = sanitize_filename(name)
        if self.menu_up(t, m):
            return
        try:
            info = self.bot.call("getFile", {"file_id": str(obj.get("file_id") or "")})
            if int(info.get("file_size") or 0) > cap:
                raise ApiError(0, "the file is larger than %d MB" % (cap // (1024 * 1024)))
            fd, dest = create_unique(path("inbox", day), name)
            try:
                with os.fdopen(fd, "wb") as out:
                    size = self.bot.download(str(info.get("file_path") or ""), out, cap)
            except BaseException:
                try:
                    os.unlink(dest)
                except OSError:
                    pass
                raise
        except (ApiError, Error, OSError) as e:
            self.reply(m, "⚠️ Not saved: %s" % scr.esc(str(e)[:200]))
            return
        caption = (m.get("caption") or "").strip()
        msg = (caption + "\n\n" if caption else "") + "(A file from Telegram is saved at: %s )" % dest
        try:
            self.imux.send(t["pane"], msg)
        except Error as e:
            self.reply(m, "⚠️ Saved as <code>%s</code>, but not typed: %s" % (scr.esc(dest), scr.esc(redact(str(e)))))
            return
        self.log.info("%s: saved a %s (%d bytes) and sent its path", t["pane"], kind, size)
        self.reply(m, "📎 Saved as <code>%s</code>; its path was sent to %s." % (scr.esc(os.path.basename(dest)), html_name(t["name"])))

    def on_callback(self, cq: Dict[str, Any]) -> None:
        data = str(cq.get("data") or "")
        cid = str(cq.get("id") or "")
        if data.startswith("s:"):
            t = self.topic_of_thread(int(data[2:])) if data[2:].isdigit() else None
            if t is None or t.get("gone"):
                self.bot.answer_callback(cid, "This agent is gone.")
                return
            self.bot.answer_callback(cid)
            self.cmd_screen(t)
            return
        m = re.match(r"^a:([0-9a-f]{8}):([1-9]|esc)$", data)
        if not m:
            self.bot.answer_callback(cid)
            return
        qid, choice = m.group(1), m.group(2)
        q = self.state["questions"].get(qid)
        t = self.topics.get(q["topic"]) if q else None
        if not q or q.get("done") or t is None or t.get("gone") or t.get("question") != qid:
            self.bot.answer_callback(cid, "This question is no longer waiting.", alert=True)
            if q and not q.get("done"):
                q["done"] = True
                self.close_question(qid, q, "⌛ <i>No longer waiting.</i>")
            elif q is None:
                msg = cq.get("message") or {}
                if msg.get("message_id"):
                    try:
                        self.bot.call("editMessageReplyMarkup", {"chat_id": self.chat, "message_id": msg["message_id"],
                                                                 "reply_markup": {"inline_keyboard": []}})
                    except ApiError:
                        pass
            return
        ok, said = self.answer(t, choice, str((cq.get("from") or {}).get("first_name") or "you"))
        self.bot.answer_callback(cid, said, alert=not ok)

    # ---- startup -----------------------------------------------------------

    def register_commands(self) -> None:
        def cmds(lst):
            return [{"command": c, "description": d} for c, d in lst]
        for scope, lst in (({"type": "chat", "chat_id": self.chat}, GENERAL_COMMANDS + TOPIC_COMMANDS[:-1]),
                           ({"type": "chat", "chat_id": self.op}, PRIVATE_COMMANDS)):
            try:
                self.bot.call("setMyCommands", {"commands": cmds(lst), "scope": scope}, retry=False)
            except ApiError as e:
                self.log.info("setMyCommands: %s", e.description)

    def check_chat(self) -> None:
        """Whether the bot can still manage the group's topics."""
        try:
            me = self.bot.call("getChatMember", {"chat_id": self.chat, "user_id": self.cfg.get("bot_id")}, retry=False)
        except ApiError as e:
            if e.code != 0:
                self.chat_failed(e)
            return
        if me.get("status") not in ("administrator", "creator") or not me.get("can_manage_topics", me.get("status") == "creator"):
            self.state["chat_ok"] = False
            if not self.rung_chat_down:
                self.rung_chat_down = True
                self.ring("⚠️ I am not an admin with <b>Manage topics</b> in the group. Make me one: I check again every few minutes.")
        else:
            self.state["chat_ok"] = True
            self.rung_chat_down = False


def describe(u: Dict[str, Any]) -> str:
    """One short line about an update for the log: its kind, never its text."""
    for k in ("message", "callback_query", "my_chat_member", "edited_message", "channel_post"):
        if k in u:
            return k
    return ",".join(sorted(k for k in u if k != "update_id"))[:40]


def dumps_event(ev: Dict[str, Any]) -> bytes:
    keep = {k: ev[k] for k in ("kind", "pane", "agent", "project", "session", "at", "until") if k in ev}
    return json.dumps(keep).encode("utf-8")
