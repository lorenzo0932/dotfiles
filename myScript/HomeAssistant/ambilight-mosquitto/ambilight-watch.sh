#!/bin/sh
# Re-apply the ambilight ACL plugin options after the Mosquitto app container starts.
# The app regenerates /etc/mosquitto/mosquitto.conf on every start, so this block
# must be re-inserted after init and before the broker serves clients.
set -u

CT=app_core_mosquitto
CONF=/etc/mosquitto/mosquitto.conf
ACL=/share/mosquitto/accesscontrollist
MARK_BEGIN="# BEGIN ambilight acl v1"
MARK_END="# END ambilight acl v1"
LOG=/share/mosquitto/ambilight-watch.log

exec >>"$LOG" 2>&1

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

patch() {
  i=0
  while [ "$i" -lt 90 ]; do
    if docker exec "$CT" sh -c \
      "[ -f $CONF ] && grep -q '^auth_opt_http_aclcheck_uri' $CONF && grep -q '^ambilight-pub:' /etc/mosquitto/pw && grep -q '^ambilight-kbd:' /etc/mosquitto/pw" \
      >/dev/null 2>&1; then
      break
    fi
    i=$((i + 1))
    sleep 1
  done
  if [ "$i" -ge 90 ]; then
    log "timeout waiting for $CT config/pw"
    return 1
  fi

  if docker exec "$CT" sh -c \
    "grep -q '^$MARK_BEGIN' $CONF && grep -q '^auth_opt_files_acl_path $ACL' $CONF && grep -q '^auth_opt_files_register user,acl' $CONF && grep -q '^auth_opt_http_register user' $CONF" \
    >/dev/null 2>&1; then
    log "already patched"
    return 0
  fi

  docker exec -i "$CT" sh -c 'cat > /tmp/ambilight-acl.block' <<EOF
$MARK_BEGIN
auth_opt_files_acl_path $ACL
auth_opt_files_register user,acl
auth_opt_http_register user
auth_opt_acl_cache_seconds 0
auth_opt_auth_cache_seconds 0
auth_opt_log_level error
$MARK_END
EOF
  if ! docker exec "$CT" sh -c \
    "sed -i '/^$MARK_BEGIN/,/^$MARK_END/d' $CONF; sed -i '/^auth_opt_http_aclcheck_uri/r /tmp/ambilight-acl.block' $CONF; rm -f /tmp/ambilight-acl.block"; then
    log "patch failed"
    return 1
  fi

  log "patched; restarting mosquitto service"
  docker exec "$CT" s6-svc -r /run/service/mosquitto >/dev/null 2>&1 || log "s6-svc restart failed"
  return 0
}

patch || true
log "watcher started"

while true; do
  docker events --filter container="$CT" --filter event=start --format '{{.Time}}' 2>/dev/null |
    while read -r _; do
      log "container start event"
      patch || true
    done
  sleep 2
done
