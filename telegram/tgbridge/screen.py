"""Reads an agent's screen (`imux read`): its last reply without the TUI's
chrome, a numbered question waiting at its bottom, and the HTML that shows
them in Telegram.

The screens are plain text (i-mux strips the colors). The heuristics know
the shapes Claude Code, Codex, Gemini CLI, Copilot and OpenCode draw: an
input box at the bottom, status and key-hint lines, spinners, the user's
prompts marked with >, › or ❯, the agent's paragraphs marked with ⏺, •, ✦.
"""

import hashlib
import html
import re
from typing import List, NamedTuple, Optional, Tuple

BOX = "─━═│┃║╭╮╰╯┌┐└┘├┤┬┴┼╔╗╚╝╠╣╦╩╬▌▐█▔▁"
_BOX_ONLY = re.compile(r"^[\s%s|+\-_=.·]*$" % re.escape(BOX))
_SIDES = re.compile(r"^\s*[│┃║|▌]\s?(.*?)\s*[│┃║|▐]?\s*$")

# Bottom-of-screen chrome: status bars, key hints, the input's placeholder.
_CHROME_WORDS = re.compile(
    r"(?i)(\? for shortcuts|for shortcuts|context left|context window|esc to (?:interrupt|cancel)|"
    r"ctrl\+[a-z]|shift\+tab|⏎ send|⌃[A-Z]|accept edits|bypass permissions|plan mode|auto-accept|"
    r"no sandbox|type your message|ask codex|ask anything|send a message|tokens? used|"
    r"\bmodel:|% left|enter to (?:send|select|confirm)|↑/↓|↑↓|tab to|press enter|/help for help|"
    r"cwd:|workspace:|auto-compact|messages? queued|approval mode)")
# A spinner line: a glyph, a word with "…" or "...", maybe "(12s · esc to interrupt)".
_SPINNER = re.compile(r"^\s*[✻✽✶✳✢·⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏◐◓◑◒∙⏳⣾⣽⣻⢿⡿⣟⣯⣷]\s*\w[^\n]{0,60}?(?:…|\.\.\.)")
_INTERRUPT = re.compile(r"(?i)\besc to (?:interrupt|cancel)\b")


def spinner(line: str) -> bool:
    return bool(_SPINNER.match(line) or _INTERRUPT.search(line))


# The user's prompt in the history (and the empty input line).
_USER = re.compile(r"^\s*(?:[│┃|]\s*)?(?:>|›|❯)\s(.*)$")
_USER_HEADER = re.compile(r"^\s*(?:user|You)\s*$")
# The agent's paragraph markers, shown as a bullet.
_BULLET = re.compile(r"^(\s*)(?:⏺|●|✦|◆|⏵)\s")

# A numbered choice: "❯ 1. Yes", "  2) No, and tell Claude …", "│ 3. No (esc) │".
_OPTION = re.compile(r"^\s*[│┃|]?\s*(?:(❯|›|>|▸|»|→|●)\s*|○\s*)?([1-9])[.)]\s+(.+?)\s*[│┃|]?\s*$")
# Buttons without numbers (OpenCode's permission dialog).
_BUTTONS = re.compile(r"(?i)\b(allow once|allow always|always allow|reject|deny)\b")
_KEY_HINT = re.compile(r"\s*\(([A-Za-z]|esc|enter)\)\s*$", re.I)


def clean_lines(text: str) -> List[str]:
    return [l.rstrip() for l in text.replace("\r", "").replace("\t", "    ").split("\n")]


def box_only(line: str) -> bool:
    return bool(_BOX_ONLY.match(line))


def unbox(line: str) -> str:
    """A line without the box's side borders around it."""
    m = _SIDES.match(line)
    if m and (line.strip()[:1] in "│┃║|▌") and (line.strip()[-1:] in "│┃║|▐"):
        return "  " + m.group(1)
    return line


def chrome(line: str) -> bool:
    t = line.strip()
    if not t or box_only(t):
        return True
    u = unbox(line).strip()
    if _CHROME_WORDS.search(u):
        return True
    if u in (">", "›", "❯") or (_USER.match(u) is not None and not _USER.match(u).group(1).strip()):
        return True  # the empty input line "> "
    if spinner(u):
        return True
    return False


def strip_bottom(lines: List[str]) -> List[str]:
    """lines without the chrome at their end: the input box, status bars,
    key hints, a spinner (looked for in the last 15 lines)."""
    end = len(lines)
    floor = max(0, end - 15)
    while end > 0 and (not lines[end - 1].strip() or (end > floor and chrome(lines[end - 1]))):
        end -= 1
    # An input box holding typed text: its borders were taken, the text stays
    # above them; drop a last "│ > draft │" left between two borders.
    if end > 0 and _USER.match(unbox(lines[end - 1])) and lines[end - 1].strip()[:1] in "│┃|":
        end -= 1
        while end > 0 and (not lines[end - 1].strip() or box_only(lines[end - 1])):
            end -= 1
    return lines[:end]


def last_reply(text: str, max_lines: int = 400) -> List[str]:
    """The agent's latest reply on the screen: what follows the user's last
    prompt, without the chrome; the last max_lines lines of the content when
    no prompt is seen."""
    lines = strip_bottom(clean_lines(text))
    start = None
    for i in range(len(lines) - 1, -1, -1):
        u = unbox(lines[i]) if lines[i].strip()[:1] in "│┃|" else lines[i]
        m = _USER.match(u)
        if (m and m.group(1).strip()) or _USER_HEADER.match(lines[i]):
            start = i + 1
            # The prompt's wrapped lines are indented; the reply starts after
            # a blank line or a marked paragraph.
            while start < len(lines) and lines[start].strip() and not _BULLET.match(lines[start]) \
                    and lines[start].startswith("  ") and not _USER_HEADER.match(lines[start]):
                start += 1
            break
    body = lines[start:] if start is not None else lines
    out: List[str] = []
    for l in body:
        if box_only(l) and l.strip():
            continue
        if spinner(l):
            continue
        if re.match(r"^\s*(?:codex|assistant|gemini)\s*$", l):
            continue  # a speaker's header line (older Codex)
        l = _BULLET.sub(lambda m: m.group(1) + "• ", l)
        if l.strip()[:1] in "│┃|" and l.strip()[-1:] in "│┃|":
            l = unbox(l)
        out.append(l)
    out = squeeze(out)
    return out[-max_lines:]


def squeeze(lines: List[str]) -> List[str]:
    """No blank lines at either end, at most one blank line in a row, and the
    common indentation removed."""
    out: List[str] = []
    for l in lines:
        if not l.strip():
            if out and out[-1] != "":
                out.append("")
            continue
        out.append(l)
    while out and out[-1] == "":
        out.pop()
    indents = [len(l) - len(l.lstrip(" ")) for l in out if l.strip()]
    cut = min(indents) if indents else 0
    return [l[cut:] for l in out]


def screen_tail(text: str, n: int) -> List[str]:
    """The screen's last n lines, as they are (for /screen)."""
    lines = clean_lines(text)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines[-n:]


class Option(NamedTuple):
    n: int
    label: str
    key: str        # what to press: the row's own key ("y"), else its digit
    selected: bool


class Question(NamedTuple):
    options: List[Option]
    above: List[str]   # the lines above the choices, top-down: the question
    digest: str        # identifies this question on this screen


def find_question(text: str, above_max: int = 25) -> Optional[Question]:
    """The numbered question that ends the screen (1..N in order, only hints,
    borders and blank lines below), None when there is none."""
    lines = clean_lines(text)
    i = len(lines)
    floor = max(0, i - 40)
    while i > floor and (not lines[i - 1].strip() or box_only(lines[i - 1]) or _hint(lines[i - 1])):
        i -= 1
    rows: List[Option] = []
    wrap: List[str] = []
    while i > 0 and len(rows) < 9:
        l = lines[i - 1]
        m = _OPTION.match(l)
        if m:
            n = int(m.group(2))
            if rows and n != rows[0].n - 1:
                break
            label = m.group(3).strip(" │┃|")
            if wrap:
                label += " " + " ".join(reversed(wrap))
                wrap = []
            key = str(n)
            k = _KEY_HINT.search(label)
            if k:
                label = label[:k.start()].rstrip()
                if len(k.group(1)) == 1:
                    key = k.group(1).lower()
            rows.insert(0, Option(n, label, key, bool(m.group(1))))
            i -= 1
            continue
        t = unbox(l)
        if rows and t.strip() and len(t) - len(t.lstrip()) >= 4 and not _hint(l):
            wrap.append(t.strip())  # the rest of a wrapped choice
            i -= 1
            continue
        break
    if len(rows) < 2 or rows[0].n != 1:
        return None
    above: List[str] = []
    j = i
    while j > 0 and len(above) < above_max:
        l = lines[j - 1]
        j -= 1
        if box_only(l):
            if above and above[0] != "":
                above.insert(0, "")
            continue
        above.insert(0, unbox(l) if l.strip()[:1] in "│┃|" else l)
    above = squeeze(above)
    h = hashlib.sha256()
    for l in above[-6:]:
        h.update(l.strip().encode("utf-8") + b"\0")
    for o in rows:
        h.update(("%d.%s" % (o.n, o.label)).encode("utf-8") + b"\1")
    return Question(rows, above, h.hexdigest()[:16])


def menu_like(text: str) -> bool:
    """Whether the screen ends with a choice to make: a numbered question,
    or a row of buttons such as Allow once / Reject. Typed text would land
    in it, and the Enter after it would take the highlighted choice."""
    if find_question(text) is not None:
        return True
    tail = [l for l in clean_lines(text) if l.strip()][-8:]
    return len({m.lower() for l in tail for m in _BUTTONS.findall(l)}) >= 2


def _hint(line: str) -> bool:
    t = unbox(line).strip().lower()
    if not t:
        return True
    if re.search(r"(esc|enter|tab|ctrl|↑|↓|←|→)", t) and not _OPTION.match(line):
        return len(t) < 120
    return False


def line_hashes(lines: List[str]) -> List[str]:
    return [hashlib.sha256(l.strip().encode("utf-8")).hexdigest()[:12] for l in lines if l.strip()]


def new_part(lines: List[str], posted: List[str]) -> List[str]:
    """What of lines was not posted yet: posted holds the line hashes of the
    last post. The lines after the last post's ending (its last three
    non-blank lines found in lines) are new; all of them when that ending is
    not on the screen; none when they are the same."""
    hs = line_hashes(lines)
    if not hs:
        return []
    if hs == posted:
        return []
    tail = posted[-3:]
    if tail:
        nonblank = [i for i, l in enumerate(lines) if l.strip()]
        for end in range(len(hs) - len(tail), -1, -1):
            if hs[end:end + len(tail)] == tail:
                last = nonblank[end + len(tail) - 1]
                return squeeze(lines[last + 1:])
    return lines


# ---- Telegram HTML ---------------------------------------------------------

LIMIT = 3900  # Telegram's 4096 characters, less room for a header and entities


def esc(s: str) -> str:
    return html.escape(s, quote=False)


def _code_line(l: str) -> bool:
    stripped = l.lstrip(" ")
    return (len(l) - len(stripped) >= 4) or any(c in l for c in "│┃┌┐└┘├┤─") or stripped.startswith("```")


def blocks(lines: List[str]) -> List[Tuple[str, List[str]]]:
    """lines as blocks: ("pre", lines) for code and tables (indented 4 or
    more, or drawn with box lines), ("text", lines) for prose."""
    out: List[Tuple[str, List[str]]] = []
    for l in lines:
        kind = "pre" if l.strip() and _code_line(l) else "text"
        if not l.strip() and out:
            kind = out[-1][0]  # a blank line stays in its block
        if out and out[-1][0] == kind:
            out[-1][1].append(l)
        else:
            out.append((kind, [l]))
    result = []
    for kind, ls in out:
        while ls and not ls[-1].strip():
            ls.pop()
        while ls and not ls[0].strip():
            ls.pop(0)
        if ls:
            result.append((kind, ls))
    return result


def render(lines: List[str], style: str = "smart") -> List[str]:
    """lines as Telegram HTML pieces, each under LIMIT: prose escaped, code
    in <pre> ("smart"), or everything in <pre> ("pre")."""
    parts: List[str] = []
    bl = [("pre", lines)] if style == "pre" else blocks(lines)
    for kind, ls in bl:
        for chunk in _chunks(ls, LIMIT - 20):
            body = esc("\n".join(chunk))
            parts.append("<pre>%s</pre>" % body if kind == "pre" else body)
    return parts


def _chunks(lines: List[str], limit: int) -> List[List[str]]:
    out: List[List[str]] = []
    cur: List[str] = []
    size = 0
    for l in lines:
        n = len(esc(l)) + 1
        while n > limit:  # a single very long line
            if cur:
                out.append(cur)
                cur, size = [], 0
            cut = limit // 2
            out.append([l[:cut]])
            l = l[cut:]
            n = len(esc(l)) + 1
        if size + n > limit and cur:
            out.append(cur)
            cur, size = [], 0
        cur.append(l)
        size += n
    if cur:
        out.append(cur)
    return out


def pack(header: str, parts: List[str], max_messages: int) -> Tuple[List[str], bool]:
    """The messages for header and parts, each under LIMIT, at most
    max_messages of them; True when parts had to be left out."""
    msgs: List[str] = []
    cur = header
    trimmed = False
    for p in parts:
        sep = "\n\n" if cur else ""
        if len(cur) + len(sep) + len(p) <= LIMIT:
            cur += sep + p
            continue
        if cur:
            msgs.append(cur)
        if len(msgs) >= max_messages:
            trimmed = True
            cur = ""
            break
        cur = p
    if cur:
        if len(msgs) >= max_messages:
            trimmed = True
        else:
            msgs.append(cur)
    return msgs, trimmed
