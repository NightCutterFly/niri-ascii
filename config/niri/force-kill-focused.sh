#!/usr/bin/env bash
# Принудительно завершает активное зависшее окно (SIGKILL / kill -9).
# Хоткей в Niri: Mod+Shift+Q.
set -u

if [[ -z "${NIRI_SOCKET:-}" || ! -S "${NIRI_SOCKET:-}" ]]; then
  _ns="$(ls -t "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/niri.*.sock 2>/dev/null | head -n1 || true)"
  [[ -n "$_ns" ]] && export NIRI_SOCKET="$_ns"
fi

info="$(niri msg -j focused-window 2>/dev/null | python3 -c '
import json, sys
try:
    w = json.load(sys.stdin)
    if isinstance(w, dict) and w.get("pid"):
        print(w["pid"], w.get("title") or w.get("app_id") or "Window", sep="\t")
except Exception:
    pass
')"

[[ -n "$info" ]] || exit 0
IFS=$'\t' read -r pid title <<< "$info"
[[ "$pid" =~ ^[0-9]+$ ]] || exit 0

comm="$(ps -p "$pid" -o comm= 2>/dev/null | xargs || true)"
case "$comm" in
  niri|systemd|dbus-broker|eww|swaync|xwayland-satellite|Xwayland)
    command -v notify-send >/dev/null 2>&1 && notify-send -t 2500 "Защита" "Системный процесс ($comm) не был убит" || true
    exit 0
    ;;
esac

kill -9 "$pid" 2>/dev/null || true
command -v notify-send >/dev/null 2>&1 && notify-send -t 2000 "Принудительно закрыто" "${title} (PID ${pid})" || true
