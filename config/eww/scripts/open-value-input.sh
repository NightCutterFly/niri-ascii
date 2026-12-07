#!/usr/bin/env bash
# Переключает всплывающее меню точного ввода яркости / громкости с анимацией и подложкой.
#   open-value-input.sh brightness
#   open-value-input.sh volume
set -u

case "${1:-}" in
  brightness) dst=brightness_input; win=brightness-input ;;
  volume)     dst=volume_input;     win=volume-input ;;
  *) exit 1 ;;
esac

eww update "$dst=" >/dev/null 2>&1 || true
exec "$HOME/.config/eww/scripts/popup-ctl.sh" toggle "$win"
