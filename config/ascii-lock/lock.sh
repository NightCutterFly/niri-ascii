#!/usr/bin/env bash
# Запускает нативный ASCII-блокировщик экрана или режим ожидания (--screensaver)
# с бесшовным переходом screensaver -> lockscreen по SIGUSR1 и резервом на hyprlock.
set -u

BIN="$HOME/.config/ascii-lock/ascii-lock"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp}"
SS_PID_FILE="$RUNTIME_DIR/ascii-screensaver.pid"
LOCK_FLOCK="$RUNTIME_DIR/ascii-lock.flock"

if [[ "${1:-}" == "--screensaver" ]]; then
  if [[ -x "$BIN" ]]; then
    exec "$BIN" "$@"
  fi
  exit 0
fi

is_lock_held() {
  [[ -e "$LOCK_FLOCK" ]] && command -v flock >/dev/null 2>&1 && ! flock -n "$LOCK_FLOCK" true 2>/dev/null
}

# Если сейчас активен режим ожидания (screensaver) — бесшовно переводим его в lockscreen по SIGUSR1
if [[ "${1:-}" != "--demo" && -r "$SS_PID_FILE" ]]; then
  ss_pid="$(<"$SS_PID_FILE")"
  if [[ "$ss_pid" =~ ^[0-9]+$ ]] && kill -0 "$ss_pid" 2>/dev/null; then
    comm="$(cat "/proc/$ss_pid/comm" 2>/dev/null || true)"
    if [[ "$comm" == "ascii-lock" ]]; then
      kill -USR1 "$ss_pid" 2>/dev/null || true
      promoted=0
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        if is_lock_held; then
          promoted=1
          break
        fi
        kill -0 "$ss_pid" 2>/dev/null || break
        sleep 0.15
      done
      if (( promoted == 1 )); then
        while kill -0 "$ss_pid" 2>/dev/null; do
          sleep 0.2
        done
        exit 0
      fi
      # Если скринсейвер уже завершался (PH_SHATTER) и не перешёл в lock — падаем дальше и запускаем lock!
    fi
  fi
fi

if [[ -x "$BIN" ]]; then
  "$BIN" "$@"
  rc=$?
  [[ $rc -eq 0 ]] && exit 0
fi

# Резервный блокировщик только для реальной блокировки (никогда не в --demo)
if [[ "${1:-}" != "--demo" ]] && command -v hyprlock >/dev/null 2>&1; then
  pidof hyprlock >/dev/null 2>&1 || exec hyprlock
fi
