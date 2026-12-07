#!/usr/bin/env bash
# Меню Bluetooth.
#
# Что было медленно и исправлено:
#   * `bluetoothctl info` вызывался для КАЖДОГО устройства — N медленных
#     вызовов перед показом меню. Теперь состояние берётся тремя
#     быстрыми вызовами: devices / devices Paired / devices Connected.
#   * `bluetoothctl --timeout 20 connect` блокировал меню на 20 секунд.
#     Теперь действие уходит в фон, а скрипт ждёт результата недолго
#     (обычно 1–3 с) и обновляет список НА МЕСТЕ.
#   * `exec "$0"` закрывал и заново открывал окно rofi — «вечное ожидание,
#     пока меню откроется заново». Теперь окно не переоткрывается: цикл
#     просто перерисовывает список.
#   * Сканирование блокировало меню на 8 секунд. Теперь идёт в фоне.
set -u

BT_LOG="$HOME/.cache/eww-bluetooth.log"
show_error() { rofi -e "$1"; }

if ! command -v bluetoothctl >/dev/null 2>&1; then
  show_error 'Не найден bluetoothctl. Установи пакет bluez-utils.'
  exit 1
fi

# --- состояние контроллера ---
controller_powered() {
  bluetoothctl show 2>/dev/null | awk -F': ' '/Powered:/ {print $2; exit}'
}

# --- список устройств: MAC|Название|Состояние ---
# Три вызова bluetoothctl вместо N вызовов info.
device_list() {
  local all paired connected mac name lmac state
  all="$(bluetoothctl devices 2>/dev/null \
    | sed -n 's/^Device \([0-9A-Fa-f:]\{17\}\) \(.*\)$/\1|\2/p')"
  [[ -z "$all" ]] && return 0
  paired="$(bluetoothctl devices Paired 2>/dev/null | awk '{print tolower($2)}')"
  connected="$(bluetoothctl devices Connected 2>/dev/null | awk '{print tolower($2)}')"
  while IFS='|' read -r mac name; do
    [[ -n "$mac" ]] || continue
    lmac="${mac,,}"
    if grep -qx -- "$lmac" <<< "$connected"; then
      state="Подключено"
    elif grep -qx -- "$lmac" <<< "$paired"; then
      state="Сопряжено"
    else
      state="Найдено"
    fi
    printf '%s|%s|%s\n' "$mac" "$name" "$state"
  done <<< "$all"
}

# --- сканирование в фоне (~12 с), меню не замирает ---
start_scan() {
  setsid -f bash -c 'timeout 12 bluetoothctl scan on >"$1" 2>&1; bluetoothctl scan off >/dev/null 2>&1' \
    _ "$BT_LOG" </dev/null >/dev/null 2>&1
}

stop_scan() {
  pkill -f "bluetoothctl scan on" >/dev/null 2>&1 || true
  bluetoothctl scan off >/dev/null 2>&1 || true
}

scanning() {
  pgrep -f "bluetoothctl scan on" >/dev/null 2>&1
}

# --- подключение/отключение: действие в фоне, ожидание короткое ---
bt_action() {
  local mac="$1" action="$2" log="$BT_LOG" i
  setsid -f bash -c 'bluetoothctl --timeout 12 "$1" "$2" >"$3" 2>&1' \
    _ "$action" "$mac" "$log" </dev/null >/dev/null 2>&1
  for i in $(seq 1 16); do
    sleep 0.5
    if [[ "$action" == connect ]]; then
      bluetoothctl devices Connected 2>/dev/null \
        | grep -qi "${mac,,}" && return 0
    else
      bluetoothctl devices Connected 2>/dev/null \
        | grep -qi "${mac,,}" || return 0
    fi
  done
  return 1
}

# --- сопряжение с новым устройством ---
bt_pair() {
  local mac="$1" i
  setsid -f bash -c 'bluetoothctl --agent NoInputNoOutput --timeout 12 pair "$1" >"$2" 2>&1' \
    _ "$mac" "$BT_LOG" </dev/null >/dev/null 2>&1
  for i in $(seq 1 12); do
    sleep 0.5
    bluetoothctl devices Paired 2>/dev/null | grep -qi "${mac,,}" && return 0
  done
  return 1
}

while true; do
  powered="$(controller_powered)"

  if [[ "$powered" != "yes" ]]; then
    choice="$(printf '%s\n' 'Включить Bluetooth' 'Закрыть' \
      | rofi -dmenu -i -p 'Bluetooth выключен' -l 2 -no-custom)" || exit 0
    [[ "$choice" == 'Включить Bluetooth' ]] || exit 0
    bluetoothctl power on >/dev/null 2>&1
    eww update "bluetooth_status=Включён" >/dev/null 2>&1
    sleep 0.2
    continue
  fi

  items=('Обновить список')
  actions=('refresh')

  while IFS='|' read -r mac name state; do
    [[ -n "$mac" ]] || continue
    items+=("${state} · ${name} · ${mac}")
    # Нельзя разделять запись двоеточиями: двоеточия входят в MAC-адрес.
    actions+=("device|${mac}|${state}")
  done < <(device_list)

  if scanning; then
    items+=('Остановить сканирование')
    actions+=('stopscan')
  else
    items+=('Найти устройства (фон, ~10 с)')
    actions+=('scan')
  fi
  items+=('Выключить Bluetooth')
  actions+=('off')
  items+=('Закрыть')
  actions+=('close')

  choice="$(printf '%s\n' "${items[@]}" \
    | rofi -dmenu -i -p 'Bluetooth' -l "${#items[@]}" -no-custom -format i)" || exit 0
  [[ "$choice" =~ ^[0-9]+$ ]] || exit 0
  index="$choice"
  (( index >= 0 && index < ${#actions[@]} )) || continue
  action="${actions[$index]}"

  case "$action" in
    refresh)
      # список и так перечитывается на каждой итерации — просто перерисовываем
      ;;
    scan)
      start_scan
      ;;
    stopscan)
      stop_scan
      ;;
    off)
      stop_scan
      bluetoothctl power off >/dev/null 2>&1
      eww update "bluetooth_status=Выключен" >/dev/null 2>&1
      ;;
    device\|*)
      payload="${action#device|}"
      IFS='|' read -r mac state <<< "$payload"
      case "$state" in
        Подключено)
          if bt_action "$mac" disconnect; then
            eww update "bluetooth_status=$("$HOME/.config/eww/scripts/bluetooth.sh" status 2>/dev/null || echo Включён)" >/dev/null 2>&1
          else
            show_error "Не удалось отключить устройство $mac"
          fi
          ;;
        Сопряжено)
          if bt_action "$mac" connect; then
            eww update "bluetooth_status=Включён" >/dev/null 2>&1
          else
            show_error "Не удалось подключить устройство $mac"
          fi
          ;;
        *)
          if bt_pair "$mac" && bt_action "$mac" connect; then
            eww update "bluetooth_status=Включён" >/dev/null 2>&1
          else
            show_error "Не удалось выполнить pairing устройства $mac"
          fi
          ;;
      esac
      ;;
    close)
      exit 0
      ;;
  esac
done
