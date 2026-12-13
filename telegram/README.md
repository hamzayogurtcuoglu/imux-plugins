# Telegram

An [i-mux](https://github.com/hamzayogurtcuoglu/i-mux) plugin: your coding agents in a Telegram
group, one forum topic each, both ways. An agent's reply lands in its topic when it finishes, its
questions come with buttons, its usage limit rings your phone; what you write in a topic is typed
into that agent.

```
Agents (group with Topics)
├── General          📌 i-mux agents: ⏳ claude · api — busy, 💤 codex · web — idle …
├── ⏳ claude · api   ✅ claude finished: "Fixed: the loop now stops at …"
├── 🙋 codex · web    🙋 codex needs you  [1. Yes, proceed] [2. Yes, and don't ask again] [⎋ Esc]
└── ⚫ gemini · docs  (closed: the agent is gone)
```

## Install

```sh
imux plugin install hamzayogurtcuoglu/imux-plugins/telegram
```

Or from i-mux's Plugins view (📦 on the left panel's rail): search for "telegram", or **Install
from a link…** with the address above. It needs i-mux 0.105.0 or newer, Python 3 (`python3`, or
`py` on Windows) and a Telegram account. It runs on macOS, Linux (WSL included) and Windows.

## Set up

1. **Make a bot.** In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot`, give
   it a name and a username ending in `bot`. It answers with a token like `123456789:AAH…`. Keep
   it secret: whoever has it controls the bot.
2. **Run the setup.** In i-mux: an agent's menu → **Plugins…** → **Telegram** → **Set up the
   Telegram bridge**. Paste the token (it is not shown); the setup checks it with Telegram.
3. **Pair your account.** The setup prints a one-time link, `https://t.me/<your_bot>?start=…`.
   Open it with your Telegram account and press **Start**. The link works once, for 10 minutes;
   the account that opens it becomes the bot's **only operator**.
4. **Make a group with Topics.**
   - New Group in Telegram, any name.
   - The group's settings (Edit) → turn on **Topics**.
   - Add your bot to the group, then make it an **administrator** (Edit → Administrators → Add
     Admin) with:

     | Right | Why |
     |---|---|
     | **Manage Topics** | Needed: a topic per agent, its name showing the agent's state. |
     | **Pin Messages** | The pinned list of agents in General. |
     | **Delete Messages** | Only if you choose to delete (not close) the topics of gone agents. |

     Every other right can stay off. As an admin the bot sees the group's messages (bots that are
     admins skip Telegram's privacy mode), but it acts on yours only.
5. **Bind it.** Send `/bind` in the group's General topic. The setup, still waiting, takes it (only
   your `/bind`, in a group with Topics where the bot can manage topics) and says so.
6. **Choose** whether gone agents' topics are closed or deleted, whether finished replies are
   posted, whether you are rung in private, whether General keeps a pinned list. Then **Start the
   bridge now?** → yes.

Running the setup again offers to keep everything, bind another group, pair another account,
start over with another token, or change the settings.

## How it works

The bridge is a small background program (a daemon) started by the plugin. i-mux tells the plugin
when an agent finishes, asks something, hits its limit or a project opens; the plugin hands the
event to the daemon and returns at once. The daemon lists the agents (`imux panes`) every few
seconds, reads their screens (`imux read`), types into them (`imux send`), and reads your
messages from Telegram (long polling: no server, no open port). It starts with the first event
or project i-mux opens, so it comes back by itself after a reboot.

**Topics.** Each agent gets a topic named `<state> <agent> · <project folder>`; the state is an
emoji, updated as it changes (once a change held 15 s, at most every 30 s; at once for a question
or a limit). Telegram shows a small line in the topic for each rename: with `"title_states":
"alerts"` in the settings, names change only for 🙋, 🚫 and ⚫ (busy and idle stay in the pinned
list and `/status`).

| | |
|---|---|
| ⏳ | busy |
| 💤 | idle |
| 🙋 | needs you |
| 🚫 | hit its usage limit |
| ⚫ | gone (the topic is closed, or deleted if you chose so) |

A pane i-mux gives again to another agent gets a new topic; an agent i-mux brings back in another
pane of the same project (after a restart) gets its old topic back.

**When an agent finishes**, its latest reply is posted in its topic: what follows your last prompt
on its screen, without the input box, status bars, borders and spinners; prose as text, code and
tables in monospace. Only what was not posted before is posted. A reply longer than three messages
is cut, and the whole of it attached as a text file.

**When an agent asks you something**, the question is posted with the lines above it and a
button per choice (`1. Yes`, `2. Yes, and don't ask again`, `3. No`, Esc), and your phone rings in
the bot's private chat with a link to it. A button presses that choice's key in the agent, and
the message then says what was chosen, by whom and when. A button of a question that is no longer
on the agent's screen (answered in i-mux, or a newer question came) is refused. See
[Limitations](#limitations): the buttons need a newer i-mux.

**When an agent hits its usage limit**, it is said in its topic, with when it lifts if known, and
your phone rings.

**What you write in an agent's topic** is typed into it, as if you typed it in i-mux (it arrives as
`[from user] …`); a 👍 reaction says it was. While a numbered question is on the agent's screen,
text is not typed (it would land in the menu, and the Enter after it would pick the highlighted
choice): answer with a button, or `1`-`9`, `y`, `n`, `esc`, `enter`. A **photo or a file** is
saved on the computer (in the plugin's data folder, `inbox/<date>/`, up to 20 MB) and its path,
with your caption, is typed into the agent.

A message written while the bridge was not running is not typed when it comes back (if it is more
than 5 minutes old): the bridge says so, send it again if it still holds.

### Commands

In an agent's topic:

| | |
|---|---|
| `/screen` | Its screen now (the last 60 lines). |
| `/last` | Its latest reply again. |
| `/wait` | Tell me when it is idle. |
| `/esc` | Press Esc in it (stops what it is doing, on most CLIs). |
| `/help` | What the bot does. |

In General: `/status` (every agent, its state and project, with links to the topics), `/new
<agent> [project]` (starts an agent in a new tab of an open project, as i-mux's phone page does:
`/new codex api`), `/help`. In the private chat: `/status`, `/help`.

### The plugin's commands

**Plugins…** → **Telegram**: **Set up the Telegram bridge**, **Start the Telegram bridge**,
**Stop the Telegram bridge**, **Telegram bridge status** (how it is set up, whether the bridge
runs, the log's last lines). They have no keys of their own. To stop it for a while: **Stop**, then
**Disable** the plugin in the Plugins view (else the next event starts it again).

## What leaves the computer

Plainly: **the agents' screens go to Telegram's servers**, and from there to your phone. That is
the replies and questions posted, `/screen` and `/last`, the agents' names and their projects'
folder names (in topic names and the pinned list), and the files the bridge attaches (long
replies). Telegram's group chats are not end-to-end encrypted: Telegram can read them.

Before anything is sent, it goes through a filter that replaces what looks like a secret with
`[redacted]`: API keys (`sk-…`, `ghp_…`, `github_pat_…`, `AKIA…`, `xox…-`, `AIza…`, JWTs,
bot tokens…), `Bearer` tokens, `password = …`, `secret: …`, `api_key=…` and alike, passwords in
URLs, `-----BEGIN … PRIVATE KEY-----` blocks, and long random-looking values on `NAME=value`
lines. It is a filter, not a guarantee: don't use the bridge with agents whose screens show what
must never leave the computer.

Nothing else is sent anywhere: the plugin talks to `api.telegram.org` only, with no telemetry and
no update checks.

## Security

Writing to an agent is like having a shell as you on the computer. So:

- **One operator.** Only the Telegram account paired at setup is listened to, and only in the
  bound group or its private chat with the bot. Everything else is dropped without an answer
  (and one line in the log with the sender's user id): other members, other chats, channel posts,
  anonymous admins (messages "as the group"), other bots, edited messages. Each button press is
  checked again. If someone adds the bot to another chat, it leaves.
- **Setup is guarded.** The pairing code is random (`secrets`), works once, for 10 minutes, and
  only in a private chat; `/bind` is the operator's only, in a group with Topics.
- **The token** is kept in the plugin's data folder (`config.json`, readable by you only on macOS
  and Linux; on Windows in your profile, as the rest of `~/.imux`). It is never put on a command
  line, in a program's environment, in a log or in an error: the Bot API puts it in its URLs, so
  every error is scrubbed of it.
- **Files** from Telegram are only saved, never opened or run: their names are cleaned (no folder,
  no leading dot, no device names), they never replace an existing file, and they are cut off at
  the size limit.
- **The log** (`daemon.log`) has one short line per thing done ("typed a message (17
  characters)"), never a message's text or a screen.
- i-mux's own guards still apply to what is typed: the agent bus must be on, a message is limited
  to `bus.max_message_bytes`, and with `bus.confirm = true` each message waits for your OK in i-mux.

## Settings

`config.json` in the plugin's data folder (`~/.imux/plugin-data/telegram/`), written by the setup.
Besides the bot, operator and group, it has:

| Key | Default | |
|---|---|---|
| `on_gone` | `"close"` | `"close"` or `"delete"` a gone agent's topic. |
| `post_done` | `true` | Post an agent's reply when it finishes. |
| `ring` | `true` | Ring you in private when an agent needs you or hits its limit. |
| `ring_on_done` | `false` | ... and when it finishes. |
| `dashboard` | `true` | The pinned list of agents in General. |
| `screen_lines` | `60` | Lines `/screen` shows. |
| `max_messages` | `3` | Messages a reply may take before it is cut (and attached whole). |
| `max_file_mb` | `20` | Largest photo or file taken (Telegram's own limit for bots is 20 MB). |
| `poll_seconds` | `5` | How often the agents are listed. |
| `topic_icons` | `true` | A colored icon per agent CLI on new topics. |
| `title_states` | `"all"` | `"all"` states in topic names, or `"alerts"`: only 🙋 🚫 ⚫ (fewer renames). |

The bridge takes a change of these at once; a change of the bot, operator or group restarts it.

## Limitations

- **Answering a question with a button, `/esc`, `1`-`9`, `y`, `n`, `enter` need i-mux to press a
  key for a plugin**, which it cannot do yet: `imux send` always types a message (it puts
  `[from user] ` before it and pastes it) and refuses an empty one. Until i-mux has a command for
  it (the bridge looks for `imux keys <pane> <key>`), questions are posted with their choices and
  without buttons, and you answer them in i-mux. Everything else works.
- The reply is read from the agent's **screen**: a reply longer than the screen's last 200 lines
  is cut at its start, and the chrome is recognized by heuristics made for Claude Code, Codex,
  Gemini CLI and alike; an unusual screen may keep a status line or lose one.
- Telegram limits a group to about 20 messages a minute: the bridge queues messages, renames
  topics and edits the pinned list only when the group has room, and waits when Telegram asks.
- One group and one operator per i-mux; a bot can be read by one program at a time, so do not run
  two bridges (two computers) with one bot.

## Troubleshooting

- **Nothing happens.** Plugins… → Telegram → **Telegram bridge status**: is it set up, does the
  bridge run, what does the log say? **Start the Telegram bridge** starts it.
- **"another program reads this bot's updates (409)"**: another bridge (another computer?) uses
  this bot, or a webhook was set. Stop the other one; the setup takes a webhook off.
- **No topics appear.** The bot must be an admin with **Manage Topics**, in a group with Topics on.
  The bridge rings you in private when it cannot write to the group, and checks again every few
  minutes.
- **A topic was deleted by hand**: the next message for that agent makes it again.
- **"Not typed: … rate limit"**: i-mux allows 20 messages a minute from the command line
  (`bus.rate_per_minute`).
- The log: `~/.imux/plugin-data/telegram/daemon.log` (kept under 2 MB). The events' own output is
  in `~/.imux/plugin-data/telegram/log`.

## Files

In `~/.imux/plugin-data/telegram/`: `config.json` (settings and token), `state.json` (topics,
the last update read; no message text), `daemon.log`, `daemon.pid`, `daemon.lock`, `spool/`
(events waiting for the daemon, a few seconds at most), `inbox/` (files you sent). Removing the
plugin removes them.

## Tests

```sh
cd telegram && python3 -m unittest -v
```

They run against a fake Telegram server on 127.0.0.1 and a fake `imux`; they never reach Telegram
or your i-mux.

## License

MIT
