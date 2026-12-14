#!/usr/bin/env bash
# ==========================================================================
#  gpu-power-state.sh — ЕДИНСТВЕННОЕ место, где решается судьба dGPU NVIDIA.
#
#    auto    привести систему в соответствие с источником питания
#            (запускается udev-правилом, таймером и при загрузке)
#              от сети     -> dGPU включена + профиль «performance»
#              от батареи  -> dGPU выгружена и снята с шины PCI (0 Вт)
#                             + профиль «power-saver»
#    wake    принудительно включить (до ближайшего auto — максимум 30 с)
#    sleep   принудительно выключить (то же ограничение)
#    status  показать состояние и тех, кто мешает выключению (без root)
#
#  Принципы:
#    * один экземпляр за раз (flock), решение по ФАКТИЧЕСКОМУ состоянию
#      питания в момент выполнения, а не по аргументу события;
#    * идемпотентность: если всё уже как надо — ничего не трогаем и молчим;
#    * карту НЕ снимаем, пока её кто-то держит: пишем в журнал кто именно
#      (никогда не убиваем чужие процессы, кроме xdg-desktop-portal-gnome);
#    * карту НЕ выгружаем, если модуль nvidia нельзя будет загрузить обратно
#      (обновилось ядро, а перезагрузки не было) — иначе она пропадёт до ребута;
#    * профиль питания ставится только при СМЕНЕ источника питания,
#      поэтому ручной выбор режима на батарее не перетирается.
# ==========================================================================
set -u
export LC_ALL=C

# Переменные GPU_POWER_* нужны только тестам (tests/test_gpu_power_state_mock.sh).
SYSROOT="${GPU_POWER_SYSROOT:-}"
RUN_DIR="${GPU_POWER_RUN_DIR:-/run}"
RETRIES="${GPU_POWER_RETRIES:-3}"
RETRY_DELAY="${GPU_POWER_RETRY_DELAY:-1}"
WAKE_POLL_DELAY="${GPU_POWER_WAKE_POLL_DELAY:-0.5}"
PCI_REMOVE_CMD="${GPU_POWER_PCI_REMOVE_CMD:-}"
PCI_RESCAN_CMD="${GPU_POWER_PCI_RESCAN_CMD:-}"

PCI_DIR="$SYSROOT/sys/bus/pci/devices"
PS_DIR="$SYSROOT/sys/class/power_supply"
MODULES_FILE="$SYSROOT/proc/modules"
PROFILE_FILE="$SYSROOT/sys/firmware/acpi/platform_profile"

LOCK="$RUN_DIR/gpu-power.lock"
LAST_AC_FILE="$RUN_DIR/gpu-power.last-ac"
PL_FLAG="$RUN_DIR/gpu-power.pl-done"
HOLDERS_FILE="$RUN_DIR/gpu-power.holders"
POLICY_CONF="${GPU_POWER_POLICY_CONF:-/etc/gpu-power-policy.conf}"
POLICY_MODE="auto"
POLICY_TDP=0

read_policy() {
  POLICY_MODE="auto"
  POLICY_TDP=0
  [[ -r "$POLICY_CONF" ]] || return 0
  local k v
  while IFS='=' read -r k v; do
    k="${k// /}"
    v="${v// /}"
    v="${v//\"/}"
    case "$k" in
      MODE)
        [[ "$v" == auto || "$v" == force-off || "$v" == force-on ]] && POLICY_MODE="$v"
        ;;
      TDP_WATTS)
        [[ "$v" =~ ^[0-9]+$ ]] && POLICY_TDP="$v"
        ;;
    esac
  done < "$POLICY_CONF"
}

# Порядок выгрузки: сначала зависимые модули.
UNLOAD_ORDER=(nvidia_drm nvidia_uvm nvidia_modeset nvidia)
NV_MODULES=(nvidia nvidia_modeset nvidia_uvm nvidia_drm)
# Эти процессы поднимаются по запросу заново — их можно безопасно остановить.
KILLABLE_RE='xdg-desktop-portal-gnome'

CHANGED=0
log() { printf 'gpu-power: %s\n' "$*"; }

# ------------------------------------------------------------- питание ----
# Печатает 1 (сеть) или 0 (батарея). Берём только адаптер типа Mains:
# у USB-C (ucsi-source-psy) online=0 даже когда зарядка воткнута.
ac_online() {
  local d
  for d in "$PS_DIR"/*; do
    [[ -r "$d/type" && "$(<"$d/type")" == Mains ]] || continue
    [[ -r "$d/online" ]] || continue
    cat "$d/online"
    return 0
  done
  return 1
}

# --------------------------------------------------------------- PCI/GPU ---
nv_functions() {            # все функции NVIDIA на шине (видео + звук)
  local d
  for d in "$PCI_DIR"/*; do
    [[ -r "$d/vendor" && "$(<"$d/vendor")" == 0x10de ]] && printf '%s\n' "$d"
  done
}

nv_gpu() {                  # сама видеокарта (class 0x03xxxx)
  local d
  for d in $(nv_functions); do
    [[ "$(<"$d/class")" == 0x03* ]] && { printf '%s\n' "$d"; return 0; }
  done
  return 1
}

mod_loaded()    { grep -q "^$1 " "$MODULES_FILE" 2>/dev/null; }
any_nv_module() { local m; for m in "${NV_MODULES[@]}"; do mod_loaded "$m" && return 0; done; return 1; }
all_nv_modules() { local m; for m in "${NV_MODULES[@]}"; do mod_loaded "$m" || return 1; done; return 0; }

# absent = карты нет на шине | bare = на шине, но драйвер не полностью
# загружен | ready = карта на шине и драйвер загружен
gpu_state() {
  if ! nv_gpu >/dev/null; then echo absent
  elif all_nv_modules;      then echo ready
  else                           echo bare
  fi
}

# ------------------------------------------------------------ кто держит ---
gpu_nodes() {
  local n d bdf
  for n in "$SYSROOT"/dev/nvidia*; do
    [[ -e "$n" ]] && printf '%s\n' "$n"
  done
  for d in $(nv_functions); do
    bdf="${d##*/}"
    for n in "$SYSROOT/dev/dri/by-path/pci-$bdf-card" "$SYSROOT/dev/dri/by-path/pci-$bdf-render"; do
      [[ -e "$n" ]] && readlink -f "$n"
    done
  done
}

gpu_holders() {             # PID-ы процессов, открывших устройства карты (единый gpu_handles.py -> fallback fuser)
  local script_dir handles_py
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  for handles_py in "$script_dir/gpu_handles.py" "/usr/local/share/niri-ascii/gpu_handles.py"; do
    if [[ -f "$handles_py" ]] && command -v python3 >/dev/null 2>&1; then
      python3 "$handles_py" --vendor nvidia --sysroot "$SYSROOT" --pids 2>/dev/null
      return $?
    fi
  done
  local -a nodes
  mapfile -t nodes < <(gpu_nodes)
  (( ${#nodes[@]} )) || return 0
  command -v fuser >/dev/null 2>&1 || return 3
  local out rc=0
  out="$(fuser "${nodes[@]}" 2>/dev/null)" || rc=$?
  if (( rc == 0 )); then
    printf '%s\n' "$out" | grep -oE '[0-9]+' | sort -un
    return 0
  elif (( rc == 1 )); then
    return 0
  fi
  return "$rc"
}

describe_holders() {
  local pid comm out=""
  for pid in "$@"; do
    comm="$(ps -o comm= -p "$pid" 2>/dev/null)"
    out+="${comm:-?}($pid) "
  done
  printf '%s' "${out% }"
}

free_known_holders() {
  local pid cmd killed=0
  for pid in "$@"; do
    cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)"
    if [[ "$cmd" =~ $KILLABLE_RE ]]; then
      kill "$pid" 2>/dev/null && { killed=1; log "остановил $cmd(pid $pid) — перезапустится по запросу"; }
    fi
  done
  (( killed )) && sleep 1
  return 0
}

# Не засоряем журнал: одно и то же сообщение о «держателях» — один раз.
note_holders() {
  local msg="$1"
  if [[ "$(cat "$HOLDERS_FILE" 2>/dev/null)" != "$msg" ]]; then
    log "не могу выключить dGPU — её держат: $msg (выключу сама, как только отпустят)"
    printf '%s' "$msg" > "$HOLDERS_FILE" 2>/dev/null
  fi
}
clear_holders_note() { rm -f "$HOLDERS_FILE" 2>/dev/null; }

# ---------------------------------------------------------------- powerd ---
POWERD_SERVICES=(nvidia-powerd.service nvidia-persistenced.service cardwired.service switcheroo-control.service)
STOPPED_POWERD_SERVICES=()

stop_powerd() {
  STOPPED_POWERD_SERVICES=()
  command -v systemctl >/dev/null 2>&1 || return 0
  local svc
  for svc in "${POWERD_SERVICES[@]}"; do
    if systemctl is-active --quiet "$svc" 2>/dev/null; then
      if systemctl stop "$svc" >/dev/null 2>&1; then
        STOPPED_POWERD_SERVICES+=("$svc")
      fi
    fi
  done
  return 0
}

restore_stopped_powerd() {  # восстанавливает ТОЛЬКО сервисы, которые были активны до неудачного sleep
  (( ${#STOPPED_POWERD_SERVICES[@]} )) || return 0
  command -v systemctl >/dev/null 2>&1 || { STOPPED_POWERD_SERVICES=(); return 0; }
  local svc
  for svc in "${STOPPED_POWERD_SERVICES[@]}"; do
    systemctl is-active --quiet "$svc" 2>/dev/null \
      || systemctl start --no-block "$svc" >/dev/null 2>&1 || true
  done
  STOPPED_POWERD_SERVICES=()
  return 0
}

start_powerd() {            # только если ты сам включил службу (enable)
  command -v systemctl >/dev/null 2>&1 || return 0
  local svc
  for svc in "${POWERD_SERVICES[@]}"; do
    systemctl is-enabled --quiet "$svc" 2>/dev/null || continue
    systemctl is-active --quiet "$svc" 2>/dev/null \
      || systemctl start --no-block "$svc" >/dev/null 2>&1
  done
  return 0
}

# ------------------------------------------------------------ лимит GPU ----
set_power_limit() {         # лимит мощности GPU (уважает TDP_WATTS из /etc/gpu-power-policy.conf)
  read_policy
  command -v nvidia-smi >/dev/null 2>&1 || return 0
  local min max cur target last_pl
  min="$(nvidia-smi -i 0 --query-gpu=power.min_limit --format=csv,noheader,nounits 2>/dev/null | awk '{print int($1)}')"
  max="$(nvidia-smi -i 0 --query-gpu=power.max_limit --format=csv,noheader,nounits 2>/dev/null | awk '{print int($1)}')"
  [[ "$max" =~ ^[0-9]+$ ]] && (( max > 0 )) || return 1
  [[ "$min" =~ ^[0-9]+$ ]] && (( min >= 25 )) || min=35
  if (( POLICY_TDP > 0 )); then
    target="$POLICY_TDP"
    (( target < min )) && target="$min"
    (( target > max )) && target="$max"
  else
    target="$max"
  fi
  last_pl="$(cat "$PL_FLAG" 2>/dev/null || true)"
  [[ -e "$PL_FLAG" && "$last_pl" == "$target" ]] && return 0
  cur="$(nvidia-smi -i 0 --query-gpu=enforced.power.limit --format=csv,noheader,nounits 2>/dev/null | awk '{print int($1)}')"
  [[ "$cur" =~ ^[0-9]+$ ]] || cur="$(nvidia-smi -i 0 --query-gpu=power.limit --format=csv,noheader,nounits 2>/dev/null | awk '{print int($1)}')"
  if [[ "$cur" != "$target" ]]; then
    nvidia-smi -i 0 -pl "$target" >/dev/null 2>&1 && log "лимит мощности GPU -> ${target} Вт"
  fi
  printf '%s' "$target" > "$PL_FLAG" 2>/dev/null
  return 0
}

# Проверяем, занята ли PCI audio function (class 0x04*, например HDMI/DP аудио NVIDIA)
audio_function_busy() {
  local d card_dir card_num
  local -a snd_nodes=()
  for d in $(nv_functions); do
    [[ -r "$d/class" && "$(<"$d/class")" == 0x04* ]] || continue
    for card_dir in "$d"/sound/card*; do
      [[ -d "$card_dir" ]] || continue
      card_num="${card_dir##*card}"
      local sn
      for sn in "$SYSROOT"/dev/snd/pcmC"${card_num}"* "$SYSROOT"/dev/snd/controlC"${card_num}" "$SYSROOT"/dev/snd/hwC"${card_num}"*; do
        [[ -e "$sn" ]] && snd_nodes+=("$sn")
      done
    done
  done
  (( ${#snd_nodes[@]} )) || return 1
  command -v fuser >/dev/null 2>&1 || return 2
  local out rc=0
  out="$(fuser "${snd_nodes[@]}" 2>/dev/null)" || rc=$?
  if (( rc == 0 )) && [[ -n "$out" ]]; then
    printf '%s\n' "$out" | grep -oE '[0-9]+' | sort -un
    return 0
  elif (( rc == 1 )); then
    return 1
  fi
  return 2
}

pci_remove_device() {
  local d="$1"
  if [[ -n "$PCI_REMOVE_CMD" ]]; then
    "$PCI_REMOVE_CMD" "$d"
  else
    timeout 20 bash -c 'echo 1 > "$1"' _ "$d/remove" 2>/dev/null
  fi
}

pci_rescan_bus() {
  if [[ -n "$PCI_RESCAN_CMD" ]]; then
    "$PCI_RESCAN_CMD"
  else
    echo 1 > "$SYSROOT/sys/bus/pci/rescan" 2>/dev/null
  fi
}

# --------------------------------------------------------------- выключить -
sleep_gpu() {
  local pids d state audio_pids audio_rc
  state="$(gpu_state)"
  [[ "$state" == absent ]] && { clear_holders_note; return 0; }

  # Модули загружены, а загрузить обратно нельзя (ядро обновилось без ребута)?
  if any_nv_module && ! modinfo -n nvidia >/dev/null 2>&1; then
    log "модуль nvidia не найден для ядра $(uname -r) — после выгрузки он не загрузится обратно. ПЕРЕЗАГРУЗИСЬ (после обновления ядра), дальше всё заработает."
    return 1
  fi

  stop_powerd

  # Проверяем PCI audio function (HDMI/DP аудио контроллер NVIDIA)
  audio_rc=0
  audio_pids="$(audio_function_busy)" || audio_rc=$?
  if (( audio_rc == 0 )); then
    # shellcheck disable=SC2086
    log "не могу выключить dGPU — занята PCI audio function: $(describe_holders $audio_pids)"
    restore_stopped_powerd
    return 1
  elif (( audio_rc == 2 )); then
    log "проверка PCI audio function неполная (ошибка fuser) — отключать карту небезопасно, отмена"
    restore_stopped_powerd
    return 1
  fi

  if any_nv_module; then
    local hrc=0
    pids="$(gpu_holders)" || hrc=$?
    if (( hrc != 0 )); then
      log "проверка процессов-держателей dGPU неполная (код $hrc) — отключать карту небезопасно, отмена"
      restore_stopped_powerd
      return 1
    fi
    if [[ -n "$pids" ]]; then
      # shellcheck disable=SC2086
      free_known_holders $pids
      hrc=0
      pids="$(gpu_holders)" || hrc=$?
      if (( hrc != 0 )); then
        log "повторная проверка процессов-держателей dGPU неполная (код $hrc) — отмена"
        restore_stopped_powerd
        return 1
      fi
    fi
    if [[ -n "$pids" ]]; then
      # shellcheck disable=SC2086
      note_holders "$(describe_holders $pids)"
      restore_stopped_powerd
      return 1
    fi
    for m in "${UNLOAD_ORDER[@]}"; do
      mod_loaded "$m" && modprobe -r "$m" >/dev/null 2>&1
    done
    if any_nv_module; then
      log "драйвер не выгружается (занят): $(awk '/^nvidia/{printf "%s(%s) ", $1, $3}' "$MODULES_FILE" 2>/dev/null)"
      modprobe nvidia_drm >/dev/null 2>&1; modprobe nvidia_uvm >/dev/null 2>&1   # вернуть как было
      restore_stopped_powerd
      return 1
    fi
  fi

  local rc=0
  for d in $(nv_functions); do
    echo auto > "$d/power/control" 2>/dev/null
    pci_remove_device "$d" \
      || { log "не удалось снять ${d##*/} с шины"; rc=1; }
  done
  if (( rc != 0 )) || [[ "$(gpu_state)" != absent ]]; then
    log "ошибка снятия dGPU с шины PCI — выполняю восстановление драйвера и шины"
    pci_rescan_bus || true
    modprobe nvidia_drm >/dev/null 2>&1 || true
    modprobe nvidia_uvm >/dev/null 2>&1 || true
    restore_stopped_powerd
    return 1
  fi
  STOPPED_POWERD_SERVICES=()
  rm -f "$PL_FLAG" 2>/dev/null
  clear_holders_note
  CHANGED=1
  log "dGPU выключена и снята с шины PCI (0 Вт)"
  return 0
}

# ---------------------------------------------------------------- включить -
wake_gpu() {
  local state i d
  state="$(gpu_state)"

  if [[ "$state" == absent ]]; then
    log "dGPU нет на шине — пересканирую PCI"
    pci_rescan_bus
    for i in 1 2 3 4 5 6 7 8 9 10; do
      nv_gpu >/dev/null && break
      sleep "$WAKE_POLL_DELAY"
    done
    if ! nv_gpu >/dev/null; then
      log "после rescan карта не появилась"
      return 1
    fi
    CHANGED=1
    state="$(gpu_state)"
  fi

  if [[ "$state" != ready ]]; then
    modprobe nvidia_drm >/dev/null 2>&1    # тянет за собой nvidia и nvidia_modeset
    modprobe nvidia_uvm >/dev/null 2>&1
    CHANGED=1
    all_nv_modules || { log "не удалось загрузить драйвер nvidia (modprobe)"; return 1; }
  fi

  d="$(nv_gpu)" && echo on > "$d/power/control" 2>/dev/null
  start_powerd
  set_power_limit
  clear_holders_note
  (( CHANGED )) && log "dGPU включена"
  return 0
}

# ------------------------------------------------------------------ профиль -
apply_profile() {           # только при СМЕНЕ источника питания
  local cur last prof
  cur="$(ac_online)" || return 0
  last="$(cat "$LAST_AC_FILE" 2>/dev/null)"
  [[ "$cur" == "$last" ]] && return 0
  command -v powerprofilesctl >/dev/null 2>&1 || return 0
  # На ранней загрузке (до multi-user.target / display-manager.target)
  # power-profiles-daemon ещё не поднят (у него After=multi-user.target).
  # Вызов powerprofilesctl в этот момент запускает D-Bus-активацию и вешает
  # загрузку на 25 секунд до таймаута (дедлок). Просто пропускаем — профиль
  # применится сразу после загрузки, когда ppd станет активен.
  if command -v systemctl >/dev/null 2>&1 \
     && ! systemctl is-active --quiet power-profiles-daemon.service 2>/dev/null; then
    return 0
  fi
  read_policy
  if [[ "$cur" == 1 ]]; then
    if [[ "$POLICY_MODE" == "force-off" ]]; then prof=balanced; else prof=performance; fi
  else
    prof=power-saver
  fi
  if timeout 3 powerprofilesctl set "$prof" >/dev/null 2>&1; then
    log "питание изменилось (${cur}) — профиль: $prof"
    printf '%s' "$cur" > "$LAST_AC_FILE" 2>/dev/null
  else
    log "профиль $prof пока не применился (power-profiles-daemon не готов) — повторю"
  fi
}

# --------------------------------------------------------------------- auto -
do_auto() {
  local ac i settled=0 want
  read_policy
  ac="$(ac_online)" || return 0           # нет данных о питании — ничего не делаем
  apply_profile

  for (( i = 1; i <= RETRIES; i++ )); do
    read_policy
    ac="$(ac_online)" || return 0         # питание могло смениться, пока ждали
    case "$POLICY_MODE" in
      force-off) want=absent ;;
      force-on)  want=ready ;;
      *)         [[ "$ac" == 1 ]] && want=ready || want=absent ;;
    esac
    if [[ "$want" == ready ]]; then
      if [[ "$(gpu_state)" == ready ]]; then
        set_power_limit
        clear_holders_note
        break
      fi
      if [[ -z "$SYSROOT" && $settled -eq 0 ]]; then
        udevadm settle --timeout=2 >/dev/null 2>&1
        settled=1
        [[ "$(gpu_state)" == ready ]] && { set_power_limit; clear_holders_note; break; }
      fi
      wake_gpu && break
    else
      [[ "$(gpu_state)" == absent ]] && { clear_holders_note; break; }
      if [[ -z "$SYSROOT" && $settled -eq 0 ]]; then
        udevadm settle --timeout=2 >/dev/null 2>&1
        settled=1
        [[ "$(gpu_state)" == absent ]] && { clear_holders_note; break; }
      fi
      sleep_gpu && break
    fi
    (( i < RETRIES )) && sleep "$RETRY_DELAY"
  done
  return 0
}

# ------------------------------------------------------------------- status -
do_status() {
  local ac st pids d
  ac="$(ac_online)" && ac="$([[ "$ac" == 1 ]] && echo 'сеть' || echo 'батарея')" || ac='нет данных'
  st="$(gpu_state)"
  read_policy
  echo "питание:           $ac"
  echo "политика dGPU:     $POLICY_MODE  (TDP: $( (( POLICY_TDP > 0 )) && echo "${POLICY_TDP} Вт" || echo "по умолчанию"))"
  echo "профиль (ядро):    $(cat "$PROFILE_FILE" 2>/dev/null || echo '?')   (ppd: $(powerprofilesctl get 2>/dev/null || echo '?'))"
  echo "состояние dGPU:    $st   (absent = снята с шины, bare = частично, ready = работает)"
  d="$(nv_gpu)" && echo "PCI/runtime:       ${d##*/}  control=$(cat "$d/power/control" 2>/dev/null)  status=$(cat "$d/power/runtime_status" 2>/dev/null)"
  echo "модули nvidia:     $(awk '/^nvidia/{printf "%s(%s) ", $1, $3}' "$MODULES_FILE" 2>/dev/null)"
  if modinfo -n nvidia >/dev/null 2>&1; then
    echo "модуль загружаем:  да ($(modinfo -F version nvidia 2>/dev/null))"
  else
    echo "модуль загружаем:  НЕТ — ядро $(uname -r) обновлено без перезагрузки, нужен ребут"
  fi
  local hrc=0
  pids="$(gpu_holders)" || hrc=$?
  if (( hrc != 0 )); then
    echo "держат dGPU:       проверка неполная (код $hrc — недостаточно прав или ошибка gpu_handles/fuser)"
  elif [[ -n "$pids" ]]; then
    # shellcheck disable=SC2086
    echo "держат dGPU:       $(describe_holders $pids)"
  else
    echo "держат dGPU:       никто$([[ $EUID -ne 0 ]] && echo ' (от обычного пользователя видны только свои процессы — запусти через sudo)')"
  fi
}

# --------------------------------------------------------------------- main -
acquire_lock() {
  exec 9>"$LOCK" 2>/dev/null || { log "нет доступа к $LOCK (нужен root)"; exit 1; }
  flock -w 180 9 || { log "занято другим экземпляром"; exit 0; }
}

case "${1:-auto}" in
  status) do_status ;;
  auto)   acquire_lock; do_auto ;;
  wake)   acquire_lock; wake_gpu ;;
  sleep)  acquire_lock; sleep_gpu ;;
  *) echo "usage: $0 [auto|wake|sleep|status]" >&2; exit 2 ;;
esac
