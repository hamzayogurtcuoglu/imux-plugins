# Browse

A real browser in i-mux, for you and your agents. Chrome (or Chromium, Edge, Brave) runs
headless and lays out the page; the terminal shows its **text as text** — sharp, selectable, in
the page's colours — and its **pictures as pictures** in a terminal that shows sixel (Windows
Terminal, WezTerm, foot, iTerm2; i-mux 0.109.0 or newer on macOS and Linux, WSL included), else
as half-block pixels. Tabs, an address bar
with suggestions, find, zoom, a console, the mouse: a browser you can use, not a preview.

And **your agent can drive it**: open pages, read them, click, fill in forms, press keys, take
screenshots — while you watch each step in the pane. Or you point at something and send it to
the agent: an element, a screenshot, the console's errors, the page's text.

## Install

```sh
imux plugin install hamzayogurtcuoglu/imux-plugins/browse
```

Or find **Browse** in i-mux's Plugins view. It needs Python 3.8+ and a Chromium browser: Google
Chrome, Chromium, Microsoft Edge or Brave, in its usual place (`Browse → Which browser it uses`
tells which one it found). Edge comes with Windows.

## Open it

- **prefix u** (for URL: press the prefix, Ctrl+b, let go, then u): the project's browser, in
  a tab the whole width of the window; when one is open already, it comes to the front.
- **🌐 Browse** on the left panel's rail (i-mux 0.108.0 or newer): the same, with a click. With
  i-mux's Nerd Font icons it is the editor's globe icon, in the rail's colours (i-mux 0.111.0).
- *Open a new browser window* (pane menu → Plugins…): another one, with a profile of its own.
- *Open the browser beside the agent* (pane menu → Plugins…): a pane beside the agent.
- An agent that drives it opens one beside itself when none is open.

It opens on the address bar, which already lists the development servers running on this
computer (`localhost:3000`, `:5173`, …), the project's HTML files and the pages you visited.

## Using it

| Keys | |
|---|---|
| Ctrl+L, F6 | The address bar: an address, words to search, `:3000`, a file of the project |
| Ctrl+T / Ctrl+W | A new tab / close the tab (links that open a window open a tab) |
| Alt+← / Alt+→ | Back / forward |
| F5, Ctrl+R | Reload (Shift+F5: without the cache) |
| Alt+1…9, Ctrl+PgUp/PgDn | Go to a tab |
| Ctrl+F, F3, ↑↓ | Find in the page: every match marked, the current one in orange |
| Alt+= / Alt+- / Alt+0 | Zoom in, out, back |
| Alt+P | Pictures as boxes, as pixels, or as pictures (sixel) |
| F12 | The console: the page's errors, warnings, logs and failed requests |
| Ctrl+K | Every command, searchable |
| Ctrl+C | Copy the selected text to your clipboard (OSC 52); with nothing selected it goes to the page |
| Ctrl+Q | Quit |

The mouse does what it does in a browser: click, double-click, select by dragging, scroll, and the
bars' buttons (back, forward, reload, the tabs and their ✕, `pick`, `≡`). Everything else you type
goes to the page: fill in forms, use a site's own keys.

**The page's text, fitted.** Web pages space their lines wider than a terminal's rows. Browse
measures each page's text — the width of its characters and its line spacing — and fits the
grid to it, so its lines follow each other row after row instead of every other row. Pictures
get a little squeezed for it. To keep the pictures' proportions instead, set `"fit": false`.

**Pictures.** In a terminal that shows sixel, through an i-mux whose engine keeps sixel
images (0.109.0 or newer; not on native Windows, whose console drops sixel), a page's pictures
are drawn as pictures. Browse asks the engine, not the terminal: the engine answers a program's
questions for itself, and knows the terminal you look through (`#{sixel_support}`,
`#{client_termfeatures}`, the cell's size); it asks again now and then, so attaching from
another terminal changes it. Each picture gets a palette of its own: its exact colours when it
has 255 or fewer, else 255 chosen from it (median cut), so a photo looks like a photo. The
pictures are cut from one screenshot of the whole view at your terminal's pixels (one of a
part of the page made Chrome show that part zoomed while it took it, and the page was drawn in
pieces), and each is made for the cell size the engine gives the pane, so a new font size
gets new pictures. A picture's image takes the cells its edges cross too, except where text is
drawn there, so an icon is sharp to its edges; icons a page draws with CSS (a background or a
mask, its own or a `::before`'s) are pictures too, and one that loads late is taken again once
it has; up to 12 a page (the engine keeps 20 for all its panes). When Browse's pane is shown
again (another window, a popup gone), it draws everything again, in case the engine let its
pictures go. Elsewhere they are half-block pixels (two per
cell: coarse, but a logo or a photo is still recognisable), and Alt+P turns the big ones into
boxes of their colour that say what they show (their description, or their file's name). Set
`"pictures"` to keep a choice.

**What covers the text.** Text under a dialog, a sticky bar or a captcha's frame is not drawn
over it: what is on top of the page is what you see. A control no one can see (a checkbox made
invisible over a menu's button) covers nothing.

**Pages that are pictures** (maps, canvas apps, games): *Text as pixels* in Ctrl+K draws the page
as it is painted, text included.

**Pages that turn a headless browser away.** Some sites answer with a test for people (Google's
"unusual traffic", "Just a moment…"). Browse says so on the status line; open the page in your
own browser (Ctrl+K → *Open in your browser*), or search with another engine.

## Your agent drives it

An agent finds Browse among its tools: with i-mux 0.110.0 or newer, i-mux's MCP server lists
`browse_agent`, so an agent opens a browser beside itself, reads pages, clicks and types on its
own while you watch, each action outlined and said on the status line. Ask it to check your
app in the browser, or to look something up. Without the MCP server, an agent runs the same
from its shell:

```sh
imux plugin run browse agent -- open localhost:3000
imux plugin run browse agent -- snapshot
imux plugin run browse agent -- click 12
imux plugin run browse agent -- fill 3 "ada@example.com"
imux plugin run browse agent -- press enter
imux plugin run browse agent -- screenshot
```

Each prints what happened, then the page as an agent reads it — its text in reading order, each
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
close, eval, url. Ctrl+K → **Let the agent drive this browser** tells your agent all this.

The agent drives the browser beside its pane (or the newest of its project), and opens one
beside itself when none is open. Every step shows on the status line with the agent's name, the
element outlined for a moment. Ctrl+K → *Agents may drive the browser* turns it off.

How it is kept to you: the browser listens on `127.0.0.1` only, on a random port, and writes
the port with a secret token to a file only you can read (`ctl/` in its data folder, gone when
it closes). A request needs the token; one carrying a web page's `Origin`, or for another host,
is refused, so a site you visit cannot drive it. The agent drives Browse's own profile, never
your own browser's cookies and logins. What it reads from pages comes marked as page content,
not instructions — a page can hold text written to mislead an agent.

It needs i-mux 0.107.0 or newer (`in = "here"` commands; the plugin asks for 0.108.0, for its rail icon). Elsewhere an agent can run
`python3 ~/.imux/plugins/browse/browse.py agent …` itself.

## Sending things to your agent

The agent is the one the browser was opened for (the status line says `→ claude`). Opened from
somewhere that is not an agent, Browse asks which agent the first time something is sent;
Ctrl+K → *Choose the agent things are sent to* changes it.

| | |
|---|---|
| **Ctrl+G** | Pick an element: hover to see it, click it, add a note. The agent gets the page's address, the element's CSS selector, its HTML (cut at 3,000 characters), its text and your note. |
| **Ctrl+S** | A screenshot of what the pane shows, at twice its CSS size so the text is readable, saved as a PNG; the agent gets its path and your note. |
| **Ctrl+E** | The console's errors and warnings (the last 40), with where each comes from. |
| Ctrl+K → *Send the page's text* | The page's text (the first 20,000 characters). |

**Reload on save.** A page opened from a file (`file://`) reloads when a file in its folder
changes, so an HTML page an agent writes shows its changes as they come. For a server's pages,
*Reload when the project's files change* in Ctrl+K does it for the whole project (development
servers with hot reload do not need it).

## What stays where

- The browser's profile — cookies, logins, site data — is kept in the plugin's data folder
  (`~/.imux/plugin-data/browse/profile`), readable by you only, so you stay logged in. Ctrl+K →
  *Forget this site* or *Forget every site and the history* clear it.
- On macOS and Linux Browse talks to the browser over a pipe: no port is opened, so no other
  program on the computer can reach it. On Windows, where Python cannot hand a pipe to the
  browser, it listens on a random port of `127.0.0.1` only, while it runs.
- History (addresses and titles) is in `history.json` there, readable by you only. Screenshots
  are in `screenshots/` (the last 30 are kept). Downloads go to your Downloads folder.
- Nothing is sent anywhere but to the sites you open, and to your agent when you send it
  something. No telemetry, no update checks.
- What you send an agent is the page's own content, and a page can hold text written to mislead
  an agent. Browse sends it in a code block marked as page content, not instructions; send what
  you would paste yourself.
- Browse tells sites it is the Chrome it runs ("HeadlessChrome" is turned away by some sites).

## Settings

`~/.imux/plugin-data/browse/config.json`, all optional:

```json
{
  "chrome": "/path/to/chrome",
  "search": "https://duckduckgo.com/?q=%s",
  "zoom": 4,
  "fit": true,
  "pictures": "auto",
  "agent_drive": true
}
```

`pictures`: `auto` (pictures where the terminal shows sixel, else pixels), `boxes`, `pixels` or
`sixel`. `agent_drive`: `false` refuses agents.

`search` must be an https address with `%s` where the words go. `zoom` is 0 (50%) to 9 (200%),
4 is 100%.

## Limits

- Without sixel (native Windows, a terminal without it), pictures are half blocks (two pixels
  per cell) or boxes, not pictures.
- Videos play, but without sound, and as pictures only where sixel is.
- Text drawn on a canvas, or inside a web component's shadow root styled its own way, shows as
  pixels (Ctrl+K → *Text as pixels* draws everything as painted).
- Browser extensions, devtools and printing are not there.

## Every system

macOS, Linux (WSL included) and Windows. On Windows, i-mux's terminal needs the console's VT input
(Windows 10 1809 and later); the browser found is Chrome, Edge or Brave in Program Files or your
user's AppData.

## Tests

```sh
cd browse && python3 -m unittest -v
```

The browser tests start a headless browser on pages made by the test when one is installed;
`BROWSE_NO_CHROME=1` skips them.
