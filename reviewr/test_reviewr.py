"""reviewr's tests: python3 -m unittest (in this folder), on synthetic
repositories in a temp folder, with i-mux's command line replaced."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import reviewr  # noqa: E402

DIFF = """\
diff --git a/src/app.py b/src/app.py
index 1111111..2222222 100644
--- a/src/app.py
+++ b/src/app.py
@@ -10,5 +10,4 @@ def main():
     setup()
-    run(1)
+    run(2)
+    log("done")

-- a removed SQL comment
--- also removed
\\ No newline at end of file
diff --git a/logo.png b/logo.png
Binary files a/logo.png and b/logo.png differ
diff --git "a/sp ace\\tx.txt" "b/sp ace\\tx.txt"
--- "a/sp ace\\tx.txt"
+++ "b/sp ace\\tx.txt"
@@ -1 +1 @@
-old
+new
"""


def with_comments(diff, after):
    """diff with comment lines after the lines (by index) of after."""
    out = []
    for i, ln in enumerate(reviewr.lines_of(diff)):
        out.append(ln)
        out.extend(after.get(i, []))
    return "".join(ln + "\n" for ln in out)


class ParseTest(unittest.TestCase):
    def test_comments_and_where(self):
        text = "# Review of x\n> about all of it\n\n" + with_comments(
            DIFF,
            {
                3: ["> the file"],
                6: ["> why 1?"],
                7: ["> yes", ">", "> two lines"],
                9: ["> keep the blank"],
                10: ["> SQL"],
                11: ["> also"],
                13: ["> the logo"],
                19: ["> renamed?"],
            },
        )
        got = [(c.file, c.line, c.kind, c.code, c.text) for c in reviewr.parse(text)]
        self.assertEqual(
            got,
            [
                (None, None, "", "", "about all of it"),
                ("src/app.py", None, "", "", "the file"),
                ("src/app.py", 11, "-", "    run(1)", "why 1?"),
                ("src/app.py", 11, "+", "    run(2)", "yes\n\ntwo lines"),
                ("src/app.py", 13, " ", "", "keep the blank"),
                ("src/app.py", 13, "-", "- a removed SQL comment", "SQL"),
                ("src/app.py", 14, "-", "-- also removed", "also"),
                ("logo.png", None, "", "", "the logo"),
                ("sp ace\tx.txt", 1, "-", "old", "renamed?"),
            ],
        )

    def test_crlf_and_edited_blank(self):
        # An editor that saved CRLF, or dropped an unchanged empty line's space.
        text = "diff --git a/a b/a\r\n--- a/a\r\n+++ b/a\r\n@@ -1,2 +1,2 @@\r\n\r\n> blank\r\n-x\r\n+y\r\n> why\r\n"
        got = [(c.file, c.line, c.kind, c.code, c.text) for c in reviewr.parse(text)]
        self.assertEqual(got, [("a", 1, " ", "", "blank"), ("a", 2, "+", "y", "why")])

    def test_form_feed_is_not_a_line_end(self):
        text = "diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1 +1,2 @@\n x\x0cy\n+z\n> on z\n"
        self.assertEqual([(c.line, c.code) for c in reviewr.parse(text)], [(2, "z")])

    def test_strip_comments_and_pane(self):
        text = "# Review of x\n# pane %7\n\n" + with_comments(DIFF, {6: ["> why 1?"]})
        self.assertEqual(reviewr.strip_comments(text), "# Review of x\n# pane %7\n\n" + DIFF)
        self.assertEqual(reviewr.pane_of(text), "%7")
        self.assertEqual(reviewr.pane_of(DIFF), "")

    def test_header_file(self):
        self.assertEqual(reviewr.header_file("a/x y b/x y"), "x y")
        self.assertEqual(reviewr.header_file("a/x b/z"), None)
        self.assertEqual(reviewr.header_file('"a/\\303\\251.txt" "b/\\303\\251.txt"'), "é.txt")


class ReviewTextTest(unittest.TestCase):
    def test_comments_kept(self):
        old = "# Review of x\n> general\n\n" + with_comments(
            DIFF, {3: ["> the file"], 7: ["> yes"], 19: ["> gone soon"]}
        )
        # The next review: lines moved down by two, sp ace's change gone.
        new = DIFF.replace("@@ -10,5 +10,4 @@", "@@ -12,5 +12,4 @@").split('diff --git "a/sp')[0]
        text = reviewr.review_text("x", new, old, "%3")
        self.assertIn("# Review of x: 2 files changed\n", text)
        self.assertIn("# pane %3\n", text)
        self.assertIn("> general\n", text)
        self.assertIn("> (was on sp ace\tx.txt:1, no longer in the changes) gone soon\n", text)
        got = {c.text: (c.file, c.line, c.kind) for c in reviewr.parse(text)}
        self.assertEqual(got["yes"], ("src/app.py", 13, "+"))
        self.assertEqual(got["the file"], ("src/app.py", None, ""))
        self.assertEqual(got["general"], (None, None, ""))
        # Of two lines alike, the one nearest where it was.
        twice = "diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1,3 +1,3 @@\n }\n-x\n+y\n }\n"
        old = twice + "> second\n"
        text = reviewr.review_text("x", twice, old, "")
        self.assertEqual([(c.line, c.text) for c in reviewr.parse(text)], [(3, "second")])

    def test_message(self):
        cs = [
            reviewr.Comment("all good?"),
            reviewr.Comment("split it", "a.py"),
            reviewr.Comment("why?", "a.py", 12, "+", "    run(2)"),
            reviewr.Comment("keep it\nplease", "a.py", 7, "-", "x = 1"),
        ]
        self.assertEqual(
            reviewr.message(cs),
            "Review comments on your changes (4):\n\n"
            "1. About all the changes\n   all good?\n\n"
            "2. a.py\n   split it\n\n"
            "3. a.py:12\n   + run(2)\n   why?\n\n"
            "4. a.py:7 (a removed line)\n   - x = 1\n   keep it\n   please\n",
        )


def run_git(top, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=top,
        check=True,
        capture_output=True,
    )


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class CommandsTest(unittest.TestCase):
    """review and send on a synthetic repository, with i-mux's command
    line replaced by a fake that records what it was asked."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.top = os.path.join(self.tmp, "acme")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.top)
        env = {
            "HOME": self.tmp,
            "USERPROFILE": self.tmp,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.path.join(self.tmp, "gitconfig"),
            "IMUX_PROJECT": self.top,
            "IMUX_PLUGIN_DATA": self.data,
            "IMUX_PANE": "%3",
            "IMUX_SESSION": "acme-1",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.calls = []
        self.panes = [{"pane": "%3", "session": "acme-1", "state": "idle"}]
        self.send_fails = False
        fake = mock.patch.object(reviewr, "imux", self.fake_imux)
        fake.start()
        self.addCleanup(fake.stop)
        quiet = mock.patch("sys.stderr", new_callable=io.StringIO)  # main's "reviewr: …"
        quiet.start()
        self.addCleanup(quiet.stop)

    def fake_imux(self, *args, stdin=None):
        self.calls.append((args, stdin))
        out, code, err = b"", 0, b""
        if args[0] == "panes":
            out = json.dumps(self.panes).encode()
        elif args[0] == "send" and self.send_fails:
            code, err = 1, b"bus: no agent pane %3"
        return subprocess.CompletedProcess(args, code, out, err)

    def write(self, name, text):
        path = os.path.join(self.top, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def notes(self):
        return [a[3] for a, _ in self.calls if a[0] == "notify"]

    def test_changes_without_a_commit(self):
        run_git(self.top, "init", "-q")
        self.write("a.txt", "one\n")
        run_git(self.top, "add", "a.txt")
        self.write("b.txt", "new\n")
        diff = reviewr.changes(reviewr.toplevel(self.top))
        self.assertIn("diff --git a/a.txt b/a.txt", diff)
        self.assertIn("+one", diff)
        self.assertIn("+++ b/b.txt", diff)

    def test_review_and_send(self):
        run_git(self.top, "init", "-q")
        self.write("src/app.py", "def main():\n    run(1)\n")
        self.write("gone.txt", "bye\n")
        run_git(self.top, "add", "-A")
        run_git(self.top, "commit", "-q", "-m", "init")
        self.write("src/app.py", "def main():\n    run(2)\n    log('done')\n")
        os.remove(os.path.join(self.top, "gone.txt"))
        self.write("notes.md", "# Notes\n")

        self.assertEqual(reviewr.review(), 0)
        path = reviewr.review_file(self.data, reviewr.toplevel(self.top))
        text = reviewr.read(path)
        self.assertTrue(text.startswith("# Review of acme: 3 files changed\n"), text)
        for want in ["# pane %3\n", "+    run(2)\n", "+    log('done')\n", "+++ b/notes.md\n", "+# Notes\n", "deleted file mode"]:
            self.assertIn(want, text)
        edit = [a for a, _ in self.calls if a[0] == "edit"]
        first = next(i for i, ln in enumerate(reviewr.lines_of(text), 1) if ln.startswith("diff --git "))
        self.assertEqual(edit, [("edit", path, "--line", str(first), "--pane", "%3")])

        # No comment yet: said, nothing sent.
        self.assertEqual(reviewr.send(), 0)
        self.assertIn('No comments to send: write them on lines that start with ">".', self.notes())

        # A comment under the line it is about, sent from the editor's pane
        # (not an agent's): the review's pane gets it, and it is cleared.
        lines = reviewr.lines_of(text)
        i = lines.index("+    log('done')")
        reviewr.write(path, "\n".join(lines[:i + 1] + ["> Use the logger here."] + lines[i + 1:]) + "\n")
        os.environ["IMUX_PANE"] = "%9"
        self.assertEqual(reviewr.send(), 0)
        sent = [(a, s) for a, s in self.calls if a[0] == "send"]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], ("send", "%3", "-"))
        self.assertEqual(
            sent[0][1], "Review comments on your changes (1):\n\n1. src/app.py:3\n   + log('done')\n   Use the logger here.\n"
        )
        self.assertEqual(reviewr.read(path), text)
        self.assertIn("Sent 1 comment to the agent.", self.notes())

        # Reviewing again keeps a comment not sent.
        reviewr.write(path, text.replace("+    run(2)\n", "+    run(2)\n> Why 2?\n"))
        self.assertEqual(reviewr.review(), 0)
        self.assertIn("+    run(2)\n> Why 2?\n", reviewr.read(path))

        # A failed send keeps it, and says why.
        self.send_fails = True
        self.assertEqual(reviewr.main(["reviewr.py", "send"]), 1)
        self.assertIn("> Why 2?", reviewr.read(path))
        self.assertIn("bus: no agent pane %3", self.notes())

    def test_whom_it_goes_to(self):
        os.environ["IMUX_PANE"] = "%9"  # the editor's
        self.panes = [{"pane": "%4", "session": "acme-1", "state": "idle"}, {"pane": "%5", "session": "other", "state": "idle"}]
        self.assertEqual(reviewr.agent_for("# pane %8\n"), "%4")  # the session's only agent
        self.panes.append({"pane": "%6", "session": "acme-1", "state": "busy"})
        with self.assertRaises(reviewr.Error):
            reviewr.agent_for("# pane %8\n")
        self.panes.append({"pane": "%8", "session": "acme-1", "state": "exited"})
        with self.assertRaises(reviewr.Error):
            reviewr.agent_for("# pane %8\n")  # its agent has exited

    def test_long_review_goes_in_a_file(self):
        run_git(self.top, "init", "-q")
        self.write("a.txt", "x\n")
        run_git(self.top, "add", "-A")
        run_git(self.top, "commit", "-q", "-m", "init")
        self.write("a.txt", "y\n")
        reviewr.review()
        path = reviewr.review_file(self.data, reviewr.toplevel(self.top))
        reviewr.write(path, reviewr.read(path) + "> " + "long " * 4000 + "\n")
        reviewr.send()
        sent = [s for a, s in self.calls if a[0] == "send"]
        long = path[: -len(".diff")] + "-sent.md"
        self.assertEqual(sent, ["Read my review comments on your changes in %s and address each one.\n" % long])
        self.assertIn("long long", reviewr.read(long))

    def test_not_a_repository(self):
        self.assertEqual(reviewr.main(["reviewr.py", "review"]), 1)
        self.assertTrue(any("is not in a git repository" in n for n in self.notes()), self.notes())
        self.assertEqual(reviewr.main(["reviewr.py"]), 2)

    def test_nothing_to_review(self):
        run_git(self.top, "init", "-q")
        self.write("a.txt", "x\n")
        run_git(self.top, "add", "-A")
        run_git(self.top, "commit", "-q", "-m", "init")
        self.assertEqual(reviewr.review(), 0)
        self.assertEqual(self.notes(), ["No changes to review in acme."])


if __name__ == "__main__":
    unittest.main()
