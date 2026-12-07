#!/usr/bin/env bash
# Усыпляет ноутбук только при работе от батареи (чтобы от сети не обрывать загрузки/сборки).
set -u

ac_online=0
for d in /sys/class/power_supply/*; do
  [[ -r "$d/type" && "$(<"$d/type")" == "Mains" && -r "$d/online" ]] || continue
  [[ "$(<"$d/online")" == "1" ]] && ac_online=1
  break
done

(( ac_online == 0 )) && systemctl suspend
exit 0
