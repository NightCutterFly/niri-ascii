#!/usr/bin/env bash
# Меню Wi-Fi (поддержка открытых, WPA/WPA2/WPA3-PSK и WPA2/WPA3-Enterprise 802.1X).
#
# Что было медленно и исправлено:
#   * `nmcli --wait 25 connection up` — ожидание до 25 секунд, меню
#     висело. Теперь подключение уходит в фон, скрипт отслеживает завершение
#     процесса и обновляет список НА МЕСТЕ.
#   * `exec "$0"` закрывал и заново открывал окно rofi. Теперь окно
#     не переоткрывается — цикл просто перерисовывает список.
#   * `sleep 2` после пересканирования и `sleep 0.4` после действий
#     замораживали меню. Сканирование теперь идёт в фоне.
set -u

show_error() { rofi -e "$1"; }

iface="$(LC_ALL=C nmcli -t -f DEVICE,TYPE device status 2>/dev/null \
  | awk -F: '$2 == "wifi" {print $1; exit}')"
if [[ -z "$iface" ]]; then
  show_error "Не найден Wi-Fi-интерфейс NetworkManager"
  exit 1
fi

# Текущее состояние Wi-Fi для иконки в панели
wifi_status() {
  "$HOME/.config/eww/scripts/wifi.sh" status 2>/dev/null
}

radio_on() {
  [[ "$(LC_ALL=C nmcli -t -f WIFI radio 2>/dev/null | head -n1)" == "enabled" ]]
}

is_enterprise() {
  [[ "$1" == *802.1X* || "$1" == *802.1x* ]]
}

# --- разбор строки nmcli (экранированные двоеточия) ---
parse_nmcli_line() {
  local line="$1" char escaped=0 field="" i
  fields=()
  for ((i = 0; i < ${#line}; i++)); do
    char="${line:i:1}"
    if (( escaped )); then
      field+="$char"
      escaped=0
    elif [[ "$char" == "\\" ]]; then
      escaped=1
    elif [[ "$char" == ":" ]]; then
      fields+=("$field")
      field=""
    else
      field+="$char"
    fi
  done
  (( escaped )) && field+="\\"
  fields+=("$field")
}

# nmcli экранирует «:» и «\» обратным слэшем — возвращаем как было
unescape() {
  local s="$1" out="" i char esc=0
  for ((i = 0; i < ${#s}; i++)); do
    char="${s:i:1}"
    if (( esc )); then out+="$char"; esc=0
    elif [[ "$char" == "\\" ]]; then esc=1
    else out+="$char"; fi
  done
  (( esc )) && out+="\\"
  printf '%s' "$out"
}

CREATED_EAP_UUID=""

# --- подключение в фоне: не блокируем меню на полминуты ---
# SSID, логин и пароль передаются позиционными параметрами, а не подстановкой
# в строку — иначе кавычка в названии сети или пароле ломает команду.
connect_in_background() {
  local uuid="$1" ssid="$2" security="$3"
  local identity="" password="" method_idx="" eap="" phase2="" add_out=""
  local -a extra_args=()
  local log="$HOME/.cache/eww-wifi-connect.log"
  local rc_file="$HOME/.cache/eww-wifi-connect.rc"
  CREATED_EAP_UUID=""
  : >"$log"
  rm -f "$rc_file"

  if [[ -n "$uuid" ]]; then
    setsid -f bash -c 'nmcli --wait 18 connection up uuid "$1" ifname "$2" >"$3" 2>&1; printf "%s\n" "$?" >"$4"' \
      _ "$uuid" "$iface" "$log" "$rc_file" </dev/null >/dev/null 2>&1
  elif is_enterprise "$security"; then
    identity="$(rofi -dmenu -i -p "Логин: $ssid" -l 0 \
      -mesg "Логин или учётная запись (например, 12345678 или user@domain)" </dev/null)" || return 1
    [[ -n "$identity" ]] || return 1

    password="$(rofi -dmenu -password -i -p "Пароль: $ssid" -l 0 </dev/null)" || return 1
    [[ -n "$password" ]] || return 1

    method_idx="$(printf '%s\n' \
      'PEAP + MSCHAPv2 (по умолчанию — eduroam / корпоративный)' \
      'PEAP + MSCHAPv2 (старый TLS — если стандарт не пускает)' \
      'TTLS + MSCHAPv2' \
      'TTLS + PAP' \
      'PEAP + GTC' \
      | rofi -dmenu -i -p "Метод: $ssid" -l 5 -no-custom -format i)" || return 1

    case "$method_idx" in
      0)
        eap="peap"
        phase2="mschapv2"
        ;;
      1)
        eap="peap"
        phase2="mschapv2"
        extra_args=(
          802-1x.phase1-auth-flags "tls-1-0-enable,tls-1-1-enable"
          802-1x.openssl-ciphers "DEFAULT@SECLEVEL=0"
        )
        ;;
      2)
        eap="ttls"
        phase2="mschapv2"
        ;;
      3)
        eap="ttls"
        phase2="pap"
        ;;
      4)
        eap="peap"
        phase2="gtc"
        ;;
      *)
        return 1
        ;;
    esac

    if ! add_out="$(LC_ALL=C nmcli connection add type wifi \
      con-name "$ssid" ifname "$iface" ssid "$ssid" autoconnect yes \
      wifi-sec.key-mgmt wpa-eap \
      802-1x.eap "$eap" \
      802-1x.phase2-auth "$phase2" \
      802-1x.identity "$identity" \
      802-1x.password "$password" \
      802-1x.password-flags 0 \
      802-1x.system-ca-certs no \
      "${extra_args[@]}" 2>&1)"; then
      show_error "Не удалось создать профиль 802.1X:\n$add_out"
      return 1
    fi

    CREATED_EAP_UUID="$(printf '%s\n' "$add_out" \
      | grep -oE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -n1)"
    if [[ -z "$CREATED_EAP_UUID" ]]; then
      show_error "Не удалось получить UUID профиля 802.1X для $ssid"
      return 1
    fi

    setsid -f bash -c 'nmcli --wait 20 connection up uuid "$1" ifname "$2" >"$3" 2>&1; printf "%s\n" "$?" >"$4"' \
      _ "$CREATED_EAP_UUID" "$iface" "$log" "$rc_file" </dev/null >/dev/null 2>&1
  elif [[ -z "$security" || "$security" == "--" ]]; then
    setsid -f bash -c 'nmcli --wait 15 device wifi connect "$1" ifname "$2" >"$3" 2>&1; printf "%s\n" "$?" >"$4"' \
      _ "$ssid" "$iface" "$log" "$rc_file" </dev/null >/dev/null 2>&1
  else
    password="$(rofi -dmenu -password -i -p "Пароль: $ssid" -l 0 </dev/null)" || return 1
    [[ -n "$password" ]] || return 1
    setsid -f bash -c 'nmcli --wait 15 device wifi connect "$1" password "$2" ifname "$3" >"$4" 2>&1; printf "%s\n" "$?" >"$5"' \
      _ "$ssid" "$password" "$iface" "$log" "$rc_file" </dev/null >/dev/null 2>&1
  fi
}

# --- ждём подключения, но реагируем сразу, если nmcli завершился ---
wait_connected() {
  local target_ssid="$1" max_steps="${2:-36}" i rc state active_ssid
  local rc_file="$HOME/.cache/eww-wifi-connect.rc"
  for i in $(seq 1 "$max_steps"); do
    sleep 0.5
    if [[ -s "$rc_file" ]]; then
      rc="$(head -n1 "$rc_file" 2>/dev/null || echo 1)"
      [[ "$rc" == "0" ]] && return 0
      return 1
    fi
    state="$(LC_ALL=C nmcli -g GENERAL.STATE device show "$iface" 2>/dev/null | head -n1)"
    if [[ "$state" == 100* ]]; then
      active_ssid="$(LC_ALL=C nmcli -t -f ACTIVE,SSID device wifi list --rescan no ifname "$iface" 2>/dev/null \
        | awk -F: '$1 == "yes" {sub(/^[^:]*:/, ""); print; exit}')"
      active_ssid="$(unescape "$active_ssid")"
      [[ "$active_ssid" == "$target_ssid" ]] && return 0
    fi
  done
  return 1
}

# --- список сетей: без пересканирования, из кэша NM ---
wifi_list() {
  LC_ALL=C nmcli -t -f IN-USE,SSID,SIGNAL,SECURITY device wifi list --rescan no ifname "$iface" 2>/dev/null
}

# --- сохранённый профиль для SSID ---
saved_uuid_for() {
  local ssid="$1" uuid type profile_ssid
  while IFS=: read -r uuid type; do
    [[ "$type" == "802-11-wireless" ]] || continue
    profile_ssid="$(nmcli -g 802-11-wireless.ssid connection show uuid "$uuid" 2>/dev/null | head -n1)"
    if [[ "$profile_ssid" == "$ssid" ]]; then
      printf '%s\n' "$uuid"
      return 0
    fi
  done < <(LC_ALL=C nmcli -t -f UUID,TYPE connection show 2>/dev/null)
  return 1
}

# --- удаление сохранённого профиля Wi-Fi (смена пароля / переподключение) ---
forget_saved_network() {
  local -a f_items=() f_uuids=()
  local uuid type name km tag choice idx
  while IFS= read -r line; do
    [[ -z "$line" ]] && continue
    parse_nmcli_line "$line"
    ((${#fields[@]} >= 3)) || continue
    uuid="${fields[0]}"
    type="${fields[1]}"
    name="${fields[2]}"
    [[ "$type" == "802-11-wireless" ]] || continue
    km="$(nmcli -g 802-11-wireless-security.key-mgmt connection show uuid "$uuid" 2>/dev/null | head -n1)"
    tag=""
    [[ "$km" == "wpa-eap" ]] && tag="  · 802.1X"
    f_items+=("${name}${tag}")
    f_uuids+=("$uuid")
  done < <(LC_ALL=C nmcli -t -f UUID,TYPE,NAME connection show 2>/dev/null)

  if ((${#f_items[@]} == 0)); then
    show_error "Нет сохранённых Wi-Fi сетей"
    return 0
  fi

  choice="$(printf '%s\n' "${f_items[@]}" \
    | rofi -dmenu -i -p 'Забыть сеть' -l "${#f_items[@]}" -no-custom -format i)" || return 0
  [[ "$choice" =~ ^[0-9]+$ ]] || return 0
  idx="$choice"
  (( idx >= 0 && idx < ${#f_uuids[@]} )) || return 0
  nmcli connection delete uuid "${f_uuids[$idx]}" >/dev/null 2>&1 || true
  eww update "wifi_status=$(wifi_status)" >/dev/null 2>&1
}

while true; do
  if ! radio_on; then
    choice="$(printf '%s\n' 'Включить Wi-Fi' 'Закрыть' \
      | rofi -dmenu -i -p 'Wi-Fi выключен' -l 2 -no-custom)" || exit 0
    [[ "$choice" == 'Включить Wi-Fi' ]] || exit 0
    nmcli radio wifi on >/dev/null 2>&1
    eww update "wifi_status=$(wifi_status)" >/dev/null 2>&1
    sleep 0.2
    continue
  fi

  items=('Обновить список' 'Пересканировать (фон)')
  actions=('refresh' 'rescan')
  ssids=('' '')
  securities=('' '')

  declare -A seen_ssid=()
  while IFS= read -r line; do
    [[ -z "$line" ]] && continue
    parse_nmcli_line "$line"
    ((${#fields[@]} >= 4)) || continue
    in_use="${fields[0]}"
    ssid="${fields[1]}"
    signal="${fields[2]}"
    security="${fields[3]}"
    [[ -n "$ssid" ]] || continue

    # Дедупликация одинаковых SSID (в универе много точек доступа на один SSID):
    # оставляем активную (*) или первую (с самым сильным сигналом).
    if [[ -n "${seen_ssid["$ssid"]:-}" ]]; then
      if [[ "$in_use" == "*" ]]; then
        prev_idx="${seen_ssid["$ssid"]}"
        security_label="$security"
        [[ -z "$security_label" || "$security_label" == "--" ]] && security_label='открытая'
        items[$prev_idx]="Подключено · ${ssid}  · ${signal}%  · ${security_label}"
        securities[$prev_idx]="$security"
      fi
      continue
    fi

    mark='  '
    [[ "$in_use" == "*" ]] && mark='Подключено · '
    security_label="$security"
    [[ -z "$security_label" || "$security_label" == "--" ]] && security_label='открытая'
    seen_ssid["$ssid"]="${#items[@]}"
    items+=("${mark}${ssid}  · ${signal}%  · ${security_label}")
    actions+=("network")
    ssids+=("$ssid")
    securities+=("$security")
  done < <(wifi_list)
  unset seen_ssid

  items+=('Забыть сохранённую сеть…')
  actions+=('forget')
  items+=('Выключить Wi-Fi')
  actions+=('off')
  items+=('Закрыть')
  actions+=('close')

  choice="$(printf '%s\n' "${items[@]}" \
    | rofi -dmenu -i -p 'Wi-Fi' -l "${#items[@]}" -no-custom -format i)" || exit 0
  [[ "$choice" =~ ^[0-9]+$ ]] || exit 0
  index="$choice"
  (( index >= 0 && index < ${#actions[@]} )) || continue
  action="${actions[$index]}"

  case "$action" in
    refresh)
      # перечитываем список на следующей итерации
      ;;
    rescan)
      # сканирование в фоне — меню не замирает
      setsid -f bash -c 'nmcli device wifi rescan ifname "$1" >/dev/null 2>&1' \
        _ "$iface" </dev/null >/dev/null 2>&1
      ;;
    forget)
      forget_saved_network
      ;;
    off)
      nmcli radio wifi off >/dev/null 2>&1
      eww update "wifi_status=Выключен" >/dev/null 2>&1
      ;;
    network)
      ssid="${ssids[$index]}"
      security="${securities[$index]}"
      uuid="$(saved_uuid_for "$ssid" || true)"
      connect_in_background "$uuid" "$ssid" "$security" || continue
      max_steps=30
      is_enterprise "$security" && max_steps=42
      if wait_connected "$ssid" "$max_steps"; then
        eww update "wifi_status=$(wifi_status)" >/dev/null 2>&1
      else
        if [[ -n "$CREATED_EAP_UUID" ]]; then
          nmcli connection delete uuid "$CREATED_EAP_UUID" >/dev/null 2>&1 || true
          CREATED_EAP_UUID=""
        fi
        output="$(cat "$HOME/.cache/eww-wifi-connect.log" 2>/dev/null || true)"
        if is_enterprise "$security"; then
          hint="Проверьте логин (с доменом @... или без), пароль или выберите метод «старый TLS» / TTLS."
          [[ -n "$output" ]] && show_error "${output}\n\n${hint}" || show_error "Не удалось подключиться к $ssid.\n\n${hint}"
        else
          [[ -n "$output" ]] && show_error "$output"
        fi
      fi
      ;;
    close)
      exit 0
      ;;
  esac
done
