#!/bin/bash
# MCP server for agents such as Claude Code. The agent starts this itself; see docs/mcp.md.
set -e
cd "$(dirname "$0")"

# Its own environment, because the MCP library and the backend need different versions of the same packages.
# Messages go to stderr: stdout belongs to the protocol.
if [ ! -x .venv-mcp/bin/python ] || [ requirements-mcp.txt -nt .venv-mcp/.installed ]; then
    {
        PATH="$PATH:$HOME/.local/bin"  # Where uv installs itself; an agent started from the desktop does not look there
        if command -v uv; then
            [ -x .venv-mcp/bin/python ] || UV_PYTHON_DOWNLOADS=automatic UV_VENV_CLEAR=1 uv venv --python 3.11 .venv-mcp
            uv pip install --python .venv-mcp/bin/python -r requirements-mcp.txt
        else
            .venv-mcp/bin/python -m pip --version || python3.11 -m venv --clear .venv-mcp
            .venv-mcp/bin/python -m pip install -r requirements-mcp.txt
        fi
        touch .venv-mcp/.installed
    } >&2
fi

[ "$1" = --install ] || exec .venv-mcp/bin/python mcp_server.py
