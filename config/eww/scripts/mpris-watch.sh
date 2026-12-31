#!/usr/bin/env bash
# Следит за событиями MPRIS по всей сессионной шине D-Bus и мгновенно
# обновляет виджет плеера и список источников звука.
set -u
export LC_ALL=C

CFG="$HOME/.config/eww"
last_ts=0

sync_now() {
  local rt="${EPOCHREALTIME/[.,]/}"
  local now="${rt:0:${#rt}-3}"
  if (( now == 0 || now - last_ts >= 250 )); then
    last_ts="$now"
    "$CFG/scripts/audio-streams.py" sync >/dev/null 2>&1 || true
  fi
}

while true; do
  last_ts=0
  sync_now
  dbus-monitor --session \
    "type='signal',interface='org.freedesktop.DBus.Properties',member='PropertiesChanged',path='/org/mpris/MediaPlayer2'" \
    "type='signal',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0namespace='org.mpris.MediaPlayer2'" 2>/dev/null |
  while IFS= read -r line; do
    case "$line" in
      *"org.mpris.MediaPlayer2.Player"*|*"org.mpris.MediaPlayer2."*)
        sync_now
        ;;
    esac
  done
  sleep 2
done
