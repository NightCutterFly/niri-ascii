#!/usr/bin/env bash
# Быстрая установка яркости / основной громкости (без отскока ползунка и со скроллом).
#   set-level.sh brightness <1..100|up|down>
#   set-level.sh volume     <0..100|up|down>
set -u
export LC_ALL=C

kind="${1:-}"
arg="${2:-}"
CACHE_DIR="$HOME/.cache/eww"
mkdir -p "$CACHE_DIR" 2>/dev/null || true

mark_drag() {
  date +%s%3N > "$CACHE_DIR/${1}-drag.ts" 2>/dev/null || true
}

case "$kind" in
  brightness)
    if [[ "$arg" == "up" || "$arg" == "down" ]]; then
      cur="$("$HOME/.config/eww/scripts/brightness.sh" 2>/dev/null)"
      [[ "$cur" =~ ^[0-9]+$ ]] || cur=50
      if [[ "$arg" == "up" ]]; then val=$((10#$cur + 5)); else val=$((10#$cur - 5)); fi
    else
      val="${arg%%[.,]*}"
      [[ "$val" =~ ^[0-9]+$ ]] || exit 1
      val=$((10#$val))
    fi
    (( val < 1 )) && val=1
    (( val > 100 )) && val=100
    mark_drag brightness
    "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backlight-ctl.sh" set "${val}%" >/dev/null 2>&1 || exit 1
    eww update "brightness_level=$val" >/dev/null 2>&1 || true
    ;;
  volume)
    if [[ "$arg" == "up" || "$arg" == "down" ]]; then
      cur="$("$HOME/.config/eww/scripts/volume.sh" 2>/dev/null)"
      [[ "$cur" =~ ^[0-9]+$ ]] || cur=50
      if [[ "$arg" == "up" ]]; then val=$((10#$cur + 5)); else val=$((10#$cur - 5)); fi
    else
      val="${arg%%[.,]*}"
      [[ "$val" =~ ^[0-9]+$ ]] || exit 1
      val=$((10#$val))
    fi
    (( val < 0 )) && val=0
    (( val > 100 )) && val=100
    mark_drag volume
    wpctl set-volume @DEFAULT_AUDIO_SINK@ "${val}%" >/dev/null 2>&1 || exit 1
    eww update "volume_level=$val" >/dev/null 2>&1 || true
    ;;
  *)
    exit 1
    ;;
esac
