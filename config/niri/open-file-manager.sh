#!/usr/bin/env bash
# Автоматический запуск файлового менеджера (по xdg-mime или первому установленному в системе).
set -u

launch_desktop() {
  local desk="$1"
  [[ -n "$desk" ]] || return 1
  # Не запускаем случайно браузер/редактор/архиватор, если xdg-mime сбился
  case "${desk,,}" in
    *dolphin*|*thunar*|*nautilus*|*nemo*|*pcmanfm*|*caja*|*spacefm*|*krusader*|*doublecmd*|*files*) ;;
    *) return 1 ;;
  esac
  if command -v gtk-launch >/dev/null 2>&1; then
    setsid -f gtk-launch "${desk%.desktop}" >/dev/null 2>&1 </dev/null && return 0
  fi
  return 1
}

# 1. Сначала пробуем системный файловый менеджер по умолчанию (xdg-mime)
if command -v xdg-mime >/dev/null 2>&1; then
  def="$(xdg-mime query default inode/directory 2>/dev/null || true)"
  if launch_desktop "$def"; then
    exit 0
  fi
fi

# 2. Иначе — первый установленный графический или терминальный файловый менеджер
for fm in dolphin thunar nautilus nemo pcmanfm-qt pcmanfm caja spacefm; do
  if command -v "$fm" >/dev/null 2>&1; then
    setsid -f "$fm" >/dev/null 2>&1 </dev/null
    exit 0
  fi
done

for tfm in yazi ranger lf mc; do
  if command -v "$tfm" >/dev/null 2>&1 && command -v kitty >/dev/null 2>&1; then
    setsid -f kitty -e "$tfm" >/dev/null 2>&1 </dev/null
    exit 0
  fi
done

command -v notify-send >/dev/null 2>&1 && notify-send "Файловый менеджер" "Не найден файловый менеджер (thunar, dolphin, nautilus…)" || true
exit 1
