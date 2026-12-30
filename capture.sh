#!/bin/bash
# Start capturing on this machine. Installs what it needs on first run.
set -e
cd "$(dirname "$0")"

# ./capture.sh pause stops saving anything until ./capture.sh resume, even across restarts
PAUSE_FILE="$HOME/.local/share/agentic_logger/paused"
case "$1" in
    pause)
        mkdir -p "$(dirname "$PAUSE_FILE")"
        [ -e "$PAUSE_FILE" ] || touch "$PAUSE_FILE"  # Its time is when the pause began
        rm -f "$PAUSE_FILE-resuming"  # A resume still waiting must not end this pause
        echo "Capture paused"; exit 0 ;;
    # Wait one check of every watcher first, so whatever was copied while paused is seen as paused
    resume)
        [ -e "$PAUSE_FILE" ] || { echo "Capture is not paused"; exit 0; }
        echo $$ > "$PAUSE_FILE-resuming"
        echo "Resuming in 6 seconds..."; sleep 6
        [ "$(cat "$PAUSE_FILE-resuming" 2> /dev/null)" = $$ ] || { echo "Left to the pause or resume that came after"; exit 0; }
        # When each pause began and ended, for what capture only gets to see later, such as a long command
        echo "$(stat -c %Y "$PAUSE_FILE") $(date +%s)" >> "$PAUSE_FILE-times"
        rm "$PAUSE_FILE" "$PAUSE_FILE-resuming"; echo "Capture resumed"; exit 0 ;;
    # Start capture with the desktop session, through a systemd user service
    autostart)
        SERVICE="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/agentic-logger.service"
        case "$2" in
            on)
                mkdir -p "$(dirname "$SERVICE")"
                # These mean something to systemd, also inside quotes
                escaped() { sed 's/[\\"]/\\&/g; s/%/%%/g' <<< "$1"; }
                cat > "$SERVICE" <<UNIT
[Unit]
Description=Agentic Logger capture
PartOf=graphical-session.target
After=graphical-session.target
StartLimitIntervalSec=0

[Service]
# KDE puts the last copy of the day before on the clipboard a few seconds after the login. What is there when capture
# starts is not saved
ExecStartPre=/bin/sleep 10
ExecStart=/bin/bash "$(escaped "${PWD//\$/\$\$}")/capture.sh"
Environment="PATH=$(escaped "$PATH")"
# The database may still be starting after a reboot, or a capture started by hand is still running
Restart=on-failure
RestartSec=30

[Install]
WantedBy=graphical-session.target
UNIT
                systemctl --user daemon-reload
                systemctl --user enable --now --no-block agentic-logger.service
                echo "Capture now starts when you log in. See it with: systemctl --user status agentic-logger" ;;
            off)
                systemctl --user disable --now agentic-logger.service
                rm -f "$SERVICE"
                systemctl --user daemon-reload
                echo "Capture no longer starts by itself" ;;
            *) echo "Usage: ./capture.sh autostart on|off"; exit 1 ;;
        esac
        exit 0 ;;
    "") ;;
    *) echo "Usage: ./capture.sh [pause | resume | autostart on|off]"; exit 1 ;;
esac

# Two would save everything twice, and one from before an update does not know about the other
if OTHER=$(pgrep -u "$(id -u)" -f 'python[^ ]* (-u )?local_agent_runner\.py$' | head -1) && [ -n "$OTHER" ]; then
    echo "Capture is running already. To start it anew, for example after an update, stop it first: kill $OTHER"
    exit 75
fi

# The autostart service may get here at the same time, and two installs at once break each other
exec 9< backend/requirements.txt
flock 9 || true  # Not every network drive can
# First run, or requirements changed since the last install
if [ ! -x .venv/bin/python ] || [ backend/requirements.txt -nt .venv/.installed ]; then
    echo "Installing capture dependencies (a few minutes the first time)..."
    if command -v uv &> /dev/null; then
        # Fedora turns the downloads off. Clear, as an update of the system may have taken away the Python of an old one
        [ -x .venv/bin/python ] || UV_PYTHON_DOWNLOADS=automatic UV_VENV_CLEAR=1 uv venv --python 3.11 .venv
        PIP=(uv pip install --python .venv/bin/python)
    else
        # Without the venv package this fails but leaves a python behind, so look for pip. Not for bin/pip, which stops
        # working when this folder is moved
        .venv/bin/python -m pip --version &> /dev/null || python3.11 -m venv --clear .venv
        PIP=(.venv/bin/python -m pip install)
    fi
    "${PIP[@]}" torch==2.16.0 --index-url https://download.pytorch.org/whl/cpu
    "${PIP[@]}" -r backend/requirements.txt
    touch .venv/.installed
fi
exec 9<&-

# Unbuffered, so warnings show at once in the system log too
exec .venv/bin/python -u local_agent_runner.py
