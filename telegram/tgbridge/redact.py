"""Removes secrets from text before it leaves the computer.

Best effort, on purpose eager: a false alarm hides a word, a miss sends a
key to Telegram's servers. Every text the bridge sends goes through
redact().
"""

import math
import re
from typing import Callable, List, Match, Tuple, Union

MARK = "[redacted]"

_PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
    re.S)

# Known token shapes: the whole match is replaced.
_TOKENS = [
    r"\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_\-]{16,}",       # OpenAI, Anthropic, Stripe-like
    r"\b(?:rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}",                 # Stripe
    r"\bgh[pousr]_[A-Za-z0-9]{30,}",                               # GitHub
    r"\bgithub_pat_[A-Za-z0-9_]{22,}",
    r"\bglpat-[A-Za-z0-9_\-]{20,}",                                # GitLab
    r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[0-9A-Z]{16}\b",          # AWS access key ids
    r"\bxox[abposr]-[A-Za-z0-9\-]{10,}",                           # Slack
    r"\bAIza[0-9A-Za-z_\-]{35}",                                   # Google
    r"\bya29\.[0-9A-Za-z_\-]{20,}",                                # Google OAuth
    r"\b[0-9]{8,10}:AA[A-Za-z0-9_\-]{33}\b",                       # Telegram bot tokens
    r"\bnpm_[A-Za-z0-9]{36}\b",
    r"\bhf_[A-Za-z0-9]{30,}\b",                                    # Hugging Face
    r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}",  # JWT
    r"https://hooks\.slack\.com/services/[A-Za-z0-9/]+",
]
_TOKEN_RE = re.compile("|".join("(?:%s)" % t for t in _TOKENS))

# "Bearer <token>", "Basic <base64>" in headers and curl lines.
_AUTH = re.compile(r"(?i)\b(bearer|basic|token)(\s+)([A-Za-z0-9._~+/=\-]{16,})")

# user:password@ in a URL.
_URL_CRED = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^\s:/@]+:)([^\s@/]+)(@)")

# name = value, name: value, "name": "value" where the name says secret.
_ASSIGN = re.compile(
    r"""(?ix)
    (\b[A-Za-z0-9_.\-]*(?:password|passwd|passphrase|secret|token|api[_\-]?key|apikey|
        access[_\-]?key|private[_\-]?key|credentials?|session[_\-]?key)[A-Za-z0-9_.\-]*
     ["']?\s*(?::|=|:=|=>)\s*)
    (["']?)
    ([^\s"',;]{4,})
    """)
_HARMLESS = re.compile(r"(?i)^(?:true|false|null|none|nil|undefined|yes|no|\d+(?:\.\d+)?[kmb]?|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|<[^>]*>|\*+|x{4,}|\[redacted\])$")

# NAME=value on an env-like line, where value looks random.
_ENV_LINE = re.compile(r"^(\s*(?:export\s+|set\s+|\$env:)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*)([\"']?)([^\s\"']{20,})(\2)\s*$", re.M)


def entropy(s: str) -> float:
    """Shannon entropy of s, in bits per character."""
    if not s:
        return 0.0
    counts = {}
    for c in s:
        counts[c] = counts.get(c, 0) + 1
    n = float(len(s))
    return -sum(k / n * math.log2(k / n) for k in counts.values())


def looks_random(s: str) -> bool:
    """A long string mixing letters and digits with high entropy: a key,
    not a word or a path."""
    if len(s) < 20 or "/" in s or "\\" in s:
        return False
    classes = sum(1 for r in (r"[a-z]", r"[A-Z]", r"[0-9]") if re.search(r, s))
    return classes >= 2 and entropy(s) >= 3.5


Replacement = Union[str, Callable[[Match], str]]


def _rules() -> List[Tuple[re.Pattern, Replacement]]:
    def assign(m: Match) -> str:
        if _HARMLESS.match(m.group(3)):
            return m.group(0)
        return m.group(1) + m.group(2) + MARK

    def env(m: Match) -> str:
        if not looks_random(m.group(3)):
            return m.group(0)
        return m.group(1) + m.group(2) + MARK + m.group(4)

    return [
        (_PEM, "[redacted private key]"),
        (_TOKEN_RE, MARK),
        (_URL_CRED, lambda m: m.group(1) + MARK + m.group(3)),
        (_AUTH, lambda m: m.group(1) + m.group(2) + MARK),
        (_ASSIGN, assign),
        (_ENV_LINE, env),
    ]


RULES = _rules()


def redact(text: str, extra: Tuple[str, ...] = ()) -> str:
    """text with secrets replaced by [redacted]; extra are exact strings to
    hide as well (the bot's own token)."""
    for s in extra:
        if s:
            text = text.replace(s, MARK)
    for pattern, repl in RULES:
        text = pattern.sub(repl, text)
    return text
