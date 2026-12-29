#!/bin/bash
# MCP server for agents such as Claude Code. The agent starts this itself; see docs/mcp.md.
set -e
cd "$(dirname "$0")"

# Its own environment, because the MCP library and the backend need different versions of the same packages.
# Messages go to stderr: stdout belongs to the protocol.
if [ ! -x .venv-mcp/bin/python ] || [ requirements-mcp.txt -nt .venv-mcp/.installed ]; then
    {
        if command -v uv; then
            [ -x .venv-mcp/bin/python ] || UV_PYTHON_DOWNLOADS=automatic uv venv --python 3.11 .venv-mcp
            uv pip install --python .venv-mcp/bin/python -r requirements-mcp.txt
        else
            [ -x .venv-mcp/bin/pip ] || python3.11 -m venv .venv-mcp
            .venv-mcp/bin/pip install -r requirements-mcp.txt
        fi
        touch .venv-mcp/.installed
    } >&2
fi

[ "$1" = --install ] || exec .venv-mcp/bin/python mcp_server.py
