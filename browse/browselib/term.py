"""The terminal: raw mode, the size, and input parsed into keys, mouse and paste.

macOS and Linux use termios; Windows' console is put in its VT input mode,
so keys and the mouse arrive as the same escape sequences everywhere.
"""

import os
import shutil
import subprocess
import sys
import threading
from typing import Callable, List, NamedTuple, Optional, Tuple

WINDOWS = sys.platform == "win32"

# Modes turned on while running: the alternate screen, mouse with motion
# (SGR), bracketed paste, focus reports (the pane shown again: images drawn again),
# cursor hidden.
ENTER = "\x1b[?1049h\x1b[?1003h\x1b[?1006h\x1b[?2004h\x1b[?1004h\x1b[?25l\x1b[H\x1b[2J"
LEAVE = "\x1b[?1004l\x1b[?2004l\x1b[?1006l\x1b[?1003l\x1b[?25h\x1b[0m\x1b[?1049l"


PASTE_END = "\x1b[201~"


class Key(NamedTuple):
    name: str          # "a", "enter", "up", "f5", ...
    ctrl: bool = False
    alt: bool = False
    shift: bool = False
    text: str = ""     # what it types, for printable keys


class Mouse(NamedTuple):
    kind: str          # press, release, move, drag, wheel
    button: int        # 0 left, 1 middle, 2 right; wheel: -1 up, 1 down, -2 left, 2 right
    x: int             # 0-based cell
    y: int
    ctrl: bool = False
    alt: bool = False
    shift: bool = False


class Paste(NamedTuple):
    text: str


class Reply(NamedTuple):
    """The terminal's answer to a question: kind "da" (CSI ? … c, the
    attributes it has; 4 is sixel) or "cell" (CSI 6 ; h ; w t, a cell's
    size in pixels), with its numbers; or "focus" (CSI I: 1, CSI O: 0),
    which it says by itself once asked (mode 1004)."""
    kind: str
    values: Tuple[int, ...]


CSI_KEYS = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end",
            "P": "f1", "Q": "f2", "R": "f3", "S": "f4", "Z": "tab"}
TILDE_KEYS = {"1": "home", "2": "insert", "3": "delete", "4": "end", "5": "pageup", "6": "pagedown",
              "7": "home", "8": "end", "11": "f1", "12": "f2", "13": "f3", "14": "f4", "15": "f5",
              "17": "f6", "18": "f7", "19": "f8", "20": "f9", "21": "f10", "23": "f11", "24": "f12"}


def _mods(n: int) -> Tuple[bool, bool, bool]:
    n = max(n - 1, 0)
    return bool(n & 4), bool(n & 2), bool(n & 1)  # ctrl, alt, shift


class Parser:
    """Turns input bytes into events. feed() returns the events complete so
    far; a lone ESC is held until flush() (called when no more input came)."""

    def __init__(self) -> None:
        self.buf = ""
        self.paste: Optional[List[str]] = None

    def feed(self, data: str) -> list:
        self.buf += data
        out: list = []
        while self.buf:
            if self.paste is not None:
                end = self.buf.find(PASTE_END)
                if end < 0:
                    keep = 0  # the start of an end marker cut in two
                    for k in range(min(len(PASTE_END) - 1, len(self.buf)), 0, -1):
                        if PASTE_END.startswith(self.buf[-k:]):
                            keep = k
                            break
                    self.paste.append(self.buf[:len(self.buf) - keep])
                    self.buf = self.buf[len(self.buf) - keep:]
                    break
                self.paste.append(self.buf[:end])
                out.append(Paste("".join(self.paste)))
                self.paste = None
                self.buf = self.buf[end + 6:]
                continue
            ev, used = self._one(self.buf)
            if used == 0:
                break  # incomplete
            self.buf = self.buf[used:]
            if ev is not None:
                out.append(ev)
        return out

    def flush(self) -> list:
        """What is held when input paused: a lone ESC, or ESC + key (Alt)."""
        if not self.buf or self.paste is not None:
            return []
        b, self.buf = self.buf, ""
        if b == "\x1b":
            return [Key("escape")]
        out = []
        for ch in b:
            out += self.feed(ch) if ch != "\x1b" else [Key("escape")]
        return out

    def _one(self, s: str):
        c = s[0]
        if c != "\x1b":
            return self._char(c), 1
        if len(s) == 1:
            return None, 0
        c1 = s[1]
        if c1 == "[":
            return self._csi(s)
        if c1 == "O":
            if len(s) < 3:
                return None, 0
            name = CSI_KEYS.get(s[2])
            return (Key(name) if name else None), 3
        if c1 == "\x1b":
            return Key("escape"), 1
        k = self._char(c1)
        return (k._replace(alt=True) if k else None), 2

    def _char(self, c: str) -> Optional[Key]:
        o = ord(c)
        if c in "\r\n":
            return Key("enter")
        if c == "\t":
            return Key("tab")
        if o in (0x7F, 0x08):
            return Key("backspace")
        if o == 0:
            return Key("space", ctrl=True)
        if o < 0x20:
            return Key(chr(o + 0x60), ctrl=True)
        return Key(c, text=c)

    def _csi(self, s: str):
        i = 2
        while i < len(s) and (0x30 <= ord(s[i]) <= 0x3F):
            i += 1
        while i < len(s) and (0x20 <= ord(s[i]) <= 0x2F):
            i += 1
        if i >= len(s):
            return None, 0 if len(s) < 64 else len(s)
        final, params, used = s[i], s[2:i], i + 1
        if params.startswith("<") and final in "Mm":
            return self._mouse(params[1:], final == "m"), used
        if params == "200" and final == "~":
            self.paste = []
            return None, used
        if final in "IO" and not params:
            return Reply("focus", (1 if final == "I" else 0,)), used  # the pane shown again, or left
        parts = params.split(";")
        if params.startswith("?") and final == "c":
            return Reply("da", tuple(int(v) for v in params[1:].split(";") if v.isdigit())), used
        if final == "t" and parts[0] == "6" and len(parts) == 3 and all(v.isdigit() for v in parts):
            return Reply("cell", (int(parts[1]), int(parts[2]))), used
        if final == "~":
            name = TILDE_KEYS.get(parts[0])
            if not name:
                return None, used
            ctrl, alt, shift = _mods(int(parts[1])) if len(parts) > 1 and parts[1].isdigit() else (False, False, False)
            return Key(name, ctrl, alt, shift), used
        if final == "Z":
            return Key("tab", shift=True), used
        if final == "u" and parts[0].isdigit():  # CSI u (kitty / fixterms)
            code = int(parts[0])
            ctrl, alt, shift = _mods(int(parts[1])) if len(parts) > 1 and parts[1].isdigit() else (False, False, False)
            k = self._char(chr(code)) or Key(chr(code))
            if code == 27:
                k = Key("escape")
            return k._replace(ctrl=ctrl or k.ctrl, alt=alt, shift=shift), used
        name = CSI_KEYS.get(final)
        if not name:
            return None, used
        ctrl, alt, shift = _mods(int(parts[-1])) if len(parts) > 1 and parts[-1].isdigit() else (False, False, False)
        return Key(name, ctrl, alt, shift), used

    def _mouse(self, params: str, release: bool) -> Optional[Mouse]:
        try:
            b, x, y = (int(v) for v in params.split(";"))
        except ValueError:
            return None
        shift, alt, ctrl = bool(b & 4), bool(b & 8), bool(b & 16)
        x, y = x - 1, y - 1
        if b & 64:
            code = b & 3
            button = {0: -1, 1: 1, 2: -2, 3: 2}[code]
            return Mouse("wheel", button, x, y, ctrl, alt, shift)
        button = b & 3
        if b & 32:
            return Mouse("move" if button == 3 else "drag", button, x, y, ctrl, alt, shift)
        if release:
            return Mouse("release", button, x, y, ctrl, alt, shift)
        if button == 3:
            return Mouse("release", 0, x, y, ctrl, alt, shift)
        return Mouse("press", button, x, y, ctrl, alt, shift)


def size() -> Tuple[int, int]:
    try:
        s = os.get_terminal_size(sys.stdout.fileno())
        return max(s.columns, 20), max(s.lines, 6)
    except OSError:
        return 100, 30


def cell_pixels() -> Optional[Tuple[int, int]]:
    """A cell's size in pixels from the terminal's window size, when it says
    (macOS and Linux; Windows' console does not)."""
    if os.name == "nt":
        return None
    try:
        import fcntl
        import struct
        import termios
        rows, cols, xpx, ypx = struct.unpack("HHHH", fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\0" * 8))
    except (OSError, ImportError, AttributeError):
        return None
    if cols and rows and xpx >= cols * 4 and ypx >= rows * 8:
        return xpx // cols, ypx // rows
    return None


class EngineView(NamedTuple):
    """What the engine Browse runs in says of its pictures (D200)."""
    sixel: bool                       # it keeps sixel and the client's terminal shows it
    cell: Optional[Tuple[int, int]]   # a cell's pixels, for sizing pictures


ENGINE_FORMAT = "#{sixel_support}|#{client_termfeatures}|#{window_cell_width}|#{window_cell_height}"


def engine_bin(env=None) -> Optional[str]:
    """The engine's binary: imux-core beside i-mux, else on PATH, else tmux."""
    env = os.environ if env is None else env
    exe = "imux-core.exe" if os.name == "nt" else "imux-core"
    imux = env.get("IMUX_BIN") or ""
    if imux:
        near = os.path.join(os.path.dirname(imux), exe)
        if os.path.isfile(near):
            return near
    return shutil.which("imux-core") or shutil.which("tmux")


def parse_engine(out: str) -> Optional[EngineView]:
    """ENGINE_FORMAT's answer, or None when it is not one."""
    parts = out.strip().split("|")
    if len(parts) != 4:
        return None
    feats = {f.strip() for f in parts[1].split(",")}
    try:
        w, h = int(parts[2] or 0), int(parts[3] or 0)
    except ValueError:
        return None
    cell = (w, h) if w >= 4 and h >= 8 else None
    return EngineView(parts[0].strip() == "1" and "sixel" in feats and cell is not None, cell)


def ask_engine(env=None) -> Optional[EngineView]:
    """Asks the engine Browse runs in (TMUX is set in its panes) whether its
    pictures can be sixel: None outside an engine or when it does not answer.
    The engine answers a pane's own query (DA1) for itself, not for the
    terminal a person looks through, so this is what decides."""
    env = os.environ if env is None else env
    if not env.get("TMUX"):
        return None
    exe = engine_bin(env)
    if not exe:
        return None
    argv = [exe, "display-message", "-p"]
    if env.get("TMUX_PANE"):
        argv += ["-t", env["TMUX_PANE"]]
    try:
        r = subprocess.run(argv + [ENGINE_FORMAT], capture_output=True, text=True, timeout=3,
                           stdin=subprocess.DEVNULL, env=dict(env))
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return parse_engine(r.stdout)


class Terminal:
    """Raw mode in, the screen out; input bytes go to on_input from a thread."""

    def __init__(self, on_input: Callable[[str], None]):
        self.on_input = on_input
        self.out = sys.stdout
        self._restore: Optional[Callable[[], None]] = None
        self._stop = False

    def start(self) -> None:
        if WINDOWS:
            self._restore = _win_raw()
        else:
            import termios
            import tty
            fd = sys.stdin.fileno()
            old = termios.tcgetattr(fd)
            tty.setraw(fd)

            def restore() -> None:
                termios.tcsetattr(fd, termios.TCSADRAIN, old)

            self._restore = restore
        self.write(ENTER)
        threading.Thread(target=self._read, name="input", daemon=True).start()

    def stop(self) -> None:
        """Gives the terminal back; quietly when it is gone (the pane closed)."""
        self._stop = True
        try:
            self.write(LEAVE)
        except OSError:
            pass
        if self._restore:
            try:
                self._restore()
            except Exception:
                pass
            self._restore = None

    def write(self, s: str) -> None:
        data = s.encode("utf-8", "replace")
        fd = self.out.fileno()
        while data:
            try:
                n = os.write(fd, data)
            except InterruptedError:
                continue
            except BlockingIOError:
                import time
                time.sleep(0.005)
                continue
            data = data[n:]

    def _read(self) -> None:
        if WINDOWS:
            read = _win_reader()
        else:
            import codecs
            fd = sys.stdin.fileno()
            dec = codecs.getincrementaldecoder("utf-8")("replace")

            def read() -> str:
                b = os.read(fd, 4096)
                if not b:
                    raise EOFError
                return dec.decode(b)
        while not self._stop:
            try:
                s = read()
            except (EOFError, OSError):
                self.on_input("\x00EOF")
                return
            if s:
                self.on_input(s)


# --- Windows' console --------------------------------------------------------

def _win_raw() -> Callable[[], None]:
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hin, hout = k32.GetStdHandle(-10), k32.GetStdHandle(-11)
    old_in, old_out = wintypes.DWORD(), wintypes.DWORD()
    k32.GetConsoleMode(hin, ctypes.byref(old_in))
    k32.GetConsoleMode(hout, ctypes.byref(old_out))
    ENABLE_PROCESSED_INPUT, ENABLE_LINE_INPUT, ENABLE_ECHO_INPUT = 0x1, 0x2, 0x4
    ENABLE_QUICK_EDIT, ENABLE_EXTENDED_FLAGS, ENABLE_VT_INPUT = 0x40, 0x80, 0x200
    new_in = (old_in.value & ~(ENABLE_PROCESSED_INPUT | ENABLE_LINE_INPUT | ENABLE_ECHO_INPUT | ENABLE_QUICK_EDIT)) \
        | ENABLE_EXTENDED_FLAGS | ENABLE_VT_INPUT
    k32.SetConsoleMode(hin, new_in)
    k32.SetConsoleMode(hout, old_out.value | 0x4 | 0x8)  # VT processing, no newline auto return
    k32.SetConsoleCP(65001)
    k32.SetConsoleOutputCP(65001)

    def restore() -> None:
        k32.SetConsoleMode(hin, old_in.value)
        k32.SetConsoleMode(hout, old_out.value)

    return restore


def _win_reader() -> Callable[[], str]:
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hin = k32.GetStdHandle(-10)
    buf = ctypes.create_unicode_buffer(4096)
    n = wintypes.DWORD()

    def read() -> str:
        if not k32.ReadConsoleW(hin, buf, 4096, ctypes.byref(n), None):
            raise OSError(ctypes.get_last_error(), "ReadConsoleW")
        return buf.value[:n.value]

    return read
