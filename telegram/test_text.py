"""Tests of the text functions: redaction, reading screens, Telegram HTML."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakes import CLAUDE_ASK, CLAUDE_DONE  # noqa: E402
from tgbridge import screen  # noqa: E402
from tgbridge.redact import MARK, redact  # noqa: E402

CODEX_DONE = """\
› add a --verbose flag

• I'll add the flag to the CLI parser.

• Ran rg -n "argparse"
  └ cli.py:3:import argparse

• Added --verbose to cli.py; it sets the log level to DEBUG.

› Ask Codex to do anything

  ⏎ send   ⌃J newline   ⌃T transcript   ⌃C quit   88% context left
"""

GEMINI_DONE = """\
> what does main.go do?

✦ It starts the HTTP server on port 8080 and
  registers two handlers.

╭────────────────────────────────────────────────────────╮
│ >   Type your message or @path/to/file                  │
╰────────────────────────────────────────────────────────╯
~/code/srv (main*)        no sandbox        gemini-2.5-pro (97% context left)
"""

CODEX_ASK = """\
Would you like to run the following command?

  $ npm install left-pad

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for this command (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


class RedactTest(unittest.TestCase):
    def test_tokens(self):
        # Made-up keys, split so secret scanners do not take them for real ones.
        cases = [
            "OPENAI_API_KEY is sk-" + "proj-abcdefghijklmnopqrstuvwxyz0123",
            "anthropic: sk-" + "ant-api03-AbCdEfGhIjKlMnOpQrStUv",
            "token ghp_" + "a1B2" * 9,
            "github_" + "pat_11ABCDEFG0123456789_abcdefghijklmnop",
            "aws AKIAIOSFODNN7EXAMPLE here",
            "slack xox" + "b-1234567890-abcdefghij",
            "curl -H 'Authorization: Bearer abcdef0123456789abcdef'",
            "google AI" + "zaSyA-1234567890abcdefghijklmnopqrstu",
            "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
            "bot 987654321:AAH" + "x" * 32,
        ]
        for c in cases:
            out = redact(c)
            self.assertIn(MARK, out, c)
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", redact("aws AKIAIOSFODNN7EXAMPLE here"))

    def test_assignments(self):
        self.assertEqual(redact("password = hunter22"), "password = " + MARK)
        self.assertEqual(redact('DB_PASSWORD="s3cr3t!x"'), 'DB_PASSWORD="' + MARK + '"')
        self.assertEqual(redact("api_key: 12ab34cd"), "api_key: " + MARK)
        self.assertEqual(redact('"client_secret": "abc123xyz"'), '"client_secret": "' + MARK + '"')
        self.assertIn(MARK, redact("export GITHUB_TOKEN=abcd1234"))
        # Harmless values stay.
        for keep in ("max_tokens = 4096", "token: true", "password = ${DB_PASS}", "secret: null",
                     "the author: Ada", "tokens: 12.5k"):
            self.assertEqual(redact(keep), keep, keep)

    def test_private_key(self):
        pem = "key:\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAA\nAAAA\n-----END OPENSSH PRIVATE KEY-----\nafter"
        out = redact(pem)
        self.assertNotIn("b3BlbnNzaC1rZXktdjEAAAA", out)
        self.assertTrue(out.startswith("key:\n[redacted private key]") and out.endswith("after"), out)
        cut = redact("-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nIBAAK")  # cut off by the screen's end
        self.assertNotIn("MIIEow", cut)

    def test_url_and_entropy(self):
        self.assertEqual(redact("postgres://app:pa55word@db:5432/x"), "postgres://app:" + MARK + "@db:5432/x")
        self.assertIn(MARK, redact("SESSION=Zx8kQ2mN7pL4vR9tY1wB6cF3"))
        self.assertEqual(redact("PATH=/usr/local/bin:/usr/bin:/bin"), "PATH=/usr/local/bin:/usr/bin:/bin")
        self.assertEqual(redact("GREETING=hellohellohellohellohello"), "GREETING=hellohellohellohellohello")

    def test_extra_and_plain_text(self):
        self.assertEqual(redact("my own words", extra=("own",)), "my " + MARK + " words")
        prose = "I fixed the parser: the loop now stops at the end of the input.\n    return s.split()"
        self.assertEqual(redact(prose), prose)


class ScreenTest(unittest.TestCase):
    def test_claude_reply(self):
        lines = screen.last_reply(CLAUDE_DONE)
        self.assertEqual(lines[0], "• I'll look at the test first.")
        self.assertIn("• Fixed: the loop now stops at the end of the input.", lines)
        self.assertIn("      def parse(s):", lines)
        text = "\n".join(lines)
        for chrome in ("Welcome", "shortcuts", "fix the failing test", "╭", "│"):
            self.assertNotIn(chrome, text)

    def test_codex_reply(self):
        text = "\n".join(screen.last_reply(CODEX_DONE))
        self.assertTrue(text.startswith("• I'll add the flag"), text)
        self.assertIn("Added --verbose", text)
        for chrome in ("Ask Codex", "context left", "add a --verbose flag"):
            self.assertNotIn(chrome, text)

    def test_gemini_reply(self):
        lines = screen.last_reply(GEMINI_DONE)
        self.assertEqual(lines, ["• It starts the HTTP server on port 8080 and", "  registers two handlers."])

    def test_spinner_and_no_prompt(self):
        s = "just output\nmore output\n\n✻ Thinking… (12s · ↑ 1.2k tokens · esc to interrupt)\n"
        self.assertEqual(screen.last_reply(s), ["just output", "more output"])

    def test_claude_question(self):
        q = screen.find_question(CLAUDE_ASK)
        self.assertIsNotNone(q)
        self.assertEqual([(o.n, o.key, o.selected) for o in q.options], [(1, "1", True), (2, "2", False), (3, "3", False)])
        self.assertEqual(q.options[2].label, "No, and tell Claude what to do differently")
        above = [l.strip() for l in q.above]
        self.assertIn("Do you want to proceed?", above)
        self.assertIn("rm -rf build", above)
        self.assertEqual(q.digest, screen.find_question(CLAUDE_ASK).digest)
        other = screen.find_question(CLAUDE_ASK.replace("rm -rf build", "rm -rf dist"))
        self.assertNotEqual(q.digest, other.digest)

    def test_codex_question_keys(self):
        q = screen.find_question(CODEX_ASK)
        self.assertEqual([o.key for o in q.options], ["y", "a", "3"])
        self.assertEqual(q.options[0].label, "Yes, proceed")

    def test_other_menus(self):
        gemini = "Allow execution of: 'npm test'?\n\n● 1. Yes, allow once\n○ 2. Yes, allow always\n○ 3. No (esc)\n"
        q = screen.find_question(gemini)
        self.assertEqual([(o.n, o.selected) for o in q.options], [(1, True), (2, False), (3, False)])
        opencode = "Permission required\n$ rm -rf build\n\n Allow once   Allow always   Reject \n ⇆ select  enter confirm\n"
        self.assertIsNone(screen.find_question(opencode))
        self.assertTrue(screen.menu_like(opencode))
        self.assertTrue(screen.menu_like(CLAUDE_ASK))
        self.assertFalse(screen.menu_like(CLAUDE_DONE))
        self.assertFalse(screen.menu_like("I will reject the change.\n"))

    def test_no_question(self):
        self.assertIsNone(screen.find_question(CLAUDE_DONE))
        # Choices followed by other output are not a waiting question.
        self.assertIsNone(screen.find_question("1. one\n2. two\n\nand then the agent went on writing\n"))
        self.assertIsNone(screen.find_question("2. Yes\n3. No\n"))  # not from 1

    def test_new_part(self):
        first = ["• one", "• two", "• three"]
        posted = screen.line_hashes(first)
        self.assertEqual(screen.new_part(first, posted), [])
        self.assertEqual(screen.new_part(first + ["", "• four"], posted), ["• four"])
        self.assertEqual(screen.new_part(["• else"], posted), ["• else"])
        self.assertEqual(screen.new_part(first, []), first)

    def test_render_and_pack(self):
        parts = screen.render(["Use <b> & co:", "", "    if a < b:", "        pass", "done"])
        self.assertEqual(parts, ["Use &lt;b&gt; &amp; co:", "<pre>    if a &lt; b:\n        pass</pre>", "done"])
        self.assertEqual(screen.render(["a", "    b"], style="pre"), ["<pre>a\n    b</pre>"])
        long = ["line %d %s" % (i, "x" * 60) for i in range(400)]
        parts = screen.render(long)
        msgs, trimmed = screen.pack("<b>head</b>", parts, 3)
        self.assertEqual(len(msgs), 3)
        self.assertTrue(trimmed)
        self.assertTrue(all(len(m) <= screen.LIMIT for m in msgs))
        self.assertTrue(msgs[0].startswith("<b>head</b>"))
        msgs, trimmed = screen.pack("h", ["short"], 3)
        self.assertEqual((msgs, trimmed), (["h\n\nshort"], False))
        # One huge line is cut, never sent over the limit.
        parts = screen.render(["y" * 10000])
        self.assertTrue(all(len(p) <= screen.LIMIT for p in parts))


if __name__ == "__main__":
    unittest.main()
