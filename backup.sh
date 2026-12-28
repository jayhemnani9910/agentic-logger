#!/bin/bash
# Save the whole history, copied images included, to one private file, or put it back:
#   ./backup.sh                  writes agentic-logger-<date>.tar.gz here
#   ./backup.sh <file>           writes <file>
#   ./backup.sh restore <file>   replaces everything saved now with the backup
set -eo pipefail
umask 077
START_DIR=$PWD
cd "$(dirname "$0")"

source ./sudo-user.sh
IMAGES=$(./image-folder.sh)
# Files made here belong to whoever ran sudo, if anyone did
own() { [ ${#AS_USER[@]} = 0 ] || chown -R "$SUDO_USER:" "$@"; }

in_start_dir() { case "$1" in /*) echo "$1" ;; *) echo "$START_DIR/$1" ;; esac; }
WORK=$(mktemp -d "${TMPDIR:-/var/tmp}/agentic-logger.XXXXXX")  # /tmp is often in memory, and images can be big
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
    "${AS_USER[@]}" mkdir -p "$IMAGES"
    # Only files capture made: the folder may hold other pictures
    find "$IMAGES" -maxdepth 1 -type f -regextype posix-extended -regex '.*/[0-9a-f]{64}\.png' -delete
    if [ -d "$WORK/images" ]; then
        own "$WORK/images"
        cp -rp "$WORK/images/." "$IMAGES/"
    fi
    # A backup from an older version lacks newer columns; the API adds them when it starts
    docker compose restart backend
    echo "✅ Restored from $FILE"
    exit 0
fi

FILE=$(in_start_dir "${1:-agentic-logger-$(date +%Y-%m-%d-%H%M).tar.gz}")
[ ! -e "$FILE" ] || { echo "❌ $FILE already exists"; exit 1; }
# Under another name until it is complete, so a failed backup never looks like a good one
trap 'rm -rf "$WORK" "$FILE.part"' EXIT
docker compose exec -T postgres pg_dump -U postgres -Fc agentic_logger > "$WORK/history.dump"
if [ -d "$IMAGES" ]; then
    # 1 means an image came or went meanwhile, which is fine while capture runs; 2 is a real failure
    tar czf "$FILE.part" --warning=no-file-changed --warning=no-file-removed \
        -C "$WORK" history.dump --transform 's,^\.,images,' -C "$IMAGES" . || [ $? = 1 ]
else
    echo "No image folder at $IMAGES, saving the history alone"
    tar czf "$FILE.part" -C "$WORK" history.dump
fi
own "$FILE.part"
mv "$FILE.part" "$FILE"
echo "✅ Saved to $FILE ($(du -h "$FILE" | cut -f1)). It is not encrypted, so keep it somewhere private."
