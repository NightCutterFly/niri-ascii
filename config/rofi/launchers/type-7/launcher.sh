#!/usr/bin/env bash

## HUD Launcher (GTK4 + Libadwaita + gtk4-layer-shell) с fallback на Rofi.
## Палитра синхронизируется Theme Hub через ~/.config/rofi/theme-colors.rasi.

HUD="$HOME/.config/rofi/scripts/hud-launcher.py"
if [[ -x "$HUD" ]] && command -v python3 >/dev/null 2>&1; then
    exec "$HUD" "$@"
fi

exec rofi \
    -show top \
    -theme "$HOME/.config/rofi/Themes/launcher-active.rasi"
