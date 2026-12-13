#!/usr/bin/env bash
# Обёртка над config/eww/scripts/backlight_ctl.py (get | set <val> | list | diagnose).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$DIR/backlight_ctl.py" "$@"
