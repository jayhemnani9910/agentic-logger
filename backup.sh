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

# Only files capture made: the folder may hold other pictures
captured() { find -H "$1" -maxdepth 1 -type f -regextype posix-extended -regex '.*/[0-9a-f]{64}\.png' "${@:2}"; }

# Capture can be told to use another database, which this script would silently miss
URL=${POSTGRES_URL-$(sed -nE 's/^ *(export +)?POSTGRES_URL *= *//p' .env 2>/dev/null | tail -1 | sed 's/ #.*//' | tr -d "\"' \r" || true)}
case "$URL" in *[?\&]host=* | *[?\&]hostaddr=* | *[?\&]port=* | *[?\&]dbname=*) URL=another ;; esac
URL=${URL%%\?*}  # Without options such as ?sslmode=disable
case "${URL/:5432\//\/}" in
    "" | *@localhost/agentic_logger | *@127.0.0.1/agentic_logger | *@postgres/agentic_logger) ;;
    *) echo "❌ POSTGRES_URL points to another database than the Docker one this script saves. Use pg_dump for it"; exit 1 ;;
esac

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
    captured "$IMAGES" -delete
    if [ -d "$WORK/images" ]; then
        own "$WORK/images"
        captured "$WORK/images" -exec cp -p -t "$IMAGES" {} +
    fi
    # A backup from an older version lacks newer columns; the API adds them when it starts
    docker compose restart backend
    echo "✅ Restored from $FILE. Reload the dashboard if it is open."
    exit 0
fi

FILE=$(in_start_dir "${1:-agentic-logger-$(date +%Y-%m-%d-%H%M).tar.gz}")
[ ! -e "$FILE" ] || { echo "❌ $FILE already exists"; exit 1; }
# Under another name until it is complete, so a failed backup never looks like a good one. Its own, as another may run
PART=$FILE.$$.part
trap 'rm -rf "$WORK" "$PART"' EXIT
docker compose exec -T postgres pg_dump -U postgres -Fc agentic_logger > "$WORK/history.dump"
if [ -d "$IMAGES" ]; then
    captured "$IMAGES" -printf '%f\0' > "$WORK/names"
    # tar would leave these out and go on
    [ -z "$(captured "$IMAGES" ! -readable)" ] || { echo "❌ Some images in $IMAGES cannot be read by $(id -un)"; exit 1; }
    # An image may be deleted meanwhile, which is fine; an error here is a real failure
    tar czf "$PART" --ignore-failed-read --transform 's,^\([0-9a-f]*\.png\)$,images/\1,' \
        -C "$WORK" history.dump -C "$IMAGES" --null --files-from="$WORK/names" || [ $? = 1 ]
else
    echo "No image folder at $IMAGES, saving the history alone"
    tar czf "$PART" -C "$WORK" history.dump
fi
own "$PART"
mv -n "$PART" "$FILE"
[ ! -e "$PART" ] || { echo "❌ Another backup was saved to $FILE meanwhile"; exit 1; }
echo "✅ Saved to $FILE ($(du -h "$FILE" | cut -f1)). It is not encrypted, so keep it somewhere private."
