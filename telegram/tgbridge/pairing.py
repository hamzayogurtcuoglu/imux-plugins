"""Setup: the bot's token, the operator's pairing, the group's binding.

Pairing: a one-time link t.me/<bot>?start=<code>, good for 10 minutes; the
Telegram account that opens it becomes the bot's only operator. Binding:
the operator sends /bind in a supergroup with Topics where the bot is an
admin that can manage topics. Setup reads the bot's updates itself while
it waits, so the daemon is stopped during setup.
"""

import getpass
import hmac
import os
import re
import secrets
import time
from typing import Any, Callable, Dict, Optional, Tuple

from . import daemon
from .api import ApiError, Bot
from .util import (DEFAULTS, TOKEN_RE, Error, load_config, path, read_json, ready, save_config, write_json)

PAIR_SECONDS = 600
BIND_SECONDS = 900

PRIVACY = """\
What leaves this computer: the agents' screens (their replies, their questions,
/screen), their names and their projects' folder names go to Telegram's servers,
and to your phone. Secrets that look like keys, tokens and passwords are replaced
by [redacted] first, as well as such a filter can. What you write in the agents'
topics is typed into the agents: as if you typed it in i-mux."""

RIGHTS = """\
  1. In Telegram, make a new group (New Group), with any name.
  2. Open the group's settings (Edit) and turn on Topics.
  3. Add @{bot} to the group, then make it an administrator (Edit > Administrators
     > Add Admin) with these rights:
       - Manage Topics   (needed: one topic per agent)
       - Pin Messages    (the pinned list of agents in General)
       - Delete Messages (only to delete the topics of gone agents, if you choose so)
     Every other right can be off. As an admin it sees the group's messages,
     but it only acts on yours.
  4. Send /bind in the group's General topic."""

Say = Callable[[str], None]


def start_code() -> str:
    """A code nobody can guess, as a deep link's start parameter allows it."""
    return secrets.token_urlsafe(18)


def check_pairing(u: Dict[str, Any], code: str, username: str) -> Tuple[str, Dict[str, Any]]:
    """("ok", user) for "/start <code>" in a private chat from a person;
    ("wrong", user) for another code; ("", {}) for anything else."""
    m = u.get("message")
    if not isinstance(m, dict) or m.get("sender_chat"):
        return "", {}
    frm = m.get("from") or {}
    chat = m.get("chat") or {}
    if chat.get("type") != "private" or frm.get("is_bot") or chat.get("id") != frm.get("id"):
        return "", {}
    r = re.match(r"^/start(?:@([A-Za-z0-9_]+))?(?:\s+(\S+))?\s*$", str(m.get("text") or ""))
    if not r:
        return "", {}
    if r.group(1) and r.group(1).lower() != username.lower():
        return "", {}
    if r.group(2) and hmac.compare_digest(r.group(2).encode("utf-8"), code.encode("utf-8")):
        return "ok", frm
    return "wrong", frm


def check_bind(u: Dict[str, Any], operator: int, username: str) -> Tuple[str, Dict[str, Any]]:
    """("ok", chat) for the operator's /bind in a forum supergroup;
    ("not_forum", chat) for theirs elsewhere in a group; ("stranger", user)
    for someone else's /bind; ("", {}) for anything else."""
    m = u.get("message")
    if not isinstance(m, dict):
        return "", {}
    r = re.match(r"^/bind(?:@([A-Za-z0-9_]+))?\s*$", str(m.get("text") or ""))
    if not r or (r.group(1) and r.group(1).lower() != username.lower()):
        return "", {}
    chat = m.get("chat") or {}
    frm = m.get("from") or {}
    if chat.get("type") not in ("group", "supergroup"):
        return "", {}
    if m.get("sender_chat") or frm.get("is_bot") or frm.get("id") != operator:
        return "stranger", frm
    if chat.get("type") != "supergroup" or not chat.get("is_forum"):
        return "not_forum", chat
    return "ok", chat


def skip_old(bot: Bot) -> int:
    """The offset after every update waiting now: an old /start or /bind is
    never taken."""
    ups = bot.get_updates(-1, timeout=0)
    return (max(int(u["update_id"]) for u in ups) + 1) if ups else 0


def wait_pairing(bot: Bot, username: str, code: str, offset: int, deadline: float, say: Say,
                 clock: Callable[[], float] = time.time, poll: int = 25) -> Tuple[Optional[Dict[str, Any]], int]:
    """Waits for the link's /start until deadline; (the operator, offset),
    or (None, offset) when the link expired."""
    while clock() < deadline:
        left = int(deadline - clock())
        try:
            ups = bot.get_updates(offset, timeout=max(0, min(poll, left)), allowed=["message"])
        except ApiError as e:
            if e.code == 409:
                raise Error("another program reads this bot's updates (a bridge on another computer?): stop it first") from None
            if e.code == 0:
                say("  (no connection: trying again)")
                time.sleep(2)
                continue
            raise
        for u in ups:
            offset = max(offset, int(u["update_id"]) + 1)
            res, frm = check_pairing(u, code, username)
            if res == "ok":
                return frm, offset
            if res == "wrong":
                say("  Ignored a /start with another code, from user id %s." % frm.get("id"))
    return None, offset


def bot_rights(bot: Bot, chat: int, bot_id: int) -> Dict[str, Any]:
    try:
        return bot.call("getChatMember", {"chat_id": chat, "user_id": bot_id}) or {}
    except ApiError:
        return {}


def wait_bind(bot: Bot, username: str, bot_id: int, operator: int, offset: int, deadline: float, say: Say,
              clock: Callable[[], float] = time.time, poll: int = 25) -> Tuple[Optional[Dict[str, Any]], int]:
    """Waits for the operator's /bind in a forum supergroup where the bot can
    manage topics; (the chat, offset), or (None, offset) at deadline."""
    while clock() < deadline:
        left = int(deadline - clock())
        try:
            ups = bot.get_updates(offset, timeout=max(0, min(poll, left)), allowed=["message", "my_chat_member"])
        except ApiError as e:
            if e.code == 409:
                raise Error("another program reads this bot's updates: stop it first") from None
            if e.code == 0:
                say("  (no connection: trying again)")
                time.sleep(2)
                continue
            raise
        for u in ups:
            offset = max(offset, int(u["update_id"]) + 1)
            cm = u.get("my_chat_member")
            if cm:
                title = (cm.get("chat") or {}).get("title") or "a chat"
                say("  The bot is now %s in %s." % ((cm.get("new_chat_member") or {}).get("status"), title))
                continue
            res, who = check_bind(u, operator, username)
            if res == "stranger":
                say("  Ignored a /bind from user id %s: only you can bind." % who.get("id"))
            elif res == "not_forum":
                say("  /bind in \"%s\": this group has no Topics yet. Turn on Topics in its settings, then /bind again." % who.get("title", ""))
                notify(bot, who["id"], "Turn on Topics in this group's settings, then send /bind again.")
            elif res == "ok":
                me = bot_rights(bot, who["id"], bot_id)
                status = me.get("status")
                if status not in ("administrator", "creator") or not me.get("can_manage_topics", status == "creator"):
                    say("  /bind in \"%s\": the bot is not an admin with Manage Topics yet. Fix it, then /bind again." % who.get("title", ""))
                    notify(bot, who["id"], "Make me an admin with <b>Manage Topics</b>, then send /bind again.")
                    continue
                if not me.get("can_pin_messages", status == "creator"):
                    say("  Note: without Pin Messages the agents' list is not pinned.")
                return who, offset
    return None, offset


def notify(bot: Bot, chat: int, text: str) -> None:
    try:
        bot.send(chat, text, silent=True)
    except ApiError:
        pass


# ---- the popup ---------------------------------------------------------------

def yes(ask: Callable[[str], str], prompt: str, default: bool) -> bool:
    a = ask("%s [%s]: " % (prompt, "Y/n" if default else "y/N")).strip().lower()
    return default if not a else a[0] in ("y", "e")  # yes, evet


def run(script: str, ask: Callable[[str], str] = input, secret: Callable[[str], str] = getpass.getpass,
        say: Say = print) -> int:
    try:
        cfg: Dict[str, Any] = load_config() or {}
    except Error:
        cfg = {}
    say("Telegram for i-mux: your agents in a Telegram group, one topic each.")
    say("")
    say(PRIVACY)
    say("")
    if daemon.running():
        say("Stopping the bridge while setup runs...")
        daemon.stop()
    step = "all"
    if ready(cfg):
        say("Set up already: bot @%s, operator %s, group \"%s\"." % (cfg.get("bot_username"), cfg.get("operator_name") or cfg.get("operator_id"), cfg.get("chat_title") or cfg.get("chat_id")))
        say("  1  keep it all (and start the bridge)")
        say("  2  bind another group")
        say("  3  pair another Telegram account as the operator")
        say("  4  start over with another bot token")
        say("  5  change the settings")
        choice = ask("Choice [1]: ").strip() or "1"
        step = {"1": "keep", "2": "bind", "3": "pair", "4": "all", "5": "settings"}.get(choice, "keep")
    elif cfg.get("token") and isinstance(cfg.get("operator_id"), int):
        step = "bind"
    elif cfg.get("token"):
        step = "pair"
    if os.environ.get("IMUX_BIN"):
        cfg["imux_bin"] = os.environ["IMUX_BIN"]
    first = step in ("all", "pair") and not ready(cfg)

    if step == "all":
        bot, me = ask_token(secret, say)
        if cfg.get("token") != bot.token:
            for k in ("operator_id", "operator_name", "chat_id", "chat_title"):
                cfg.pop(k, None)
        cfg.update({"token": bot.token, "bot_id": me["id"], "bot_username": me["username"]})
        save_config(cfg)
        step = "pair"
    if step in ("pair", "bind", "keep", "settings"):
        bot = Bot(cfg["token"])
    if step == "pair":
        offset = skip_old(bot)
        while True:
            code = start_code()
            say("")
            say("Open this link on the phone or computer with your Telegram account, and press Start:")
            say("")
            say("    https://t.me/%s?start=%s" % (cfg["bot_username"], code))
            say("")
            say("It works once, for 10 minutes. The account that opens it becomes the bot's only operator.")
            say("Waiting...")
            frm, offset = wait_pairing(bot, cfg["bot_username"], code, offset, time.time() + PAIR_SECONDS, say)
            if frm:
                break
            if not yes(ask, "The link expired. A new one?", True):
                return 1
        name = str(frm.get("first_name") or frm.get("username") or frm["id"])
        if cfg.get("operator_id") != frm["id"]:
            cfg.pop("chat_id", None)
            cfg.pop("chat_title", None)
        cfg.update({"operator_id": int(frm["id"]), "operator_name": name[:60]})
        save_config(cfg)
        notify(bot, frm["id"], "✅ Paired: you are this bot's operator. Now bind a group: setup in i-mux says how.")
        say("Paired with %s (user id %s)." % (name, frm["id"]))
        set_offset(cfg, offset)
        step = "bind" if not isinstance(cfg.get("chat_id"), int) else "done"
    if step == "bind":
        offset = skip_old(bot)
        say("")
        say("Now a group for the agents:")
        say(RIGHTS.format(bot=cfg["bot_username"]))
        say("Waiting for your /bind...")
        while True:
            chat, offset = wait_bind(bot, cfg["bot_username"], cfg["bot_id"], cfg["operator_id"], offset,
                                     time.time() + BIND_SECONDS, say)
            if chat:
                break
            if not yes(ask, "No /bind came. Keep waiting?", True):
                return 1
        cfg.update({"chat_id": int(chat["id"]), "chat_title": str(chat.get("title") or "")[:100]})
        save_config(cfg)
        set_offset(cfg, offset)
        notify(bot, chat["id"], "✅ Bound to i-mux. Each agent gets its own topic here; /help says more.")
        say("Bound to \"%s\"." % cfg["chat_title"])
    if step == "settings" or first:
        ask_settings(cfg, ask, say)
    save_config(cfg)
    say("")
    if yes(ask, "Start the bridge now?", True):
        daemon.ensure_running(script)
        say("The bridge runs." if daemon.wait_running() else "The bridge did not start: see daemon.log in the plugin's data folder.")
    else:
        say("Start it with Plugins... > Telegram > Start the bridge, or it starts with the next agent event.")
    ask("\nPress Enter to close.")
    return 0


def ask_token(secret: Callable[[str], str], say: Say) -> Tuple[Bot, Dict[str, Any]]:
    say("1. In Telegram, talk to @BotFather: /newbot, a name, a username ending in \"bot\".")
    say("   It gives a token like 123456789:AA...: paste it here (it is not shown).")
    while True:
        token = secret("Bot token: ").strip()
        if not TOKEN_RE.match(token):
            say("  That is not a bot token (digits, a colon, then letters).")
            continue
        bot = Bot(token)
        try:
            me = bot.get_me()
        except ApiError as e:
            say("  Telegram refused it: %s" % ("not a valid token" if e.code in (401, 404) else e.description))
            continue
        say("  The bot is @%s." % me.get("username"))
        try:
            hook = bot.call("getWebhookInfo") or {}
        except ApiError:
            hook = {}
        if hook.get("url"):
            say("  This bot sends its updates to a webhook; the bridge needs to read them itself.")
            say("  Its webhook is taken off (another program using this bot would stop getting updates).")
            bot.call("deleteWebhook", {"drop_pending_updates": False})
        return bot, me


def ask_settings(cfg: Dict[str, Any], ask: Callable[[str], str], say: Say) -> None:
    say("")
    gone = ask("When an agent is gone, its topic is [c]losed (kept, read-only) or [d]eleted? [%s]: "
               % cfg.get("on_gone", DEFAULTS["on_gone"])[0]).strip().lower()
    if gone:
        cfg["on_gone"] = "delete" if gone[0] == "d" else "close"
    cfg["post_done"] = yes(ask, "Post an agent's reply in its topic when it finishes?", cfg.get("post_done", True))
    cfg["ring"] = yes(ask, "Ring you in private when an agent needs you or hits its limit?", cfg.get("ring", True))
    cfg["dashboard"] = yes(ask, "Keep a pinned list of the agents in General?", cfg.get("dashboard", True))


def set_offset(cfg: Dict[str, Any], offset: int) -> None:
    """Tells the daemon where setup's reading stopped: it never takes the
    /start or the /bind as a message for an agent."""
    try:
        st = read_json(path("state.json")) or {}
    except Error:
        st = {}
    if st.get("chat_id") != cfg.get("chat_id"):
        st = {"chat_id": cfg.get("chat_id")}
    st["offset"] = offset
    write_json(path("state.json"), st)
