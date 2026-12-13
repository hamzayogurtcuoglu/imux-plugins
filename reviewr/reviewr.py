#!/usr/bin/env python3
"""reviewr: comment on an agent's changes, then send the comments to it.

An i-mux plugin (https://github.com/hamzayogurtcuoglu/i-mux). Its two commands:

  review  writes the project's changes (`git diff HEAD` and the new files)
          to a review file and opens it in i-mux's editor. Comments are
          lines that start with ">", under the lines they are about.
  send    sends the comments to the agent as one message, with
          `imux send`, then clears them from the review file.

i-mux runs it with IMUX_BIN, IMUX_PANE, IMUX_PROJECT, IMUX_SESSION and
IMUX_PLUGIN_DATA (docs/PLUGINS.md in i-mux). Python 3.8 or newer, the standard library only.
"""

import codecs
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Tuple

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
PANE_LINE = re.compile(r"^# pane (%\d+)\s*$")

# The most of the new files a review shows, and of each one.
MAX_NEW_FILES = 200
MAX_NEW_FILE_BYTES = 200_000
# imux send takes up to bus.max_message_bytes (16 KiB by default): a
# longer message goes in a file the one sent points at.
MAX_MESSAGE_BYTES = 15_000

HEADER = """\
# Review of {name}: {count}
# Write comments on lines that start with ">", under the lines they are
# about (above the first file: about all of it). Then run Reviewr's Send
# review: the comments go to the agent and are cleared from this file.
"""

DIFF = ["--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", "-M"]


class Error(Exception):
    """What stops a command, said to the user."""


@dataclass
class Comment:
    """A comment of a review: what it says and what it is about."""

    text: str
    file: Optional[str] = None  # None: about all the changes
    line: Optional[int] = None  # None: about the whole file
    kind: str = ""  # "+" added, "-" removed, " " unchanged
    code: str = ""  # the line it is about


@dataclass
class Spot:
    """What a line of a review is about: its file, and the diff line it is
    or follows (line None: a file's header, or the review's)."""

    file: Optional[str] = None
    line: Optional[int] = None
    kind: str = ""
    code: str = ""


def lines_of(text: str) -> List[str]:
    """text's lines, on "\\n" only (a diff line can hold a form feed or a
    lone CR), without their ends."""
    ls = text.split("\n")
    if ls and ls[-1] == "":
        ls.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in ls]


# ---------------------------------------------------------------- git


def git(top: str, *args: str, ok: Tuple[int, ...] = (0,), stdin: bytes = b"") -> str:
    """Runs git in top and returns its output; another exit is an Error."""
    try:
        p = subprocess.run(
            ["git", "-C", top, "-c", "core.quotePath=false", *args],
            input=stdin,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        raise Error("git is not installed, or not on PATH") from None
    if p.returncode not in ok:
        msg = p.stderr.decode("utf-8", "replace").strip().splitlines()
        raise Error(msg[-1] if msg else "git %s failed" % args[0])
    return p.stdout.decode("utf-8", "replace")


def toplevel(project: str) -> str:
    """The top of the git repository project is in."""
    try:
        return git(project, "rev-parse", "--show-toplevel").strip()
    except Error:
        raise Error("%s is not in a git repository" % project) from None


def changes(top: str) -> str:
    """The repository's changes since its last commit, staged or not, then
    its new files (those git does not ignore), as one diff."""
    try:
        git(top, "rev-parse", "--verify", "-q", "HEAD")
        base = "HEAD"
    except Error:
        # No commit yet: everything against the empty tree.
        base = git(top, "hash-object", "-t", "tree", "--stdin").strip()
    out = git(top, "diff", *DIFF, base, "--")
    new = [f for f in git(top, "ls-files", "-z", "--others", "--exclude-standard").split("\0") if f]
    for f in new[:MAX_NEW_FILES]:
        if os.path.getsize(os.path.join(top, f)) > MAX_NEW_FILE_BYTES:
            out += "diff --git a/{0} b/{0}\nnew file, too long to show\n".format(f)
            continue
        out += git(top, "diff", *DIFF, "--no-index", "--", os.devnull, f, ok=(0, 1))
    if len(new) > MAX_NEW_FILES:
        out += "# … and %d more new files\n" % (len(new) - MAX_NEW_FILES)
    return out


def count(diff: str) -> str:
    """How many files diff changes, in words."""
    n = sum(1 for ln in lines_of(diff) if ln.startswith("diff --git "))
    return "1 file changed" if n == 1 else "%d files changed" % n


# ---------------------------------------------------------- reading


def unquote(path: str) -> str:
    """A path as git writes it, unquoted ("a\\tb" is a, a tab, b)."""
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
        raw = codecs.escape_decode(path[1:-1].encode("utf-8"))[0]
        return raw.decode("utf-8", "replace")
    return path


def side(path: str) -> Optional[str]:
    """The file of a ---/+++ line: None for /dev/null."""
    path = unquote(path.rstrip("\t"))
    if path in ("/dev/null", os.devnull):
        return None
    return path[2:] if path[:2] in ("a/", "b/") else path


def header_file(rest: str) -> Optional[str]:
    """The file of a "diff --git a/x b/x" line (rest is what follows
    "diff --git ") when both sides are one file; a binary file has no
    ---/+++ lines."""
    if rest.startswith('"'):
        end = rest.find('" ', 1)
        if end < 0:
            return None
        a, b = side(rest[:end + 1]), side(rest[end + 2:])
        return b if a == b else None
    if (len(rest) - 1) % 2:
        return None
    half = (len(rest) - 1) // 2
    a, b = rest[:half], rest[half + 1:]
    return b[2:] if a[:2] == "a/" and b[:2] == "b/" and a[2:] == b[2:] else None


def walk(lines: List[str]) -> Iterator[Tuple[str, Spot]]:
    """Each line of a review with its Spot; a comment line (">") has the
    Spot of the line above it."""
    spot = Spot()
    old = new = left_old = left_new = 0
    for raw in lines:
        if raw.startswith(">"):
            yield raw, spot
            continue
        if left_old > 0 or left_new > 0:
            k = raw[:1]
            if k in (" ", "") and left_old > 0 and left_new > 0:
                # An editor can drop an unchanged empty line's space.
                spot = Spot(spot.file, new, " ", raw[1:])
                old, new, left_old, left_new = old + 1, new + 1, left_old - 1, left_new - 1
                yield raw, spot
                continue
            if k == "+" and left_new > 0:
                spot = Spot(spot.file, new, "+", raw[1:])
                new, left_new = new + 1, left_new - 1
                yield raw, spot
                continue
            if k == "-" and left_old > 0:
                spot = Spot(spot.file, old, "-", raw[1:])
                old, left_old = old + 1, left_old - 1
                yield raw, spot
                continue
            if k == "\\":  # "\ No newline at end of file"
                yield raw, spot
                continue
            left_old = left_new = 0  # the hunk was edited: read on as headers
        if raw.startswith("diff --git "):
            spot = Spot(header_file(raw[len("diff --git "):]))
        elif raw.startswith("+++ ") or raw.startswith("--- "):
            f = side(raw[4:])
            spot = Spot(f if f is not None else spot.file)
        elif raw.startswith("rename to ") or raw.startswith("copy to "):
            spot = Spot(unquote(raw.split(" to ", 1)[1]))
        else:
            m = HUNK.match(raw)
            if m and spot.file is not None:
                old, new = int(m.group(1)), int(m.group(3))
                left_old = int(m.group(2)) if m.group(2) is not None else 1
                left_new = int(m.group(4)) if m.group(4) is not None else 1
                spot = Spot(spot.file)
        yield raw, spot


def parse(text: str) -> List[Comment]:
    """The comments of a review, in order: a run of ">" lines is one, about
    the line above it."""
    out: List[Comment] = []
    run: List[str] = []
    at = Spot()

    def flush() -> None:
        body = "\n".join(run).strip("\n")
        if body.strip():
            out.append(Comment(body, at.file, at.line, at.kind, at.code))
        run.clear()

    for raw, spot in walk(lines_of(text)):
        if raw.startswith(">"):
            if not run:
                at = spot
            t = raw[1:]
            run.append(t[1:] if t.startswith(" ") else t)
            continue
        flush()
    flush()
    return out


def pane_of(text: str) -> str:
    """The pane a review was made for ("" when it does not say)."""
    for ln in lines_of(text):
        if not ln.startswith("#"):
            break
        m = PANE_LINE.match(ln)
        if m:
            return m.group(1)
    return ""


def strip_comments(text: str) -> str:
    """The review without its comments."""
    return "".join(ln + "\n" for ln in lines_of(text) if not ln.startswith(">"))


# ---------------------------------------------------------- writing


def quote(c: Comment) -> List[str]:
    """A comment's lines in a review."""
    return [">" + (" " + ln if ln else "") for ln in c.text.split("\n")]


def own_line(raw: str, s: Spot) -> bool:
    """Whether raw is the diff line its Spot is about."""
    return s.line is not None and (raw[:1] == s.kind or (s.kind == " " and raw == ""))


def place(diff: str, kept: List[Comment]) -> Tuple[str, List[Comment]]:
    """diff with the comments kept from the last review under the same
    lines (file, kind and text; of several, the nearest to where it was),
    a file's comment at the end of its header; and those with no place."""
    spots = list(walk(lines_of(diff)))

    def header_end(i: int) -> bool:
        raw, s = spots[i]
        if s.file is None or s.line is not None:
            return False
        if i + 1 == len(spots):
            return True
        nxt, ns = spots[i + 1]
        return nxt.startswith("diff --git ") or (HUNK.match(nxt) is not None and ns.line is None)

    at: Dict[int, List[Comment]] = {}
    lost: List[Comment] = []
    for c in kept:
        if c.line is None:
            cands = [i for i, (_, s) in enumerate(spots) if s.file == c.file and header_end(i)]
        else:
            cands = [
                i
                for i, (raw, s) in enumerate(spots)
                if s.file == c.file and own_line(raw, s) and s.kind == c.kind and s.code == c.code
            ]
        if not cands:
            lost.append(c)
            continue
        best = min(cands, key=lambda i: abs((spots[i][1].line or 0) - (c.line or 0)))
        at.setdefault(best, []).append(c)
    out: List[str] = []
    for i, (raw, _) in enumerate(spots):
        out.append(raw)
        for c in at.get(i, []):
            out.extend(quote(c))
    return "".join(ln + "\n" for ln in out), lost


def review_text(name: str, diff: str, old: str, pane: str) -> str:
    """The review of diff, keeping old's comments; pane is the one it is
    made for."""
    kept = parse(old) if old else []
    body, lost = place(diff, [c for c in kept if c.file is not None])
    top = HEADER.format(name=name, count=count(diff))
    if pane:
        top += "# pane %s\n" % pane
    # Above the first file, each comment after a blank line: a run of ">"
    # lines is one comment.
    for c in kept:
        if c.file is None:
            top += "\n" + "".join(ln + "\n" for ln in quote(c))
    for c in lost:
        where = c.file if c.line is None else "%s:%d" % (c.file, c.line)
        top += "\n" + "".join(ln + "\n" for ln in quote(Comment("(was on %s, no longer in the changes) %s" % (where, c.text))))
    return top + "\n" + body


def message(cs: List[Comment]) -> str:
    """The comments as one message to the agent: each with its file and
    line, the line itself and what the user wrote."""
    parts = ["Review comments on your changes (%d):" % len(cs)]
    for i, c in enumerate(cs, 1):
        if c.file is None:
            where = "About all the changes"
        elif c.line is None:
            where = c.file
        elif c.kind == "-":
            where = "%s:%d (a removed line)" % (c.file, c.line)
        else:
            where = "%s:%d" % (c.file, c.line)
        block = ["%d. %s" % (i, where)]
        if c.line is not None:
            code = c.code.strip()
            if len(code) > 200:
                code = code[:200] + "…"
            block.append("   %s %s" % (c.kind, code))
        block += ["   " + ln for ln in c.text.split("\n")]
        parts.append("\n".join(block))
    return "\n\n".join(parts) + "\n"


# ------------------------------------------------------------- i-mux


def imux(*args: str, stdin: Optional[str] = None) -> "subprocess.CompletedProcess[bytes]":
    """Runs i-mux's command line: IMUX_BIN, the i-mux that runs the plugin."""
    env = dict(os.environ)
    # Not the agent's pane or name: what reviewr sends is the user's.
    for k in ("TMUX_PANE", "IMUX_AGENT"):
        env.pop(k, None)
    return subprocess.run(
        [os.environ.get("IMUX_BIN") or "imux", *args],
        input=None if stdin is None else stdin.encode("utf-8"),
        capture_output=True,
        env=env,
        check=False,
    )


def failed(p: "subprocess.CompletedProcess[bytes]", what: str) -> Error:
    return Error(p.stderr.decode("utf-8", "replace").strip() or "%s failed" % what)


def notify(text: str) -> None:
    """Says text on i-mux's windows."""
    imux("notify", "--title", "Reviewr", text)


def review_file(data: str, top: str) -> str:
    """The review of the repository at top, in the plugin's data."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(top.rstrip("/\\"))).strip("-") or "project"
    key = hashlib.sha1(os.path.normcase(os.path.abspath(top)).encode("utf-8")).hexdigest()[:8]
    return os.path.join(data, "review-%s-%s.diff" % (name, key))


def where() -> Tuple[str, str]:
    """The repository's top and its review."""
    project = os.environ.get("IMUX_PROJECT") or os.getcwd()
    data = os.environ.get("IMUX_PLUGIN_DATA") or os.path.join(os.path.expanduser("~"), ".reviewr")
    top = toplevel(project)
    return top, review_file(data, top)


def read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def agent_for(text: str) -> str:
    """The pane whose agent gets the review: the pane it runs for when it
    is an agent's, else the one the review was made for, else the
    session's only agent."""
    here, made = os.environ.get("IMUX_PANE", ""), pane_of(text)
    p = imux("panes", "--json")
    try:
        panes = json.loads(p.stdout.decode("utf-8")) if p.returncode == 0 else None
    except ValueError:
        panes = None
    if panes is None:  # i-mux's list not read: take its word
        if here or made:
            return here or made
        raise failed(p, "imux panes")
    live = [x for x in panes if x.get("state") != "exited"]
    ids = [x.get("pane") for x in live]
    for cand in (here, made):
        if cand and cand in ids:
            return cand
    session = os.environ.get("IMUX_SESSION", "")
    mine = [x.get("pane") for x in live if session and x.get("session") == session]
    if len(mine) == 1:
        return mine[0]
    raise Error("No agent to send the review to: run Send review from the agent's pane")


def review() -> int:
    """Review changes: the review written and opened beside the agent."""
    top, path = where()
    diff = changes(top)
    if not diff.strip():
        notify("No changes to review in %s." % os.path.basename(top))
        return 0
    pane = os.environ.get("IMUX_PANE", "")
    text = review_text(os.path.basename(top), diff, read(path), pane)
    write(path, text)
    if not pane:
        print("reviewr: the review is in %s" % path)
        notify("The review is in %s." % path)
        return 0
    first = next((i for i, ln in enumerate(lines_of(text), 1) if ln.startswith("diff --git ")), 1)
    p = imux("edit", path, "--line", str(first), "--pane", pane)
    if p.returncode != 0:
        raise failed(p, "imux edit")
    return 0


def send() -> int:
    """Send review: the comments to the agent, then cleared."""
    _, path = where()
    text = read(path)
    if not text:
        notify("No review yet: run Review changes first.")
        return 0
    cs = parse(text)
    if not cs:
        notify('No comments to send: write them on lines that start with ">".')
        return 0
    to = agent_for(text)
    msg = message(cs)
    if len(msg.encode("utf-8")) > MAX_MESSAGE_BYTES:
        long = path[: -len(".diff")] + "-sent.md"
        write(long, msg)
        msg = "Read my review comments on your changes in %s and address each one.\n" % long
    p = imux("send", to, "-", stdin=msg)
    if p.returncode != 0:
        raise failed(p, "imux send")
    write(path, strip_comments(text))
    notify("Sent %d comment%s to the agent." % (len(cs), "" if len(cs) == 1 else "s"))
    return 0


def main(argv: List[str]) -> int:
    commands = {"review": review, "send": send}
    if len(argv) != 2 or argv[1] not in commands:
        print("usage: reviewr.py review|send", file=sys.stderr)
        return 2
    try:
        return commands[argv[1]]()
    except Error as e:
        print("reviewr: %s" % e, file=sys.stderr)
        notify(str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
