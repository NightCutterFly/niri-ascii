#!/usr/bin/env bash
## Универсальный диспетчер лаунчера (Mod+D и кнопка в панели Eww).
## Режим задаётся в Theme Hub → Оформление → Лаунчер (~/.config/rofi/launcher-mode.json):
##   - hud:           GTK4 HUD Launcher (~/.config/rofi/scripts/hud-launcher.py)
##   - rofi-theme:    Rofi с активной темой макета Theme Hub (launcher-active.rasi)
##   - rofi-preset:   Rofi со встроенным пресетом ~/.config/rofi/launchers/<preset>
##   - custom-rasi:   Rofi со своим файлом ~/.config/rofi/custom/<file>
##   - custom-script: Свой исполняемый скрипт ~/.config/rofi/custom/<file>

MODE_FILE="$HOME/.config/rofi/launcher-mode.json"
HUD="$HOME/.config/rofi/scripts/hud-launcher.py"
ACTIVE_RASI="$HOME/.config/rofi/Themes/launcher-active.rasi"
LAUNCHERS_DIR="$HOME/.config/rofi/launchers"
CUSTOM_DIR="$HOME/.config/rofi/custom"

MODE="hud"
PRESET=""
CUSTOM_FILE=""

if [[ -f "$MODE_FILE" ]] && command -v python3 >/dev/null 2>&1; then
    IFS=$'\t' read -r MODE PRESET CUSTOM_FILE < <(
        python3 - "$MODE_FILE" <<'PY' 2>/dev/null || printf 'hud\t\t\n'
import json, sys
try:
    d = json.loads(open(sys.argv[1], encoding="utf-8").read())
    if isinstance(d, dict):
        m = str(d.get("mode") or "hud").replace("\t", " ").replace("\n", " ")
        p = str(d.get("preset") or "").replace("\t", " ").replace("\n", " ")
        c = str(d.get("custom_file") or "").replace("\t", " ").replace("\n", " ")
        print(f"{m}\t{p}\t{c}")
    else:
        print("hud\t\t")
except Exception:
    print("hud\t\t")
PY
    )
fi

case "$MODE" in
    rofi-theme)
        exec rofi -show top -theme "$ACTIVE_RASI"
        ;;
    rofi-preset)
        if [[ -n "$PRESET" && "$PRESET" != *".."* && "$PRESET" != /* ]]; then
            TARGET="$LAUNCHERS_DIR/$PRESET"
            if [[ -f "$TARGET" ]]; then
                exec rofi -show drun -theme "$TARGET"
            fi
        fi
        exec rofi -show top -theme "$ACTIVE_RASI"
        ;;
    custom-rasi)
        if [[ -n "$CUSTOM_FILE" && "$CUSTOM_FILE" != *"/"* && "$CUSTOM_FILE" != *".."* ]]; then
            TARGET="$CUSTOM_DIR/$CUSTOM_FILE"
            if [[ -f "$TARGET" ]]; then
                exec rofi -show drun -theme "$TARGET"
            fi
        fi
        exec rofi -show top -theme "$ACTIVE_RASI"
        ;;
    custom-script)
        if [[ -n "$CUSTOM_FILE" && "$CUSTOM_FILE" != *"/"* && "$CUSTOM_FILE" != *".."* ]]; then
            TARGET="$CUSTOM_DIR/$CUSTOM_FILE"
            if [[ -f "$TARGET" && -x "$TARGET" ]]; then
                exec "$TARGET" "$@"
            fi
        fi
        ;;
esac

# По умолчанию (и fallback): HUD Launcher, затем классический Rofi
if [[ -x "$HUD" ]] && command -v python3 >/dev/null 2>&1; then
    exec "$HUD" "$@"
fi
exec rofi -show top -theme "$ACTIVE_RASI"
