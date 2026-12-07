#!/usr/bin/env bash
# История буфера обмена через cliphist + Rofi (хоткей: Mod+Alt+V).
set -u

if ! command -v cliphist >/dev/null 2>&1 || ! command -v wl-paste >/dev/null 2>&1; then
  rofi -e "Установи пакеты буфера обмена: sudo pacman -S wl-clipboard cliphist"
  exit 1
fi

# Автозапуск наблюдателей буфера, если cliphist был доустановлен уже после входа в Niri
started_now=0
if ! pgrep -f "wl-paste --type text --watch cliphist store" >/dev/null 2>&1; then
  setsid -f wl-paste --type text --watch cliphist store </dev/null >/dev/null 2>&1
  started_now=1
fi
if ! pgrep -f "wl-paste --type image --watch cliphist store" >/dev/null 2>&1; then
  setsid -f wl-paste --type image --watch cliphist store </dev/null >/dev/null 2>&1
  started_now=1
fi
(( started_now == 1 )) && sleep 0.15

mapfile -t lines < <(cliphist list 2>/dev/null | head -n 60)
if (( ${#lines[@]} == 0 )); then
  if (( started_now == 1 )); then
    rofi -e "Наблюдатель буфера обмена запущен! Скопируйте что-нибудь и нажмите Mod+Alt+V снова."
  else
    rofi -e "История буфера обмена пуста"
  fi
  exit 0
fi

# Убираем внутренний номер записи cliphist (123\t...) из отображения в Rofi
display=()
for ln in "${lines[@]}"; do
  display+=("${ln#*$'\t'}")
done

clear_label="Очистить историю"
idx="$(printf '%s\n' "${display[@]}" "$clear_label" \
  | rofi -dmenu -i -p "Буфер обмена" -l 12 -no-custom -format i)" || exit 0
[[ "$idx" =~ ^[0-9]+$ ]] || exit 0

if (( idx == ${#lines[@]} )); then
  cliphist wipe >/dev/null 2>&1 || true
  rm -f "${XDG_CACHE_HOME:-$HOME/.cache}/cliphist/db" 2>/dev/null || true
  wl-copy --clear >/dev/null 2>&1 || true
  notify-send -t 1800 "Буфер обмена" "История и счётчик очищены" 2>/dev/null || true
elif (( idx >= 0 && idx < ${#lines[@]} )); then
  printf '%s\n' "${lines[$idx]}" | cliphist decode | wl-copy
fi
