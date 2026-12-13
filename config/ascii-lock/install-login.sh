#!/usr/bin/env bash
# Experimental ASCII Greetd login installer — disabled in Alpha (0.1.0-alpha.1).
# Active-session ASCII Lock (lock.sh / Mod+Alt+L) continues to work normally.
set -euo pipefail

if [[ "${1:-}" == "--restore" || "${1:-}" == "--restore-sddm" ]]; then
  echo "ERROR: Automatic Display Manager restore is disabled in Alpha." >&2
  echo "Reason: blindly enabling sddm.service can break GDM, LightDM, Ly, TTY-only, or existing Greetd setups." >&2
  echo "No system services, backups, or existing Greetd files were modified." >&2
  exit 1
fi

echo "ERROR: Greetd integration is experimental and unavailable in Alpha." >&2
echo "Active-session ASCII Lock continues to work normally (lock.sh / Mod+Alt+L)." >&2
echo "No system services, PAM settings, or existing Greetd files were modified." >&2
exit 1
