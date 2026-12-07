#!/usr/bin/env bash
set -u

case "${1:-}" in
  status)
    if bluetoothctl show 2>/dev/null | grep -q 'Powered: yes'; then
      echo "Включён"
    else
      echo "Выключен"
    fi
    ;;
  toggle)
    if bluetoothctl show 2>/dev/null | grep -q 'Powered: yes'; then
      bluetoothctl power off
    else
      bluetoothctl power on
    fi
    ;;
  *)
    echo "Usage: bluetooth.sh {status|toggle}" >&2
    exit 1
    ;;
esac
