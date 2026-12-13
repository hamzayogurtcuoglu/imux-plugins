"""tgbridge: the Telegram plugin's modules (Python 3.8+, standard library only).

  util      paths, settings, state, the log, the token scrubber
  redact    removes secrets from text before it leaves the computer
  screen    reads an agent's screen: its last reply, a waiting question
  api       the Telegram Bot API client and its rate limiter
  imux      the `imux` command line
  bridge    what the bridge does with updates and events
  daemon    the long-running process: lock, start, stop, spool
  pairing   setup: the token, the operator's pairing, the group's binding
"""

VERSION = "0.1.0"
