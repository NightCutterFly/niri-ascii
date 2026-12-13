#!/usr/bin/env bash
# Isolated mock test for config/ascii-lock/install-login.sh
# Covers: interactive decline, SDDM, GDM, reinstall, TTY/no-DM, existing greetd,
# mid-install failure automatic rollback, and --restore without manifest.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

MOCK_BIN="$TMP_ROOT/mock-bin"
STATE_FILE="$TMP_ROOT/enabled-dms.txt"
FAIL_ENABLE_FILE="$TMP_ROOT/fail-enable.flag"
mkdir -p "$MOCK_BIN" "$TMP_ROOT/etc/greetd" "$TMP_ROOT/etc/polkit-1/rules.d" "$TMP_ROOT/usr/local/bin" "$TMP_ROOT/home/.config/ascii-lock"

printf 'MOCK_LOCK_BIN' > "$TMP_ROOT/home/.config/ascii-lock/ascii-lock"
chmod 755 "$TMP_ROOT/home/.config/ascii-lock/ascii-lock"

# Mock systemctl, greetd, usermod, gpasswd
cat > "$MOCK_BIN/systemctl" <<SH
#!/usr/bin/env bash
STATE="$STATE_FILE"
FAIL_FLAG="$FAIL_ENABLE_FILE"
case "\${1:-}" in
  is-enabled)
    grep -qx "\$2" "\$STATE" 2>/dev/null
    ;;
  enable)
    if [[ -f "\$FAIL_FLAG" && "\$2" == "greetd.service" ]]; then
      echo "simulated systemctl enable greetd.service failure" >&2
      exit 1
    fi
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

# 1. Interactive decline (n) -> exits 0, no manifest, SDDM and files untouched
printf 'sddm.service\n' > "$STATE_FILE"
printf 'ORIG_SDDM_TOML\n' > "$TMP_ROOT/etc/greetd/config.toml"
printf 'n\n' | run_login >/dev/null
[[ ! -f "$TMP_ROOT/restore/manifest.env" ]] || { echo "FAIL 1: manifest created despite decline"; exit 1; }
grep -qx "sddm.service" "$STATE_FILE" || { echo "FAIL 1: sddm touched on decline"; exit 1; }
[[ "$(cat "$TMP_ROOT/etc/greetd/config.toml")" == "ORIG_SDDM_TOML" ]] || { echo "FAIL 1: config.toml modified on decline"; exit 1; }
echo "PASS 1: interactive decline aborted without modifying DM or files"

# 2. Install over SDDM (--yes) & restore -> SDDM disabled -> greetd enabled -> SDDM restored
run_login --yes >/dev/null
grep -qx "greetd.service" "$STATE_FILE" || { echo "FAIL 2: greetd not enabled"; exit 1; }
! grep -qx "sddm.service" "$STATE_FILE" || { echo "FAIL 2: sddm not disabled"; exit 1; }
grep -q 'PREV_DM_UNITS="sddm.service"' "$TMP_ROOT/restore/manifest.env" || { echo "FAIL 2: sddm not recorded"; exit 1; }
run_login --restore >/dev/null
grep -qx "sddm.service" "$STATE_FILE" || { echo "FAIL 2: sddm not restored"; exit 1; }
! grep -qx "greetd.service" "$STATE_FILE" || { echo "FAIL 2: greetd still enabled"; exit 1; }
[[ "$(cat "$TMP_ROOT/etc/greetd/config.toml")" == "ORIG_SDDM_TOML" ]] || { echo "FAIL 2: config.toml not restored"; exit 1; }
echo "PASS 2: SDDM install and --restore verified"

# 3. Install over GDM + reinstall over greetd -> original GDM manifest preserved -> restore
printf 'gdm.service\n' > "$STATE_FILE"
printf 'ORIG_GREETD_TOML\n' > "$TMP_ROOT/etc/greetd/config.toml"
run_login --yes >/dev/null
[[ -f "$TMP_ROOT/restore/manifest.env" ]] || { echo "FAIL 3: manifest not created"; exit 1; }
grep -q 'PREV_DM_UNITS="gdm.service"' "$TMP_ROOT/restore/manifest.env" || { echo "FAIL 3: gdm not recorded"; exit 1; }
run_login --yes >/dev/null
grep -q 'PREV_DM_UNITS="gdm.service"' "$TMP_ROOT/restore/manifest.env" || { echo "FAIL 3: reinstall overwrote original manifest"; exit 1; }
run_login --restore >/dev/null
grep -qx "gdm.service" "$STATE_FILE" || { echo "FAIL 3: gdm not restored"; exit 1; }
! grep -qx "greetd.service" "$STATE_FILE" || { echo "FAIL 3: greetd still enabled"; exit 1; }
[[ "$(cat "$TMP_ROOT/etc/greetd/config.toml")" == "ORIG_GREETD_TOML" ]] || { echo "FAIL 3: config.toml not restored"; exit 1; }
[[ ! -f "$TMP_ROOT/etc/greetd/niri-greeter.kdl" ]] || { echo "FAIL 3: niri-greeter.kdl not removed"; exit 1; }
[[ ! -d "$TMP_ROOT/restore" ]] || { echo "FAIL 3: restore dir not cleaned"; exit 1; }
echo "PASS 3: GDM install, reinstall preservation, and --restore verified"

# 4. No Display Manager (TTY) -> PREV_DM_NONE=1 -> restore disables greetd & enables no DM
: > "$STATE_FILE"
rm -f "$TMP_ROOT/etc/greetd/config.toml"
run_login --yes >/dev/null
grep -q 'PREV_DM_NONE=1' "$TMP_ROOT/restore/manifest.env" || { echo "FAIL 4: PREV_DM_NONE not set"; exit 1; }
run_login --restore >/dev/null
[[ ! -s "$STATE_FILE" ]] || { echo "FAIL 4: unexpected DM enabled after TTY restore"; exit 1; }
[[ ! -f "$TMP_ROOT/etc/greetd/config.toml" ]] || { echo "FAIL 4: created config.toml not removed"; exit 1; }
echo "PASS 4: no-DM (TTY) install and --restore verified"

# 5. Existing custom Greetd -> --restore keeps greetd enabled & restores user config.toml
printf 'greetd.service\n' > "$STATE_FILE"
printf 'CUSTOM_USER_GREETD\n' > "$TMP_ROOT/etc/greetd/config.toml"
run_login --yes >/dev/null
run_login --restore >/dev/null
grep -qx "greetd.service" "$STATE_FILE" || { echo "FAIL 5: existing greetd not kept enabled"; exit 1; }
[[ "$(cat "$TMP_ROOT/etc/greetd/config.toml")" == "CUSTOM_USER_GREETD" ]] || { echo "FAIL 5: custom greetd config not restored"; exit 1; }
echo "PASS 5: existing custom Greetd preserved and restored"

# 6. Mid-install failure (systemctl enable greetd fails) -> automatic rollback restores SDDM & files
printf 'sddm.service\n' > "$STATE_FILE"
printf 'PRE_FAIL_TOML\n' > "$TMP_ROOT/etc/greetd/config.toml"
touch "$FAIL_ENABLE_FILE"
set +e
OUT6="$(run_login --yes 2>&1)"
RC6=$?
set -e
rm -f "$FAIL_ENABLE_FILE"
[[ "$RC6" -ne 0 ]] || { echo "FAIL 6: expected non-zero exit on mid-install failure"; exit 1; }
grep -qx "sddm.service" "$STATE_FILE" || { echo "FAIL 6: sddm not rolled back after failure"; exit 1; }
! grep -qx "greetd.service" "$STATE_FILE" || { echo "FAIL 6: greetd enabled despite failure"; exit 1; }
[[ "$(cat "$TMP_ROOT/etc/greetd/config.toml")" == "PRE_FAIL_TOML" ]] || { echo "FAIL 6: config.toml not rolled back"; exit 1; }
[[ ! -d "$TMP_ROOT/restore" ]] || { echo "FAIL 6: temporary manifest left behind after rollback"; exit 1; }
grep -q "автоматический откат" <<< "$OUT6" || { echo "FAIL 6: missing rollback message"; exit 1; }
echo "PASS 6: mid-install failure automatically rolled back SDDM and configs"

# 7. Restore without manifest -> must refuse safely (not blindly enable sddm)
: > "$STATE_FILE"
set +e
OUT7="$(run_login --restore 2>&1)"
RC7=$?
set -e
[[ "$RC7" -ne 0 ]] || { echo "FAIL 7: expected non-zero exit without manifest"; exit 1; }
! grep -qx "sddm.service" "$STATE_FILE" || { echo "FAIL 7: blindly enabled sddm"; exit 1; }
grep -q -- "--restore-dm" <<< "$OUT7" || { echo "FAIL 7: missing --restore-dm hint"; exit 1; }
echo "PASS 7: --restore without manifest refused safely without touching sddm"
