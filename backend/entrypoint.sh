#!/bin/sh
# Give up root before starting the API. It runs as whoever owns the code folder, which is the person who
# cloned the repo, so it can read their private images and leaves no root-owned files behind.
set -e

if [ "$(id -u)" = 0 ]; then
    uid=$(stat -c %u /app)
    gid=$(stat -c %g /app)
    # With rootless Docker the owner shows up as root here, and root here is only that person outside
    [ "$uid" = 0 ] && exec "$@"

    # Older versions ran as root and left these root-owned
    for folder in /app/logs "$HF_HOME" "$IMAGE_DIR"; do
        mkdir -p "$folder"
        find "$folder" \! -user "$uid" -exec chown -h "$uid:$gid" {} + || echo "Could not take over $folder"
    done

    export HOME=/tmp
    exec setpriv --no-new-privs --reuid "$uid" --regid "$gid" --clear-groups "$@"
fi
exec "$@"
