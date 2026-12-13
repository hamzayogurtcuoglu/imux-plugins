"""Tests of setup: pairing the operator, binding the group."""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import CHAT, OPERATOR, STRANGER, Base  # noqa: E402
from tgbridge import pairing  # noqa: E402

BOT = "imux_test_bot"


def start(text, frm=OPERATOR, chat_type="private", chat=None, **kw):
    m = {"message_id": 1, "date": 0, "text": text, "from": {"id": frm, "is_bot": False, "first_name": "Op"},
         "chat": {"id": frm if chat is None else chat, "type": chat_type}}
    m.update(kw)
    return {"update_id": 1, "message": m}


def bind(frm=OPERATOR, chat=CHAT, forum=True, chat_type="supergroup", text="/bind", **kw):
    m = {"message_id": 2, "date": 0, "text": text, "from": {"id": frm, "is_bot": False},
         "chat": {"id": chat, "type": chat_type, "is_forum": forum, "title": "Agents"}}
    m.update(kw)
    return {"message": m}


class PairingTest(Base):
    def test_check_pairing(self):
        code = pairing.start_code()
        self.assertGreaterEqual(len(code), 20)
        self.assertNotEqual(code, pairing.start_code())
        self.assertEqual(pairing.check_pairing(start("/start " + code), code, BOT)[0], "ok")
        self.assertEqual(pairing.check_pairing(start("/start@imux_test_bot " + code), code, BOT)[0], "ok")
        self.assertEqual(pairing.check_pairing(start("/start nope"), code, BOT)[0], "wrong")
        self.assertEqual(pairing.check_pairing(start("/start"), code, BOT)[0], "wrong")
        self.assertEqual(pairing.check_pairing(start("/start@other_bot " + code), code, BOT)[0], "")
        # Only in a private chat, from a person.
        self.assertEqual(pairing.check_pairing(start("/start " + code, chat_type="supergroup", chat=CHAT), code, BOT)[0], "")
        bot_from = start("/start " + code)
        bot_from["message"]["from"]["is_bot"] = True
        self.assertEqual(pairing.check_pairing(bot_from, code, BOT)[0], "")
        self.assertEqual(pairing.check_pairing({"update_id": 3}, code, BOT)[0], "")

    def test_wait_pairing(self):
        code = pairing.start_code()
        said = []
        self.tg.add_update(**start("/start wrong-code", frm=STRANGER))
        self.tg.add_update(**start("hello"))
        self.tg.add_update(**start("/start " + code))
        self.tg.add_update(**start("/start " + code, frm=STRANGER))  # a second account, too late
        ticks = iter(range(100))  # a bounded wait, whatever happens
        frm, offset = pairing.wait_pairing(self.bot, BOT, code, 0, 50, said.append, clock=lambda: next(ticks), poll=0)
        self.assertEqual(frm["id"], OPERATOR)
        self.assertEqual(offset, 4)
        self.assertTrue(any(str(STRANGER) in s for s in said))
        # The second account's /start is not taken, even with the code: it was used.
        ticks = iter(range(3))
        frm2, _ = pairing.wait_pairing(self.bot, BOT, pairing.start_code(), offset, 2, said.append,
                                       clock=lambda: next(ticks), poll=0)
        self.assertIsNone(frm2)

    def test_expired(self):
        code = pairing.start_code()
        self.tg.add_update(**start("/start " + code))
        frm, _ = pairing.wait_pairing(self.bot, BOT, code, 0, self.clock.t - 1, print, clock=self.clock)
        self.assertIsNone(frm)  # the deadline passed: nothing is read
        self.assertEqual(self.tg.calls_of("getUpdates"), [])

    def test_skip_old(self):
        self.tg.add_update(**start("/start old"))
        self.tg.add_update(**start("/start older"))
        self.assertEqual(pairing.skip_old(self.bot), 3)

    def test_check_bind(self):
        self.assertEqual(pairing.check_bind(bind(), OPERATOR, BOT)[0], "ok")
        self.assertEqual(pairing.check_bind(bind(text="/bind@imux_test_bot"), OPERATOR, BOT)[0], "ok")
        self.assertEqual(pairing.check_bind(bind(text="/bind@other_bot"), OPERATOR, BOT)[0], "")
        self.assertEqual(pairing.check_bind(bind(frm=STRANGER), OPERATOR, BOT)[0], "stranger")
        self.assertEqual(pairing.check_bind(bind(sender_chat={"id": CHAT}), OPERATOR, BOT)[0], "stranger")
        self.assertEqual(pairing.check_bind(bind(forum=False), OPERATOR, BOT)[0], "not_forum")
        self.assertEqual(pairing.check_bind(bind(chat_type="group", forum=False), OPERATOR, BOT)[0], "not_forum")
        self.assertEqual(pairing.check_bind(bind(chat_type="private", chat=OPERATOR), OPERATOR, BOT)[0], "")

    def test_wait_bind(self):
        said = []
        self.tg.add_update(**bind(frm=STRANGER))
        self.tg.add_update(**bind(forum=False, chat=-100222))
        self.tg.add_update(**bind())
        ticks = iter(range(100))
        chat, offset = pairing.wait_bind(self.bot, BOT, 999, OPERATOR, 0, 50, said.append, clock=lambda: next(ticks), poll=0)
        self.assertEqual(chat["id"], CHAT)
        self.assertEqual(offset, 4)
        self.assertTrue(any("only you can bind" in s for s in said))
        self.assertTrue(any("no Topics" in s for s in said))
        self.assertIn(-100222, [p["chat_id"] for p in self.tg.calls_of("sendMessage")])

    def test_bind_needs_rights(self):
        self.tg.member = {"status": "member"}
        self.tg.add_update(**bind())
        said = []
        ticks = iter(range(3))
        chat, _ = pairing.wait_bind(self.bot, BOT, 999, OPERATOR, 0, 2, said.append, clock=lambda: next(ticks), poll=0)
        self.assertIsNone(chat)
        self.assertTrue(any("Manage Topics" in s for s in said))

    def test_whole_setup(self):
        os.unlink(pairing.path("config.json"))
        self.env("IMUX_BIN", "/opt/imux/bin/imux")
        out = []

        def say(line):
            out.append(line)
            m = re.search(r"https://t\.me/imux_test_bot\?start=(\S+)", line)
            if m:  # the operator opens the link (a stranger tried a guess first)
                self.tg.add_update(**start("/start guess", frm=STRANGER))
                self.tg.add_update(**start("/start " + m.group(1)))
            if line.startswith("Waiting for your /bind"):
                self.tg.add_update(**bind(frm=STRANGER))
                self.tg.add_update(**bind())
        answers = iter(["", "", "", "", "n", ""])  # settings: defaults; start the bridge: no; Enter
        secrets_asked = iter(["not a token", self.cfg["token"]])
        rc = pairing.run("telegram.py", ask=lambda p: next(answers), secret=lambda p: next(secrets_asked), say=say)
        self.assertEqual(rc, 0, "\n".join(out))
        cfg = pairing.load_config()
        self.assertEqual((cfg["operator_id"], cfg["chat_id"], cfg["bot_username"]), (OPERATOR, CHAT, BOT))
        self.assertEqual(cfg["imux_bin"], "/opt/imux/bin/imux")
        text = "\n".join(out)
        self.assertIn("not a bot token", text)
        self.assertIn("Telegram's servers", text)
        self.assertIn("Manage Topics", text)
        self.assertIn("Ignored a /start with another code, from user id %d" % STRANGER, text)
        self.assertIn("only you can bind", text)
        self.assertNotIn(self.cfg["token"], text)
        st = pairing.read_json(pairing.path("state.json"))
        self.assertEqual(st["offset"], self.tg.next_update)  # the daemon starts after the /bind
        self.assertIn(OPERATOR, [p["chat_id"] for p in self.tg.calls_of("sendMessage")])

    def test_set_offset(self):
        pairing.set_offset({"chat_id": CHAT}, 42)
        st = pairing.read_json(pairing.path("state.json"))
        self.assertEqual((st["chat_id"], st["offset"]), (CHAT, 42))


if __name__ == "__main__":
    import unittest
    unittest.main()
