#!/usr/bin/env bash
# ==============================================================================
# Niri ASCII Desktop — One-Command GitHub Bootstrap Installer
#
# Usage:
#   bash <(curl -fsSL https://raw.githubusercontent.com/NightCutterFly/niri-ascii/main/bootstrap.sh)
#
# Optional env vars:
#   NIRI_ASCII_DIR   Target clone directory (default: $HOME/niri-ascii-dotfiles)
#   NIRI_ASCII_REF   Branch or release tag to checkout (default: main)
# ==============================================================================
set -euo pipefail

REPO_URL="https://github.com/NightCutterFly/niri-ascii.git"
TARGET_DIR="${NIRI_ASCII_DIR:-$HOME/niri-ascii-dotfiles}"
TARGET_REF="${NIRI_ASCII_REF:-}"

if ! command -v git >/dev/null 2>&1; then
  if command -v pacman >/dev/null 2>&1; then
    echo "==> Installing git via pacman..."
    sudo pacman -S --needed --noconfirm git
  else
    echo "ERROR: git is required. Install git and re-run this script." >&2
    exit 1
  fi
fi

if [[ -d "$TARGET_DIR/.git" ]]; then
  if [[ -n "$(git -C "$TARGET_DIR" status --porcelain 2>/dev/null || true)" ]]; then
    echo "Note: local uncommitted changes detected in $TARGET_DIR — using existing files as-is."
  else
    echo "==> Updating existing repository in $TARGET_DIR..."
    git -C "$TARGET_DIR" fetch --tags || true
    if [[ -n "$TARGET_REF" ]]; then
      git -C "$TARGET_DIR" checkout "$TARGET_REF"
    else
      git -C "$TARGET_DIR" pull --ff-only || true
    fi
  fi
elif [[ -e "$TARGET_DIR" ]]; then
  echo "ERROR: $TARGET_DIR already exists and is not a git repository." >&2
  echo "Move it aside or set NIRI_ASCII_DIR=/path/to/new/dir and re-run." >&2
  exit 1
else
  echo "==> Cloning Niri ASCII into $TARGET_DIR..."
  if [[ -n "$TARGET_REF" ]]; then
    git clone --branch "$TARGET_REF" "$REPO_URL" "$TARGET_DIR"
  else
    git clone "$REPO_URL" "$TARGET_DIR"
  fi
fi

cd "$TARGET_DIR"
chmod +x install.sh

if [[ ! -t 0 && -r /dev/tty ]]; then
  exec ./install.sh "$@" < /dev/tty
fi
exec ./install.sh "$@"
