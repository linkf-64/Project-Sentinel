#!/usr/bin/env bash
# Remove the Sentinel launchers installed by install_desktop.sh.
set -u
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
for f in sentinel.desktop sentinel-voice.desktop; do
  rm -f "$APPS/$f" "$DESK/$f"
done
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" 2>/dev/null || true
echo "Removed Sentinel launchers."
