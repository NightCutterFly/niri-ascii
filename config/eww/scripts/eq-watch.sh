#!/usr/bin/env bash
# Живой 5-полосный ASCII-эквалайзер для виджета плеера Eww.
# Активен ТОЛЬКО когда включён ASCII-макет (crt / cyber-glass) и плеер воспроизводит звук.
# В паузе или в обычных макетах спит без вызовов eww (0% CPU).
set -u

MODE_FILE="$HOME/.cache/eww/ascii-mode"
PLAY_FILE="$HOME/.cache/eww/media.playing"
FRAMES=(
  "▂▆▄█▃"
  "▄█▆▃▅"
  "▆▃█▅▂"
  "▃▅▂▇▆"
  "▅▂▇▄█"
  "▇▄▂▆▃"
  "▃▇▅▂▆"
  "▆▅▃█▄"
)

idx=0
was_active=0

while true; do
  mode="off"
  playing="0"
  [[ -r "$MODE_FILE" ]] && read -r mode < "$MODE_FILE" 2>/dev/null || true
  [[ -r "$PLAY_FILE" ]] && read -r playing < "$PLAY_FILE" 2>/dev/null || true

  if [[ ("$mode" == "crt" || "$mode" == "cyber-glass") && "$playing" == "1" ]]; then
    eww update "media_eq=${FRAMES[$idx]}" >/dev/null 2>&1 || true
    idx=$(( (idx + 1) % ${#FRAMES[@]} ))
    was_active=1
    sleep 0.55
  else
    if (( was_active == 1 )); then
      eww update "media_eq=" >/dev/null 2>&1 || true
      was_active=0
    fi
    if [[ "$mode" == "crt" || "$mode" == "cyber-glass" ]]; then
      sleep 2.5
    else
      sleep 4
    fi
  fi
done
