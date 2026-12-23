#!/usr/bin/env bash
set -u
export LC_ALL=C

wifi_iface() {
  nmcli -t -f DEVICE,TYPE device status 2>/dev/null \
    | awk -F: '$2 == "wifi" {print $1; exit}'
}

ethernet_conn() {
  nmcli -t -f TYPE,STATE,CONNECTION device status 2>/dev/null \
    | awk -F: '$1 == "ethernet" && $2 ~ /^connected/ {print $3; exit}'
}

case "${1:-}" in
  status)
    eth="$(ethernet_conn)"
    if [[ -n "$eth" ]]; then
      printf 'Провод · %s\n' "$eth"
      exit 0
    fi

    radio="$(nmcli -t -f WIFI radio 2>/dev/null)"
    if [[ "$radio" != "enabled" ]]; then
      echo "Выключен"
      exit 0
    fi

    iface="$(wifi_iface)"
    if [[ -z "$iface" ]]; then
      echo "Включён · нет подключения"
      exit 0
    fi

    state="$(nmcli -g GENERAL.STATE device show "$iface" 2>/dev/null)"
    connection="$(nmcli -g GENERAL.CONNECTION device show "$iface" 2>/dev/null)"

    if [[ "$state" == 100* && -n "$connection" && "$connection" != "--" ]]; then
      printf 'Подключён · %s\n' "$connection"
    else
      echo "Включён · нет подключения"
    fi
    ;;

  toggle)
    if [[ "$(nmcli -t -f WIFI radio)" == "enabled" ]]; then
      nmcli radio wifi off
    else
      nmcli radio wifi on
    fi
    ;;

  scan)
    iface="$(wifi_iface)"
    [[ -n "$iface" ]] && nmcli device wifi rescan ifname "$iface"
    ;;

  *)
    echo "Usage: wifi.sh {status|toggle|scan}" >&2
    exit 1
    ;;
esac
