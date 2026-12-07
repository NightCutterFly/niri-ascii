#!/usr/bin/env bash
# Единый менеджер всплывающих окон Eww с плавной анимацией revealer:
#   - держит открытым только один попап за раз
#   - открывает подложку popup-backdrop (слой fg) и сам попап (слой overlay)
#   - плавно выдвигает и задвигает окна через popup_rev (защищено токеном от гонок)
#   - минимизирует число IPC-вызовов eww, чтобы мгновенно работать даже в power-saver от батареи
set -u
export LC_ALL=C

CFG="$HOME/.config/eww"
CACHE_DIR="$HOME/.cache/eww"
TOK_FILE="$CACHE_DIR/popup.token"
mkdir -p "$CACHE_DIR"

ALL_POPUPS=(calendar media-popup battery-popup power-popup brightness-input volume-input)

active_list() {
  eww active-windows 2>/dev/null | awk -F: '{gsub(/^[ \t]+|[ \t]+$/, "", $1); print $1}'
}

animate_close_all() {
  local tok="close-${EPOCHREALTIME/[.,]/}-$$"
  printf '%s\n' "$tok" > "$TOK_FILE"
  # Подложку убираем мгновенно, чтобы клики по рабочему столу не блокировались
  eww close popup-backdrop >/dev/null 2>&1 || true
  eww update "timer_input_open=false" "timer_input=" "popup_rev=false" >/dev/null 2>&1 || true

  setsid -f bash -c '
    sleep 0.17
    if [[ "$(cat "$1" 2>/dev/null || true)" == "$2" ]]; then
      eww close calendar media-popup battery-popup power-popup brightness-input volume-input >/dev/null 2>&1 || true
    fi
  ' _ "$TOK_FILE" "$tok" </dev/null >/dev/null 2>&1
}

cmd="${1:-}"
target="${2:-}"

case "$cmd" in
  close-all)
    animate_close_all
    ;;
  toggle)
    case "$target" in
      calendar|media-popup|battery-popup|power-popup|brightness-input|volume-input) ;;
      *) exit 1 ;;
    esac

    active="$(active_list)"
    cur_tok="$(cat "$TOK_FILE" 2>/dev/null || true)"
    if grep -qx -- "$target" <<<"$active" && [[ "$cur_tok" != close-* ]]; then
      animate_close_all
      exit 0
    fi

    # Отменяем любой таймер закрытия новым токеном открытия
    printf 'open-%s-%s\n' "${EPOCHREALTIME/[.,]/}" "$$" > "$TOK_FILE"

    # Закрываем ТОЛЬКО реально открытые соседние попапы (экономит IPC-вызовы)
    to_close=()
    for p in "${ALL_POPUPS[@]}"; do
      if [[ "$p" != "$target" ]] && grep -qx -- "$p" <<<"$active"; then
        to_close+=("$p")
      fi
    done
    if (( ${#to_close[@]} > 0 )); then
      eww close "${to_close[@]}" >/dev/null 2>&1 || true
      eww update "popup_rev=false" >/dev/null 2>&1 || true
    fi

    # Одним IPC-вызовом открываем подложку и целевое окно, затем запускаем анимацию раскрытия
    eww open-many popup-backdrop "$target" >/dev/null 2>&1 || {
      eww open popup-backdrop >/dev/null 2>&1 || true
      eww open "$target" >/dev/null 2>&1 || true
    }
    eww update "popup_rev=true" >/dev/null 2>&1 || true

    case "$target" in
      media-popup) setsid -f "$CFG/scripts/audio-streams.py" sync >/dev/null 2>&1 </dev/null ;;
      power-popup) setsid -f "$CFG/scripts/power-popup.sh" sync >/dev/null 2>&1 </dev/null ;;
    esac
    ;;
  *)
    exit 1
    ;;
esac
