"""Termium draws the page (D204): finding it, installing the release Browse
pins, and the environment Browse runs it in.

Termium (https://github.com/codr1/termium, MIT) is a Go client in the pane, a
Node server and Chromium through Puppeteer; it sends the whole page as one
picture (Kitty graphics or sixel). Browse installs it with Termium's own
steps when none is installed, after asking: the archive over HTTPS, checked
against the SHA-256 pinned here, no member outside its folder, then the
archive's `termium --install-bundle`, which fetches Chromium and Vimium and
checks them against the archive's own bundle.json."""

import hashlib
import json
import os
import platform as _platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

VERSION = "v0.2.4"
SHA256 = {
    "linux-amd64": "1f4d9ef2b19533d1429be98df6020af2f149ef20e685db77e7402f7544fad175",
    "darwin-arm64": "1230a1956163bf66ed29de551434245fd8bc7f24e102c46517be4d5b0364a64f",
    "darwin-amd64": "f73a92f9904570fe1913469e6cc478d85af473b30491481d7ae812d8e306bd1b",
}
URL = "https://github.com/codr1/termium/releases/download/%s/termium-%s.tar.gz"
SIZE = {"linux-amd64": 175, "darwin-arm64": 49, "darwin-amd64": 50}  # MB, the archive (Chromium comes after)
HOME_PAGE = "about:termium"  # Termium's own page, on this computer: not termium.dev
_GLIBC = re.compile(rb"GLIBC_2\.(\d+)")


class Unavailable(Exception):
    """Termium cannot run or be installed here; said to the person as it is."""


class Termium:
    """An installed Termium: root holds bin/termium, the server, its Node and
    the Chromium its bundle.json names."""

    def __init__(self, root: str, manifest: Dict):
        self.root = root
        self.version = str(manifest.get("version") or "")
        self.client = os.path.join(root, "bin", "termium")
        self.server = os.path.join(root, "server", "dist", "src", "server.js")
        self.node = os.path.join(root, "runtime", "bin", "node")
        self.browser = os.path.join(root, *_parts(str(manifest.get("browser") or "")))  # bundle.json's "a/b"
        self.lib = os.path.join(root, "lib")
        self.fonts = os.path.join(root, "fonts.conf")


def platform() -> Optional[str]:
    """Termium's name for this system, or None where it has no build."""
    machine = _platform.machine().lower()
    if sys.platform.startswith("linux") and machine in ("x86_64", "amd64"):
        return "linux-amd64"
    if sys.platform == "darwin":
        return "darwin-arm64" if machine in ("arm64", "aarch64") else "darwin-amd64"
    return None


def _executable(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def load(root: str) -> Optional[Termium]:
    """The Termium installed at root, or None when it is not a whole one."""
    try:
        with open(os.path.join(root, "bundle.json"), encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError):
        return None
    browser = str(manifest.get("browser") or "") if isinstance(manifest, dict) else ""
    if not browser or os.path.isabs(browser) or ".." in browser.replace("\\", "/").split("/"):
        return None
    if platform() and manifest.get("platform") not in (None, platform()):
        return None
    t = Termium(root, manifest)
    if not (_executable(t.client) and _executable(t.node) and _executable(t.browser) and os.path.isfile(t.server)):
        return None
    return t


def homes(env=None) -> List[str]:
    """Where Termium's installer puts it, in its order: $TERMIUM_HOME, else
    $XDG_DATA_HOME/termium, else ~/.local/share/termium."""
    env = os.environ if env is None else env
    if env.get("TERMIUM_HOME"):
        return [env["TERMIUM_HOME"]]
    home = env.get("HOME") or os.path.expanduser("~")
    data = env.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return [os.path.join(data, "termium")]


def find(env=None) -> Optional[Termium]:
    """The installed Termium: the installer's current version, else the one
    the `termium` on the PATH is."""
    env = os.environ if env is None else env
    for home in homes(env):
        t = load(os.path.realpath(os.path.join(home, "current")))
        if t:
            return t
    exe = shutil.which("termium", path=env.get("PATH"))
    if exe:
        return load(os.path.dirname(os.path.dirname(os.path.realpath(exe))))
    return None


# --- installing ---------------------------------------------------------------------

def glibc() -> Optional[Tuple[int, int]]:
    """This system's glibc (2, 35), or None (macOS, musl)."""
    try:
        v = os.confstr("CS_GNU_LIBC_VERSION") or ""
    except (AttributeError, ValueError, OSError):
        return None
    m = re.match(r"glibc (\d+)\.(\d+)", v)
    return (int(m.group(1)), int(m.group(2))) if m else None


def needs(path: str) -> Optional[Tuple[int, int]]:
    """The newest glibc a library names (its GLIBC_2.n symbol versions)."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    found = [int(m) for m in _GLIBC.findall(data)]
    return (2, max(found)) if found else None


def set_aside(lib: str, have: Tuple[int, int]) -> List[str]:
    """Removes from lib the bundled libraries that need a newer glibc than
    have, so the system's own are loaded (Termium asks glibc 2.36; Ubuntu
    22.04 has 2.35). Returns their names."""
    gone = []
    try:
        names = sorted(os.listdir(lib))
    except OSError:
        return gone
    for name in names:
        path = os.path.join(lib, name)
        if ".so" not in name or os.path.islink(path) or not os.path.isfile(path):
            continue
        n = needs(path)
        if n and n > have:
            os.remove(path)
            gone.append(name)
    return gone


def _parts(path: str) -> List[str]:
    return [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]


def _absolute(path: str) -> bool:
    path = path.replace("\\", "/")
    return path.startswith("/") or bool(re.match(r"^[A-Za-z]:", path))


def _safe(tar: tarfile.TarFile) -> None:
    """Refuses an archive with a member that could land outside its folder:
    an absolute name or a `..` in one, a name given twice, a member under a
    link, a symbolic link whose target is absolute, climbs above the folder
    or climbs after going down (only `../` first, then names: so a chain of
    links cannot climb out either), a hard link to anything but a file before
    it, or a special file. Termium's release has four links, all `../` then
    names, inside it."""
    seen: Dict[str, str] = {}
    links = set()
    for m in tar.getmembers():
        parts = _parts(m.name)
        if not parts and m.isdir() and not _absolute(m.name):
            continue  # "./", the folder itself
        if not parts or _absolute(m.name) or ".." in parts:
            raise Unavailable("the archive has an unsafe path: %s" % m.name)
        key = "/".join(parts)
        if key in seen:
            raise Unavailable("the archive names a member twice: %s" % m.name)
        if any("/".join(parts[:i]) in links for i in range(1, len(parts))):
            raise Unavailable("the archive has a member under a link: %s" % m.name)
        if m.issym():
            target = _parts(m.linkname)
            ups = 0
            while ups < len(target) and target[ups] == "..":
                ups += 1
            if _absolute(m.linkname) or ".." in target[ups:] or ups > len(parts) - 1:
                raise Unavailable("the archive has a link out of it: %s" % m.name)
            links.add(key)
            kind = "link"
        elif m.islnk():
            if _absolute(m.linkname) or seen.get("/".join(_parts(m.linkname))) != "file":
                raise Unavailable("the archive has a hard link to no file in it: %s" % m.name)
            links.add(key)
            kind = "link"
        elif m.isfile():
            kind = "file"
        elif m.isdir():
            kind = "dir"
        else:
            raise Unavailable("the archive has a special file: %s" % m.name)
        seen[key] = kind


def extract(archive: str, dest: str) -> None:
    """The archive's members, checked first (_safe), into dest. Python's
    "data" filter is not used: before 3.10.13 and 3.11.5 (Ubuntu 22.04's
    3.10.12 among them) it took a link's target from the archive's top, not
    from the link's folder, and refused Termium's own
    node_modules/termium-server -> ../server. The "tar" filter still drops
    setuid bits and refuses a member whose path, links followed, leaves dest."""
    with tarfile.open(archive, "r:gz") as tar:
        _safe(tar)
        if hasattr(tarfile, "tar_filter"):
            tar.extractall(dest, filter="tar")
        else:  # a Python without filters: the members were checked above
            tar.extractall(dest)


class _HTTPSOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise Unavailable("the download was sent to a non-HTTPS address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str, path: str, progress: Callable[[int], None] = lambda n: None) -> str:
    """Downloads url (HTTPS only, redirects too) to path; its SHA-256."""
    if not url.lower().startswith("https://"):
        raise Unavailable("not an HTTPS address: %s" % url)
    opener = urllib.request.build_opener(_HTTPSOnly)
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "imux-browse"})
    with opener.open(req, timeout=60) as r, open(path, "wb") as f:
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            progress(done)
    return h.hexdigest()


def install(say: Callable[[str], None], fetch: Callable[..., str] = download, env=None) -> Termium:
    """Installs the pinned Termium as its installer would, for this user:
    Termium's own folder (homes()) and ~/.local/bin/termium; no shell
    profile is edited."""
    plat = platform()
    if plat not in SHA256:
        raise Unavailable("Termium has no build for this system (it runs on Linux x86-64 and macOS)")
    env = dict(os.environ if env is None else env)
    work = tempfile.mkdtemp(prefix="termium-install-")
    try:
        archive = os.path.join(work, "termium-%s.tar.gz" % plat)
        say("Downloading Termium %s for %s (about %d MB; Chromium follows)…" % (VERSION, plat, SIZE.get(plat, 100)))
        digest = fetch(URL % (VERSION, plat), archive)
        if digest != SHA256[plat]:
            raise Unavailable("the download's SHA-256 is not the one Browse expects: nothing was installed")
        say("Checked. Unpacking…")
        app = os.path.join(work, "app")
        os.makedirs(app)
        extract(archive, app)
        os.remove(archive)
        if not _executable(os.path.join(app, "bin", "termium")):
            raise Unavailable("the archive has no Termium in it")
        have = glibc() if plat.startswith("linux") else None
        if have:
            gone = set_aside(os.path.join(app, "lib"), have)
            if gone:
                say("This system's glibc is %d.%d: its own %s used instead of Termium's." % (have + (", ".join(gone),)))
        env.update(TERMIUM_INSTALL_SHA256=SHA256[plat], TERMIUM_NO_MODIFY_PATH="1")
        r = subprocess.run([os.path.join(app, "bin", "termium"), "--install-bundle"], stdin=subprocess.DEVNULL, env=env)
        if r.returncode != 0:
            raise Unavailable("Termium's installer stopped (exit %d)" % r.returncode)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    t = find(env)
    if t is None:
        raise Unavailable("Termium was installed but is not where its installer puts it")
    return t


# --- running it ---------------------------------------------------------------------

def environment(t: Termium, launcher: str, data: str, base=None) -> Dict[str, str]:
    """The environment Termium runs in: its server from its own file (so it
    starts Chromium through PUPPETEER_EXECUTABLE_PATH, Browse's launcher),
    its own Node first on the PATH, and on Linux its libraries and fonts, as
    its own launcher sets them."""
    env = dict(os.environ if base is None else base)
    env["TERMIUM_SERVER"] = t.server
    env["PATH"] = os.path.dirname(t.node) + os.pathsep + env.get("PATH", "")
    env["PUPPETEER_EXECUTABLE_PATH"] = launcher
    env["PUPPETEER_SKIP_DOWNLOAD"] = "true"
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = t.lib
        env["FONTCONFIG_FILE"] = t.fonts
    env["IMUX_BROWSE_CHROME"] = t.browser
    env["IMUX_BROWSE_DATA"] = data
    return env


def chosen_home(env=None) -> bool:
    """Whether the person chose Termium's home page (TERMIUM_HOMEPAGE, or
    `termium --set-homepage`, saved in its settings.json): then it is theirs."""
    env = os.environ if env is None else env
    if env.get("TERMIUM_HOMEPAGE"):
        return True
    home = env.get("HOME") or os.path.expanduser("~")
    if sys.platform == "darwin":
        folder = os.path.join(home, "Library", "Application Support", "termium")
    else:
        folder = os.path.join(env.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "termium")
    try:
        with open(os.path.join(folder, "settings.json"), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(saved, dict) and any(k.lower() == "homepage" and v for k, v in saved.items())


def args(url: str = "", env=None, renderer: str = "") -> List[str]:
    """Termium's arguments: no splash, and its own page on this computer as
    the home page (not termium.dev) unless the person chose one. renderer,
    when known: "sixel" (Termium then skips its second of asking the
    terminal), or "tcell", the page in coloured characters for a terminal
    that shows no sixel."""
    home = [] if chosen_home(env) else ["--homepage", HOME_PAGE]
    draw = ["--renderer", renderer] if renderer else []
    return ["--splash", "NONE"] + home + draw + ([url] if url else [])
