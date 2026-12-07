#!/usr/bin/env bash
# Быстрая установка громкости конкретного PipeWire sink-input (без запуска Python).
# Использование: set-stream-vol.sh <sid> <percent>
set -u

sid="${1:-}"
raw="${2:-}"
[[ "$sid" =~ ^[0-9]+$ ]] || exit 1

# Округляем/отрезаем дробную часть и зажимаем в 0..100
val="${raw%%.*}"
[[ "$val" =~ ^[0-9]+$ ]] || exit 1
val=$((10#$val))
(( val > 100 )) && val=100

DRAG_TS="$HOME/.cache/eww/vol-drag.ts"
mkdir -p "$HOME/.cache/eww" 2>/dev/null || true
date +%s%3N > "$DRAG_TS" 2>/dev/null || true

pactl set-sink-input-volume "$sid" "${val}%" >/dev/null 2>&1 || exit 1
eww update "media_active_vol=$val" >/dev/null 2>&1 || true
