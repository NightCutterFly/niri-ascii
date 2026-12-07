#!/usr/bin/env bash
# Запустить системный монитор (по клику на виджет метрик).
#
# Пробуем по очереди: btop → neohtop → glances → gotop → nvtop.
# Если ничего не установлено — показываем подсказку, что поставить.
#
# Важно: btop и neohtop рисуют интерфейс на ncurses и требуют
# терминала — без TTY они молча не запускаются («No tty detected!»).
# Поэтому запускаем их в отдельном окне терминала.
set -u

monitor=""
for c in btop htop neohtop glances gotop nvtop; do
  command -v "$c" >/dev/null 2>&1 && { monitor="$c"; break; }
done

if [[ -z "$monitor" ]]; then
  msg="Системный монитор не установлен.\nbtop (рекомендую): sudo pacman -S btop\nneohtop (только из AUR): yay -S neohtop"
  if command -v notify-send >/dev/null 2>&1; then
    notify-send "Eww — системный монитор" "$msg" 2>/dev/null || true
  else
    echo "$msg" >&2
  fi
  exit 0
fi

# --- терминалы: запускаем монитор в отдельном окне ---
launch() {
  local term="$1" prog="$2"
  case "$term" in
    kitty)       setsid -f kitty --class=sysmon -e "$prog" ;;
    alacritty)   setsid -f alacritty -e "$prog" ;;
    foot)        setsid -f foot -e "$prog" ;;
    wezterm)     setsid -f wezterm -e "$prog" ;;
    ghostty)     setsid -f ghostty -e "$prog" ;;
    gnome-terminal) setsid -f gnome-terminal -- "$prog" ;;
    konsole)     setsid -f konsole -e "$prog" ;;
    xterm)       setsid -f xterm -e "$prog" ;;
    *)           return 1 ;;
  esac
}

for term in kitty alacritty foot wezterm ghostty gnome-terminal konsole xterm; do
  command -v "$term" >/dev/null 2>&1 || continue
  if launch "$term" "$monitor"; then
    exit 0
  fi
done

# Терминала не нашлось — пробуем запустить как есть (вдруг программа
# умеет работать без TTY).
setsid -f "$monitor" >/dev/null 2>&1 </dev/null
