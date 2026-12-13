"""A one-line text field: the address bar, find, prompts, the palette's filter."""

from typing import Optional

from .render import width
from .term import Key, Paste


class LineEdit:
    def __init__(self, text: str = "", select_all: bool = False):
        self.text = text
        self.pos = len(text)
        self.select_all = select_all and bool(text)

    def set(self, text: str, select_all: bool = False) -> None:
        self.text, self.pos, self.select_all = text, len(text), select_all and bool(text)

    def _insert(self, s: str) -> None:
        if self.select_all:
            self.text, self.pos, self.select_all = "", 0, False
        self.text = self.text[:self.pos] + s + self.text[self.pos:]
        self.pos += len(s)

    def handle(self, ev) -> Optional[bool]:
        """Applies a key or paste; True when the text changed, False when only
        the cursor moved, None when the key is not the field's."""
        if isinstance(ev, Paste):
            self._insert(" ".join(ev.text.splitlines()))
            return True
        if not isinstance(ev, Key):
            return None
        k = ev
        if k.text and not k.ctrl and not k.alt:
            self._insert(k.text)
            return True
        name = k.name
        if name == "space" and not k.ctrl:
            self._insert(" ")
            return True
        if name == "backspace":
            if self.select_all:
                self.set("")
                return True
            if k.alt or k.ctrl:
                return self._delete_word()
            if self.pos:
                self.text = self.text[:self.pos - 1] + self.text[self.pos:]
                self.pos -= 1
                return True
            return False
        if name == "delete":
            if self.select_all:
                self.set("")
                return True
            if self.pos < len(self.text):
                self.text = self.text[:self.pos] + self.text[self.pos + 1:]
                return True
            return False
        was = self.select_all
        self.select_all = False
        if name == "left":
            self.pos = 0 if was else (self._word_left() if k.ctrl or k.alt else max(self.pos - 1, 0))
            return False
        if name == "right":
            self.pos = len(self.text) if was else (self._word_right() if k.ctrl or k.alt else min(self.pos + 1, len(self.text)))
            return False
        if name == "home" or (k.ctrl and name == "a"):
            self.pos = 0
            return False
        if name == "end" or (k.ctrl and name == "e"):
            self.pos = len(self.text)
            return False
        if k.ctrl and name == "u":
            self.text, self.pos = self.text[self.pos:], 0
            return True
        if k.ctrl and name == "k":
            self.text = self.text[:self.pos]
            return True
        if k.ctrl and name == "w":
            return self._delete_word()
        self.select_all = was
        return None

    def _word_left(self) -> int:
        i = self.pos
        while i > 0 and not self.text[i - 1].isalnum():
            i -= 1
        while i > 0 and self.text[i - 1].isalnum():
            i -= 1
        return i

    def _word_right(self) -> int:
        i, n = self.pos, len(self.text)
        while i < n and not self.text[i].isalnum():
            i += 1
        while i < n and self.text[i].isalnum():
            i += 1
        return i

    def _delete_word(self) -> bool:
        i = self._word_left()
        if i == self.pos:
            return False
        self.text = self.text[:i] + self.text[self.pos:]
        self.pos = i
        return True

    def view(self, n: int):
        """(the text shown in n cells, the cursor's cell in it)."""
        before = self.text[:self.pos]
        bw = sum(width(c) for c in before)
        start = 0
        while bw > n - 1 and start < len(before):
            bw -= width(before[start])
            start += 1
        shown, w = [], 0
        for c in self.text[start:]:
            cw = width(c)
            if w + cw > n:
                break
            shown.append(c)
            w += cw
        return "".join(shown), bw
