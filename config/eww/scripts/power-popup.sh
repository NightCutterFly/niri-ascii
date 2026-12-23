#!/usr/bin/env bash
# Действия для Eww-попапа «Питание» (power-popup).
#   power-popup.sh sync
#   power-popup.sh timer <мин>
#   power-popup.sh cancel-timer
#   power-popup.sh open-input
#   power-popup.sh apply-input <текст>
#   power-popup.sh quit|reboot|poweroff
set -u

CFG="$HOME/.config/eww"
TIMER="$CFG/scripts/shutdown-timer.sh"

sync_timer() {
  local label=""
  [[ -x "$TIMER" ]] && label="$("$TIMER" label 2>/dev/null || true)"
  eww update "shutdown_left=$label" >/dev/null 2>&1 || true
}

case "${1:-sync}" in
  sync)
    eww update "timer_input_open=false" "timer_input=" >/dev/null 2>&1 || true
    sync_timer
    ;;
  timer)
    mins="${2:-}"
    [[ -x "$TIMER" && "$mins" =~ ^[0-9]{1,4}$ ]] || exit 1
    "$TIMER" set "$mins" >/dev/null 2>&1 || true
    eww update "timer_input_open=false" "timer_input=" >/dev/null 2>&1 || true
    sync_timer
    ;;
  cancel-timer)
    [[ -x "$TIMER" ]] && "$TIMER" cancel >/dev/null 2>&1 || true
    sync_timer
    ;;
  open-input)
    eww update "timer_input=" "timer_input_open=true" >/dev/null 2>&1 || true
    ;;
  apply-input)
    if [[ $# -ge 2 ]]; then
      raw="${2:-}"
    elif [[ ! -t 0 ]]; then
      IFS= read -r raw || raw=""
    else
      raw=""
    fi
    mins="${raw//[^0-9]/}"
    if [[ -n "$mins" && -x "$TIMER" ]]; then
      mins=$((10#$mins))
      (( mins < 1 )) && mins=1
      (( mins > 1440 )) && mins=1440
      "$TIMER" set "$mins" >/dev/null 2>&1 || true
    fi
    eww update "timer_input_open=false" "timer_input=" >/dev/null 2>&1 || true
    sync_timer
    ;;
  lock)
    "$CFG/scripts/popup-ctl.sh" close-all
    if [[ -x "$HOME/.config/ascii-lock/lock.sh" ]]; then
      setsid -f "$HOME/.config/ascii-lock/lock.sh" </dev/null >/dev/null 2>&1
    elif command -v hyprlock >/dev/null 2>&1; then
      setsid -f bash -c 'pidof hyprlock >/dev/null 2>&1 || exec hyprlock' </dev/null >/dev/null 2>&1
    else
      notify-send -t 3000 "Блокировка экрана" "Блокировщик не найден" 2>/dev/null || true
    fi
    ;;
  quit)
    "$CFG/scripts/popup-ctl.sh" close-all
    if [[ -z "${NIRI_SOCKET:-}" || ! -S "${NIRI_SOCKET:-}" ]]; then
      _ns="$(ls -t "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/niri.*.sock 2>/dev/null | head -n1 || true)"
      [[ -n "$_ns" ]] && export NIRI_SOCKET="$_ns"
    fi
    niri msg action quit --skip-confirmation >/dev/null 2>&1 || true
    ;;
  reboot)
    "$CFG/scripts/popup-ctl.sh" close-all
    systemctl reboot
    ;;
  poweroff)
    "$CFG/scripts/popup-ctl.sh" close-all
    systemctl poweroff
    ;;
  *)
    exit 1
    ;;
esac
