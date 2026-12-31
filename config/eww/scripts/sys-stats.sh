#!/usr/bin/env bash
# Метрики системы одной строкой для виджета:
#
#   CPU 23% 52° · GPU 12% 45° · RAM 9.4/32.0G
#
# Всё читается напрямую из /proc и /sys — без сторонних утилит.
set -u

CACHE_DIR="$HOME/.cache/eww"
CACHE="$CACHE_DIR/cpu-load"

# --- загрузка CPU: дельта между двумя снимками /proc/stat ---
cpu_load() {
  local _ u n s id io irq sirq st now idle
  read -r _ u n s id io irq sirq st _ < /proc/stat 2>/dev/null || { echo 0; return; }
  now=$((u + n + s + id + io + irq + sirq + st))
  idle=$((id + io))

  if [[ -r "$CACHE" ]]; then
    local ptotal=0 pidle=0 dt didle pct
    read -r ptotal pidle < "$CACHE" 2>/dev/null || true
    dt=$((now - ptotal))
    didle=$((idle - pidle))
    if (( dt > 0 )); then
      pct=$(( 100 - (100 * didle / dt) ))
      (( pct < 0 )) && pct=0
      (( pct > 100 )) && pct=100
      [[ -d "$CACHE_DIR" ]] || mkdir -p "$CACHE_DIR" 2>/dev/null || true
      printf '%s %s\n' "$now" "$idle" > "$CACHE" 2>/dev/null || true
      echo "$pct"
      return
    fi
  fi
  [[ -d "$CACHE_DIR" ]] || mkdir -p "$CACHE_DIR" 2>/dev/null || true
  printf '%s %s\n' "$now" "$idle" > "$CACHE" 2>/dev/null || true
  echo 0
}

# --- температура CPU: k10temp/zenpower (AMD), coretemp (Intel), x86_pkg_temp/acpitz как запасные ---
cpu_temp() {
  local h z t name ztype
  for name in k10temp zenpower coretemp; do
    for h in /sys/class/hwmon/hwmon*/; do
      [[ "$(<"$h/name")" == "$name" ]] 2>/dev/null || continue
      t="$(<"$h/temp1_input")" 2>/dev/null || continue
      [[ -n "$t" ]] || continue
      echo $(( t / 1000 ))
      return
    done
  done
  for ztype in x86_pkg_temp acpitz; do
    for z in /sys/class/thermal/thermal_zone*; do
      [[ "$(<"$z/type")" == "$ztype" ]] 2>/dev/null || continue
      t="$(<"$z/temp")" 2>/dev/null || continue
      [[ -n "$t" ]] || continue
      echo $(( t / 1000 ))
      return
    done
  done
  echo "--"
}

# --- GPU: активная дискретка NVIDIA (если не спит), иначе встройка (amdgpu) ---
gpu_stats() {
  local d card h load temp t line
  # 1. Если NVIDIA на шине и активна (runtime_status == active) — берём её % и температуру,
  #    не будя спящую/выгруженную карту.
  for d in /sys/bus/pci/devices/*; do
    [[ "$(<"$d/vendor")" == "0x10de" ]] 2>/dev/null || continue
    [[ "$(<"$d/class")" == 0x03* ]] 2>/dev/null || continue
    if [[ "$(<"$d/power/runtime_status")" == "active" ]] 2>/dev/null && command -v nvidia-smi >/dev/null 2>&1; then
      line="$(timeout 1 nvidia-smi --query-gpu=utilization.gpu,temperature.gpu --format=csv,noheader,nounits 2>/dev/null | head -n1)"
      if [[ "$line" =~ ^[[:space:]]*([0-9]+)[[:space:]]*,[[:space:]]*([0-9]+) ]]; then
        echo "dGPU ${BASH_REMATCH[1]}% ${BASH_REMATCH[2]}"
        return
      fi
    fi
  done

  # 2. Иначе — встроенная графика (amdgpu / другая с gpu_busy_percent)
  for card in /sys/class/drm/card*/device; do
    [[ -r "$card/gpu_busy_percent" ]] || continue
    load="$(<"$card/gpu_busy_percent")" 2>/dev/null || load=""
    [[ -n "$load" ]] || continue
    temp=""
    for h in "$card"/hwmon/hwmon*/; do
      [[ -r "$h/temp1_input" ]] || continue
      t="$(<"$h/temp1_input")" 2>/dev/null || continue
      [[ -n "$t" ]] || continue
      temp=$(( t / 1000 ))
      break
    done
    echo "iGPU ${load}% ${temp:---}"
    return
  done
  echo "GPU -- --"
}

# --- память ---
ram_stats() {
  local key val total="" avail="" used ug tg
  while read -r key val _; do
    case "$key" in
      MemTotal:)     total="$val" ;;
      MemAvailable:) avail="$val" ;;
    esac
    [[ -n "$total" && -n "$avail" ]] && break
  done < /proc/meminfo 2>/dev/null
  [[ -n "$total" && -n "$avail" ]] || { echo "-- --"; return; }
  used=$(( total - avail ))
  ug=$(( used * 10 / 1048576 ))
  tg=$(( total * 10 / 1048576 ))
  echo "$(( ug / 10 )).$(( ug % 10 )) $(( tg / 10 )).$(( tg % 10 ))G"
}

load="$(cpu_load)"
temp="$(cpu_temp)"
read -r gpu_tag gpu_load gpu_temp <<< "$(gpu_stats)"
read -r ram_used ram_total <<< "$(ram_stats)"

mode="off"
[[ -r "$HOME/.cache/eww/ascii-mode" ]] && read -r mode < "$HOME/.cache/eww/ascii-mode" 2>/dev/null || true

if [[ "$mode" == "crt" || "$mode" == "cyber-glass" ]]; then
  SPARK_FILE="$HOME/.cache/eww/spark.hist"
  BLOCKS=(▁ ▂ ▃ ▄ ▅ ▆ ▇ █)

  to_block() {
    local v="${1//[^0-9]/}" idx
    [[ -z "$v" ]] && { REPLY='▁'; return; }
    (( v > 100 )) && v=100
    idx=$(( (v * 7 + 50) / 100 ))
    (( idx < 0 )) && idx=0
    (( idx > 7 )) && idx=7
    REPLY="${BLOCKS[$idx]}"
  }

  c_hist="0 0 0 0"
  g_hist="0 0 0"
  if [[ -r "$SPARK_FILE" ]]; then
    IFS='|' read -r c_hist g_hist < "$SPARK_FILE" 2>/dev/null || true
  fi

  g_num="${gpu_load//[^0-9]/}"
  [[ -z "$g_num" ]] && g_num=0

  read -r -a c_arr <<< "$c_hist"
  read -r -a g_arr <<< "$g_hist"
  c_arr+=("$load")
  g_arr+=("$g_num")
  while (( ${#c_arr[@]} > 4 )); do c_arr=("${c_arr[@]:1}"); done
  while (( ${#g_arr[@]} > 3 )); do g_arr=("${g_arr[@]:1}"); done

  [[ -d "$CACHE_DIR" ]] || mkdir -p "$CACHE_DIR" 2>/dev/null || true
  printf '%s|%s\n' "${c_arr[*]}" "${g_arr[*]}" > "$SPARK_FILE" 2>/dev/null || true

  c_sp=""
  for v in "${c_arr[@]}"; do to_block "$v"; c_sp+="$REPLY"; done
  g_sp=""
  for v in "${g_arr[@]}"; do to_block "$v"; g_sp+="$REPLY"; done

  printf 'CPU %s %s%% %s° · %s %s %s · %sG\n' \
    "$c_sp" "$load" "$temp" "$gpu_tag" "$g_sp" "$gpu_load" "$ram_used"
else
  printf 'CPU %s%% %s° · %s %s %s° · RAM %s/%s\n' \
    "$load" "$temp" "$gpu_tag" "$gpu_load" "$gpu_temp" "$ram_used" "$ram_total"
fi
