#!/usr/bin/env bash
# Универсальный helper управления яркостью:
#   1) Выбирает реальное устройство в /sys/class/backlight/ (приоритет: amdgpu_bl*, intel_backlight, nvidia_wmi_ec_backlight, nvidia_*, любое другое)
#   2) Если /sys/class/backlight/ пустой — пробует ddcutil (для внешних мониторов)
#   3) Если ничего нет — сообщает причину (например, на ASUS TUF нужен параметр ядра acpi_backlight=native)
set -euo pipefail

pick_backlight_dev() {
  local d bn
  for pat in "amdgpu_bl*" "intel_backlight" "nvidia_wmi_ec_backlight" "nvidia_*" "*"; do
    for d in /sys/class/backlight/$pat; do
      [[ -e "$d" ]] || continue
      bn="$(basename "$d")"
      printf '%s\n' "$bn"
      return 0
    done
  done
  return 1
}

notify_no_backlight() {
  local stamp="${XDG_RUNTIME_DIR:-/tmp}/niri-no-backlight-warned"
  if [[ ! -f "$stamp" ]] && command -v notify-send >/dev/null 2>&1; then
    : > "$stamp" 2>/dev/null || true
    notify-send -u normal "Яркость недоступна" \
      "/sys/class/backlight пуст. На ноутбуках ASUS/AMD добавьте параметр ядра acpi_backlight=native (для внешнего монитора установите ddcutil)." \
      2>/dev/null || true
  fi
}

DEV="$(pick_backlight_dev || true)"
ACTION="${1:-get}"
VAL="${2:-}"

case "$ACTION" in
  get)
    if [[ -n "$DEV" ]] && command -v brightnessctl >/dev/null 2>&1; then
      brightnessctl -d "$DEV" -m 2>/dev/null | awk -F, '
        NR == 1 {
          v = $4; sub(/%$/, "", v)
          if (v ~ /^[0-9]+$/) print v; else print 0
          found = 1; exit
        }
        END { if (!found) print 0 }
      '
    elif command -v ddcutil >/dev/null 2>&1; then
      ddcutil getvcp 10 --brief 2>/dev/null | awk '{print int($4)}' || echo 0
    else
      echo 0
    fi
    ;;
  set)
    [[ -n "$VAL" ]] || exit 1
    if [[ -n "$DEV" ]] && command -v brightnessctl >/dev/null 2>&1; then
      brightnessctl -d "$DEV" set "$VAL" >/dev/null 2>&1
    elif command -v ddcutil >/dev/null 2>&1; then
      case "$VAL" in
        +*) ddcutil setvcp 10 + "${VAL//[^0-9]/}" >/dev/null 2>&1 ;;
        *-) ddcutil setvcp 10 - "${VAL//[^0-9]/}" >/dev/null 2>&1 ;;
        *)  ddcutil setvcp 10 "${VAL//[^0-9]/}" >/dev/null 2>&1 ;;
      esac
    else
      notify_no_backlight
      exit 1
    fi
    ;;
  *)
    echo "Usage: $0 <get|set> [value]" >&2
    exit 2
    ;;
esac
