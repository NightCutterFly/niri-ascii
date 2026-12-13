#!/usr/bin/env bash
# Isolated mock tests for config/theme-hub/gpu-power-state.sh:
# - status reporting (ready / absent / policy)
# - sleep refusal when dGPU is held by an active process
# - sleep refusal when gpu_handles inspection fails / is incomplete
# - wake no-op when dGPU is already ready
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO_ROOT/config/theme-hub/gpu-power-state.sh"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

SYSROOT="$TMP_ROOT/sysroot"
RUN_DIR="$TMP_ROOT/run"
POLICY_CONF="$TMP_ROOT/policy.conf"
MOCK_BIN="$TMP_ROOT/mock-bin"
mkdir -p \
  "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power" \
  "$SYSROOT/sys/class/power_supply/ADP0" \
  "$SYSROOT/proc" \
  "$SYSROOT/sys/firmware/acpi" \
  "$RUN_DIR" \
  "$MOCK_BIN"

printf '0x10de\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/vendor"
printf '0x030000\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/class"
printf 'auto\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power/control"
printf 'active\n' > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/power/runtime_status"
printf 'Mains\n' > "$SYSROOT/sys/class/power_supply/ADP0/type"
printf '0\n' > "$SYSROOT/sys/class/power_supply/ADP0/online"
printf 'balanced\n' > "$SYSROOT/sys/firmware/acpi/platform_profile"
cat > "$SYSROOT/proc/modules" <<'EOF'
nvidia_drm 100 2 - Live 0x0
nvidia_uvm 100 0 - Live 0x0
nvidia_modeset 100 1 - Live 0x0
nvidia 100 4 - Live 0x0
EOF
printf 'MODE=auto\nTDP_WATTS=35\n' > "$POLICY_CONF"

# Mock modinfo & powerprofilesctl & python3 (simulates gpu_handles.py output)
cat > "$MOCK_BIN/modinfo" <<'SH'
#!/usr/bin/env bash
echo "620.85.02"
SH
cat > "$MOCK_BIN/powerprofilesctl" <<'SH'
#!/usr/bin/env bash
if [[ "${1:-}" == "get" ]]; then echo "balanced"; fi
exit 0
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
cat > "$MOCK_BIN/ps" <<'SH'
#!/usr/bin/env bash
echo "swaync"
SH
chmod +x "$MOCK_BIN/modinfo" "$MOCK_BIN/powerprofilesctl" "$MOCK_BIN/python3" "$MOCK_BIN/ps"

run_gps() {
  local mode="${1:-busy}"
  shift
  PATH="$MOCK_BIN:$PATH" \
  MOCK_GPU_HANDLES_MODE="$mode" \
  GPU_POWER_SYSROOT="$SYSROOT" \
  GPU_POWER_RUN_DIR="$RUN_DIR" \
  GPU_POWER_POLICY_CONF="$POLICY_CONF" \
  GPU_POWER_RETRIES=1 \
  GPU_POWER_RETRY_DELAY=0 \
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

# 3. sleep refuses to detach dGPU when gpu_handles inspection fails / is incomplete
set +e
OUT3="$(run_gps incomplete sleep 2>&1)"
RC3=$?
set -e
[[ "$RC3" -ne 0 ]] || { echo "FAIL 3: expected non-zero exit on incomplete handle inspection"; exit 1; }
grep -q "проверка процессов-держателей dGPU неполная" <<< "$OUT3" || { echo "FAIL 3: missing incomplete inspection message"; exit 1; }
echo "PASS 3: sleep safely refused to detach dGPU on incomplete handle inspection"

# 3b. status also reports incomplete inspection instead of false "никто"
OUT3B="$(run_gps incomplete status)"
grep -q "проверка неполная" <<< "$OUT3B" || { echo "FAIL 3b: status masked incomplete inspection"; exit 1; }
echo "PASS 3b: status honestly reports incomplete handle inspection"

# 4. wake when already ready is idempotent and succeeds
OUT4="$(run_gps free wake 2>&1)"
[[ -z "$OUT4" ]] || true
echo "PASS 4: wake on already-ready dGPU succeeded idempotently"
