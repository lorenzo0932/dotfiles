#!/bin/sh
# Start the ambilight Mosquitto ACL watcher in a detached tmux session.
# Safe to run repeatedly: an old session is killed first.
set -u
tmux kill-session -t ambilight-watch 2>/dev/null || true
exec tmux new-session -d -s ambilight-watch '/share/mosquitto/ambilight-watch.sh'
