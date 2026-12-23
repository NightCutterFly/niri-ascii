#!/usr/bin/env bash
# Автоматический запуск файлового менеджера (по xdg-mime или первому установленному в системе).
# Поддерживает опциональный аргумент: путь к папке для открытия.
set -u

TARGET="${1:-}"
GPU_RUN=""
[[ -x "$HOME/.local/bin/gpu-run" ]] && GPU_RUN="$HOME/.local/bin/gpu-run"

desktop_file_exists() {
  local desk="$1" d
  for d in "$HOME/.local/share/applications" /usr/local/share/applications /usr/share/applications; do
    if [[ -r "$d/$desk" ]]; then
      local exec_bin
      exec_bin="$(awk -F= '/^Exec=/{print $2; exit}' "$d/$desk" | awk '{print $1}')"
      exec_bin="${exec_bin%\"}"
      exec_bin="${exec_bin#\"}"
      [[ -n "$exec_bin" ]] && command -v "$exec_bin" >/dev/null 2>&1 && return 0
    fi
  done
  return 1
}

launch_desktop() {
  local desk="$1"
  [[ -n "$desk" ]] || return 1
  # Не запускаем случайно терминал/браузер/редактор/архиватор, если xdg-mime сбился
  case "${desk,,}" in
    *dolphin*|*thunar*|*nautilus*|*nemo*|*pcmanfm*|*caja*|*spacefm*|*krusader*|*doublecmd*|*files*) ;;
    *) return 1 ;;
  esac
  desktop_file_exists "$desk" || return 1
  if command -v gtk-launch >/dev/null 2>&1; then
    local -a cmd=(gtk-launch "${desk%.desktop}")
    [[ -n "$TARGET" ]] && cmd+=("$TARGET")
    if [[ -n "$GPU_RUN" ]]; then
      setsid -f "$GPU_RUN" --mode igpu -- "${cmd[@]}" >/dev/null 2>&1 </dev/null && return 0
    else
      setsid -f "${cmd[@]}" >/dev/null 2>&1 </dev/null && return 0
    fi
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

# 2. Иначе — первый установленный графический файловый менеджер
for fm in dolphin thunar nautilus nemo pcmanfm-qt pcmanfm caja spacefm; do
  if command -v "$fm" >/dev/null 2>&1; then
    local_cmd=("$fm")
    [[ -n "$TARGET" ]] && local_cmd+=("$TARGET")
    if [[ -n "$GPU_RUN" ]]; then
      setsid -f "$GPU_RUN" --mode igpu -- "${local_cmd[@]}" >/dev/null 2>&1 </dev/null
    else
      setsid -f "${local_cmd[@]}" >/dev/null 2>&1 </dev/null
    fi
    exit 0
  fi
done

# 3. Последний fallback — терминальный файловый менеджер (только если GUI-менеджер не установлен)
for tfm in yazi ranger lf mc; do
  if command -v "$tfm" >/dev/null 2>&1 && command -v kitty >/dev/null 2>&1; then
    if [[ -n "$TARGET" ]]; then
      setsid -f kitty -e "$tfm" "$TARGET" >/dev/null 2>&1 </dev/null
    else
      setsid -f kitty -e "$tfm" >/dev/null 2>&1 </dev/null
    fi
    exit 0
  fi
done

command -v notify-send >/dev/null 2>&1 && notify-send "Файловый менеджер" "Не найден файловый менеджер (thunar, dolphin, nautilus…)" || true
exit 1
