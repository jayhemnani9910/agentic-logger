#!/bin/bash
# Start capturing on this machine. Installs what it needs on first run.
set -e
cd "$(dirname "$0")"

# ./capture.sh pause stops saving anything until ./capture.sh resume, even across restarts
PAUSE_FILE="$HOME/.local/share/agentic_logger/paused"
case "$1" in
    pause) mkdir -p "$(dirname "$PAUSE_FILE")" && touch "$PAUSE_FILE" && echo "Capture paused"; exit 0 ;;
    resume) rm -f "$PAUSE_FILE" && echo "Capture resumed"; exit 0 ;;
esac

if [ ! -x .venv/bin/python ]; then
    echo "First run: installing capture dependencies (a few minutes)..."
    if command -v uv &> /dev/null; then
        uv venv --python 3.11 .venv
        PIP=(uv pip install --python .venv/bin/python)
    else
        python3.11 -m venv .venv
        PIP=(.venv/bin/pip install)
    fi
    "${PIP[@]}" torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
    "${PIP[@]}" -r backend/requirements.txt
fi

exec .venv/bin/python local_agent_runner.py
