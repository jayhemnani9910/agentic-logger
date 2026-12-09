#!/bin/bash
# Re-check saved events with the credential filter. Dry run unless --apply is given.
set -e
cd "$(dirname "$0")"
exec .venv/bin/python local_agent_runner.py --scrub "$@"
