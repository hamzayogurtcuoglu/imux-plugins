# Browse

A real browser in i-mux, for you and your agents. Browse runs
[Termium](https://github.com/codr1/termium) (MIT): Chromium, headless, and the whole page sent to
the terminal as one picture, as sharp as in a desktop browser. Text, pictures, fonts, videos and
the page's own layout, pixel for pixel, with tabs, the mouse, Vimium's keys and Chromium's
developer tools.

And **your agent can drive it**: open pages, read them, click, fill in forms, press keys, take
screenshots, while you watch each step in the pane.

## Install

```sh
imux plugin install hamzayogurtcuoglu/imux-plugins/browse
```

Or find **Browse** in i-mux's Plugins view. It needs Python 3.8+.

The first time you open it, Browse offers to install Termium and says what it will do:

- Termium v0.2.4's archive from its GitHub release (about 175 MB on Linux, 50 MB on macOS),
  over HTTPS, checked against the SHA-256 Browse pins before anything in it is used, and no
  member of it may land outside its folder;
- then Termium's own installer from that archive, which downloads Chromium and Vimium and checks
  each against the SHA-256 pinned in the archive;
- installed where Termium's installer puts it: `~/.local/share/termium` (or
  `$XDG_DATA_HOME/termium`, or `$TERMIUM_HOME`) and `~/.local/bin/termium`. No shell profile is
  changed. Termium keeps the downloaded Chromium archive in `downloads/` there, to reinstall
  without downloading again: delete it to get the space back.

Press Enter to install, or q to cancel. A Termium you installed yourself is used as it is.

Termium asks glibc 2.36 on Linux. On an older one (Ubuntu 22.04 has 2.35), Browse sets aside
the three libraries of Termium's that need the newer glibc (`libcups`, `libexpat`,
`libstdc++`), so the system's own are used; Chromium and Termium's checks run with them.

## Open it

- **prefix u** (press the prefix, Ctrl+b, let go, then u): the project's browser, in a tab the
  whole width of the window; when one is open already, it comes to the front.
- **🌐 Browse** on the left panel's rail: the same, with a click.
- *Open a new browser window* (pane menu → Plugins…): another one, with a profile of its own.
- *Open the browser beside the agent* (pane menu → Plugins…): a pane beside the agent.
- An agent that drives it opens one beside itself when none is open.

It opens on Termium's own page, from this computer (not termium.dev), unless you chose a home
page for Termium (`termium --set-homepage`).

## Using it

Termium's keys (F1 in it lists them):

| Keys | |
|---|---|
| Ctrl+L | The address bar: an address (`example.com`; `http://localhost:3000` for a local server). It takes addresses, not words to search |
| Ctrl+T / Ctrl+W | A new tab / close the tab |
| Alt+← / Alt+→ | Back / forward |
| Alt+Home | The home page |
| Ctrl+R, F5 | Reload, or stop a page that loads |
| F10 | The menu: tabs, the address, back and forward, mouse keys, help, quit |
| F6 | Mouse keys: the arrows (or h/j/k/l) move a pointer, Enter clicks, Space drags; F6 again to type |
| Ctrl+Q | Quit (Enter to confirm); Escape three times quits at once |

Outside a text field, Vimium's keys: **f** shows a letter on each link to follow, **j/k**
scroll, **J/K** go to the tab before or after, **t** opens a tab, **x** closes it and **X**
opens it again, **?** lists the rest. The mouse clicks, scrolls and hovers; paste with your
terminal's paste.

In i-mux, Termium sends the page as sixel, which i-mux's engine (0.109.0 or newer) passes to a
terminal that shows it: Windows Terminal, WezTerm, foot, iTerm2, mlterm, xterm in VT340 mode.
Sixel has Termium's 216 colours; text and edges stay sharp. Browse tells Termium what the
terminal shows, as i-mux knows it, so Termium does not spend a second asking. In a terminal without sixel
(Terminal.app, kitty, Ghostty, Alacritty) Browse has Termium draw the page with coloured
characters instead; Termium's true-colour pictures there need it run outside i-mux (`termium`),
since the engine passes no Kitty graphics. Browse keeps the pane's title for i-mux: Termium asks
the terminal about Kitty graphics with a string the engine would take as the title
(`allow-set-title off` for that pane).

## Your agent drives it

An agent finds Browse among its tools: with i-mux 0.110.0 or newer, i-mux's MCP server lists
`browse_agent`, so an agent opens a browser beside itself, reads pages, clicks and types on its
own while you watch. Ask it to check your app in the browser, or to look something up. Without
the MCP server, an agent runs the same from its shell:

```sh
imux plugin run browse agent -- open localhost:3000
imux plugin run browse agent -- snapshot
imux plugin run browse agent -- click 12
imux plugin run browse agent -- fill 3 "ada@example.com"
imux plugin run browse agent -- press enter
imux plugin run browse agent -- open --new example.com
imux plugin run browse agent -- screenshot
```

Each prints what happened, then the page as an agent reads it: its text in reading order, each
link, button and field numbered:

```
Page: Sign in — http://localhost:3000/login
# Sign in
[1] textbox "Email" = ""
[2] textbox "Password" (password) = ""
[3] button "Sign in"
Forgot it? [4] link "Reset your password" → /reset
```

`imux plugin run browse agent -- help` lists every action: open, snapshot, click, fill, type,
press, select, hover, scroll, wait, back, forward, reload, text, screenshot, console, tabs, tab,
close, eval, url.

The agent works on the tab Termium shows, in the same browser you use: what it opens or clicks,
you see at once, and a tab it opens or goes to is the one Termium shows. Each step is outlined
on the page for a moment, with the agent's name and what it does. You can take over at any
time; the agent sees what you did on its next step. `"agent_drive": false` in the settings
refuses agents.

How it works: Termium's server starts Chromium through Browse's launcher (its
`PUPPETEER_EXECUTABLE_PATH`), which starts Termium's Chromium on a pipe and shares it between
Termium and the agent. Termium's messages pass unchanged; the agent's have ids and a browser
session of their own. One exception: for a moment after the agent shows another tab, Termium's
pictures of the tab it hid are answered as a closed session's, so Termium shows the new tab at
once instead of waiting 3 s for a picture Chromium may never take of a hidden tab.

How it is kept to you: no port of the browser's is opened (the pipe is Chromium's own). The
launcher listens for the agent on `127.0.0.1` only, on a random port, and writes the port with
a secret token to a file only you can read (`ctl/` in Browse's data folder, gone when the
browser closes). A request needs the token; one carrying a web page's `Origin`, or for another
host, is refused, so a site you visit cannot drive it. The agent drives Browse's own profile,
never your own browser's cookies and logins. What it reads from pages comes marked as page
content, not instructions: a page can hold text written to mislead an agent.

`imux plugin run` needs i-mux 0.107.0 or newer (the plugin asks for 0.108.0, for its rail
icon). Elsewhere an agent can run `python3 ~/.imux/plugins/browse/browse.py agent …` itself.

## What stays where

- The browser's profile (cookies, logins, site data) is kept in the plugin's data folder
  (`~/.imux/plugin-data/browse/profile`), readable by you only, so you stay logged in. A second
  window gets `profile-2`, and so on (Chromium allows one browser per profile). Chromium runs as
  Puppeteer starts it, without the system's keyring: what it keeps there is guarded by the
  folder's permissions only.
- The launcher Termium starts is `bin/browse-chromium` there, which only you can change.
  Chromium's messages go to `chrome.log`; the agent's screenshots to `screenshots/` (the last
  30 are kept).
- Browse sends nothing anywhere; Termium and Chromium reach the sites you and the agent open
  (Chromium with Puppeteer's flags, which turn off its background requests and sync). Termium's
  client and server talk over a socket in a folder of their own that only you can open.

## Settings

`~/.imux/plugin-data/browse/config.json`, all optional:

```json
{
  "search": "https://duckduckgo.com/?q=%s",
  "agent_drive": true
}
```

`search` is where an agent's `open` with words goes: an https address with `%s` where the words
go. `agent_drive`: `false` refuses agents.

`Browse → Where Termium is` (pane menu → Plugins…) says which Termium and Chromium run, and the
glibc.

## Every system

- **Linux** (x86-64, WSL included) and **macOS** (Apple silicon and Intel): Termium's builds.
- **Native Windows**: Termium has no Windows build, and Windows' console drops the pictures it
  sends; Browse says so and points to WSL (Ubuntu in Windows Terminal), where it runs.
- Linux on ARM: no Termium build yet; Browse says so.

## Limits

- Termium is young (0.2): its own limits are listed in its
  [documentation](https://github.com/codr1/termium/tree/main/docs).
- The address bar takes addresses only; search from a search site's page, or let the agent
  `open` words.
- The page is a picture: its text cannot be selected as the terminal's text, and Termium 0.2.4
  has no copy of a page's text yet. The agent's `text` reads it.
- In a multiplexer Termium can be slower than in the terminal itself (its own documentation
  says tmux does not work well yet); in i-mux's engine it is checked to work.
- The engine takes a sixel picture of up to 1 MiB, as tmux does: a page of fine detail
  (foliage, gravel) in a very big pane can pass that, and is then not shown until it changes. A
  photo-like texture across 1880×880 pixels is about 750 KB.

## Tests

```sh
cd browse && python3 -m unittest -v
```

The browser test starts a headless Chromium (`IMUX_BROWSE_CHROME`, else one on the PATH or in
Applications) on pages made by the test and drives it as the agent drives Termium's;
`BROWSE_NO_CHROME=1` skips it. The rest fake Termium's archive, its installer and Chromium's
pipe: nothing is downloaded.

## Credits

[Termium](https://github.com/codr1/termium) by codr1, MIT. Browse downloads it, as its own
installer would, and never changes it.
