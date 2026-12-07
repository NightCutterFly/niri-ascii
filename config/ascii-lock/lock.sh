#!/usr/bin/env bash
# Запускает нативный ASCII-блокировщик экрана с автоматическим резервом на hyprlock.
set -u

BIN="$HOME/.config/ascii-lock/ascii-lock"

if [[ -x "$BIN" ]]; then
  "$BIN" "$@"
  rc=$?
  [[ $rc -eq 0 ]] && exit 0
fi

# Резервный блокировщик, если сессия или модуль недоступны
if command -v hyprlock >/dev/null 2>&1; then
  pidof hyprlock >/dev/null 2>&1 || exec hyprlock
fi
