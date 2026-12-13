# Browse

A real browser in an i-mux pane, beside your agent. Chrome (or Chromium, Edge, Brave) runs
headless and lays out the page; the pane shows its **text as text** — sharp, selectable, in the
page's colours — and its pictures and backgrounds as half-block pixels. Tabs, an address bar
with suggestions, find, zoom, a console, the mouse: it is a browser you can use, not a preview.

And it works with your agent: point at a broken button and send it, send a screenshot, send the
console's errors, send the page's text. The agent gets them as a message, typed into its pane.

## Install

```sh
imux plugin install hamzayogurtcuoglu/imux-plugins/browse
```

Or find **Browse** in i-mux's Plugins view. It needs Python 3.8+ and a Chromium browser: Google
Chrome, Chromium, Microsoft Edge or Brave, in its usual place (`Browse → Which browser it uses`
tells which one it found). Edge comes with Windows.

## Open it

- **prefix B**, or *Open the browser beside the agent* in the pane menu: a pane beside the agent.
- *Open the browser in a tab*: a tab of the project.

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

**Pages that are pictures** (maps, canvas apps, games): *Text as pixels* in Ctrl+K draws the page
as it is painted, text included.

## With your agent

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
  "fit": true
}
```

`search` must be an https address with `%s` where the words go. `zoom` is 0 (50%) to 9 (200%),
4 is 100%.

## Limits

- Pixels are half blocks: two per cell. Text is sharp; pictures are coarse, to see what is where.
- Videos play, but as coarse pixels, and without sound.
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
