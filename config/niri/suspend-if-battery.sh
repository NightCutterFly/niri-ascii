#!/usr/bin/env bash
# Усыпляет ноутбук только при работе от батареи (чтобы от сети не обрывать загрузки/сборки).
set -u

has_bat=0
ac_online=0
for d in /sys/class/power_supply/*; do
  [[ -r "$d/type" ]] || continue
  ps_type="$(<"$d/type")"
  if [[ "$ps_type" == "Battery" ]]; then
    has_bat=1
  elif [[ "$ps_type" == "Mains" && -r "$d/online" ]]; then
    if [[ "$(<"$d/online")" == "1" ]]; then
      ac_online=1
      break
    fi
  fi
done

(( has_bat == 1 && ac_online == 0 )) && systemctl suspend
exit 0
