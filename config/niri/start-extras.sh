#!/usr/bin/env bash
# Запуск новых фоновых демонов (cliphist, hypridle, wlsunset) без перезагрузки.
set -u

if command -v cliphist >/dev/null 2>&1; then
  pgrep -f "wl-paste --type text --watch cliphist store" >/dev/null 2>&1 \
    || setsid -f wl-paste --type text --watch cliphist store </dev/null >/dev/null 2>&1
  pgrep -f "wl-paste --type image --watch cliphist store" >/dev/null 2>&1 \
    || setsid -f wl-paste --type image --watch cliphist store </dev/null >/dev/null 2>&1
fi

if command -v hypridle >/dev/null 2>&1; then
  pgrep -x hypridle >/dev/null 2>&1 \
    || setsid -f hypridle </dev/null >/dev/null 2>&1
fi

if command -v wlsunset >/dev/null 2>&1; then
  "$HOME/.config/eww/scripts/night-light.sh" boot >/dev/null 2>&1 || true
fi

if [[ -x "$HOME/.config/niri/sticky-windows.py" ]]; then
  pgrep -f "sticky-windows.py daemon" >/dev/null 2>&1 \
    || setsid -f python3 "$HOME/.config/niri/sticky-windows.py" daemon </dev/null >/dev/null 2>&1
fi

# Единое управление SwayNC через systemd --user + iGPU drop-in (без дублирующихся экземпляров)
if [[ -x "$HOME/.config/niri/swaync-ctl.sh" ]]; then
  "$HOME/.config/niri/swaync-ctl.sh" start >/dev/null 2>&1 || true
fi
