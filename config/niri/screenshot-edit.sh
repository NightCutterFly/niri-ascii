#!/usr/bin/env bash
# Мгновенный захват экрана Niri -> полноэкранный редактор аннотаций Satty.
# Хоткей: Mod+Alt+P (обычный Mod+P остаётся стандартным скриншотом Niri).
set -u

if ! command -v satty >/dev/null 2>&1; then
  notify-send -u normal "Скриншот-редактор" "Установи satty: sudo pacman -S satty" 2>/dev/null || true
  exit 1
fi

mkdir -p "$HOME/Pictures/Screenshots"
RUN_DIR="${XDG_RUNTIME_DIR:-$HOME/.cache}"
mkdir -p "$RUN_DIR"
umask 077
TMP_IMG="$(mktemp "${RUN_DIR}/niri-satty-XXXXXX.png")"
chmod 0600 "$TMP_IMG"
trap 'rm -f "$TMP_IMG"' EXIT INT TERM

# Сразу снимаем текущий экран без промежуточного UI Niri
niri msg action screenshot-screen --write-to-disk true --path "$TMP_IMG" >/dev/null 2>&1 || exit 1

# Ждём завершения записи PNG (обычно ~50 мс)
prev_size=-1
for _ in $(seq 1 60); do
  if [[ -f "$TMP_IMG" ]]; then
    cur_size="$(stat -c %s "$TMP_IMG" 2>/dev/null || echo 0)"
    if (( cur_size > 0 && cur_size == prev_size )); then
      break
    fi
    prev_size="$cur_size"
  fi
  sleep 0.05
done

[[ -s "$TMP_IMG" ]] || exit 1

OUT_IMG="$HOME/Pictures/Screenshots/Screenshot from $(date '+%Y-%m-%d %H-%M-%S').png"
satty --fullscreen current-screen --filename "$TMP_IMG" --output-filename "$OUT_IMG"
