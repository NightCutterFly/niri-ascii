#!/usr/bin/env bash
# Таймер выключения компьютера.
#
#   shutdown-timer.sh set <минуты>   — запланировать выключение
#   shutdown-timer.sh cancel        — отменить
#   shutdown-timer.sh remaining     — сколько минут осталось (пусто, если нет)
#   shutdown-timer.sh show          — «осталось 12 мин» для меню
#
# Используется systemd --user: таймер переживает перезапуск панели
# и не требует root. Проверка polkit показала, что poweroff в этой
# сессии разрешён без агента (is_authorized=true), так что из таймера
# выключение сработает.
set -u

UNIT="eww-shutdown"
DEADLINE_FILE="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/${UNIT}.deadline"

timer_active() {
  systemctl --user is-active "${UNIT}.service" >/dev/null 2>&1
}

case "${1:-}" in
  set)
    minutes="${2:-}"
    [[ "$minutes" =~ ^[0-9]{1,4}$ ]] || { echo "неверное число минут" >&2; exit 1; }
    minutes=$((10#$minutes))
    (( minutes < 1 )) && minutes=1
    (( minutes > 1440 )) && minutes=1440
    # Старый таймер/сервис — снести.
    systemctl --user stop "${UNIT}.timer" >/dev/null 2>&1
    systemctl --user stop "${UNIT}.service" >/dev/null 2>&1
    systemctl --user reset-failed "${UNIT}.service" >/dev/null 2>&1
    seconds=$((minutes * 60))
    # Не используем systemd timer: в некоторых версиях systemd transient
    # timer и service с одним именем могут запускать service сразу. Сервис
    # стартует сейчас, но сначала спит нужное число секунд; остановка unit
    # отменяет выключение.
    if systemd-run --user --unit="$UNIT" \
         --description="Выключение по таймеру" \
         /usr/bin/bash -c "sleep ${seconds}; exec /usr/bin/systemctl poweroff" >/dev/null 2>&1; then
      printf '%s\n' "$(( $(date +%s) + seconds ))" > "$DEADLINE_FILE"
      if command -v notify-send >/dev/null 2>&1; then
        notify-send "Eww" "Выключение компьютера через $minutes мин. Отмена — в меню питания." 2>/dev/null || true
      fi
      eww update "shutdown_left=⏻ $minutes мин" >/dev/null 2>&1
      echo "$minutes"
      exit 0
    fi
    echo "не удалось создать таймер" >&2
    exit 1
    ;;
  cancel)
    timer_active || { echo "таймер не активен"; exit 0; }
    systemctl --user stop "${UNIT}.timer" >/dev/null 2>&1
    systemctl --user stop "${UNIT}.service" >/dev/null 2>&1
    systemctl --user reset-failed "${UNIT}.service" >/dev/null 2>&1
    rm -f "$DEADLINE_FILE"
    eww update "shutdown_left=" >/dev/null 2>&1
    echo "таймер отменён"
    ;;
  remaining)
    timer_active || { exit 0; }
    deadline="$(cat "$DEADLINE_FILE" 2>/dev/null)"
    [[ "$deadline" =~ ^[0-9]+$ ]] || exit 0
    secs=$(( deadline - $(date +%s) ))
    (( secs < 0 )) && secs=0
    echo $(( (secs + 59) / 60 ))
    ;;
  show)
    rem="$("$0" remaining)"
    [[ -n "$rem" ]] && echo "Отменить выключение (осталось $rem мин)"
    ;;
  label)
    # короткая надпись для панели: "⏻ 45 мин" (пусто, если таймера нет)
    rem="$("$0" remaining)"
    if [[ -n "$rem" ]]; then echo "⏻ $rem мин"; fi
    exit 0
    ;;
  class)
    # класс кнопки в панели: без таймера — прозрачная (ничего не видно)
    if "$0" remaining | grep -q '[0-9]'; then
      echo "pill shutdown-pill"
    else
      echo "shutdown-pill shutdown-pill-off"
    fi
    exit 0
    ;;
  *)
    echo "Usage: shutdown-timer.sh {set <мин>|cancel|remaining|show}" >&2
    exit 1
    ;;
esac
