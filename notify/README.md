# Notify

An [i-mux](https://github.com/hamzayogurtcuoglu/i-mux) plugin: a push notification on your phone
when an agent needs you, finishes its turn or hits its usage limit, through
[ntfy](https://ntfy.sh).

## Install

```sh
imux plugin install hamzayogurtcuoglu/imux-plugins/notify
```

Or from i-mux's Plugins view (📦 on the left panel's rail): search for "notify", or **Install
from a link…** with the address above. It needs Python 3 (`python3`, or `py` on Windows) and
i-mux 0.104.0 or newer. It runs on macOS, Linux (WSL included) and Windows.

## Set up

1. Install the ntfy app on your phone ([Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy),
   [iOS](https://apps.apple.com/app/ntfy/id1625396347)).
2. In i-mux: an agent's menu → **Plugins…** → **Notify** → **Set up notifications**. It offers
   a random topic, asks whether finished turns should notify too and whether to say the
   project's name, saves, and sends a test notification.
3. In the ntfy app, subscribe to the topic it shows (`https://ntfy.sh/imux-…`).

**Send a test notification** (Plugins… → Notify) checks it again at any time.

## What is sent

| Event | Notification |
|---|---|
| An agent asks you something | "claude needs you", "in api", high priority |
| An agent finished its turn (after 10 s or more of work) | "claude finished", "in api" |
| An agent hit its usage limit | "claude hit its limit", "in api · until 15:00" |

Only the agent's name, what happened and the project folder's name (or not, if you say so at
setup). Never a screen, a prompt, a file or a path.

## Privacy and safety

- **Whoever knows the topic can read it** on a public server such as ntfy.sh. The topic offered
  is random (`imux-` and 24 hexadecimal characters); do not pick a guessable one.
- The settings are in i-mux's data folder for the plugin (`~/.imux/plugin-data/notify/config.json`),
  readable by you only.
- Your own ntfy server works too: give its address at setup (`https://…`; plain `http` only on
  this computer). For a server or topic that needs a login, put an access token in the settings
  file as `"token": "tk_…"`: it is sent as `Authorization: Bearer`, never printed.
- A plugin runs as you. This one runs `notify.py` with Python's standard library only; read it
  before installing.

## Settings

`config.json`, written by **Set up notifications**:

```json
{
  "server": "https://ntfy.sh",
  "topic": "imux-3f9c2a7b1d4e8f60a5b2c9d1",
  "events": ["agent.needs_you", "agent.done", "limit.hit"],
  "show_project": true,
  "token": ""
}
```

To stop notifications for a while: **Disable** the plugin in the Plugins view.

## Tests

```sh
python3 test_notify.py -v
```

## License

MIT
