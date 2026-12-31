#!/usr/bin/env bash
set -euo pipefail

TMP_HOME="$(mktemp -d)"
MOCK_BIN="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME" "$MOCK_BIN"' EXIT

mkdir -p "$TMP_HOME/.config/niri" "$TMP_HOME/.config/theme-hub"
echo "ORIGINAL_CONFIG" > "$TMP_HOME/.config/niri/config.kdl"
echo "ORIGINAL_THEME" > "$TMP_HOME/.config/niri/theme.kdl"

cat > "$MOCK_BIN/python3" <<'SH'
#!/usr/bin/env bash
echo "OVERWRITTEN_BY_APPLY" > "$HOME/.config/niri/theme.kdl"
exit 0
SH
chmod +x "$MOCK_BIN/python3"

cat > "$MOCK_BIN/niri" <<'SH'
#!/usr/bin/env bash
echo "simulated validation error" >&2
exit 1
SH
chmod +x "$MOCK_BIN/niri"

BAK_DIR="$TMP_HOME/.cache/niri-ascii-update-bak/test-run"
mkdir -p "$BAK_DIR"
cp -a "$TMP_HOME/.config/niri/config.kdl" "$BAK_DIR/config.kdl"

PATH="$MOCK_BIN:$PATH" HOME="$TMP_HOME" BAK_DIR="$BAK_DIR" bash -c '
  set -euo pipefail
  if [[ -f "$HOME/.config/niri/theme.kdl" && ! -f "$BAK_DIR/theme.kdl" ]]; then
    cp -a "$HOME/.config/niri/theme.kdl" "$BAK_DIR/theme.kdl"
  fi
  python3 "$HOME/.config/theme-hub/apply.py" || true
  if command -v niri >/dev/null 2>&1; then
    val_out="$(niri validate 2>&1 || true)"
    if ! niri validate >/dev/null 2>&1; then
      if grep -qiE "blur|background-effect" <<< "$val_out"; then
        :
      fi
      if ! niri validate >/dev/null 2>&1; then
        [[ -f "$BAK_DIR/config.kdl" ]] && cp -a "$BAK_DIR/config.kdl" "$HOME/.config/niri/config.kdl"
        [[ -f "$BAK_DIR/theme.kdl" ]] && cp -a "$BAK_DIR/theme.kdl" "$HOME/.config/niri/theme.kdl"
      fi
    fi
  fi
'

[[ "$(cat "$BAK_DIR/theme.kdl")" == "ORIGINAL_THEME" ]] || { echo "FAIL: backup does not contain ORIGINAL_THEME"; exit 1; }
[[ "$(cat "$TMP_HOME/.config/niri/theme.kdl")" == "ORIGINAL_THEME" ]] || { echo "FAIL: theme.kdl was not restored"; exit 1; }
echo "PASS: ORIGINAL_THEME backed up before apply.py and restored after failed niri validate"

# Verify update.sh syncs icon-templates and icon-templates-ascii SVG files
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOME_UPD="$TMP_HOME/upd_home"
mkdir -p "$HOME_UPD"
HOME="$HOME_UPD" WAYLAND_DISPLAY="" NIRI_INSTALL_SKIP_PRIV_HELPER=1 PATH="$MOCK_BIN:$PATH" \
  bash "$REPO_ROOT/update.sh" --no-pull >/dev/null 2>&1
[[ -f "$HOME_UPD/.config/theme-hub/icon-templates/search.svg" ]] || { echo "FAIL: icon-templates/search.svg not synced by update.sh"; exit 1; }
[[ -f "$HOME_UPD/.config/theme-hub/icon-templates-ascii/search.svg" ]] || { echo "FAIL: icon-templates-ascii/search.svg not synced by update.sh"; exit 1; }
echo "PASS: update.sh synced icon-templates and icon-templates-ascii SVGs"
