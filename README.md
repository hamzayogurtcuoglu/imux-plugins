# i-mux plugins

Plugins for [i-mux](https://github.com/hamzayogurtcuoglu/i-mux), one folder each. i-mux's Plugins
view (📦 on the left panel's rail) lists each of them under **DISCOVER**; or install one from a
terminal:

| Plugin | What it does | Install |
|---|---|---|
| [Notify](notify) | A push notification on your phone ([ntfy](https://ntfy.sh)) when an agent needs you, finishes its turn or hits its usage limit. | `imux plugin install hamzayogurtcuoglu/imux-plugins/notify` |
| [Reviewr](reviewr) | Review an agent's changes like a pull request in i-mux's editor, then send your comments back to it. | `imux plugin install hamzayogurtcuoglu/imux-plugins/reviewr` |
| [Browse](browse) | A real browser in i-mux: [Termium](https://github.com/codr1/termium) draws each page as one sharp picture, Chromium as on the desktop, with tabs, the mouse and Vimium's keys. Your agent drives it — opens, reads, clicks, fills in forms — while you watch. | `imux plugin install hamzayogurtcuoglu/imux-plugins/browse` |
| [Telegram](telegram) | Your agents in a Telegram group with a topic each: their replies, questions and limits there, your answers and files typed back. | `imux plugin install hamzayogurtcuoglu/imux-plugins/telegram` |

They need i-mux 0.104.0 or newer (Telegram: 0.105.0, Browse: 0.108.0) and Python 3 (`python3`, or
`py` on Windows). They run on macOS, Linux (WSL included) and Windows; Browse on macOS and Linux
x86-64 (WSL included), where it installs Termium and its Chromium after asking.

A plugin runs as you, with your files and your access: read what it runs before you install it
(i-mux shows it, and each folder's README says what it sends where).

## A collection

This repository is an i-mux plugin collection: it has the topics `imux-plugin` and
`imux-plugin-collection`, and each folder at its top with an `imux-plugin.toml` is a plugin. How
to write one: [docs/PLUGINS.md](https://github.com/hamzayogurtcuoglu/i-mux/blob/main/docs/PLUGINS.md).

## Tests

Each folder has its own, with Python's standard library:

```sh
cd notify && python3 -m unittest -v
cd reviewr && python3 -m unittest -v
cd telegram && python3 -m unittest -v
cd browse && python3 -m unittest -v
```

CI runs them on Linux, macOS and Windows.

## License

MIT
