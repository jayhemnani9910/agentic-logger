# Sourced by setup.sh and backup.sh. With sudo, files still belong to the person who ran it, and in their home
AS_USER=()
if [ "$(id -u)" = 0 ] && [ -n "$SUDO_USER" ] && [ "$SUDO_USER" != root ]; then
    AS_USER=(sudo -u "$SUDO_USER")
    export DOCKER_CONFIG=${DOCKER_CONFIG:-$HOME/.docker}  # Still root's, so docker leaves nothing of root in their home
    HOME=$(getent passwd "$SUDO_USER" | cut -d: -f6)
    export HOME
fi
