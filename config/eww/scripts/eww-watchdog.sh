#!/usr/bin/env bash
# Авто-перезапуск Eww, если демон упал (например, известный краш libdbusmenu-gtk3 в systray).
# Работает с нулевой нагрузкой на CPU; завершается сам, когда завершается текущая сессия Niri.
set -u

NS="${NIRI_SOCKET:-}"
if [[ -z "$NS" ]]; then
  NS="$(ls -t "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/niri.*.sock 2>/dev/null | head -n1 || true)"
fi

exec 8>"$HOME/.cache/eww-watchdog.lock"
flock -n 8 || exit 0

while true; do
  # Если сессия Niri завершилась — выходим
  [[ -n "$NS" && ! -S "$NS" ]] && exit 0

  if [[ -f "$HOME/.cache/eww/switching.lock" ]]; then
    sleep 1
    continue
  fi

  if ! pgrep -x eww >/dev/null 2>&1; then
    sleep 0.5
    if [[ ! -f "$HOME/.cache/eww/switching.lock" ]] && ! pgrep -x eww >/dev/null 2>&1 && [[ -z "$NS" || -S "$NS" ]]; then
      "$HOME/.config/eww/start.sh" 8>&- >/dev/null 2>&1 || true
    fi
  fi
  sleep 2
done
