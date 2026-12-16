#!/bin/sh
# Starts a virtual screen for Firefox, then replaces itself with radar so that
# `docker stop` reaches it directly.
set -eu

number=${DISPLAY#:}
socket="/tmp/.X11-unix/X$number"
rm -f "/tmp/.X$number-lock" "$socket" # left over when the container was restarted

Xvfb "$DISPLAY" -screen 0 1366x850x24 -nolisten tcp &

tries=0
while [ ! -S "$socket" ]; do
    tries=$((tries + 1))
    if [ "$tries" -gt 50 ]; then
        echo "The virtual screen did not start" >&2
        exit 1
    fi
    sleep 0.1
done

exec radar "$@"
