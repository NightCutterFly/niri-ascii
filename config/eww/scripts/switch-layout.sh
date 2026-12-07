#!/usr/bin/env bash
# Переключение раскладки по клику в Eww.
#
# В Eww 0.5.0 обработчик button-press-event срабатывает И на GDK_BUTTON_PRESS (4),
# И на синтетический GDK_2BUTTON_PRESS (5) / GDK_3BUTTON_PRESS (6), которые GTK3
# шлёт в ту же миллисекунду на 2-й и 3-й быстрый клик (<400 мс) — из-за чего один
# клик переключал раскладку ДВАЖДЫ подряд (RU -> EN -> RU) и она «застревала».
# Отсекаем дубли ближе 45 мс через встроенный $EPOCHREALTIME (0 подпроцессов).
set -u
export LC_ALL=C

STAMP="/dev/shm/eww-layout-click-$UID"
now_rt="${EPOCHREALTIME/[.,]/}"       # микросекунды (16 цифр)
now_ms="${now_rt:0:${#now_rt}-3}"     # миллисекунды

if [[ -r "$STAMP" ]]; then
  last_ms="$(<"$STAMP")"
  if [[ "$last_ms" =~ ^[0-9]+$ ]] && (( now_ms - last_ms >= 0 && now_ms - last_ms < 45 )); then
    exit 0
  fi
fi
printf '%s' "$now_ms" > "$STAMP"

exec niri msg action switch-layout next >/dev/null 2>&1
