"""Tests of the bridge: topics, events, questions and buttons, the
operator's messages and files, commands, who is listened to."""

import os
import stat
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import CHAT, CLAUDE_ASK, CLAUDE_DONE, OPERATOR, STRANGER, TOKEN, Base, pane  # noqa: E402
from tgbridge import bridge, util  # noqa: E402


class TopicTest(Base):
    def test_topic_per_agent(self):
        self.script["panes"].append(pane("%5", agent="codex", project="web", state="busy"))
        self.write_imux()
        self.assertTrue(self.b.sync())
        made = self.tg.calls_of("createForumTopic")
        self.assertEqual(sorted(c["name"] for c in made), ["⏳ codex · web", "💤 claude · api"])
        self.assertTrue(all(c["chat_id"] == CHAT for c in made))
        t = self.topic("%3")
        self.assertEqual((t["agent"], t["project"], t["session"]), ("claude", "api", "api-1"))
        self.assertIn("api-1|%3|claude", self.b.topics)
        # The intro in each topic, and the pinned dashboard in General.
        intro = [p for p in self.tg.calls_of("sendMessage") if p.get("message_thread_id") == t["thread"]]
        self.assertIn("Write here to type to it", intro[0]["text"])
        self.assertEqual(len(self.tg.calls_of("pinChatMessage")), 1)
        # Kept across a restart of the bridge.
        self.b.save()
        again = bridge.Bridge(util.load_config(), self.bot, self.b.imux, clock=self.clock)
        self.assertEqual(again.live_topic("%3")["thread"], t["thread"])
        again.sync()
        self.assertEqual(len(self.tg.calls_of("createForumTopic")), 2)

    def test_status_rename_throttled(self):
        self.b.sync()
        t = self.topic()
        self.script["panes"][0]["state"] = "busy"
        self.write_imux()
        self.b.sync()
        self.assertEqual(self.tg.calls_of("editForumTopic"), [])  # renamed a moment ago
        self.clock.advance(bridge.RENAME_EVERY + 1)
        self.b.sync()
        edits = self.tg.calls_of("editForumTopic")
        self.assertEqual([(e["message_thread_id"], e["name"]) for e in edits], [(t["thread"], "⏳ claude · api")])
        self.clock.advance(bridge.RENAME_EVERY + 1)
        self.b.sync()
        self.assertEqual(len(self.tg.calls_of("editForumTopic")), 1)  # no change, no edit

    def test_flapping_not_renamed(self):
        self.b.sync()
        for state in ("busy", "idle") * 3:  # busy and idle in turn, 10 s each
            self.clock.advance(10)
            self.script["panes"][0]["state"] = state
            self.write_imux()
            self.b.sync()
        self.assertEqual(self.tg.calls_of("editForumTopic"), [])
        self.clock.advance(bridge.SETTLE + 1)
        self.b.sync()
        self.assertEqual(self.tg.calls_of("editForumTopic"), [])  # it ended idle, as named

    def test_alerts_only_titles(self):
        self.b.cfg["title_states"] = "alerts"
        self.script["panes"][0]["state"] = "busy"
        self.write_imux()
        self.b.sync()
        self.assertEqual(self.tg.calls_of("createForumTopic")[0]["name"], "🤖 claude · api")
        self.script["panes"][0]["state"] = "idle"
        self.write_imux()
        self.clock.advance(120)
        self.b.sync()
        self.clock.advance(120)
        self.b.sync()
        self.assertEqual(self.tg.calls_of("editForumTopic"), [])
        self.b.on_event({"kind": "limit.hit", "pane": "%3"})
        self.assertEqual(self.tg.calls_of("editForumTopic")[-1]["name"], "🚫 claude · api")

    def test_gone_closed_and_reuse(self):
        self.b.sync()
        old = self.topic()
        # %3 is given to another agent: the old topic closes, a new one opens.
        self.script["panes"] = [pane("%3", agent="gemini")]
        self.write_imux()
        self.b.sync()
        self.assertTrue(self.b.topics["api-1|%3|claude"]["gone"])
        self.assertEqual(self.tg.calls_of("closeForumTopic")[0]["message_thread_id"], old["thread"])
        new = self.topic("%3")
        self.assertEqual(new["agent"], "gemini")
        self.assertNotEqual(new["thread"], old["thread"])
        # claude comes back in another pane of the same session: its old topic again.
        self.script["panes"].append(pane("%8"))
        self.write_imux()
        self.b.sync()
        back = self.topic("%8")
        self.assertEqual(back["thread"], old["thread"])
        self.assertEqual(self.tg.calls_of("reopenForumTopic")[0]["message_thread_id"], old["thread"])
        self.assertIn("api-1|%8|claude", self.b.topics)
        self.assertNotIn("api-1|%3|claude", self.b.topics)

    def test_same_pane_back_reopens(self):
        self.b.sync()
        thread = self.topic()["thread"]
        self.script["panes"] = []
        self.write_imux()
        self.b.sync()
        self.script["panes"] = [pane("%3")]  # the same agent, pane and session again
        self.write_imux()
        self.b.sync()
        self.assertEqual(self.topic()["thread"], thread)
        self.assertEqual(len(self.tg.calls_of("createForumTopic")), 1)
        self.assertEqual(self.tg.calls_of("reopenForumTopic")[0]["message_thread_id"], thread)

    def test_delete_when_gone(self):
        self.b.cfg["on_gone"] = "delete"
        self.b.sync()
        thread = self.topic()["thread"]
        self.script["panes"] = []
        self.write_imux()
        self.b.sync()
        self.assertEqual(self.tg.calls_of("deleteForumTopic")[0]["message_thread_id"], thread)
        self.assertEqual(self.b.topics, {})

    def test_imux_down_closes_nothing(self):
        self.b.sync()
        self.script["fail"] = {"panes": "the engine is not running"}
        self.write_imux()
        self.assertFalse(self.b.sync())
        self.assertFalse(self.topic()["gone"])
        self.assertIn("not answering", self.b.status_text())

    def test_deleted_topic_made_again(self):
        self.b.sync()
        t = self.topic()
        self.tg.fail("sendMessage", 400, "Bad Request: message thread not found")
        self.b.post(t, "hello")
        self.assertNotEqual(t["thread"], None)
        self.assertEqual(len(self.tg.calls_of("createForumTopic")), 2)
        self.assertEqual(self.tg.calls_of("sendMessage")[-1]["message_thread_id"], t["thread"])

    def test_bot_removed(self):
        self.b.sync()
        self.tg.fail("sendMessage", 403, "Forbidden: bot was kicked from the supergroup chat")
        self.b.post(self.topic(), "hello")
        self.assertFalse(self.b.state["chat_ok"])
        ring = self.tg.sent_texts(OPERATOR)
        self.assertEqual(len(ring), 1)
        self.assertIn("cannot write in the group", ring[0])
        n = len(self.tg.calls_of("sendMessage"))
        self.b.post(self.topic(), "again")  # nothing more is tried while the group refuses
        self.assertEqual(len(self.tg.calls_of("sendMessage")), n)


class EventTest(Base):
    def test_done_posts_reply_once(self):
        self.b.sync()
        t = self.topic()
        self.b.on_event({"kind": "agent.done", "pane": "%3", "agent": "claude", "project": "/home/me/code/api"})
        posts = [p for p in self.tg.calls_of("sendMessage") if "finished" in p["text"]]
        self.assertEqual(len(posts), 1)
        text = posts[0]["text"]
        self.assertEqual(posts[0]["message_thread_id"], t["thread"])
        self.assertEqual(posts[0]["parse_mode"], "HTML")
        self.assertIn("Fixed: the loop now stops", text)
        self.assertIn("<pre>", text)
        self.assertNotIn("for shortcuts", text)
        # The same screen again: nothing new to post.
        self.b.on_event({"kind": "agent.done", "pane": "%3"})
        self.assertEqual(len([p for p in self.tg.calls_of("sendMessage") if "finished" in p["text"]]), 1)
        # More output after it: only the new part.
        self.script["screens"]["%3"] = CLAUDE_DONE.replace("╭───────────────────────────────────────────╮\n│ >",
                                                           "⏺ Also updated the changelog.\n\n╭───────────────────────────────────────────╮\n│ >", 1)
        self.script["screens"]["%3"] = self.script["screens"]["%3"].replace(
            "      def parse(s):\n          return s.split()\n\n", "      def parse(s):\n          return s.split()\n\n⏺ Also updated the changelog.\n\n", 1)
        self.write_imux()
        self.b.on_event({"kind": "agent.done", "pane": "%3"})
        posts = [p for p in self.tg.calls_of("sendMessage") if "finished" in p["text"]]
        self.assertEqual(len(posts), 2)
        self.assertIn("Also updated the changelog", posts[1]["text"])
        self.assertNotIn("Fixed: the loop", posts[1]["text"])

    def test_done_redacts(self):
        self.script["screens"]["%3"] = "> show the env\n\n⏺ OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwx\n  bot " + TOKEN + "\n"
        self.write_imux()
        self.b.on_event({"kind": "agent.done", "pane": "%3"})
        text = [p for p in self.tg.calls_of("sendMessage") if "finished" in p["text"]][0]["text"]
        self.assertNotIn("sk-proj-abcdefghijklmnopqrstuvwx", text)
        self.assertNotIn(TOKEN, text)
        self.assertIn("[redacted]", text)

    def test_long_reply_trimmed_with_file(self):
        self.b.cfg["max_messages"] = 2
        body = "\n".join("⏺ line %d %s" % (i, "word " * 15) for i in range(300))
        self.script["screens"]["%3"] = "> go\n\n" + body + "\n"
        self.write_imux()
        self.b.on_event({"kind": "agent.done", "pane": "%3"})
        t = self.topic()
        posts = [p for p in self.tg.calls_of("sendMessage") if p.get("message_thread_id") == t["thread"] and "Write here" not in p["text"]]
        self.assertEqual(len(posts), 2)
        self.assertTrue(all(len(p["text"]) <= 4096 for p in posts))
        self.assertTrue(posts[1].get("disable_notification"))
        doc = self.tg.calls_of("sendDocument")[0]["_multipart"]
        self.assertIn("line 299", doc)

    def test_limit_rings(self):
        self.b.sync()
        self.b.on_event({"kind": "limit.hit", "pane": "%3", "until": "15:00"})
        t = self.topic()
        self.assertEqual(t["status"], "limit")
        self.assertTrue(any("until <b>15:00</b>" in p["text"] for p in self.tg.calls_of("sendMessage") if p.get("message_thread_id") == t["thread"]))
        ring = self.tg.calls_of("sendMessage")[-1]
        self.assertEqual(ring["chat_id"], OPERATOR)
        self.assertIn("until 15:00", ring["text"])
        self.assertIn("https://t.me/c/1234567890/%d/" % t["thread"], ring["reply_markup"]["inline_keyboard"][0][0]["url"])
        # The status holds while the agent stays idle.
        self.clock.advance(60)
        self.b.sync()
        self.assertEqual(t["status"], "limit")

    def test_bad_events_ignored(self):
        self.b.on_event({"kind": "agent.done", "pane": "; rm -rf /"})
        self.b.on_event({"kind": "other", "pane": "%3"})
        self.assertEqual(self.imux_calls("read"), [])


class QuestionTest(Base):
    def ask(self):
        self.script["screens"]["%3"] = CLAUDE_ASK
        self.write_imux()
        self.b.sync()
        self.b.on_event({"kind": "agent.needs_you", "pane": "%3", "agent": "claude"})
        t = self.topic()
        q = [p for p in self.tg.calls_of("sendMessage") if "needs you" in p["text"] and p.get("message_thread_id")][-1]
        return t, q

    def press(self, data, frm=OPERATOR, chat=CHAT):
        self.b.on_update({"update_id": 9, "callback_query": {"id": "cb1", "data": data, "from": {"id": frm, "first_name": "Op"},
                                                             "message": {"message_id": 1, "chat": {"id": chat}}}})

    def test_buttons_and_answer(self):
        t, q = self.ask()
        self.assertEqual(t["status"], "needs")
        rows = q["reply_markup"]["inline_keyboard"]
        self.assertEqual([r[0]["text"] for r in rows[:3]], ["1. Yes", "2. Yes, and don't ask again for rm commands",
                                                            "3. No, and tell Claude what to do differently"])
        self.assertIn("rm -rf build", q["text"])
        ring = self.tg.calls_of("sendMessage")[-1]
        self.assertEqual(ring["chat_id"], OPERATOR)
        self.assertIn("needs you", ring["text"])
        self.press(rows[1][0]["callback_data"])
        self.assertEqual(self.imux_calls("keys")[-1]["argv"], ["keys", "%3", "2"])
        edit = self.tg.calls_of("editMessageText")[-1]
        self.assertIn("2. Yes, and don't ask again", edit["text"])
        self.assertIn("chosen by Op", edit["text"])
        self.assertNotIn("reply_markup", edit)
        self.assertEqual(self.tg.calls_of("answerCallbackQuery")[-1]["text"][:5], "Sent:")
        # A second press of an answered question is refused.
        self.press(rows[0][0]["callback_data"])
        self.assertEqual(len(self.imux_calls("keys")), 1)
        self.assertTrue(self.tg.calls_of("answerCallbackQuery")[-1]["show_alert"])

    def test_answer_after_restart(self):
        t, q = self.ask()
        self.b.qhtml.clear()  # the bridge restarted: the question's text is not kept
        self.press(q["reply_markup"]["inline_keyboard"][0][0]["callback_data"])
        self.assertEqual(self.imux_calls("keys")[-1]["argv"], ["keys", "%3", "1"])
        self.assertEqual(self.tg.calls_of("editMessageReplyMarkup")[-1]["reply_markup"], {"inline_keyboard": []})
        note = self.tg.calls_of("sendMessage")[-1]
        self.assertIn("1. Yes</b> · chosen by Op", note["text"])
        self.assertEqual(note["reply_parameters"]["message_id"], self.b.state["questions"][q["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":")[1]]["message_id"])

    def test_stale_screen_refused(self):
        t, q = self.ask()
        self.script["screens"]["%3"] = CLAUDE_DONE  # answered in i-mux meanwhile
        self.write_imux()
        self.press(q["reply_markup"]["inline_keyboard"][0][0]["callback_data"])
        self.assertEqual(self.imux_calls("keys"), [])
        self.assertIn("no longer waiting", self.tg.calls_of("answerCallbackQuery")[-1]["text"])
        self.assertIn("No longer waiting", self.tg.calls_of("editMessageText")[-1]["text"])

    def test_newer_question_supersedes(self):
        t, q = self.ask()
        old = q["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.script["screens"]["%3"] = CLAUDE_ASK.replace("rm -rf build", "rm -rf dist")
        self.write_imux()
        self.b.on_event({"kind": "agent.needs_you", "pane": "%3"})
        self.press(old)
        self.assertEqual(self.imux_calls("keys"), [])
        # The same question twice is posted once.
        n = len(self.tg.calls_of("sendMessage"))
        self.b.on_event({"kind": "agent.needs_you", "pane": "%3"})
        self.assertEqual(len(self.tg.calls_of("sendMessage")), n)

    def test_stranger_button_ignored(self):
        t, q = self.ask()
        data = q["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.press(data, frm=STRANGER)
        self.press(data, chat=-100999)
        self.assertEqual(self.imux_calls("keys"), [])
        self.assertEqual(self.tg.calls_of("answerCallbackQuery"), [])

    def test_short_reply_answers(self):
        t, q = self.ask()
        self.b.on_update(self.msg("n", thread=t["thread"]))
        self.assertEqual(self.imux_calls("keys")[-1]["argv"], ["keys", "%3", "3"])
        self.assertEqual(self.imux_calls("send"), [])

    def test_text_refused_on_buttons(self):
        self.b.sync()
        self.script["screens"]["%3"] = "Permission required\n$ rm -rf build\n\n Allow once   Allow always   Reject \n"
        self.write_imux()
        self.b.on_update(self.msg("go ahead", thread=self.topic()["thread"]))
        self.assertEqual(self.imux_calls("send"), [])

    def test_text_refused_while_menu_up(self):
        t, q = self.ask()
        self.b.on_update(self.msg("please use a temp dir instead", thread=t["thread"]))
        self.assertEqual(self.imux_calls("send"), [])
        self.assertIn("waiting on a choice", self.tg.sent_texts(CHAT)[-1])


class NoKeysTest(Base):
    keys = False

    def test_no_buttons_without_keys(self):
        self.script["screens"]["%3"] = CLAUDE_ASK
        self.write_imux()
        self.b.sync()
        self.b.on_event({"kind": "agent.needs_you", "pane": "%3"})
        t = self.topic()
        q = [p for p in self.tg.calls_of("sendMessage") if "needs you" in p["text"] and p.get("message_thread_id")][-1]
        self.assertNotIn("reply_markup", q)
        self.assertIn("Answer it in i-mux", q["text"])
        self.b.on_update(self.msg("1", thread=t["thread"]))
        self.assertEqual(self.imux_calls("keys"), [])
        self.assertEqual(self.imux_calls("send"), [])  # never typed as text into a menu
        self.assertIn("cannot press keys", self.tg.sent_texts(CHAT)[-1])


class MessageTest(Base):
    def setUp(self):
        super().setUp()
        self.b.sync()
        self.t = self.topic()

    def test_text_typed(self):
        self.b.on_update(self.msg("-rf is fine, go on", thread=self.t["thread"]))
        sent = self.imux_calls("send")
        self.assertEqual(sent[-1]["argv"], ["send", "%3", "-"])
        self.assertEqual(sent[-1]["stdin"], "-rf is fine, go on")
        self.assertEqual(self.tg.calls_of("setMessageReaction")[-1]["reaction"][0]["emoji"], "👍")

    def test_who_is_ignored(self):
        cases = [
            self.msg("from a stranger", frm=STRANGER, thread=self.t["thread"]),
            self.msg("anonymous admin", thread=self.t["thread"], sender_chat={"id": CHAT, "type": "supergroup"}),
            self.msg("another group", chat=-100777, thread=self.t["thread"]),
            self.msg("stranger in private", frm=STRANGER, chat=STRANGER),
        ]
        bot_msg = self.msg("a bot", thread=self.t["thread"])
        bot_msg["message"]["from"]["is_bot"] = True
        cases.append(bot_msg)
        edited = self.msg("edited", thread=self.t["thread"])
        cases.append({"update_id": 2, "edited_message": edited["message"]})
        cases.append({"update_id": 3, "channel_post": {"message_id": 1, "chat": {"id": CHAT}, "text": "x", "date": int(self.clock.t)}})
        n = len(self.tg.calls)
        for u in cases:
            self.b.on_update(u)
        self.assertEqual(self.imux_calls("send"), [])
        self.assertEqual(len(self.tg.calls), n)  # not even an answer

    def test_stale_message_not_typed(self):
        m = self.msg("old news", thread=self.t["thread"])
        m["message"]["date"] = int(self.clock.t) - 3600
        self.b.on_update(m)
        self.assertEqual(self.imux_calls("send"), [])
        self.assertIn("Not delivered", self.tg.sent_texts(CHAT)[-1])

    def test_clock_skew(self):
        self.bot.get_me()
        self.assertLess(abs(self.bot.skew), 5)  # read from the fake server's Date header
        self.bot.skew = -900  # Telegram's clock 15 minutes behind this computer's
        m = self.msg("on time", thread=self.t["thread"])
        m["message"]["date"] = int(self.clock.t) - 900
        self.b.on_update(m)
        self.assertEqual(self.imux_calls("send")[-1]["stdin"], "on time")

    def test_own_topic_ignored(self):
        n = len(self.tg.calls)
        self.b.on_update(self.msg("notes to self", thread=999999))
        self.assertEqual(self.imux_calls("send"), [])
        self.assertEqual(len(self.tg.calls), n)

    def test_send_error_said(self):
        self.script["fail"] = {"send": "rate limit: 20 messages a minute"}
        self.write_imux()
        self.b.on_update(self.msg("hello", thread=self.t["thread"]))
        self.assertIn("Not typed: imux send: imux: rate limit", self.tg.sent_texts(CHAT)[-1])

    def test_commands(self):
        self.b.on_update(self.msg("/screen", thread=self.t["thread"]))
        self.assertIn("its screen", self.tg.sent_texts(CHAT)[-1])
        self.assertIn("<pre>", self.tg.sent_texts(CHAT)[-1])
        self.b.on_update(self.msg("/last@imux_test_bot", thread=self.t["thread"]))
        self.assertIn("Fixed: the loop", self.tg.sent_texts(CHAT)[-1])
        self.b.on_update(self.msg("/screen@other_bot", thread=self.t["thread"]))
        self.assertEqual(self.imux_calls("send")[-1]["stdin"], "/screen@other_bot")  # not ours: typed as text
        self.b.on_update(self.msg("/status"))
        self.assertIn(">claude</a> · api — busy", self.tg.sent_texts(CHAT)[-1])  # typed to a moment ago
        self.b.on_update(self.msg("/status", chat=OPERATOR))
        self.assertIn("i-mux agents", self.tg.sent_texts(OPERATOR)[-1])
        self.b.on_update(self.msg("/help"))
        self.assertIn("/new", self.tg.sent_texts(CHAT)[-1])

    def test_wait(self):
        self.script["panes"][0]["state"] = "busy"
        self.write_imux()
        self.b.on_update(self.msg("/wait", thread=self.t["thread"]))
        self.assertIn("I'll say when", self.tg.sent_texts(CHAT)[-1])
        self.script["panes"][0]["state"] = "idle"
        self.write_imux()
        self.b.sync()
        self.assertIn("is idle", self.tg.sent_texts(CHAT)[-1])
        self.assertFalse(self.t["wait"])

    def test_new_agent(self):
        self.b.on_update(self.msg("/new codex"))
        self.assertEqual(self.imux_calls("tab")[-1]["argv"], ["tab", "codex", "--pane", "%3", "--behind"])
        for bad in ("/new shell", "/new --pane=%1", "/new", "/new codex nowhere"):
            self.b.on_update(self.msg(bad))
        self.assertEqual(len(self.imux_calls("tab")), 1)

    def test_file_saved_and_sent(self):
        self.tg.files["documents/file_9.txt"] = b"notes"
        self.tg.file_info["F1"] = {"file_id": "F1", "file_path": "documents/file_9.txt", "file_size": 5}
        doc = {"file_id": "F1", "file_name": "../../.bashrc", "file_size": 5}
        self.b.on_update(self.msg(thread=self.t["thread"], document=doc, caption="read this"))
        self.b.on_update(self.msg(thread=self.t["thread"], document=doc))
        sent = self.imux_calls("send")
        self.assertEqual(len(sent), 2)
        p1 = sent[0]["stdin"].split("saved at: ")[1].rstrip(" )")
        p2 = sent[1]["stdin"].split("saved at: ")[1].rstrip(" )")
        self.assertTrue(sent[0]["stdin"].startswith("read this"))
        inbox = os.path.realpath(util.path("inbox"))
        for p in (p1, p2):
            self.assertTrue(os.path.realpath(p).startswith(inbox + os.sep), p)
        self.assertEqual(os.path.basename(p1), "bashrc")
        self.assertEqual(os.path.basename(p2), "bashrc-1")  # never over the first
        with open(p1, "rb") as f:
            self.assertEqual(f.read(), b"notes")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(p1).st_mode), 0o600)

    def test_file_too_large(self):
        self.b.on_update(self.msg(thread=self.t["thread"], document={"file_id": "F2", "file_name": "big.iso", "file_size": 50 * 1024 * 1024}))
        self.assertEqual(self.tg.calls_of("getFile"), [])
        self.assertIn("Too large", self.tg.sent_texts(CHAT)[-1])
        # Telegram's size said late, or no size: the download stops at the cap.
        self.b.cfg["max_file_mb"] = 1
        self.tg.files["documents/big"] = b"x" * (1024 * 1024 + 10)
        self.tg.file_info["F3"] = {"file_id": "F3", "file_path": "documents/big"}
        self.b.on_update(self.msg(thread=self.t["thread"], document={"file_id": "F3", "file_name": "big.bin"}))
        self.assertIn("larger than 1 MB", self.tg.sent_texts(CHAT)[-1])
        self.assertEqual(self.imux_calls("send"), [])
        day = os.listdir(util.path("inbox"))[0]
        self.assertEqual(os.listdir(util.path("inbox", day)), [])  # the partial file is removed

    def test_photo(self):
        self.tg.files["photos/p.jpg"] = b"\xff\xd8jpeg"
        self.tg.file_info["P2"] = {"file_id": "P2", "file_path": "photos/p.jpg", "file_size": 6}
        photo = [{"file_id": "P1", "file_unique_id": "small", "file_size": 2},
                 {"file_id": "P2", "file_unique_id": "AbC/../x", "file_size": 6}]
        self.b.on_update(self.msg(thread=self.t["thread"], photo=photo))
        path = self.imux_calls("send")[-1]["stdin"].split("saved at: ")[1].rstrip(" )")
        self.assertRegex(os.path.basename(path), r"^photo-\d{6}-AbCx\.jpg$")

    def test_bot_added_elsewhere_leaves(self):
        self.b.on_update({"update_id": 5, "my_chat_member": {"chat": {"id": -100555, "type": "supergroup"}, "from": {"id": STRANGER},
                                                            "new_chat_member": {"status": "member"}}})
        self.assertEqual(self.tg.calls_of("leaveChat")[0]["chat_id"], -100555)


class FileNameTest(Base):
    def test_sanitize(self):
        cases = {
            "../../etc/passwd": "passwd", "..\\..\\boot.ini": "boot.ini", ".env": "env", "CON.txt": "_CON.txt",
            "nul": "_nul", "a b?.pdf": "a b_.pdf", "": "file", "...": "file", "rapport été.docx": "rapport e_te_.docx",
            "x" * 300 + ".png": "x" * 80 + ".png",
        }
        for raw, want in cases.items():
            got = bridge.sanitize_filename(raw)
            self.assertNotIn("/", got)
            self.assertNotIn("\\", got)
            self.assertFalse(got.startswith("."), got)
            if raw != "rapport été.docx":
                self.assertEqual(got, want, raw)


if __name__ == "__main__":
    import unittest
    unittest.main()
