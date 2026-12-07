#!/usr/bin/env bash
# Меню питания: выход, таймер выключения, перезагрузка, выключение.
set -u

TIMER="$HOME/.config/eww/scripts/shutdown-timer.sh"
show_error() { rofi -e "$1"; }

# Готовые варианты таймера (в минутах)
PRESETS=(15 30 60 120 180 240 480 720)

# ---------------------------------------------------------------- таймер
timer_menu() {
  local items actions choice index minutes

  items=()
  actions=()
  local m
  for m in "${PRESETS[@]}"; do
    items+=("Выключить через $m мин")
    actions+=("set:$m")
  done
  items+=('Свой вариант …')
  actions+=('custom')

  if [[ -x "$TIMER" ]]; then
    local active
    active="$("$TIMER" show 2>/dev/null)"
    if [[ -n "$active" ]]; then
      items+=("$active")
      actions+=('cancel')
    fi
  fi
  items+=('Назад')
  actions+=('back')

  choice="$(printf '%s\n' "${items[@]}" \
    | rofi -dmenu -i -p 'Таймер выключения' -l "${#items[@]}" -no-custom -format i)" || return 0
  [[ "$choice" =~ ^[0-9]+$ ]] || return 0
  index="$choice"
  (( index >= 0 && index < ${#actions[@]} )) || return 0

  case "${actions[$index]}" in
    set:*)
      minutes="${actions[$index]#set:}"
      "$TIMER" set "$minutes" >/dev/null \
        || show_error "Не удалось запланировать выключение"
      ;;
    custom)
      # -format f возвращает набранный текст, а -format i — индекс
      # списка (из-за этого в поле попадал мусор).
      # Без -filter: rofi показывает сам шаблон фильтра прямо в поле
      # («^[0-9]{1,4}$»), и его приходилось стирать. Проверку ввода
      # делаем ниже. -no-disable-history убирает подстановку прошлого
      # ввода из истории.
      minutes="$(printf '' | rofi -dmenu -i \
        -p 'Через сколько минут выключить? (1–1440)' \
        -no-disable-history \
        -format f)" || return 0
      minutes="${minutes//[^0-9]/}"
      [[ -n "$minutes" ]] || return 0
      minutes=$((10#$minutes))
      (( minutes < 1 )) && minutes=1
      (( minutes > 1440 )) && minutes=1440
      "$TIMER" set "$minutes" >/dev/null \
        || show_error "Не удалось запланировать выключение"
      ;;
    cancel)
      "$TIMER" cancel >/dev/null 2>&1
      ;;
    back)
      ;;
  esac
}

# ---------------------------------------------------------------- основное
while true; do
  items=('Выйти из Niri' 'Таймер выключения' 'Перезагрузить компьютер' 'Выключить компьютер' 'Закрыть')
  actions=('quit' 'timer' 'reboot' 'poweroff' 'close')

  # активный таймер показываем и в главном меню
  if [[ -x "$TIMER" ]]; then
    active="$("$TIMER" show 2>/dev/null)"
    if [[ -n "$active" ]]; then
      items=("${items[@]:0:2}" "$active" "${items[@]:2}")
      actions=('quit' 'timer' 'cancel-timer' 'reboot' 'poweroff' 'close')
    fi
  fi

  choice="$(printf '%s\n' "${items[@]}" \
    | rofi -dmenu -i -p 'Питание' -l "${#items[@]}" -no-custom -format i)" || exit 0
  [[ "$choice" =~ ^[0-9]+$ ]] || exit 0
  index="$choice"
  (( index >= 0 && index < ${#actions[@]} )) || continue

  case "${actions[$index]}" in
    quit)
      niri msg action quit --skip-confirmation
      exit 0
      ;;
    timer)
      timer_menu
      ;;
    cancel-timer)
      "$TIMER" cancel >/dev/null 2>&1
      ;;
    reboot)
      systemctl reboot
      exit 0
      ;;
    poweroff)
      systemctl poweroff
      exit 0
      ;;
    close)
      exit 0
      ;;
  esac
done
