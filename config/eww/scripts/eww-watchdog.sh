#!/usr/bin/env bash
# Авто-перезапуск Eww, если демон упал (например, известный краш libdbusmenu-gtk3 в systray).
# Работает с нулевой нагрузкой на CPU; завершается сам, когда завершается текущая сессия Niri.
set -u

NS="${NIRI_SOCKET:-}"
if [[ -z "$NS" ]]; then
  _ns_mtime=0
  for _cand in "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/niri.*.sock; do
    [[ -S "$_cand" ]] || continue
    _m="$(stat -c '%Y' "$_cand" 2>/dev/null || echo 0)"
    if (( _m >= _ns_mtime )); then
      _ns_mtime="$_m"
      NS="$_cand"
    fi
  done
fi

exec 8>"$HOME/.cache/eww-watchdog.lock"
flock -n 8 || exit 0

eww_pid=""
while true; do
  # Если сессия Niri завершилась — выходим
  [[ -n "$NS" && ! -S "$NS" ]] && exit 0

  if [[ -f "$HOME/.cache/eww/switching.lock" ]]; then
    sleep 1
    continue
  fi

  if [[ -n "$eww_pid" && -r "/proc/$eww_pid/comm" && "$(<"/proc/$eww_pid/comm")" == "eww" ]]; then
    sleep 6
    continue
  fi

  eww_pid="$(pgrep -xo eww 2>/dev/null || true)"
  if [[ -z "$eww_pid" ]]; then
    sleep 0.5
    eww_pid="$(pgrep -xo eww 2>/dev/null || true)"
    if [[ ! -f "$HOME/.cache/eww/switching.lock" && -z "$eww_pid" ]] && [[ -z "$NS" || -S "$NS" ]]; then
      "$HOME/.config/eww/start.sh" 8>&- >/dev/null 2>&1 || true
      eww_pid="$(pgrep -xo eww 2>/dev/null || true)"
    fi
  fi
  sleep 6
done
