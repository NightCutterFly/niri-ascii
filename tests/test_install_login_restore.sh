#!/usr/bin/env bash
# Isolated mock test for config/ascii-lock/install-login.sh (manifest, reinstall, restore).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

MOCK_BIN="$TMP_ROOT/mock-bin"
STATE_FILE="$TMP_ROOT/enabled-dms.txt"
mkdir -p "$MOCK_BIN" "$TMP_ROOT/etc/greetd" "$TMP_ROOT/etc/polkit-1/rules.d" "$TMP_ROOT/usr/local/bin" "$TMP_ROOT/home/.config/ascii-lock"

printf 'MOCK_LOCK_BIN' > "$TMP_ROOT/home/.config/ascii-lock/ascii-lock"
chmod 755 "$TMP_ROOT/home/.config/ascii-lock/ascii-lock"

# Seed GDM as active DM + an existing user config.toml
printf 'gdm.service\n' > "$STATE_FILE"
printf 'ORIG_GREETD_TOML\n' > "$TMP_ROOT/etc/greetd/config.toml"

# Mock systemctl, greetd, id, usermod, gpasswd
cat > "$MOCK_BIN/systemctl" <<SH
#!/usr/bin/env bash
STATE="$STATE_FILE"
case "\${1:-}" in
  is-enabled)
    grep -qx "\$2" "\$STATE" 2>/dev/null
    ;;
  enable)
    grep -qx "\$2" "\$STATE" 2>/dev/null || echo "\$2" >> "\$STATE"
    ;;
  disable)
    grep -vx "\$2" "\$STATE" > "\$STATE.tmp" 2>/dev/null || true
    mv -f "\$STATE.tmp" "\$STATE"
    ;;
  list-unit-files)
    echo "\$2 enabled"
    ;;
esac
SH
printf '#!/usr/bin/env bash\nexit 0\n' > "$MOCK_BIN/greetd"
printf '#!/usr/bin/env bash\nexit 0\n' > "$MOCK_BIN/usermod"
printf '#!/usr/bin/env bash\nexit 0\n' > "$MOCK_BIN/gpasswd"
chmod +x "$MOCK_BIN/systemctl" "$MOCK_BIN/greetd" "$MOCK_BIN/usermod" "$MOCK_BIN/gpasswd"

run_login() {
  PATH="$MOCK_BIN:$PATH" \
  ASCII_LOGIN_TEST_MODE=1 \
  ASCII_LOGIN_USER_HOME="$TMP_ROOT/home" \
  ASCII_LOGIN_RESTORE_DIR="$TMP_ROOT/restore" \
  ASCII_LOGIN_ETC_GREETD="$TMP_ROOT/etc/greetd" \
  ASCII_LOGIN_POLKIT_DIR="$TMP_ROOT/etc/polkit-1/rules.d" \
  ASCII_LOGIN_BIN_DIR="$TMP_ROOT/usr/local/bin" \
  ASCII_LOGIN_SHARE_DIR="$TMP_ROOT/usr/local/share/ascii-lock" \
  ASCII_LOGIN_CACHE_DIR="$TMP_ROOT/var/cache/ascii-lock" \
  bash "$REPO_ROOT/config/ascii-lock/install-login.sh" "$@"
}

# 1. Install over GDM -> manifest saved, GDM disabled, greetd enabled
run_login >/dev/null
[[ -f "$TMP_ROOT/restore/manifest.env" ]] || { echo "FAIL 1: manifest not created"; exit 1; }
grep -qx "greetd.service" "$STATE_FILE" || { echo "FAIL 1: greetd not enabled"; exit 1; }
! grep -qx "gdm.service" "$STATE_FILE" || { echo "FAIL 1: gdm not disabled"; exit 1; }
grep -q 'PREV_DM_UNITS="gdm.service"' "$TMP_ROOT/restore/manifest.env" || { echo "FAIL 1: gdm not recorded"; exit 1; }
echo "PASS 1: installed over GDM and recorded manifest"

# 2. Re-install over greetd -> must NOT overwrite original manifest
run_login >/dev/null
grep -q 'PREV_DM_UNITS="gdm.service"' "$TMP_ROOT/restore/manifest.env" || { echo "FAIL 2: reinstall overwrote original manifest"; exit 1; }
echo "PASS 2: reinstall preserved original GDM manifest"

# 3. Restore -> disables greetd, re-enables GDM, restores original config.toml, removes manifest
run_login --restore >/dev/null
grep -qx "gdm.service" "$STATE_FILE" || { echo "FAIL 3: gdm not restored"; exit 1; }
! grep -qx "greetd.service" "$STATE_FILE" || { echo "FAIL 3: greetd still enabled"; exit 1; }
[[ "$(cat "$TMP_ROOT/etc/greetd/config.toml")" == "ORIG_GREETD_TOML" ]] || { echo "FAIL 3: config.toml not restored"; exit 1; }
[[ ! -f "$TMP_ROOT/etc/greetd/niri-greeter.kdl" ]] || { echo "FAIL 3: niri-greeter.kdl not removed"; exit 1; }
[[ ! -d "$TMP_ROOT/restore" ]] || { echo "FAIL 3: restore dir not cleaned"; exit 1; }
echo "PASS 3: --restore restored GDM, original config.toml, and cleaned up"

# 4. Restore without manifest -> must refuse safely (not blindly enable sddm)
set +e
OUT4="$(run_login --restore 2>&1)"
RC4=$?
set -e
[[ "$RC4" -ne 0 ]] || { echo "FAIL 4: expected non-zero exit without manifest"; exit 1; }
! grep -qx "sddm.service" "$STATE_FILE" || { echo "FAIL 4: blindly enabled sddm"; exit 1; }
grep -q -- "--restore-dm" <<< "$OUT4" || { echo "FAIL 4: missing --restore-dm hint"; exit 1; }
echo "PASS 4: --restore without manifest refused safely without touching sddm"
