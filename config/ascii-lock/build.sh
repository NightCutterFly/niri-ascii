#!/usr/bin/env bash
# Сборка: ascii_core.so (для Python-утилит/превью) и нативный бинарник ascii-lock.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

PROT=/usr/share/wayland-protocols
gen() { # gen <xml> <name>
  local xml="$1" name="$2"
  local hdr="$name-client.h"
  local src="$name-protocol.c"

  if command -v wayland-scanner >/dev/null 2>&1 && [[ -f "$xml" ]]; then
    if wayland-scanner client-header "$xml" "$hdr" && wayland-scanner private-code "$xml" "$src"; then
      return 0
    fi
    if [[ -f "$hdr" && -f "$src" ]]; then
      echo "Warning: wayland-scanner failed for $name; using existing $hdr and $src" >&2
      return 0
    fi
    echo "Error: wayland-scanner failed for $name and prebuilt $hdr/$src are missing" >&2
    return 1
  fi

  if [[ -f "$hdr" && -f "$src" ]]; then
    return 0
  fi

  echo "Error: cannot generate $name protocol (missing wayland-scanner or $xml) and $hdr/$src not found" >&2
  return 1
}
gen wlr-screencopy-unstable-v1.xml   wlr-screencopy
gen wlr-layer-shell-unstable-v1.xml  wlr-layer-shell
gen "$PROT/staging/ext-session-lock/ext-session-lock-v1.xml" ext-session-lock
gen "$PROT/stable/viewporter/viewporter.xml" viewporter

# atlas_data.h уже поставляется в репозитории; перегенерируем только если доступен python-cairo
if [[ ! -f atlas_data.h ]] || python3 -c "import cairo" >/dev/null 2>&1; then
  python3 gen_atlas_header.py || {
    [[ -f atlas_data.h ]] && echo "Note: using prebuilt atlas_data.h" || exit 1
  }
else
  echo "Note: python-cairo not installed, using prebuilt atlas_data.h"
fi

BUILD_TMP="$(mktemp -d "$DIR/.build.XXXXXX")"
cleanup() {
  rm -rf "$BUILD_TMP"
}
trap cleanup EXIT

CC="${CC:-gcc}"
"$CC" -std=gnu17 -O3 -march=native -fopenmp -shared -fPIC \
  ascii_core.c wlr-screencopy-protocol.c \
  -o "$BUILD_TMP/ascii_core.so" -lwayland-client -lm

"$CC" -std=gnu17 -O3 -march=native -fopenmp -Wall -Wno-unused-function \
  ascii_lock.c wlr-screencopy-protocol.c wlr-layer-shell-protocol.c \
  ext-session-lock-protocol.c viewporter-protocol.c \
  -o "$BUILD_TMP/ascii-lock" -lwayland-client -lxkbcommon -lm -lpthread -ldl

chmod 755 "$BUILD_TMP/ascii_core.so" "$BUILD_TMP/ascii-lock"
if [[ ! -s "$BUILD_TMP/ascii_core.so" || ! -x "$BUILD_TMP/ascii_core.so" || ! -s "$BUILD_TMP/ascii-lock" || ! -x "$BUILD_TMP/ascii-lock" ]]; then
  echo "Error: build verification failed; keeping existing binaries." >&2
  exit 1
fi

mv -f "$BUILD_TMP/ascii_core.so" "$DIR/ascii_core.so"
mv -f "$BUILD_TMP/ascii-lock" "$DIR/ascii-lock"
echo "Built $DIR/ascii_core.so and $DIR/ascii-lock"
