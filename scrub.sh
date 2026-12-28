#!/bin/bash
# Re-check saved events with the credential filter. Dry run unless --apply is given.
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { echo "❌ Run ./capture.sh once first, it installs what this needs"; exit 1; }
exec .venv/bin/python local_agent_runner.py --scrub "$@"
