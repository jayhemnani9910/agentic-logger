#!/bin/bash
# Save the whole history, copied images included, to one private file, or put it back:
#   ./backup.sh                  writes agentic-logger-<date>.tar.gz here
#   ./backup.sh <file>           writes <file>
#   ./backup.sh restore <file>   replaces everything saved now with the backup
set -eo pipefail
umask 077
START_DIR=$PWD
cd "$(dirname "$0")"

# The image folder capture uses: IMAGE_DIR from .env, or the default
IMAGES=$([ -f .env ] && sed -n 's/^IMAGE_DIR=//p' .env | tail -1 | tr -d "\"'" || true)
IMAGES=${IMAGE_DIR:-${IMAGES:-$HOME/.local/share/agentic_logger/images}}
IMAGES=${IMAGES/#\~/$HOME}

in_start_dir() { case "$1" in /*) echo "$1" ;; *) echo "$START_DIR/$1" ;; esac; }
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

if [ "$1" = restore ]; then
    [ -n "$2" ] || { echo "Usage: ./backup.sh restore <file>"; exit 1; }
    FILE=$(in_start_dir "$2")
    tar xzf "$FILE" -C "$WORK"
    [ -s "$WORK/history.dump" ] || { echo "❌ $FILE is not a backup made by this script"; exit 1; }
    read -rp "This replaces the history saved now with the backup. Type yes to go on: " ANSWER
    [ "$ANSWER" = yes ] || { echo "Nothing changed"; exit 1; }
    # All or nothing: a failed restore leaves the history as it was
    docker compose exec -T postgres pg_restore -U postgres -d agentic_logger --clean --if-exists \
        --no-owner --single-transaction < "$WORK/history.dump"
    # A backup from an older version lacks newer columns; the API adds them when it starts
    docker compose restart backend
    mkdir -p "$IMAGES"
    [ ! -d "$WORK/images" ] || cp -r "$WORK/images/." "$IMAGES/"
    echo "✅ Restored from $FILE"
    exit 0
fi

FILE=$(in_start_dir "${1:-agentic-logger-$(date +%Y-%m-%d-%H%M).tar.gz}")
[ ! -e "$FILE" ] || { echo "❌ $FILE already exists"; exit 1; }
docker compose exec -T postgres pg_dump -U postgres -Fc agentic_logger > "$WORK/history.dump"
[ ! -d "$IMAGES" ] || cp -r "$IMAGES" "$WORK/images"
tar czf "$FILE" -C "$WORK" .
echo "✅ Saved to $FILE ($(du -h "$FILE" | cut -f1)). It is not encrypted, so keep it somewhere private."
