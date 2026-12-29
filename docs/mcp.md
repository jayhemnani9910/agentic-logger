# Let an agent search your history (MCP)

An agent such as Claude Code can look up "the command I used to fix this last week" by itself. This is off until you add it:

```bash
/path/to/agentic-logger/mcp.sh --install   # once, so the agent does not wait for it
claude mcp add --scope user agentic-logger -- /path/to/agentic-logger/mcp.sh
```

Without `--scope user` it is there only in the folder you add it from.

Other clients want the same thing as JSON: `{"command": "/path/to/agentic-logger/mcp.sh"}`. The API must be running (`./setup.sh`).

| Tool | Finds |
|---|---|
| `search_history` | Events holding every word you ask for, or the closest in meaning, in the last 7 days (30 at most) |
| `history_around` | What happened just before and after one moment |

## Before you turn it on

> [!WARNING]
> What the agent reads goes to the model behind it. With a cloud model, that part of your history leaves your machine.

- **Only commands are shared.** To add more, set `MCP_SHARE` to a list of `commands`, `clipboard` and `windows`, for example `claude mcp add --scope user agentic-logger -e MCP_SHARE=commands,clipboard -- /path/to/agentic-logger/mcp.sh`, after `claude mcp remove agentic-logger` if it is there already. Image files are never shared, but the text read from a copied image is part of `clipboard`.
- **Copied text can hold instructions** written by someone else, such as a web page. The server marks results as recorded data and removes hidden characters, but a model can still be fooled. Think twice before sharing `clipboard` or `windows` with an agent that may run commands without asking you.
- **Every call is written down** in `~/.local/share/agentic_logger/mcp.log`.

## How access works

- The agent starts the server as its own child process and talks to it over stdin and stdout. There is no port, so there is no login or token: whoever can start it is already you.
- It only reads. There is no tool to change or delete anything.
- A reply holds at most 20 events, 500 characters each and about 8,000 in all, and says so when more were found than fit. Text goes through the credential filter once more, because older rows may have been saved before a filter was added.
- These limits bind an agent that only has these tools. The API on `localhost:8000` has no login, so an agent that can run shell commands can already read everything there.
