#!/usr/bin/env bash
set -euo pipefail

TMP_HOME="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME"' EXIT

ASCII_DIR="$TMP_HOME/.config/ascii-lock"
STATE_DIR="$TMP_HOME/.local/state/niri-ascii"
MARKER="$STATE_DIR/ascii-lock-build.sha256"
mkdir -p "$ASCII_DIR" "$STATE_DIR"

printf '/* v1 */\n' > "$ASCII_DIR/ascii_lock.c"
printf '/* v1 */\n' > "$ASCII_DIR/ascii_core.c"
printf 'OLD_BIN' > "$ASCII_DIR/ascii-lock"
printf 'OLD_SO' > "$ASCII_DIR/ascii_core.so"
chmod 755 "$ASCII_DIR/ascii-lock" "$ASCII_DIR/ascii_core.so"
printf 'OLD_HASH\n' > "$MARKER"

cat > "$ASCII_DIR/build.sh" <<'SH'
#!/usr/bin/env bash
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "call" >> "$DIR/build_calls.log"
if [[ "${FAIL_BUILD:-0}" == "1" ]]; then
  exit 1
fi
printf 'NEW_BIN' > "$DIR/ascii-lock"
printf 'NEW_SO' > "$DIR/ascii_core.so"
chmod 755 "$DIR/ascii-lock" "$DIR/ascii_core.so"
exit 0
SH
chmod +x "$ASCII_DIR/build.sh"

run_rebuild_block() {
  local fail="$1"
  HOME="$TMP_HOME" XDG_STATE_HOME="$TMP_HOME/.local/state" FAIL_BUILD="$fail" bash -c '
    set -euo pipefail
    ascii_lock_sources_hash() {
      local dir="$1"
      local files=()
      local f
      for f in "$dir"/*.c "$dir"/*.h "$dir"/*.xml "$dir/build.sh" "$dir/gen_atlas_header.py"; do
        [[ -f "$f" ]] && files+=("$f")
      done
      if [[ "${#files[@]}" -eq 0 ]]; then echo ""; return 0; fi
      LC_ALL=C printf "%s\n" "${files[@]}" | LC_ALL=C sort -u | while IFS= read -r p; do
        sha256sum "$p"
      done | sha256sum | awk "{print \$1}"
    }
    ASCII_DIR="$HOME/.config/ascii-lock"
    ASCII_STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/niri-ascii"
    ASCII_MARKER="$ASCII_STATE_DIR/ascii-lock-build.sha256"
    CUR_ASCII_HASH="$(ascii_lock_sources_hash "$ASCII_DIR")"
    BUILT_ASCII_HASH="$(cat "$ASCII_MARKER" 2>/dev/null || true)"
    if [[ -x "$ASCII_DIR/build.sh" ]]; then
      if [[ "$CUR_ASCII_HASH" != "$BUILT_ASCII_HASH" || ! -s "$ASCII_DIR/ascii-lock" || ! -x "$ASCII_DIR/ascii-lock" || ! -s "$ASCII_DIR/ascii_core.so" || ! -x "$ASCII_DIR/ascii_core.so" ]]; then
        if "$ASCII_DIR/build.sh"; then
          if [[ -s "$ASCII_DIR/ascii-lock" && -x "$ASCII_DIR/ascii-lock" && -s "$ASCII_DIR/ascii_core.so" && -x "$ASCII_DIR/ascii_core.so" ]]; then
            mkdir -p "$ASCII_STATE_DIR"
            _tmp_marker="$(mktemp "$ASCII_STATE_DIR/.ascii-lock-build.XXXXXX")"
            printf "%s\n" "$CUR_ASCII_HASH" > "$_tmp_marker"
            mv -f "$_tmp_marker" "$ASCII_MARKER"
          fi
        fi
      fi
    fi
  '
}

# 1. Sources changed, first build fails -> marker stays OLD_HASH, old binaries preserved
printf '/* v2 */\n' > "$ASCII_DIR/ascii_lock.c"
run_rebuild_block 1
[[ "$(cat "$MARKER")" == "OLD_HASH" ]] || { echo "FAIL: marker changed on failed build"; exit 1; }
[[ "$(cat "$ASCII_DIR/ascii-lock")" == "OLD_BIN" ]] || { echo "FAIL: old binary not preserved"; exit 1; }
[[ "$(wc -l < "$ASCII_DIR/build_calls.log")" -eq 1 ]] || { echo "FAIL: expected 1 call"; exit 1; }
echo "PASS 1: failed build kept OLD_HASH and OLD_BIN"

# 2. Second run with same sources -> retries build, succeeds, atomically updates marker
run_rebuild_block 0
[[ "$(cat "$MARKER")" != "OLD_HASH" ]] || { echo "FAIL: marker not updated on success"; exit 1; }
[[ "$(cat "$ASCII_DIR/ascii-lock")" == "NEW_BIN" ]] || { echo "FAIL: new binary not installed"; exit 1; }
[[ "$(wc -l < "$ASCII_DIR/build_calls.log")" -eq 2 ]] || { echo "FAIL: expected retry (2 calls)"; exit 1; }
echo "PASS 2: second run retried build, installed NEW_BIN, updated marker"

# 3. Third run with same sources -> skips rebuild
run_rebuild_block 0
[[ "$(wc -l < "$ASCII_DIR/build_calls.log")" -eq 2 ]] || { echo "FAIL: expected skip (still 2 calls)"; exit 1; }
echo "PASS 3: third run skipped rebuild (marker matches)"
