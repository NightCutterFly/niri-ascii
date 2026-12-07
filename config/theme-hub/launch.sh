#!/usr/bin/env bash
# Мгновенный запуск Theme Hub: если фоновый процесс уже поднят, будим его через D-Bus (~15 мс),
# иначе запускаем основной процесс (который останется прогретым в фоне после закрытия).
if [[ "$#" -eq 0 ]]; then
  if gdbus call --session \
      --dest org.desktop.ThemeHub \
      --object-path /org/desktop/ThemeHub \
      --method org.freedesktop.Application.Activate "{}" >/dev/null 2>&1; then
    exit 0
  fi
fi
exec python3 "$HOME/.config/theme-hub/app.py" "$@"
