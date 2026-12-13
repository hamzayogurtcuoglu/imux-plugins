"""Where to go: what typed in the address bar means, the project's pages and
servers, and the history of visited pages."""

import json
import os
import re
import socket
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

DEFAULT_SEARCH = "https://duckduckgo.com/?q=%s"
DEV_PORTS = (3000, 3001, 4000, 4200, 4321, 5000, 5173, 5174, 5500, 8000, 8001, 8080, 8081, 8888, 9000)
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", ".cache", "target", ".idea", ".vscode"}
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


def open_ports(ports=DEV_PORTS, timeout: float = 0.15) -> List[int]:
    """The usual development servers' ports something listens on here."""
    def probe(port: int) -> Optional[int]:
        for host in ("127.0.0.1", "::1"):
            try:
                with socket.create_connection((host, port), timeout=timeout):
                    return port
            except OSError:
                continue
        return None
    with ThreadPoolExecutor(max_workers=8) as ex:
        return [p for p in ex.map(probe, ports) if p]


def project_pages(project: str, limit: int = 40, depth: int = 4) -> List[str]:
    """The project's HTML files, nearest first."""
    out: List[Tuple[int, str]] = []
    if not project or not os.path.isdir(project):
        return []
    base = project.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(project):
        d = root.count(os.sep) - base
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")) if d < depth else []
        for f in files:
            if f.lower().endswith((".html", ".htm", ".svg", ".md")) and not f.startswith("."):
                if f.lower().endswith(".md") and d > 1:
                    continue
                out.append((d, os.path.join(root, f)))
        if len(out) > limit * 4:
            break
    out.sort()
    return [p for _, p in out[:limit]]


class History:
    """Visited pages: address, title, visits, last visit. Kept in the
    plugin's data folder, readable by you only."""

    def __init__(self, path: str, limit: int = 1000):
        self.path, self.limit = path, limit
        self.items: Dict[str, Dict] = {}
        self.dirty = False
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self.items = {d["url"]: d for d in data if isinstance(d, dict) and "url" in d}
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def visit(self, url: str, title: str = "") -> None:
        if not url or url.startswith(("about:", "data:", "chrome:", "devtools:")):
            return
        d = self.items.setdefault(url, {"url": url, "title": "", "visits": 0, "last": 0})
        d["visits"] += 1
        d["last"] = int(time.time())
        if title:
            d["title"] = title
        self.dirty = True

    def title(self, url: str, title: str) -> None:
        if url in self.items and title and self.items[url].get("title") != title:
            self.items[url]["title"] = title
            self.dirty = True

    def save(self) -> None:
        self.dirty = False
        items = sorted(self.items.values(), key=lambda d: -d["last"])[:self.limit]
        tmp = self.path + ".tmp"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(items, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def clear(self) -> None:
        self.items = {}
        self.save()

    def match(self, q: str, n: int = 8) -> List[Dict]:
        """The pages q's words are all in (address or title), the most
        visited and recent first; the most recent when q is empty."""
        words = q.lower().split()
        now = time.time()

        def score(d: Dict) -> float:
            age = max(now - d["last"], 60) / 86400
            return d["visits"] / (1 + age)

        out = []
        for d in self.items.values():
            hay = (d["url"] + " " + d.get("title", "")).lower()
            if all(w in hay for w in words):
                bonus = 3 if words and re.sub(r"^https?://(www\.)?", "", d["url"].lower()).startswith(words[0]) else 1
                out.append((score(d) * bonus, d))
        out.sort(key=lambda x: -x[0])
        return [d for _, d in out[:n]]
