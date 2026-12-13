# Reviewr

An [i-mux](https://github.com/hamzayogurtcuoglu/i-mux) plugin: review an agent's changes like a pull request, then send the comments back to it.

- **Review changes** (prefix R) writes the project's changes, `git diff HEAD` and the new files,
  to a review file and opens it in i-mux's editor beside the agent.
- Write comments on lines that start with `>`, under the lines they are about. A comment above
  a file's first `@@` is about the whole file; one above the first file is about all the changes.
- **Send review** (Plugins… → Reviewr → Send review) sends the comments to the agent as one
  message, each with its file, line and the line itself, then clears them from the review file.

```diff
diff --git a/src/app.py b/src/app.py
--- a/src/app.py
+++ b/src/app.py
@@ -10,4 +10,5 @@ def main():
     setup()
-    run(1)
+    run(2)
> Why 2? The limit is 1 everywhere else.
+    log("done")
```

Reviewing again keeps the comments you have not sent, under the same lines. A review too long for
one message is written beside the review file, and the agent is asked to read it.

## Install

```sh
imux plugin install hamzayogurtcuoglu/imux-plugins/reviewr
```

Or from i-mux's Plugins view (📦 on the left panel's rail): search for "reviewr", or **Install
from a link…** with the address above. It needs i-mux 0.104.0 or newer, Python 3 (`python3`, or
`py` on Windows) and git. It runs on macOS, Linux (WSL included) and Windows.

Installed from its old address, `hamzayogurtcuoglu/i-mux/plugins/reviewr` (i-mux 0.104.0)? Remove
it and install it from this one: `imux plugin remove reviewr`, then the command above.

## Writing one like it

Reviewr is a plain example of the plugin API ([docs/PLUGINS.md](https://github.com/hamzayogurtcuoglu/i-mux/blob/main/docs/PLUGINS.md)):
`imux-plugin.toml` declares two commands that run in the background, and `reviewr.py` does its
work through `imux edit`, `imux panes --json`, `imux send` and `imux notify`, with the variables
i-mux gives a plugin (`IMUX_BIN`, `IMUX_PANE`, `IMUX_PROJECT`, `IMUX_SESSION`,
`IMUX_PLUGIN_DATA`). Its tests: `python3 -m unittest` in this folder.

## License

MIT
