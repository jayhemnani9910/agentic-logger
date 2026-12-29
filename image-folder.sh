#!/bin/bash
# Print the folder on this machine that holds the copied images, as docker-compose.yml resolves IMAGE_DIR
set -eo pipefail
cd "$(dirname "$0")"
# As JSON, because YAML breaks long names over two lines. Compose doubles a $
docker compose config --format json | awk '
    $1 == "\"source\":" {
        sub(/^ *"source": "/, ""); sub(/",?$/, "")
        gsub(/\\u0026/, "\\&"); gsub(/\\u003c/, "<"); gsub(/\\u003e/, ">")
        gsub(/\\"/, "\""); gsub(/\\\\/, "\\"); gsub(/\$\$/, "$")
        source = $0
    }
    $1 == "\"target\":" && $2 ~ /^"\/images"/ { print source; found = 1 }
    END { exit !found }' || {
    echo "❌ IMAGE_DIR in .env must be a full path, or start with ~/" >&2
    exit 1
}
