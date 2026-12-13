#!/usr/bin/env bash
# Данные батареи:
#   battery.sh       — строка процента ("85%") + уведомления о разряде
#   battery.sh json  — JSON {"level":"85%","state":"Charging","icon":"..."}
set -u

MODE="${1:-text}"
STATE="$HOME/.cache/eww/battery-notify-level"
ICONS="$HOME/.config/eww/icons"
mkdir -p "$(dirname "$STATE")" 2>/dev/null || true

for bat in /sys/class/power_supply/*; do
  [[ -r "$bat/type" && "$(<"$bat/type")" == "Battery" ]] || continue
  [[ -r "$bat/scope" && "$(<"$bat/scope")" == "Device" ]] && continue
  [[ -r "$bat/capacity" && -r "$bat/status" ]] || continue
  level="$(<"$bat/capacity")"
  status="$(<"$bat/status")"
  previous=""
  [[ -r "$STATE" ]] && previous="$(<"$STATE")"

  # Уведомляем только при реальном пересечении порога вниз. Пока ноутбук
  # заряжается, обновляем базовый уровень, чтобы после нового разряда
  # уведомления снова сработали.
  if [[ "$status" == "Discharging" && "$previous" =~ ^[0-9]+$ && "$level" =~ ^[0-9]+$ ]]; then
    for threshold in 30 20 10; do
      if (( 10#$previous > threshold && 10#$level <= threshold )); then
        case "$threshold" in
          30) title="Низкий заряд"; body="Осталось $level% батареи"; urgency=low ;;
          20) title="Очень низкий заряд"; body="Осталось $level% батареи — подключите зарядку"; urgency=normal ;;
          10) title="Критический заряд"; body="Осталось $level% батареи — подключите зарядку сейчас"; urgency=critical ;;
        esac
        if command -v notify-send >/dev/null 2>&1; then
          notify-send -u "$urgency" -i battery "$title" "$body" 2>/dev/null || true
        fi
      fi
    done
  fi

  printf '%s\n' "$level" > "$STATE" 2>/dev/null || true

  if [[ "$MODE" == "json" ]]; then
    if [[ "$status" == "Charging" ]]; then
      icon="$ICONS/battery-charging.svg"
    elif [[ "$level" =~ ^[0-9]+$ ]] && (( 10#$level <= 30 )); then
      icon="$ICONS/battery-low.svg"
    else
      icon="$ICONS/battery-normal.svg"
    fi
    printf '{"level":"%s%%","state":"%s","icon":"%s"}\n' "$level" "$status" "$icon"
  else
    printf '%s%%\n' "$level"
  fi
  exit 0
done

if [[ "$MODE" == "json" ]]; then
  printf '{"level":"--","state":"Unknown","icon":"%s/battery-normal.svg"}\n' "$ICONS"
else
  echo "--"
fi
