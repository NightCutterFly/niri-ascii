#!/usr/bin/env bash
# Тик панели: обновляет дату (с учётом макета и выбранного языка) и освежает сетку календаря.
set -u

"$HOME/.config/eww/scripts/cal-popup.py" refresh >/dev/null 2>&1

mode="off"
lang="ru"
[[ -r "$HOME/.cache/eww/ascii-mode" ]] && read -r mode < "$HOME/.cache/eww/ascii-mode" 2>/dev/null || true
[[ -r "$HOME/.cache/eww/lang" ]] && read -r lang < "$HOME/.cache/eww/lang" 2>/dev/null || true

if [[ "$mode" == "crt" || "$mode" == "cyber-glass" ]]; then
  if [[ "$lang" == "en" ]]; then
    wd=(SUN MON TUE WED THU FRI SAT)
    mo=(JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC)
  else
    wd=(ВС ПН ВТ СР ЧТ ПТ СБ)
    mo=(ЯНВ ФЕВ МАР АПР МАЯ ИЮН ИЮЛ АВГ СЕН ОКТ НОЯ ДЕК)
  fi
  read -r w d m <<< "$(date '+%w %d %m')"
  printf '%s %s %s\n' "${wd[$((10#$w))]}" "$d" "${mo[$((10#$m - 1))]}"
else
  if [[ "$lang" == "en" ]]; then
    LC_TIME=en_US.UTF-8 date '+%a, %d %b'
  else
    date '+%a, %d %b'
  fi
fi
