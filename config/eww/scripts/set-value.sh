#!/usr/bin/env bash
# Применяет введённое значение.
#
#   set-value.sh brightness 70
#   set-value.sh volume 35
set -u

kind="${1:-}"
if [[ $# -ge 2 ]]; then
  raw="${2:-}"
elif [[ ! -t 0 ]]; then
  IFS= read -r raw || raw=""
else
  raw=""
fi
LOG="$HOME/.cache/eww/set-value.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || true

log() {
  printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" >>"$LOG" 2>/dev/null || true
  if [[ -f "$LOG" ]] && (( $(wc -l < "$LOG" 2>/dev/null || echo 0) > 200 )); then
    tail -n 100 "$LOG" >"$LOG.tmp" 2>/dev/null && mv -f "$LOG.tmp" "$LOG" 2>/dev/null || true
  fi
}

case "$kind" in
  brightness) dst=brightness_input ;;
  volume)     dst=volume_input ;;
  *) exit 1 ;;
esac

old="$(eww get "$dst" 2>/dev/null)"

# Поле открывается пустым, но если в нём что-то уже есть и пользователь
# печатает поверх, старый префикс отбрасываем.
if [[ -n "$old" && "$raw" != "$old" && "$raw" == "$old"* ]]; then
  raw="${raw#"$old"}"
fi

log "kind=$kind raw='$raw' old='$old'"

# только целое число 0..100
if [[ ! "$raw" =~ ^[0-9]{1,3}$ ]]; then
  log "  отклонено (не число)"
  exit 1
fi

value=$((10#$raw))
(( value > 100 )) && value=100

if [[ "$kind" == brightness ]]; then
  # Не даём полностью погасить подсветку в 0%
  (( value < 1 )) && value=1
  # Именно со знаком процента! Без него brightnessctl трактует число как
  # абсолютное значение в сырых единицах.
  "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backlight-ctl.sh" set "$value%" >/dev/null 2>&1 \
    || { log "  ошибка backlight-ctl"; exit 1; }
  eww update "brightness_level=$value" >/dev/null 2>&1
else
  wpctl set-volume @DEFAULT_AUDIO_SINK@ "$value%" >/dev/null 2>&1 \
    || { log "  ошибка wpctl"; exit 1; }
  eww update "volume_level=$value" >/dev/null 2>&1
fi
log "  применено: $value"
