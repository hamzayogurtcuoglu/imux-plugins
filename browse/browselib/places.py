"""What an address an agent opens means: an address, a host or a port on this
computer, a file of the project, else a search."""

import os
import re
import urllib.parse
from typing import Optional

DEFAULT_SEARCH = "https://duckduckgo.com/?q=%s"
HOST = re.compile(r"^(localhost|\d{1,3}(\.\d{1,3}){3}|\[[0-9a-f:]+\]|([a-z0-9-]+\.)+[a-z]{2,63})(:\d{1,5})?(/.*)?$", re.I)


def normalize(text: str, project: str = "", search: str = DEFAULT_SEARCH) -> str:
    """The address for what was typed: an address as it is, a host or a port
    on this computer as http(s), a file of the project, else a search."""
    t = text.strip()
    if not t:
        return ""
    low = t.lower()
    if re.match(r"^(https?|file|about|data|chrome|view-source):", low):
        return t
    if re.match(r"^:\d{1,5}(/.*)?$", t):
        return "http://localhost" + t
    if re.match(r"^\d{2,5}$", t) and 0 < int(t) < 65536:
        return "http://localhost:" + t
    if " " not in t and HOST.match(t):
        host = t.split("/", 1)[0].split(":", 1)[0].lower()
        local = host == "localhost" or re.match(r"^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)", host)
        return ("http://" if local else "https://") + t
    for base in ([project] if project else []) + [os.getcwd()]:
        p = os.path.expanduser(t)
        p = p if os.path.isabs(p) else os.path.join(base, p)
        if os.path.isfile(p):
            return file_url(p)
    return search.replace("%s", urllib.parse.quote_plus(t))


def file_url(path: str) -> str:
    path = os.path.abspath(path)
    if os.name == "nt":
        return "file:///" + urllib.parse.quote(path.replace("\\", "/"), safe="/:")
    return "file://" + urllib.parse.quote(path)


def file_path(url: str) -> Optional[str]:
    """The local file a file:// address is, if it is one."""
    if not url.startswith("file://"):
        return None
    p = urllib.parse.unquote(urllib.parse.urlparse(url).path)
    if os.name == "nt" and re.match(r"^/[A-Za-z]:", p):
        p = p[1:]
    return p
