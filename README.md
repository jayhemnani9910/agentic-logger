<div align="center">

# agentic-logger

<img src="docs/demo.gif" alt="Finding a copied screenshot by meaning, seeing what happened around it, then the commands that failed" width="100%" />

**Searchable history of your clipboard, windows and shell commands, on your own machine.**

[![CI](https://github.com/jayhemnani9910/agentic-logger/actions/workflows/ci.yml/badge.svg)](https://github.com/jayhemnani9910/agentic-logger/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/jayhemnani9910/agentic-logger)](https://github.com/jayhemnani9910/agentic-logger/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.11](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

[Install](#install) · [What it captures](#what-it-captures) · [How it works](#how-it-works) · [Privacy](#privacy) · [Contributing](CONTRIBUTING.md)

</div>

## Install

Needs Docker with Compose v2.

```bash
git clone https://github.com/jayhemnani9910/agentic-logger && cd agentic-logger && ./setup.sh
```

The dashboard is now at <http://localhost:3000>.

To update later, run `git pull && ./setup.sh`. The pull alone is not enough: the containers have to be rebuilt too. Then stop and start `./capture.sh`, unless it starts by itself at login. Before you go back to a version older than this one, run `docker compose exec postgres psql -U postgres agentic_logger -c 'DROP EXTENSION vector CASCADE'`, or its database refuses to save anything. Nothing is lost by it: this version fills the search in again.

## Start capturing

Capture runs on your machine, outside Docker, so it can see your desktop. Needs [uv](https://docs.astral.sh/uv/) or Python 3.11 with `venv`. Most systems have a newer Python by now; uv fetches 3.11 by itself.

```bash
./capture.sh
```

The first run installs its dependencies, which takes a few minutes. Copy something, run a command, then open the dashboard.

To start capture by itself whenever you log in, run `./capture.sh autostart on` (needs systemd and a desktop that starts `graphical-session.target`, such as GNOME or KDE). Capture then begins about ten seconds after the login. `./capture.sh autostart off` undoes it.

To stop saving for a while, for example before typing a password, run `./capture.sh pause`, and `./capture.sh resume` after (it waits a few seconds, so anything copied during the pause stays unsaved). Nothing copied, opened or run in between is saved, and a pause lasts across restarts. The edges are under [Known limits](#known-limits).

For summaries and tags, install [Ollama](https://ollama.com) and pull the default model:

```bash
ollama pull qwen3.5:4b
```

Everything else works without it. Copies of the last 30 days saved while Ollama was off get their summary later, once it is running.

## What it captures

| What | How | Needs on Linux |
|---|---|---|
| Clipboard text | Checked once a second | `xclip` on X11 and GNOME, `wl-clipboard` on KDE, sway and other Wayland desktops, with `xclip` too if your password manager is an X program (its mark is only seen there) |
| Copied images | Text read with OCR, image kept on disk and shown in the dashboard. An image that cannot be read is not saved, because it cannot be checked for passwords | `tesseract-ocr` (Fedora: `tesseract` and `tesseract-osd`, Arch: `tesseract`, `tesseract-data-eng` and `tesseract-data-osd`; without `osd`, turned pictures are not read) |
| Active window on X11 | Checked every 5 seconds | `xdotool`, and `xprop` (package `x11-utils`) for the app name |
| Active window on GNOME Wayland | Checked every 5 seconds | The [Window Calls](https://extensions.gnome.org/) GNOME extension |
| Active window on other Wayland desktops | Not supported yet | |
| Shell commands | New lines in `~/.bash_history`, `~/.zsh_history` or `~/.histfile` | Nothing extra; the hook below if your `HISTFILE` is another file |

Shell history does not record exit codes, folders or durations. To save those too, load the optional hook at the end of `~/.bashrc` (bash 5 or newer) or `~/.zshrc`, and open your terminals anew. While one terminal uses the hook, and for a day after, commands from others of the same shell without it are not saved:

```bash
source /path/to/agentic-logger/shell-hook.sh
```

The hook also saves every command right away, except one that replaces the shell, like `exec zsh`. With or without it, commands that start with a space, or run while capture is paused, are never saved (without the hook there are two exceptions, under [Known limits](#known-limits)). In bash, the same command twice in a row counts once if your history skips duplicates (`ignoredups`).

Without the hook, exit codes show as unknown. After removing the hook, close its terminals and run `rm ~/.local/share/agentic_logger/shell/*.hook`, so the history is read again at once.
Bash writes history only when a shell exits, so commands show up late, and those of a terminal that is still open when capture stops are not saved. To save each command right away, add this to `~/.bashrc`:

```bash
PROMPT_COMMAND="${PROMPT_COMMAND:+${PROMPT_COMMAND%;}; }history -a"
HISTTIMEFORMAT="%F %T "
```

For zsh, this in `~/.zshrc` does the same:

```bash
HISTFILE=~/.zsh_history HISTSIZE=1000 SAVEHIST=1000  # Without these zsh keeps no history. Leave out what you have set already
setopt INC_APPEND_HISTORY EXTENDED_HISTORY
```

The times matter: a command that may be from a pause, or typed with a space, is left out when they are missing. What else the history cannot tell is under [Known limits](#known-limits); the hook has none of these gaps.

## How it works

```mermaid
flowchart LR
    A[Clipboard, windows, shell history] --> B[capture.sh]
    B --> C[Credential filter]
    C --> D[Ollama summary and tags]
    C --> E[Local embeddings]
    D --> F[(PostgreSQL)]
    E --> F
    F --> G[Flask API]
    G --> H[React dashboard]
```

The dashboard refreshes itself every 10 seconds, and says at the top when capture is paused or not running. Copy anything back with one click, also pictures, filter a list by text, app or kind, or show only the commands that failed. What counts as code is a guess from how its lines look.

Search in two ways: press Enter to search by meaning, or Shift+Enter to find exact words in copies, windows and commands. Both look at all time; the period is for the lists and Stats. Of a long copy only the start, about 200 words, counts in the search by meaning; use Shift+Enter for the rest.

Open any event and choose **Around this moment** to see what you copied, looked at and ran in the 10 minutes before and after it, for example the page and the error that led to a fix.

## Privacy

> [!WARNING]
> This tool records what you copy and the commands you run, and stores them unencrypted in a local database. Only run it on a machine you trust.

- Nothing leaves your machine, unless you let an agent search it (see [docs/mcp.md](docs/mcp.md)). Summaries use your local Ollama, and embeddings run locally after a one-time model download.
- Text that looks like a credential, such as `password=...`, API tokens and private keys, is replaced with a placeholder before saving. The filter works on patterns, so a bare password is **not** caught by it, and neither are rare key formats or the password flags of less common tools. In a copied picture a key can be misread so badly that it is not caught, and a picture that only seems to show a key may be left out. Copies that a password manager marks as secret (KeePassXC, Bitwarden and others do) are skipped on Linux, unless the password manager is closed within a second of the copy.
- Nothing is saved from windows with a word from `EXCLUDE_WINDOWS` in their title or app name, nor from private browser windows that say so in their title, as in Firefox (in about 30 languages) and Edge. Chrome may not say so, nor do extra windows such as Firefox's Page Info: pause capture first. This is about copies and window titles, not about commands typed in such a window: start those with a space (with the shell hook) or pause. It goes by the active window, so it needs window tracking to work on your desktop: on GNOME capture prints a warning when the extension stops answering. The window is checked every 5 seconds, so copies made in the few seconds after leaving such a window are skipped too (also when you copy the same text again, until capture is started again), but one made while you only open it for a moment may be saved: pause capture for that.
- Delete any event from its detail view. Its image file is removed by the capture process within a minute.
- After the filter learns a new pattern, `./scrub.sh` lists saved events it would now catch, and `./scrub.sh --apply` replaces them, with their summaries, embeddings and images.
- All ports are published on `127.0.0.1` only, and the API answers only to `localhost` and `127.0.0.1`, so a web page cannot reach it through DNS rebinding. The API has no login, so do not expose it to a network.

## Known limits

**Pause and excluded windows**

- The window that is still open when capture goes on is saved.
- What you copied in a pause or in an excluded window stays unsaved until capture is started again, also when you copy the same text once more later: clipboard managers put old copies back by themselves.
- A copy made within two seconds after a resume may be left out too, and so may the first one after it if the program you copied from in the pause hangs or answers slowly. The same goes for the start of capture.
- Firefox marks copies from its private windows as secret, like a password manager does, so on X11 and GNOME those stay unsaved until capture is started again.
- Shell commands typed during a pause are never saved, also when the shell writes them to its history later.

**Clipboard**

- While a copied text of several megabytes is checked for passwords, about a second per megabyte, other copies can be missed. The same goes, for up to 15 seconds, while a program hands over a photo of 50 megapixels or more.
- GIF images are not saved.
- On KDE and sway, copies made within ten seconds after a program you copied from hangs may be missed. Capture reads each new copy there, so one offered for a single paste (`wl-copy --paste-once`) is used up.
- On KDE, a text is missed when you close its program within a second.
- On Xfce, the clipboard manager puts the last text back when you close an image viewer you copied a picture from, so that text is listed once more.
- On X11, a picture copied from a Java program such as ImageJ keeps that program busy until you copy something else.

**Shell history without the hook**

When capture cannot tell whether a command is new, ran during a pause or was typed with a space, it leaves it out:

- After a pause, commands without a time (and in bash those of several lines) are not saved from any terminal until those that were open during it are closed. The terminal of a container that runs under your own user counts too.
- A bash without times does not say which lines belong together, so of a command of several lines the indented ones are not saved. The other way round, only the lines that start with a space are left out of a command you typed with a space in front. The hook, or `HISTCONTROL=ignoreboth`, leaves out all of it.
- zsh with `HIST_REDUCE_BLANKS` takes the space in front away before it writes the history, so set `HIST_IGNORE_SPACE` too, or use the hook.
- When a shell drops duplicates from its history file (`HIST_IGNORE_ALL_DUPS`, or `erasedups` with `history -w`), commands it writes in that moment are not saved. With the `~/.zshrc` that zsh suggests on Debian (`histignorealldups`) that was a quarter of the commands in a test. Use the hook there.
- zsh with `SHARE_HISTORY` alone rewrites its history file when a terminal exits, and the last commands before that are not saved. Add `EXTENDED_HISTORY`, or use the hook.
- A session about as long as the history limit (500 commands in plain bash, 1000 in Fedora or after zsh's first-run questions) is not saved when the shell writes it only at its exit. Save each command right away as above, or raise the limit.

## Let an agent search it

An agent such as Claude Code can look up past commands by itself over MCP, read-only. It is off until you add it, and what the agent reads goes to its model: see [docs/mcp.md](docs/mcp.md).

## Backup

`./backup.sh` saves the whole history, images included, to one file, and `./backup.sh restore <file>` puts it back. The file is not encrypted. Restoring needs a database with pgvector, as the one here; `postgres:15-alpine` alone refuses it.

## Configuration

Copy `.env.example` to `.env` to change a setting. All are optional. Run `./setup.sh` after a change, and stop and start `./capture.sh` unless it starts by itself at login.

| Variable | Default | Used for |
|---|---|---|
| `OLLAMA_MODEL` | `qwen3.5:4b` | Model for summaries and tags |
| `OLLAMA_URL` | `http://localhost:11434` | Where Ollama runs |
| `POSTGRES_PASSWORD` | `postgres` | Database password. In single quotes if it has a `$` or `#`. Run `./setup.sh` after changing it |
| `POSTGRES_URL` | Local Docker database | Database that capture writes to. The dashboard and `./backup.sh` only know the Docker one |
| `CORS_ORIGINS` | `http://localhost:3000` and `http://127.0.0.1:3000` | Pages allowed to call the API; changes asked for by any other page are refused |
| `TRUSTED_HOSTS` | `localhost,127.0.0.1` | Host names the API answers to. Add to these two: the dashboard and the health check need `localhost` |
| `IMAGE_DIR` | `~/.local/share/agentic_logger/images` | Where copied images are kept. To change it, stop capture and move the images there first, or the old ones are neither shown nor deleted |
| `EXCLUDE_WINDOWS` | None | More windows to save nothing from, besides private browser windows: words in the title or app name, without quotes, for example `KeePassXC,My Bank` |
| `RETENTION_DAYS` | `0` (keep everything) | Capture deletes the copies, images, windows and commands it saved that are older than this many days. Events that agents sent to `/api/events` stay. Search by meaning takes about 8 KB for each different copy, window title and command |

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/clipboard`, `/api/activity`, `/api/commands` | List captured events |
| `GET /api/clipboard/<id>/details` (also `activity`, `commands`) | One event in full |
| `GET /api/clipboard/<id>/image` | The copied image |
| `POST /api/search` | Search everything captured |
| `POST /api/search/semantic` | Search copies, windows and commands by meaning; `types` picks some of them |
| `POST /api/search/keywords` | Search the clipboard for any of the words |
| `GET /api/timeline?at=<time>&minutes=10` | Everything around one moment |
| `GET /api/capture` | Whether capture is running, paused or stopped |
| `GET /api/stats` | Capture counts and top apps |
| `POST /api/events`, `GET /api/events` | Log events from your own agents |
| `POST /api/sessions`, `GET`/`PUT /api/sessions/<agent_id>` | Track agent sessions |
| `GET /health` | Health check |

## Contributing

Bug reports and pull requests are welcome, and I reply to issues within 24 hours. See [CONTRIBUTING.md](CONTRIBUTING.md) to get set up.

## License

[MIT](LICENSE)
