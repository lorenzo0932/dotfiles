#!/bin/bash
# Re-apply the output volume after a resume from suspend.
#
# Why: the USB Sound Blaster resets its *hardware* volume register when it loses
# power during suspend. WirePlumber restores the value it knows, but the hardware
# stays lower until something writes it again -- the "after standby it is quieter,
# but nudging the volume gives a boost" symptom.
#
# The snd_usb_audio driver caches the mixer value and skips sending a USB control
# message when the value is unchanged. So we force a real hardware write by
# temporarily changing the value (50%), then restoring the target.
#
# Started by WatchResume.sh (a user service), i.e. inside the user session, right
# after the session is thawed.

set -u

# Force the session runtime dir (works both under systemd --user and runuser).
export XDG_RUNTIME_DIR="/run/user/$(id -u)"

sink_pattern='usb-Generic_Sound_Blaster_Play__4.*analog-stereo'

log() { logger -t soundblaster-resume "$*" 2>/dev/null; }

apply() {
    local sink vol card pcm_raw target_val
    sink=$(pactl list short sinks 2>/dev/null | awk -v p="$sink_pattern" '$2 ~ p { print $2 }' | sort | head -n1)
    [ -z "${sink:-}" ] && return 1
    vol=$(pactl get-sink-volume "$sink" 2>/dev/null | grep -oE '[0-9]+%' | head -n1)
    [ -z "${vol:-}" ] && return 1

    # Resolve ALSA card name for Sound Blaster
    card=$(awk -F'[][]' '/Sound Blaster Play! 4/ { gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $2; exit }' /proc/asound/cards 2>/dev/null)
    [ -n "${card:-}" ] || return 1

    # Get the current ALSA PCM value
    target_val=$(amixer -c "$card" cget numid=8 2>/dev/null |
        awk '/^[[:space:]]*: values=/{ sub(/^[[:space:]]*: values=/, ""); print; exit }')
    [ -z "${target_val:-}" ] && return 1

    # Force a real hardware write:
    # 1. Write 50% (87,87 on a 0–175 scale) to the DAC
    # 2. Then write the target value
    # This forces snd_usb_audio to send two USB control messages,
    # ensuring the DAC actually receives the target volume.
    amixer -c "$card" cset numid=8 '87,87' >/dev/null 2>&1
    sleep 0.1
    amixer -c "$card" cset numid=8 "$target_val" >/dev/null 2>&1

    # Also nudge PipeWire volume
    pactl set-sink-volume "$sink" "$vol" 2>/dev/null || true

    log "re-applied $vol on $sink; ALSA PCM forced: 87,87 -> $target_val on card $card"
}

# Wait for the sink to come back (USB re-enumeration after resume is not instant).
for _ in $(seq 1 30); do
    apply && break
    sleep 0.5
done

# Apply once more once the graph has settled: the device can re-enumerate twice.
sleep 3
apply
