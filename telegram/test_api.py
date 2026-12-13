"""Tests of the Bot API client: retries, 429, token scrubbing, the limiter."""

import io
import os
import socket
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import TOKEN, Base, Clock  # noqa: E402
from tgbridge import api, util  # noqa: E402


class ApiTest(Base):
    def test_429_is_waited_out(self):
        slept = []
        bot = api.Bot(TOKEN, limiter=api.Limiter(enabled=False), sleep=slept.append)
        self.tg.fail("sendMessage", 429, "Too Many Requests: retry after 7", retry_after=7)
        res = bot.send(-100, "hello")
        self.assertIn("message_id", res)
        self.assertEqual(slept, [7])
        self.assertEqual(len(self.tg.calls_of("sendMessage")), 2)

    def test_server_error_retried_then_raised(self):
        slept = []
        bot = api.Bot(TOKEN, limiter=api.Limiter(enabled=False), sleep=slept.append, retries=2)
        for _ in range(3):
            self.tg.fail("getMe", 502, "Bad Gateway")
        with self.assertRaises(api.ApiError) as cm:
            bot.get_me()
        self.assertEqual(cm.exception.code, 502)
        self.assertEqual(slept, [2, 4])

    def test_refusal_not_retried(self):
        self.tg.fail("sendMessage", 400, "Bad Request: chat not found")
        with self.assertRaises(api.ApiError) as cm:
            self.bot.send(-100, "x")
        self.assertTrue(cm.exception.says("chat not found"))
        self.assertEqual(len(self.tg.calls_of("sendMessage")), 1)

    def test_not_modified_is_fine(self):
        self.tg.fail("editMessageText", 400, "Bad Request: message is not modified")
        self.assertIsNone(self.bot.edit(-100, 5, "same"))

    def test_token_never_in_errors(self):
        # A closed port: urllib's error would name the URL, which holds the token.
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.env("IMUX_TELEGRAM_API", "http://127.0.0.1:%d" % port)
        bot = api.Bot(TOKEN, limiter=api.Limiter(enabled=False), sleep=lambda s: None, retries=0)
        with self.assertRaises(api.ApiError) as cm:
            bot.get_me()
        self.assertEqual(cm.exception.code, 0)
        self.assertIsNone(cm.exception.__cause__)
        self.assertTrue(cm.exception.__suppress_context__)
        self.assertNotIn(TOKEN, str(cm.exception))
        # A wrong token: the server's answer is passed on without it.
        self.env("IMUX_TELEGRAM_API", self.tg.url)
        wrong = TOKEN[:-4] + "zzzz"
        with self.assertRaises(api.ApiError) as cm:
            api.Bot(wrong, limiter=api.Limiter(enabled=False), retries=0).get_me()
        self.assertEqual(cm.exception.code, 401)
        self.assertNotIn(wrong, str(cm.exception))
        self.assertEqual(util.scrub("GET /bot%s/getMe failed" % TOKEN), "GET /<token>/getMe failed")
        # A description that would echo the token is scrubbed too.
        self.tg.fail("getMe", 400, "Bad Request: bot%s is odd" % TOKEN)
        with self.assertRaises(api.ApiError) as cm:
            self.bot.get_me()
        self.assertNotIn(TOKEN, str(cm.exception))

    def test_download_cap_and_paths(self):
        self.tg.files["documents/file_1.txt"] = b"x" * 3000
        out = io.BytesIO()
        self.assertEqual(self.bot.download("documents/file_1.txt", out, 10000), 3000)
        with self.assertRaises(api.ApiError):
            self.bot.download("documents/file_1.txt", io.BytesIO(), 1000)
        for bad in ("../etc/passwd", "/etc/passwd", "a/../../b", "a\\b", ""):
            with self.assertRaises(api.ApiError, msg=bad):
                self.bot.download(bad, io.BytesIO(), 1000)

    def test_base_url(self):
        for ok in ("https://api.telegram.org", "http://127.0.0.1:8080", "http://localhost:1"):
            self.env("IMUX_TELEGRAM_API", ok)
            self.assertEqual(api.base_url(), ok)
        for bad in ("http://api.telegram.org", "ftp://127.0.0.1", "http://10.0.0.1"):
            self.env("IMUX_TELEGRAM_API", bad)
            with self.assertRaises(util.Error, msg=bad):
                api.base_url()
        self.env("IMUX_TELEGRAM_API", None)
        self.assertEqual(api.base_url(), "https://api.telegram.org")

    def test_document_upload(self):
        self.bot.send_document(-100, "reply-claude.txt", b"hello body", caption="All", thread=5)
        body = self.tg.calls_of("sendDocument")[0]["_multipart"]
        self.assertIn('filename="reply-claude.txt"', body)
        self.assertIn("hello body", body)
        self.assertIn('name="message_thread_id"\r\n\r\n5', body)


class LimiterTest(unittest.TestCase):
    def test_group_minute_and_gap(self):
        clock = Clock(0)
        slept = []

        def sleep(s):
            slept.append(s)
            clock.advance(s)
        lim = api.Limiter(per_minute=3, gap=1.0, clock=clock, sleep=sleep)
        for _ in range(3):
            lim.acquire(-5)
        self.assertAlmostEqual(clock.t, 2.0)  # a second between messages
        self.assertFalse(lim.try_acquire(-5, reserve=0))  # the minute is full
        lim.acquire(-5)
        self.assertGreaterEqual(clock.t, 60.0)
        # A private chat has the gap only.
        lim2 = api.Limiter(per_minute=1, gap=1.0, clock=clock, sleep=sleep)
        lim2.acquire(5)
        clock.advance(1)
        lim2.acquire(5)
        lim2.acquire(5)

    def test_reserve_keeps_slots(self):
        clock = Clock(0)
        lim = api.Limiter(per_minute=10, gap=0, clock=clock, sleep=clock.advance)
        took = 0
        while lim.try_acquire(-5, reserve=8):
            took += 1
        self.assertEqual(took, 2)
        lim.acquire(-5)  # a message still gets through


if __name__ == "__main__":
    unittest.main()
