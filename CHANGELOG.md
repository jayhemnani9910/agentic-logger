# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

After updating, rebuild the containers with `docker compose up -d --build`; the backend image needs the new packages.

### Added

- Delete any event from its detail view; its image file goes too.
- `./capture.sh pause` and `./capture.sh resume`.
- `RETENTION_DAYS` to delete old events, off by default.
- `./scrub.sh` to run the credential filter over events saved before.
- Copies that a password manager marks as secret are skipped.
- Load more under full event lists, and search results open their details.

### Changed

- Copies are saved at once and summarised in the background.
- Keyword search covers windows and commands, over all time.
- Semantic search scores every copy and hides weak matches in the dashboard.
- Commands are saved with the time they ran.
- `capture.sh` reads `.env`. `setup.sh` copies `.env.example`.
- Flask 3.1, torch 2.15, sentence-transformers 6.3, Node 24, and other updates with security fixes.
- Ollama answers without its thinking step, so summaries take seconds, not minutes.
- The dashboard builds with Vite instead of Create React App.
- The redis container is gone; nothing used it.

### Fixed

- Credentials in names like `POSTGRES_PASSWORD=`, in URLs, in `curl -u`, and in window titles were saved.
- The API answered to any Host name, so a web page could read it through DNS rebinding.
- Copied images were readable by other users.
- A failed save lost the copy.
- Filtered credentials were labelled as JSON.
- Times were sent without a time zone.
- Shell history: bash and zsh side by side, multi-line zsh commands, and history files that shrink.
- Event counts on agent sessions.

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
