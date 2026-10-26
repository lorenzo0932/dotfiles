#!/bin/bash
# Make EasyEffects adopt the new system default sink after a device switch.
#
# Usage: EEFollowDefault.sh [sink-name]     (default: current default sink)
#
# Why this exists: EasyEffects 8.3.0 has "Use default output" enabled, but its
# default.audio.sink metadata listener stops receiving events after the initial
# enumeration (verified with `--debug`: one "New metadata property" burst at
# startup, then nothing). So changing the default sink with pactl leaves EE's
# output on the previous device, and players keep playing there.
# A graceful restart makes EE read the current default again and reload the
# per-device autoload preset. Upstream has fixes in git (Oct 2026) not yet in
# the 8.3.0 flatpak; drop this helper once a fixed release is available.
#
# Does nothing when EE is not running or already outputs to the target sink.

set -u

target="${1:-$(pactl get-default-sink 2>/dev/null)}"
[ -n "$target" ] || exit 0

pgrep -x easyeffects >/dev/null 2>&1 || exit 0

# Current sink EE is linked to (its first output link on the FL channel).
current=$(pw-link -l 2>/dev/null | awk '
    /^ee_soe_output_level:output_FL$/ { f = 1; next }
    f && /^[[:space:]]*\|->/ { sub(/:playback_FL$/, "", $2); print $2; exit }
')

[ "$current" = "$target" ] && exit 0

logger -t easyeffects-follow "EE output '$current' != default '$target': restarting EasyEffects" 2>/dev/null

# Graceful quit lets EE save its config/preset; then start it again hidden.
flatpak run --command=easyeffects com.github.wwmm.easyeffects --quit >/dev/null 2>&1
for _ in $(seq 1 25); do
    pgrep -x easyeffects >/dev/null 2>&1 || break
    sleep 0.2
done

setsid -f flatpak run --command=easyeffects com.github.wwmm.easyeffects --service-mode --hide-window \
    >/dev/null 2>&1
