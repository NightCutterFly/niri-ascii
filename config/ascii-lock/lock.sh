#!/usr/bin/env bash
# Запускает нативный ASCII-блокировщик экрана или режим ожидания (--screensaver)
# с бесшовным переходом screensaver -> lockscreen по SIGUSR1 и резервом на hyprlock.
set -u

BIN="$HOME/.config/ascii-lock/ascii-lock"
SS_PID_FILE="${XDG_RUNTIME_DIR:-/tmp}/ascii-screensaver.pid"

if [[ "${1:-}" == "--screensaver" ]]; then
  if [[ -x "$BIN" ]]; then
    exec "$BIN" "$@"
  fi
  exit 0
fi

# Если сейчас активен режим ожидания (screensaver) — бесшовно переводим его в lockscreen по SIGUSR1
if [[ "${1:-}" != "--demo" && -r "$SS_PID_FILE" ]]; then
  ss_pid="$(<"$SS_PID_FILE")"
  if [[ "$ss_pid" =~ ^[0-9]+$ ]] && kill -0 "$ss_pid" 2>/dev/null; then
    comm="$(cat "/proc/$ss_pid/comm" 2>/dev/null || true)"
    if [[ "$comm" == "ascii-lock" ]]; then
      kill -USR1 "$ss_pid" 2>/dev/null || true
      while kill -0 "$ss_pid" 2>/dev/null; do
        sleep 0.2
      done
      exit 0
    fi
  fi
fi

if [[ -x "$BIN" ]]; then
  "$BIN" "$@"
  rc=$?
  [[ $rc -eq 0 ]] && exit 0
fi

# Резервный блокировщик, если сессия или модуль недоступны
if command -v hyprlock >/dev/null 2>&1; then
  pidof hyprlock >/dev/null 2>&1 || exec hyprlock
fi
