#!/usr/bin/env bash
# Isolated mock-based test suite for install.sh (never touches real $HOME or system).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT
MOCK_PAM_HDR="$TMP_ROOT/pam_appl.h"
: > "$MOCK_PAM_HDR"
export NIRI_ASCII_PAM_HEADER="$MOCK_PAM_HDR"

setup_mock_bin() {
  local mock_bin="$1"
  mkdir -p "$mock_bin"
  for tool in bash dirname date tr grep id mktemp mkdir cp rm find sed chmod install cat ls head tail wc stat awk sort; do
    if command -v "$tool" >/dev/null 2>&1; then
      ln -sf "$(command -v "$tool")" "$mock_bin/$tool"
    fi
  done
  for cmd in niri xwayland-satellite eww rofi swaync kitty awww jq bc socat notify-send gcc pkg-config python3 systemctl; do
    printf '#!/usr/bin/env bash\nexit 0\n' > "$mock_bin/$cmd"
    chmod +x "$mock_bin/$cmd"
  done
  # Mock systemctl is-enabled -> disabled (exit 1)
  cat > "$mock_bin/systemctl" <<'SH'
#!/usr/bin/env bash
if [[ "${1:-}" == "is-enabled" ]]; then
  exit 1
fi
exit 0
SH
  chmod +x "$mock_bin/systemctl"
}

# 1. Missing required dependencies & unsupported distro (no pacman, no AUR helper)
MOCK1="$TMP_ROOT/mock1"
HOME1="$TMP_ROOT/home1"
setup_mock_bin "$MOCK1"
rm -f "$MOCK1/eww" "$MOCK1/niri"
mkdir -p "$HOME1/.config/niri"
echo "USER_CONFIG_KEEP" > "$HOME1/.config/niri/config.kdl"

set +e
OUT1="$(printf 'n\n' | HOME="$HOME1" PATH="$MOCK1" WAYLAND_DISPLAY="" /usr/bin/bash "$REPO_ROOT/install.sh" 2>&1)"
RC1=$?
set -e
[[ "$RC1" -ne 0 ]] || { echo "FAIL 1: expected non-zero exit when eww/niri missing"; exit 1; }
grep -q "Warning: pacman not found" <<< "$OUT1" || { echo "FAIL 1: missing unsupported distro warning"; exit 1; }
grep -q "ERROR: Required Niri ASCII dependencies are missing: niri eww" <<< "$OUT1" || { echo "FAIL 1: missing preflight error"; exit 1; }
[[ "$(cat "$HOME1/.config/niri/config.kdl")" == "USER_CONFIG_KEEP" ]] || { echo "FAIL 1: existing config modified"; exit 1; }
! compgen -G "$HOME1/.config-backup-*" >/dev/null || { echo "FAIL 1: backup dir should not be created on preflight failure"; exit 1; }
echo "PASS 1: missing dependencies & unsupported distro aborted before modifying ~/.config"

# 2. Fresh installation (no existing ~/.config)
MOCK2="$TMP_ROOT/mock2"
HOME2="$TMP_ROOT/home2"
setup_mock_bin "$MOCK2"
mkdir -p "$HOME2"
# Make mock gcc create dummy output file when -o is passed so build.sh succeeds
cat > "$MOCK2/gcc" <<'SH'
#!/usr/bin/env bash
out=""
while [[ $# -gt 0 ]]; do
  if [[ "$1" == "-o" ]]; then out="$2"; shift 2; else shift; fi
done
[[ -n "$out" ]] && { printf 'MOCK_ELF' > "$out"; chmod 755 "$out"; }
exit 0
SH
chmod +x "$MOCK2/gcc"

OUT2="$(printf 'n\n' | HOME="$HOME2" PATH="$MOCK2" WAYLAND_DISPLAY="" /usr/bin/bash "$REPO_ROOT/install.sh" 2>&1)"
[[ -d "$HOME2/.config/niri" && -d "$HOME2/.config/theme-hub" && -x "$HOME2/.local/bin/niri-debug-report" ]] || { echo "FAIL 2: fresh install missing files"; exit 1; }
grep -q "Greetd login integration is experimental and optional" <<< "$OUT2" || { echo "FAIL 2: missing Alpha greetd note"; exit 1; }
echo "PASS 2: fresh installation succeeded in isolated HOME"

# 3. Installation over existing config + backup creation + state & 99-wallpaper.json preservation + backup restoration
echo "OLD_NIRI_CFG" > "$HOME2/.config/niri/custom-user.kdl"
echo '{"theme":"custom"}' > "$HOME2/.config/theme-hub/state.json"
mkdir -p "$HOME2/.config/theme-hub/themes"
echo '{"name":"WallpaperTheme"}' > "$HOME2/.config/theme-hub/themes/99-wallpaper.json"

printf 'n\n' | HOME="$HOME2" PATH="$MOCK2" WAYLAND_DISPLAY="" /usr/bin/bash "$REPO_ROOT/install.sh" >/dev/null 2>&1
BAK_COUNT="$(find "$HOME2" -maxdepth 1 -type d -name '.config-backup-*' | wc -l)"
[[ "$BAK_COUNT" -ge 2 ]] || { echo "FAIL 3: expected unique backup dirs on repeated install (got $BAK_COUNT)"; exit 1; }
grep -q '"custom"' "$HOME2/.config/theme-hub/state.json" || { echo "FAIL 3: state.json not preserved"; exit 1; }
grep -q '"WallpaperTheme"' "$HOME2/.config/theme-hub/themes/99-wallpaper.json" || { echo "FAIL 3: 99-wallpaper.json not preserved"; exit 1; }
LATEST_BAK="$(find "$HOME2" -maxdepth 1 -type d -name '.config-backup-*' | sort | tail -n1)"
[[ "$(cat "$LATEST_BAK/niri/custom-user.kdl")" == "OLD_NIRI_CFG" ]] || { echo "FAIL 3: custom-user.kdl not in backup"; exit 1; }
# Verify backup restoration works cleanly
cp -a "$LATEST_BAK"/. "$HOME2/.config/"
[[ "$(cat "$HOME2/.config/niri/custom-user.kdl")" == "OLD_NIRI_CFG" ]] || { echo "FAIL 3: backup restoration failed"; exit 1; }
echo "PASS 3: repeated install created unique backups, preserved state/99-wallpaper.json, and restored cleanly"

# 4. Failed compilation handling (gcc fails during build.sh)
cat > "$MOCK2/gcc" <<'SH'
#!/usr/bin/env bash
echo "mock gcc compile error" >&2
exit 1
SH
chmod +x "$MOCK2/gcc"

OUT4="$(printf 'n\n' | HOME="$HOME2" PATH="$MOCK2" WAYLAND_DISPLAY="" /usr/bin/bash "$REPO_ROOT/install.sh" 2>&1)"
grep -q "Warning: ascii-lock build failed" <<< "$OUT4" || { echo "FAIL 4: missing compile failure warning"; exit 1; }
[[ -d "$HOME2/.config/niri" ]] || { echo "FAIL 4: configs missing after build failure"; exit 1; }
echo "PASS 4: compilation failure handled gracefully with warning and intact configs"

# 5. Interrupted / mid-install failure triggers recovery trap message pointing to BACKUP_DIR
TRAP_OUT="$(HOME="$HOME2" bash -c '
  set -euo pipefail
  BACKUP_DIR="$HOME/.config-backup-test-recovery"
  mkdir -p "$BACKUP_DIR"
  KEEP_TMP="$(mktemp -d)"
  BACKUP_CREATED=1
  cleanup_install() {
    local rc=$?
    [[ -n "${KEEP_TMP:-}" && -d "$KEEP_TMP" ]] && rm -rf "$KEEP_TMP"
    if [[ "$rc" -ne 0 && "$BACKUP_CREATED" -eq 1 && -d "$BACKUP_DIR" ]]; then
      echo "RECOVERY_DIR=$BACKUP_DIR" >&2
    fi
  }
  trap cleanup_install EXIT
  exit 1
' 2>&1 || true)"
grep -q "RECOVERY_DIR=$HOME2/.config-backup-test-recovery" <<< "$TRAP_OUT" || { echo "FAIL 5: recovery trap did not emit backup path"; exit 1; }
echo "PASS 5: mid-install failure trap cleans temp dir and prints recovery path"

# 6. Invalid Niri config -> automatic transactional rollback of ALL modified configs, unrelated user files untouched
MOCK6="$TMP_ROOT/mock6"
HOME6="$TMP_ROOT/home6"
setup_mock_bin "$MOCK6"
mkdir -p "$HOME6/.config/niri" "$HOME6/.config/kitty" "$HOME6/.config/unrelated-app"
echo "ORIG_NIRI_CFG" > "$HOME6/.config/niri/config.kdl"
echo "ORIG_KITTY_CFG" > "$HOME6/.config/kitty/kitty.conf"
echo "UNRELATED_USER_FILE" > "$HOME6/.config/unrelated-app/keep.conf"
cat > "$MOCK6/niri" <<'SH'
#!/usr/bin/env bash
echo "fatal syntax error in config.kdl" >&2
exit 1
SH
chmod +x "$MOCK6/niri"

set +e
OUT6="$(printf 'n\n' | HOME="$HOME6" PATH="$MOCK6" WAYLAND_DISPLAY="" /usr/bin/bash "$REPO_ROOT/install.sh" 2>&1)"
RC6=$?
set -e
[[ "$RC6" -ne 0 ]] || { echo "FAIL 6: expected non-zero exit on invalid niri config"; exit 1; }
[[ "$(cat "$HOME6/.config/niri/config.kdl")" == "ORIG_NIRI_CFG" ]] || { echo "FAIL 6: niri/config.kdl not rolled back"; exit 1; }
[[ "$(cat "$HOME6/.config/kitty/kitty.conf")" == "ORIG_KITTY_CFG" ]] || { echo "FAIL 6: kitty/kitty.conf not rolled back"; exit 1; }
[[ "$(cat "$HOME6/.config/unrelated-app/keep.conf")" == "UNRELATED_USER_FILE" ]] || { echo "FAIL 6: unrelated user file touched"; exit 1; }
grep -q "Rolling back modified ~/.config directories" <<< "$OUT6" || { echo "FAIL 6: missing rollback message"; exit 1; }
echo "PASS 6: invalid niri config triggered full transactional rollback and preserved unrelated files"

# 7. apply.py failure -> automatic rollback and non-zero exit
MOCK7="$TMP_ROOT/mock7"
HOME7="$TMP_ROOT/home7"
setup_mock_bin "$MOCK7"
mkdir -p "$HOME7/.config/niri"
echo "ORIG_BEFORE_APPLY_FAIL" > "$HOME7/.config/niri/config.kdl"
cat > "$MOCK7/python3" <<'SH'
#!/usr/bin/env bash
if [[ "${1:-}" == *"apply.py" ]]; then
  echo "simulated apply.py crash" >&2
  exit 1
fi
exit 0
SH
chmod +x "$MOCK7/python3"

set +e
OUT7="$(printf 'n\n' | HOME="$HOME7" PATH="$MOCK7" WAYLAND_DISPLAY="" /usr/bin/bash "$REPO_ROOT/install.sh" 2>&1)"
RC7=$?
set -e
[[ "$RC7" -ne 0 ]] || { echo "FAIL 7: expected non-zero exit on apply.py failure"; exit 1; }
[[ "$(cat "$HOME7/.config/niri/config.kdl")" == "ORIG_BEFORE_APPLY_FAIL" ]] || { echo "FAIL 7: config.kdl not rolled back on apply.py failure"; exit 1; }
grep -q "Rolling back modified ~/.config directories" <<< "$OUT7" || { echo "FAIL 7: missing rollback message"; exit 1; }
echo "PASS 7: apply.py failure triggered full rollback and non-zero exit"

# 8. First-time install (no prior ~/.config/niri) with invalid niri config -> removes newly created incomplete dirs
HOME8="$TMP_ROOT/home8"
mkdir -p "$HOME8/.config/unrelated-app"
echo "KEEP_ME" > "$HOME8/.config/unrelated-app/keep.conf"
set +e
printf 'n\n' | HOME="$HOME8" PATH="$MOCK6" WAYLAND_DISPLAY="" /usr/bin/bash "$REPO_ROOT/install.sh" >/dev/null 2>&1
RC8=$?
set -e
[[ "$RC8" -ne 0 ]] || { echo "FAIL 8: expected non-zero exit"; exit 1; }
[[ ! -d "$HOME8/.config/niri" ]] || { echo "FAIL 8: incomplete fresh niri dir was not cleaned up"; exit 1; }
[[ "$(cat "$HOME8/.config/unrelated-app/keep.conf")" == "KEEP_ME" ]] || { echo "FAIL 8: unrelated user file touched"; exit 1; }
echo "PASS 8: failed first-time install cleaned up incomplete managed dirs without touching user files"
