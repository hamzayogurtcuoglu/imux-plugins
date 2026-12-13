#!/usr/bin/env python3
"""A stand-in for `imux` in the tests: scripted agents and screens, every
call recorded. Its script is the JSON file named by FAKE_IMUX:

  {"panes": [...], "screens": {"%3": "..."}, "keys": true, "fail": {"send": "why"}}

Each call is appended to FAKE_IMUX + ".log", one JSON line: argv and stdin.
"""

import json
import os
import sys


def main(argv):
    state_file = os.environ["FAKE_IMUX"]
    with open(state_file, encoding="utf-8") as f:
        st = json.load(f)
    cmd = argv[1] if len(argv) > 1 else "help"
    stdin = ""
    if cmd == "send" and "-" in argv[2:]:
        stdin = sys.stdin.buffer.read().decode("utf-8")
    with open(state_file + ".log", "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": argv[1:], "stdin": stdin}) + "\n")
    if cmd in st.get("fail", {}):
        sys.stderr.write("imux: %s\n" % st["fail"][cmd])
        return 1
    out = sys.stdout
    if cmd == "help":
        out.write("Commands:\n  panes     List panes.\n  read      Print a pane.\n  send      Send a message.\n")
        if st.get("keys"):
            out.write("  keys      Press keys in a pane.\n")
        return 0
    if cmd == "panes":
        out.write(json.dumps(st.get("panes", [])))
        return 0
    known = {p["pane"] for p in st.get("panes", [])}
    if cmd in ("read", "send", "keys"):
        pane = argv[2]
        if pane not in known:
            sys.stderr.write("imux: no such pane: %s\n" % pane)
            return 1
        if cmd == "read":
            out.buffer.write(st.get("screens", {}).get(pane, "").encode("utf-8"))
        return 0
    if cmd in ("tab", "notify", "wait"):
        return 0
    sys.stderr.write("imux: unknown command %s\n" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
