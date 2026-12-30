# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

After updating, run `./setup.sh` again: the containers have to be rebuilt.

### Added

- Delete any event from its detail view; its image file goes too.
- `./capture.sh pause` and `./capture.sh resume`.
- `RETENTION_DAYS` to delete old events, off by default.
- `./scrub.sh` to run the credential filter over events saved before.
- Copies that a password manager marks as secret are skipped.
- Load more under full event lists, and search results open their details.
- Copy buttons, list filters, a 10 second refresh and an All time range in the dashboard.
- Copied images are shown in the dashboard.
- **Around this moment**: what was copied, opened and run in the minutes around an event (`GET /api/timeline`).
- `shell-hook.sh`, optional: saves the exit code, folder and duration of commands.
- `EXCLUDE_WINDOWS`, and private browser windows are skipped.
- `./capture.sh autostart on`: capture starts at login. Only one capture can run at a time.
- `./backup.sh` and `./backup.sh restore <file>`.
- The dashboard says when capture is paused or not running (`GET /api/capture`).
- `./mcp.sh`: lets an agent search the history, read-only and commands only by default. See `docs/mcp.md`.

### Changed

- Copies are saved at once and summarised in the background.
- Keyword search covers windows and commands, over all time.
- A search with many matches says that it shows only the newest.
- Semantic search scores every copy and hides weak matches in the dashboard.
- Search by meaning covers windows and commands too, and stays fast on a long history. The database image is built with pgvector; back up before going back to an older version.
- nginx serves the built dashboard instead of the development server.
- Commands are saved with the time they ran.
- `capture.sh` reads `.env`. `setup.sh` copies `.env.example`.
- React 19, Flask 3.1, torch 2.16, sentence-transformers 6.3, Node 24, and other updates with security fixes.
- Ollama answers without its thinking step, so summaries take seconds, not minutes.
- The dashboard builds with Vite instead of Create React App.
- The redis container is gone; nothing used it.
- The API container no longer runs as root.
- `setup.sh` waits for the API and fails when it does not start.
- `setup.sh` gives an existing database the password from `.env`, which may hold any character.
- App names on X11 come from `xprop` (package `x11-utils`).
- KDE and sway need `wl-clipboard`: `xclip` misses what Wayland programs copy there. GNOME and X11 keep `xclip`.
- Commands typed with a space in front are left out, with and without the hook.
- Autostart begins ten seconds after the login.
- Copied pictures are saved as PNG, also when a program offers only JPEG, WebP, BMP or TIFF.
- The list filters look at everything a card shows: app, tags and folder too, and words with a line break between them.

### Fixed

- Credentials in names like `POSTGRES_PASSWORD=`, in URLs, in `curl -u`, and in window titles were saved.
- The API answered to any Host name, so a web page could read it through DNS rebinding.
- Copied images were readable by other users.
- A failed save lost the copy, and stopping capture could lose the last commands.
- Commands from the seconds before a pause were lost, and the window open after a resume was missing.
- Changing `POSTGRES_PASSWORD` while capture runs lost what came after it.
- No copy was saved until the next start when the program holding the clipboard was busy while capture started.
- Stopping capture could end in "core dumped" while the search model was at work.
- After loading `~/.bashrc` again, the shell hook could save failed commands as exit code 0.
- Copies whose summary or tags failed while Ollama had trouble stayed without them until capture was restarted.
- Long links and folder names made the dashboard wider than the window.
- With a shell history without times, a command typed while a resume waited could be saved.
- Commands typed during a pause could be saved when their terminal was closed after it. Commands without a time that may be from a pause are now left out; the README says how to have times.
- What was copied while a big picture was read was lost, and a picture was fetched again every second.
- Filtered credentials were labelled as JSON.
- Times were sent without a time zone.
- Shell history: bash and zsh side by side, multi-line zsh commands, and history files that shrink.
- Many more kinds of credentials are filtered: provider keys, card numbers, commands split over lines.
- Copies with odd bytes were lost, and non-ASCII zsh commands were garbled.
- Commands were missed after the shell rewrote a full history file.
- Copies made while Ollama was off never got a summary.
- Odd API input gave a server error instead of a clear message.
- Event counts on agent sessions.
- Agent sessions with a name like `team/agent` never ended, their `info` was not returned, and events with NUL characters were lost.
- Other web pages could delete events or start analysis through the API.
- Folder names of commands went around the credential filter.
- Captured commands were printed to the terminal.
- Tags with stray quotes and brackets when the model wrote its list differently.
- A slow answer to an older search replaced the newer one.
- Commands of the same second could be listed in the wrong order, and an image got the time its text was read.
- Commands of a zsh set up by its own first-run questions (`~/.histfile`) were not saved.
- The install failed on Fedora (SELinux, uv without downloads) and on Arch without buildx.
- Capture says at the start when images cannot be read, and so are not saved.
- A long document pasted into the search kept the database busy for minutes; 100 words is the most now.
- The detail window closed when a text selection ended outside it.
- Text with thousands of nested brackets was not saved.
- `npm ci` failed after `./setup.sh`, because the dashboard container left `node_modules` to root.
- Copies and windows were lost while the database was away; capture keeps them now and saves them when it is back.
- Copies made while the embedding model was missing stayed out of semantic search until capture started again.
- Copies from Wayland programs on KDE and sway were not saved.
- A password came back without its mark when its manager closed or KDE's clipboard history put it back, and was saved. So was a copy made in a pause.
- A copy made in a pause or in an excluded window could be saved when its program was slow to answer.
- Keys and passwords in copied pictures were saved; many are recognised now, also when the text recognition misreads them.
- PGP and PuTTY private keys, and passwords piped into a command, were saved.
- A very big copy could stop capture for lack of memory.
- A picture that did not fit on the disk took the last space on it.
- A new copy could take minutes to show up in the search by meaning while Ollama was slow.
- Without internet, the first search by meaning took minutes although the model was there.
- Text cut inside an emoji was not saved.
- On GNOME, closing an image viewer saved the path of the copied picture as a second copy.
- Plain sentences were labelled as code.

## [0.1.0] - 2026-11-09

### Added

- Clipboard, active window and shell command capture.
- Summaries and tags from a local Ollama model.
- Keyword and semantic search with sentence-transformers.
- OCR for images copied to the clipboard.
- GNOME Wayland window tracking through the Window Calls extension.
- Filter that replaces text that looks like a credential before saving.
- Automatic upgrade for databases made by an older schema.
- `capture.sh`, CI, tests, and contributor docs.

### Changed

- One event pipeline shared by the backend and the local runner.
- All ports published on localhost, and CORS limited to the dashboard.
- Unknown exit codes now show as unknown instead of failed.

### Fixed

- Clipboard, stats and search failing on a fresh database.
- Backend exiting on a fresh start before Postgres was ready.
- Agents stopping after the first request.
- Shell commands being lost when several arrived together.

[0.1.0]: https://github.com/jayhemnani9910/agentic-logger/releases/tag/v0.1.0
