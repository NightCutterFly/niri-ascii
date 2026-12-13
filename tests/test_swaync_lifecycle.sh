#!/usr/bin/env bash
# Isolated mock lifecycle test for config/niri/swaync-ctl.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

SYSROOT="$TMP_ROOT/sysroot"
MOCK_BIN="$TMP_ROOT/mock-bin"
HOME_DIR="$TMP_ROOT/home"
LOG_FILE="$TMP_ROOT/systemctl.log"
STATE_FILE="$TMP_ROOT/service.state"
mkdir -p "$MOCK_BIN" "$HOME_DIR/.config" \
  "$SYSROOT/sys/bus/pci/devices/0000:01:00.0" \
  "$SYSROOT/sys/bus/pci/devices/0000:05:00.0" \
  "$SYSROOT/usr/share/glvnd/egl_vendor.d" \
  "$SYSROOT/usr/share/vulkan/icd.d"

# Hybrid ASUS TUF A15 mock: NVIDIA 10de:25a2 + AMD 1002:1681
echo "0x10de" > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/vendor"
echo "0x25a2" > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/device"
echo "0x030000" > "$SYSROOT/sys/bus/pci/devices/0000:01:00.0/class"

echo "0x1002" > "$SYSROOT/sys/bus/pci/devices/0000:05:00.0/vendor"
echo "0x1681" > "$SYSROOT/sys/bus/pci/devices/0000:05:00.0/device"
echo "0x030000" > "$SYSROOT/sys/bus/pci/devices/0000:05:00.0/class"

: > "$SYSROOT/usr/share/glvnd/egl_vendor.d/50_mesa.json"
: > "$SYSROOT/usr/share/vulkan/icd.d/radeon_icd.x86_64.json"

echo "inactive" > "$STATE_FILE"

cat > "$MOCK_BIN/systemctl" <<SH
#!/usr/bin/env bash
echo "\$*" >> "$LOG_FILE"
case "\${2:-}" in
  daemon-reload) exit 0 ;;
  is-active) [[ "\$(cat "$STATE_FILE")" == "active" ]] ;;
  show) [[ "\$(cat "$STATE_FILE")" == "active" ]] && echo "5001" || echo "0" ;;
  start|restart) echo "active" > "$STATE_FILE"; exit 0 ;;
  stop) echo "inactive" > "$STATE_FILE"; exit 0 ;;
esac
SH
cat > "$MOCK_BIN/pgrep" <<'SH'
#!/usr/bin/env bash
# Simulate 1 managed PID (5001) and 1 rogue PID (999999) when ROGUE=1
if [[ "${SIM_ROGUE:-0}" == "1" ]]; then
  printf '5001\n999999\n'
else
  printf '5001\n'
fi
SH
cat > "$MOCK_BIN/kill" <<SH
#!/usr/bin/env bash
echo "kill \$*" >> "$LOG_FILE"
exit 0
SH
chmod +x "$MOCK_BIN/systemctl" "$MOCK_BIN/pgrep" "$MOCK_BIN/kill"

run_ctl() {
  PATH="$MOCK_BIN:$PATH" HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" \
    SWAYNC_CTL_SYSROOT="$SYSROOT" bash -c 'enable -n kill; source "$1" "${@:2}"' _ "$REPO_ROOT/config/niri/swaync-ctl.sh" "$@"
}

DROPIN="$HOME_DIR/.config/systemd/user/swaync.service.d/10-igpu.conf"

# 1. First start after login: creates drop-in with iGPU GL/Vulkan (NO cairo!), reloads daemon, starts service
run_ctl start
[[ -f "$DROPIN" ]] || { echo "FAIL 1: drop-in not created"; exit 1; }
grep -q "Environment=MESA_VK_DEVICE_SELECT=1002:1681!" "$DROPIN" || { echo "FAIL 1: missing MESA_VK_DEVICE_SELECT"; exit 1; }
grep -q "Environment=__EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json" "$DROPIN" || { echo "FAIL 1: missing Mesa EGL"; exit 1; }
grep -q "Environment=VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/radeon_icd.x86_64.json" "$DROPIN" || { echo "FAIL 1: missing Radeon ICD"; exit 1; }
grep -q "Environment=GSK_RENDERER=gl" "$DROPIN" || { echo "FAIL 1: missing GSK_RENDERER=gl"; exit 1; }
! grep -q "cairo" "$DROPIN" || { echo "FAIL 1: must NOT use GSK_RENDERER=cairo"; exit 1; }
[[ "$(cat "$STATE_FILE")" == "active" ]] || { echo "FAIL 1: service not active"; exit 1; }
echo "PASS 1: first start created hardware-accelerated iGPU drop-in and started swaync.service"

# 2. Repeated start: idempotent (no duplicate start/restart)
: > "$LOG_FILE"
run_ctl start
! grep -q "restart\|start swaync" "$LOG_FILE" || { echo "FAIL 2: repeated start should be no-op when active & unchanged"; exit 1; }
echo "PASS 2: repeated start is idempotent (no duplicate instances)"

# 3. Rogue unmanaged swaync process killed, managed PID 5001 preserved
: > "$LOG_FILE"
SIM_ROGUE=1 run_ctl restart
grep -q "kill 999999" "$LOG_FILE" || { echo "FAIL 3: rogue swaync PID not killed"; exit 1; }
! grep -q "kill 5001" "$LOG_FILE" || { echo "FAIL 3: managed MainPID should not be killed directly"; exit 1; }
grep -q -- "--user restart swaync.service" "$LOG_FILE" || { echo "FAIL 3: systemd restart not called"; exit 1; }
echo "PASS 3: rogue duplicate killed and swaync.service restarted via systemd"

# 4. Clean stop
run_ctl stop
[[ "$(cat "$STATE_FILE")" == "inactive" ]] || { echo "FAIL 4: service not stopped"; exit 1; }
echo "PASS 4: clean stop deactivated swaync.service"
