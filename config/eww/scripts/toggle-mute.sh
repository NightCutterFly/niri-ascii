#!/usr/bin/env bash
# Переключает mute и сразу обновляет иконку в панели.
#
# Раньше здесь был `eww poll volume_muted` — в eww 0.5 такой команды
# нет («unrecognized subcommand 'poll'»), иконка менялась только когда
# срабатывал наблюдатель.
set -u

case "${1:-}" in
  sink)   target="@DEFAULT_AUDIO_SINK@";   var=volume_muted ;;
  source) target="@DEFAULT_AUDIO_SOURCE@"; var=mic_muted ;;
  *) exit 1 ;;
esac

wpctl set-mute "$target" toggle >/dev/null 2>&1

if wpctl get-volume "$target" 2>/dev/null | grep -q '\[MUTED\]'; then
  state=muted
else
  state=unmuted
fi
eww update "$var=$state" >/dev/null 2>&1
