#!/bin/bash
# Print the folder on this machine that holds the copied images, as docker-compose.yml resolves IMAGE_DIR
set -eo pipefail
cd "$(dirname "$0")"
# YAML puts odd names in quotes and doubles a single quote inside them; compose doubles a $
docker compose config | awk '
    $1 == "source:" {
        sub(/^ *source: /, "")
        if (/^\047/) { gsub(/^\047|\047$/, ""); gsub(/\047\047/, "\047") }
        gsub(/^"|"$/, "")
        gsub(/\$\$/, "$")
        source = $0
    }
    $1 == "target:" && $2 == "/images" { print source; found = 1 }
    END { exit !found }' || {
    echo "❌ IMAGE_DIR in .env must be a full path, or start with ~/" >&2
    exit 1
}
