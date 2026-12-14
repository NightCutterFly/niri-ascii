#!/usr/bin/env bash
# Comprehensive isolated mock tests for the REAL production script:
#   config/theme-hub/gpu-power-state.sh
#
# Covers:
#   1. status reporting (ready + active holder)
#   2. sleep refusal when GPU is held by an active process
#   3. sleep refusal + honest status on incomplete handle inspection
#   4. sleep refusal when PCI audio function (0x040300) is busy
#   5. modprobe -r failure -> error + automatic driver reload recovery
#   6. PCI remove failure -> error + automatic PCI rescan & driver recovery
#   7. full successful sleep transition (unload modules + remove VGA & audio PCI functions -> absent)
#   8. full successful wake transition from absent (rescan + load modules + power/control=on -> ready)
#   9. idempotent repeated wake when GPU is already ready (no redundant rescan/modprobe)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO_ROOT/config/theme-hub/gpu-power-state.sh"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

SYSROOT="$TMP_ROOT/sysroot"
RUN_DIR="$TMP_ROOT/run"
POLICY_CONF="$TMP_ROOT/policy.conf"
MOCK_BIN="$TMP_ROOT/mock-bin"
MODPROBE_LOG="$TMP_ROOT/modprobe.log"
RESCAN_LOG="$TMP_ROOT/rescan.log"
SVC_ACTIVE_FILE="$TMP_ROOT/svc-active.txt"
SVC_ENABLED_FILE="$TMP_ROOT/svc-enabled.txt"
SVC_LOG="$TMP_ROOT/svc.log"
: > "$SVC_ACTIVE_FILE"
: > "$SVC_ENABLED_FILE"
: > "$SVC_LOG"

mkdir -p \
  "$SYSROOT/sys/bus/pci/devices" \
  "$SYSROOT/sys/class/power_supply/ADP0" \
  "$SYSROOT/dev/snd" \
  "$SYSROOT/proc" \
  "$SYSROOT/sys/firmware/acpi" \
  "$RUN_DIR" \
  "$MOCK_BIN"

printf 'Mains\n' > "$SYSROOT/sys/class/power_supply/ADP0/type"
printf '0\n' > "$SYSROOT/sys/class/power_supply/ADP0/online"
printf 'balanced\n' > "$SYSROOT/sys/firmware/acpi/platform_profile"
printf 'MODE=auto\nTDP_WATTS=35\n' > "$POLICY_CONF"
: > "$SYSROOT/dev/snd/pcmC1D3p"

seed_pci_devices() {
  mkdir -p \
    "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power" \
    "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/power" \
    "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/sound/card1"
  printf '0x10de\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/vendor"
  printf '0x030000\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/class"
  printf 'auto\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power/control"
  printf 'active\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power/runtime_status"

  printf '0x10de\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/vendor"
  printf '0x040300\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/class"
  printf 'auto\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/power/control"
  printf 'active\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/power/runtime_status"
}

seed_nv_modules() {
  cat > "$SYSROOT/proc/modules" <<'EOF'
nvidia_drm 100 0 - Live 0x0
nvidia_uvm 100 0 - Live 0x0
nvidia_modeset 100 0 - Live 0x0
nvidia 100 0 - Live 0x0
EOF
}

seed_pci_devices
seed_nv_modules

# Mock helper binaries
cat > "$MOCK_BIN/modinfo" <<'SH'
#!/usr/bin/env bash
echo "620.85.02"
SH

cat > "$MOCK_BIN/powerprofilesctl" <<'SH'
#!/usr/bin/env bash
if [[ "${1:-}" == "get" ]]; then echo "balanced"; fi
exit 0
SH

cat > "$MOCK_BIN/systemctl" <<SH
#!/usr/bin/env bash
ACTIVE="$SVC_ACTIVE_FILE"
ENABLED="$SVC_ENABLED_FILE"
LOG="$SVC_LOG"
case "\${1:-}" in
  is-active)
    svc="\${2:-}"
    [[ "\$svc" == "--quiet" ]] && svc="\${3:-}"
    grep -qx "\$svc" "\$ACTIVE" 2>/dev/null
    ;;
  is-enabled)
    svc="\${2:-}"
    [[ "\$svc" == "--quiet" ]] && svc="\${3:-}"
    grep -qx "\$svc" "\$ENABLED" 2>/dev/null
    ;;
  stop)
    svc="\${2:-}"
    echo "stop \$svc" >> "\$LOG"
    grep -vx "\$svc" "\$ACTIVE" > "\$ACTIVE.tmp" 2>/dev/null || true
    mv -f "\$ACTIVE.tmp" "\$ACTIVE"
    exit 0
    ;;
  start)
    svc="\${2:-}"
    [[ "\$svc" == "--no-block" ]] && svc="\${3:-}"
    echo "start \$svc" >> "\$LOG"
    grep -qx "\$svc" "\$ACTIVE" 2>/dev/null || echo "\$svc" >> "\$ACTIVE"
    exit 0
    ;;
  *)
    exit 1
    ;;
esac
SH

cat > "$MOCK_BIN/nvidia-smi" <<'SH'
#!/usr/bin/env bash
exit 0
SH

cat > "$MOCK_BIN/ps" <<'SH'
#!/usr/bin/env bash
case "${4:-}" in
  5487) echo "swaync" ;;
  9001) echo "pipewire" ;;
  *) echo "proc" ;;
esac
SH

cat > "$MOCK_BIN/python3" <<'SH'
#!/usr/bin/env bash
case "${MOCK_GPU_HANDLES_MODE:-busy}" in
  busy)
    echo "5487"
    exit 0
    ;;
  incomplete)
    echo "INCOMPLETE: fuser permission denied" >&2
    exit 2
    ;;
  free)
    exit 0
    ;;
esac
SH

cat > "$MOCK_BIN/fuser" <<'SH'
#!/usr/bin/env bash
case "${MOCK_AUDIO_MODE:-free}" in
  busy)
    echo "9001"
    exit 0
    ;;
  error)
    exit 2
    ;;
  free)
    exit 1
    ;;
esac
SH

cat > "$MOCK_BIN/modprobe" <<SH
#!/usr/bin/env bash
MODULES_FILE="$SYSROOT/proc/modules"
echo "\$*" >> "$MODPROBE_LOG"
if [[ "\${1:-}" == "-r" ]]; then
  mod="\$2"
  if [[ "\${MOCK_RMMOD_FAIL:-0}" == "1" && "\$mod" == "nvidia" ]]; then
    exit 1
  fi
  grep -v "^\${mod} " "\$MODULES_FILE" > "\$MODULES_FILE.tmp" 2>/dev/null || true
  mv -f "\$MODULES_FILE.tmp" "\$MODULES_FILE"
  exit 0
else
  mod="\$1"
  if [[ "\$mod" == "nvidia_drm" ]]; then
    for m in nvidia_drm nvidia_modeset nvidia; do
      grep -q "^\${m} " "\$MODULES_FILE" 2>/dev/null || echo "\${m} 100 0 - Live 0x0" >> "\$MODULES_FILE"
    done
  else
    grep -q "^\${mod} " "\$MODULES_FILE" 2>/dev/null || echo "\${mod} 100 0 - Live 0x0" >> "\$MODULES_FILE"
  fi
  exit 0
fi
SH

cat > "$MOCK_BIN/mock-pci-remove" <<'SH'
#!/usr/bin/env bash
d="$1"
if [[ "${MOCK_PCI_REMOVE_FAIL:-0}" == "1" ]]; then
  exit 1
fi
rm -rf "$d"
exit 0
SH

cat > "$MOCK_BIN/mock-pci-rescan" <<SH
#!/usr/bin/env bash
echo "rescan" >> "$RESCAN_LOG"
mkdir -p \
  "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power" \
  "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/power" \
  "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/sound/card1"
printf '0x10de\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/vendor"
printf '0x030000\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/class"
printf 'auto\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power/control"
printf 'active\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power/runtime_status"
printf '0x10de\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/vendor"
printf '0x040300\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/class"
printf 'auto\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/power/control"
printf 'active\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.1/power/runtime_status"
exit 0
SH

chmod +x "$MOCK_BIN/"*

run_gps() {
  local handles_mode="${1:-free}"
  shift
  PATH="$MOCK_BIN:$PATH" \
  MOCK_GPU_HANDLES_MODE="$handles_mode" \
  GPU_POWER_SYSROOT="$SYSROOT" \
  GPU_POWER_RUN_DIR="$RUN_DIR" \
  GPU_POWER_POLICY_CONF="$POLICY_CONF" \
  GPU_POWER_RETRIES=1 \
  GPU_POWER_RETRY_DELAY=0 \
  GPU_POWER_WAKE_POLL_DELAY=0 \
  GPU_POWER_PCI_REMOVE_CMD="$MOCK_BIN/mock-pci-remove" \
  GPU_POWER_PCI_RESCAN_CMD="$MOCK_BIN/mock-pci-rescan" \
  bash "$SCRIPT" "$@"
}

# 1. status reports ready state, policy, and holder
OUT1="$(run_gps busy status)"
grep -q "состояние dGPU:.*ready" <<< "$OUT1" || { echo "FAIL 1: expected ready state"; exit 1; }
grep -q "swaync(5487)" <<< "$OUT1" || { echo "FAIL 1: expected holder swaync(5487)"; exit 1; }
echo "PASS 1: status reports ready dGPU state and active holder"

# 2. sleep refuses to detach dGPU when held by swaync(5487)
set +e
OUT2="$(run_gps busy sleep 2>&1)"
RC2=$?
set -e
[[ "$RC2" -ne 0 ]] || { echo "FAIL 2: expected non-zero exit when GPU is busy"; exit 1; }
grep -q "не могу выключить dGPU" <<< "$OUT2" || { echo "FAIL 2: missing busy refusal message"; exit 1; }
grep -q "swaync(5487)" <<< "$OUT2" || { echo "FAIL 2: missing holder in refusal message"; exit 1; }
echo "PASS 2: sleep safely refused to detach dGPU while held"

# 3. sleep refuses + status is honest on incomplete handle inspection
set +e
OUT3="$(run_gps incomplete sleep 2>&1)"
RC3=$?
set -e
[[ "$RC3" -ne 0 ]] || { echo "FAIL 3: expected non-zero exit on incomplete handle inspection"; exit 1; }
grep -q "проверка процессов-держателей dGPU неполная" <<< "$OUT3" || { echo "FAIL 3: missing incomplete message"; exit 1; }
OUT3B="$(run_gps incomplete status)"
grep -q "проверка неполная" <<< "$OUT3B" || { echo "FAIL 3b: status masked incomplete inspection"; exit 1; }
echo "PASS 3: incomplete handle inspection refused sleep and reported honestly in status"

# 4. sleep refuses when PCI audio function (0000:01:00.1) is busy
set +e
OUT4="$(MOCK_AUDIO_MODE=busy run_gps free sleep 2>&1)"
RC4=$?
set -e
[[ "$RC4" -ne 0 ]] || { echo "FAIL 4: expected non-zero exit when PCI audio function is busy"; exit 1; }
grep -q "PCI audio function" <<< "$OUT4" || { echo "FAIL 4: missing PCI audio refusal message"; exit 1; }
grep -q "pipewire(9001)" <<< "$OUT4" || { echo "FAIL 4: missing audio holder pipewire(9001)"; exit 1; }
echo "PASS 4: sleep safely refused when PCI audio function is busy"

# 5. modprobe -r failure -> returns error AND reloads nvidia modules (recovery)
seed_pci_devices
seed_nv_modules
set +e
OUT5="$(MOCK_RMMOD_FAIL=1 run_gps free sleep 2>&1)"
RC5=$?
set -e
[[ "$RC5" -ne 0 ]] || { echo "FAIL 5: expected non-zero exit on rmmod failure"; exit 1; }
grep -q "драйвер не выгружается" <<< "$OUT5" || { echo "FAIL 5: missing rmmod error message"; exit 1; }
grep -q "^nvidia_drm " "$SYSROOT/proc/modules" || { echo "FAIL 5: nvidia_drm not recovered after rmmod failure"; exit 1; }
grep -q "^nvidia_uvm " "$SYSROOT/proc/modules" || { echo "FAIL 5: nvidia_uvm not recovered after rmmod failure"; exit 1; }
echo "PASS 5: rmmod failure returned error and recovered nvidia modules"

# 6. PCI remove failure -> returns error AND recovers PCI bus + nvidia modules
seed_pci_devices
seed_nv_modules
: > "$RESCAN_LOG"
set +e
OUT6="$(MOCK_PCI_REMOVE_FAIL=1 run_gps free sleep 2>&1)"
RC6=$?
set -e
[[ "$RC6" -ne 0 ]] || { echo "FAIL 6: expected non-zero exit on PCI remove failure"; exit 1; }
grep -q "выполняю восстановление драйвера и шины" <<< "$OUT6" || { echo "FAIL 6: missing PCI recovery message"; exit 1; }
[[ -s "$RESCAN_LOG" ]] || { echo "FAIL 6: PCI rescan was not called during recovery"; exit 1; }
grep -q "^nvidia_drm " "$SYSROOT/proc/modules" || { echo "FAIL 6: nvidia_drm not reloaded after PCI remove failure"; exit 1; }
echo "PASS 6: PCI remove failure returned error and recovered PCI bus + driver"

# 7. Full successful sleep transition -> unloads modules + removes both VGA & audio PCI functions -> absent
seed_pci_devices
seed_nv_modules
OUT7="$(run_gps free sleep 2>&1)"
grep -q "dGPU выключена и снята с шины PCI" <<< "$OUT7" || { echo "FAIL 7: missing sleep success log"; exit 1; }
[[ ! -d "$SYSROOT/sys/bus/pci/devices/0000:01:00.0" ]] || { echo "FAIL 7: VGA PCI device not removed"; exit 1; }
[[ ! -d "$SYSROOT/sys/bus/pci/devices/0000:01:00.1" ]] || { echo "FAIL 7: audio PCI device not removed"; exit 1; }
! grep -q "^nvidia" "$SYSROOT/proc/modules" || { echo "FAIL 7: nvidia modules still loaded"; exit 1; }
OUT7_ST="$(run_gps free status)"
grep -q "состояние dGPU:.*absent" <<< "$OUT7_ST" || { echo "FAIL 7: status did not report absent"; exit 1; }
echo "PASS 7: full sleep cycle unloaded modules, removed VGA+audio PCI functions, reached absent"

# 8. Full successful wake transition from absent -> rescan + load modules + power/control=on -> ready
: > "$RESCAN_LOG"
: > "$MODPROBE_LOG"
OUT8="$(run_gps free wake 2>&1)"
grep -q "dGPU включена" <<< "$OUT8" || { echo "FAIL 8: missing wake success log"; exit 1; }
[[ -d "$SYSROOT/sys/bus/pci/devices/0000:01:00.0" ]] || { echo "FAIL 8: VGA PCI device not restored"; exit 1; }
[[ "$(cat "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power/control")" == "on" ]] || { echo "FAIL 8: power/control not set to on"; exit 1; }
grep -q "^nvidia_drm " "$SYSROOT/proc/modules" || { echo "FAIL 8: nvidia_drm not loaded on wake"; exit 1; }
OUT8_ST="$(run_gps free status)"
grep -q "состояние dGPU:.*ready" <<< "$OUT8_ST" || { echo "FAIL 8: status did not report ready"; exit 1; }
echo "PASS 8: full wake cycle rescanned PCI, loaded modules, set power/control=on, reached ready"

# 9. Repeated wake when GPU is already ready -> idempotent no-op (no rescan / no modprobe)
: > "$RESCAN_LOG"
: > "$MODPROBE_LOG"
run_gps free wake >/dev/null 2>&1
[[ ! -s "$RESCAN_LOG" ]] || { echo "FAIL 9: repeated wake triggered unnecessary PCI rescan"; exit 1; }
[[ ! -s "$MODPROBE_LOG" ]] || { echo "FAIL 9: repeated wake triggered unnecessary modprobe"; exit 1; }
echo "PASS 9: repeated wake on already-ready GPU succeeded idempotently without rescan/modprobe"

# 10. All 4 services active + sleep fails (busy GPU) -> all 4 services restored
seed_pci_devices
seed_nv_modules
printf 'nvidia-powerd.service\nnvidia-persistenced.service\ncardwired.service\nswitcheroo-control.service\n' > "$SVC_ACTIVE_FILE"
printf 'nvidia-powerd.service\nnvidia-persistenced.service\ncardwired.service\nswitcheroo-control.service\n' > "$SVC_ENABLED_FILE"
: > "$SVC_LOG"
set +e
run_gps busy sleep >/dev/null 2>&1
RC10=$?
set -e
[[ "$RC10" -ne 0 ]] || { echo "FAIL 10: expected non-zero exit"; exit 1; }
for svc in nvidia-powerd.service nvidia-persistenced.service cardwired.service switcheroo-control.service; do
  grep -qx "$svc" "$SVC_ACTIVE_FILE" || { echo "FAIL 10: $svc was not restored after failed sleep"; exit 1; }
done
echo "PASS 10: all 4 initially active services restored after failed sleep"

# 11. Partial services active (user intentionally stopped nvidia-persistenced even though enabled) + sleep fails
#     -> ONLY previously active services restored; stopped services must NOT be started!
printf 'nvidia-powerd.service\ncardwired.service\n' > "$SVC_ACTIVE_FILE"
printf 'nvidia-powerd.service\nnvidia-persistenced.service\ncardwired.service\n' > "$SVC_ENABLED_FILE"
: > "$SVC_LOG"
set +e
run_gps busy sleep >/dev/null 2>&1
set -e
grep -qx "nvidia-powerd.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 11: nvidia-powerd not restored"; exit 1; }
grep -qx "cardwired.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 11: cardwired not restored"; exit 1; }
! grep -qx "nvidia-persistenced.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 11: user-stopped nvidia-persistenced was started!"; exit 1; }
! grep -qx "switcheroo-control.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 11: inactive switcheroo-control was started!"; exit 1; }
echo "PASS 11: partial service restoration respected user-stopped services"

# 12. Errors at different sleep stages (PCI audio busy, incomplete scan, rmmod fail, PCI remove fail)
for stage in audio incomplete rmmod pciremove; do
  seed_pci_devices
  seed_nv_modules
  printf 'nvidia-powerd.service\ncardwired.service\n' > "$SVC_ACTIVE_FILE"
  set +e
  case "$stage" in
    audio)      MOCK_AUDIO_MODE=busy run_gps free sleep >/dev/null 2>&1 ;;
    incomplete) run_gps incomplete sleep >/dev/null 2>&1 ;;
    rmmod)      MOCK_RMMOD_FAIL=1 run_gps free sleep >/dev/null 2>&1 ;;
    pciremove)  MOCK_PCI_REMOVE_FAIL=1 run_gps free sleep >/dev/null 2>&1 ;;
  esac
  RC12=$?
  set -e
  [[ "$RC12" -ne 0 ]] || { echo "FAIL 12 ($stage): expected non-zero exit"; exit 1; }
  grep -qx "nvidia-powerd.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 12 ($stage): nvidia-powerd not restored"; exit 1; }
  grep -qx "cardwired.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 12 ($stage): cardwired not restored"; exit 1; }
  ! grep -qx "nvidia-persistenced.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 12 ($stage): stopped service started"; exit 1; }
done
echo "PASS 12: service restoration verified across audio, incomplete, rmmod, and PCI-remove failure stages"

# 13. Successful sleep keeps services stopped
seed_pci_devices
seed_nv_modules
printf 'nvidia-powerd.service\ncardwired.service\n' > "$SVC_ACTIVE_FILE"
printf 'nvidia-powerd.service\ncardwired.service\n' > "$SVC_ENABLED_FILE"
run_gps free sleep >/dev/null 2>&1
[[ ! -s "$SVC_ACTIVE_FILE" ]] || { echo "FAIL 13: services should remain stopped after successful sleep"; exit 1; }
echo "PASS 13: successful sleep left GPU services stopped"

# 14. Subsequent wake restores enabled services (not disabled) and repeated wake does not double-start
printf 'nvidia-powerd.service\ncardwired.service\n' > "$SVC_ENABLED_FILE"
: > "$SVC_LOG"
run_gps free wake >/dev/null 2>&1
grep -qx "nvidia-powerd.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 14: enabled nvidia-powerd not started on wake"; exit 1; }
grep -qx "cardwired.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 14: enabled cardwired not started on wake"; exit 1; }
! grep -qx "switcheroo-control.service" "$SVC_ACTIVE_FILE" || { echo "FAIL 14: disabled switcheroo-control was started on wake"; exit 1; }
: > "$SVC_LOG"
run_gps free wake >/dev/null 2>&1
! grep -q "^start " "$SVC_LOG" || { echo "FAIL 14: repeated wake double-started active services"; exit 1; }
echo "PASS 14: wake restored enabled services and repeated wake avoided double-start"
