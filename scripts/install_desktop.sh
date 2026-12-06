#!/usr/bin/env bash
# Install the Sentinel launcher (starts with voice mode on) for KDE/freedesktop.
# Writes ~/.local/share/applications/sentinel.desktop and copies it to ~/Desktop.
# Removes the old separate "Sentinel Voice" launcher if it exists.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UV="$(command -v uv || true)"
if [ -z "$UV" ]; then
  echo "error: uv not found in PATH" >&2
  exit 1
fi
ICON="$PROJECT/gui/assets/sentinel.svg"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
# No --model by default: the app opens on its model picker. Set SENTINEL_GUI_MODEL=<name> to skip the picker.
MODEL_ARG=""
if [ -n "${SENTINEL_GUI_MODEL:-}" ]; then
  MODEL_ARG=" --model $SENTINEL_GUI_MODEL"
fi
mkdir -p "$APPS"

write_entry() {  # name file comment extra-args
  local name="$1" file="$2" comment="$3" extra="$4"
  cat > "$file" <<DESKTOP
[Desktop Entry]
Type=Application
Version=1.0
Name=$name
Comment=$comment
Exec=$UV run --project "$PROJECT" python -m gui.app$MODEL_ARG$extra
Path=$PROJECT
Icon=$ICON
Terminal=false
Categories=Utility;Security;
StartupWMClass=sentinel
StartupNotify=true
DESKTOP
  chmod +x "$file"
}

write_entry "Sentinel" "$APPS/sentinel.desktop" "Local voice and text security assistant" " --voice"
rm -f "$APPS/sentinel-voice.desktop" "$DESK/sentinel-voice.desktop"  # old second launcher

for f in sentinel.desktop; do
  if [ -d "$DESK" ]; then
    cp "$APPS/$f" "$DESK/$f"
    chmod +x "$DESK/$f"
    if command -v gio >/dev/null 2>&1; then
      gio set "$DESK/$f" metadata::trusted true 2>/dev/null || true
    fi
  fi
  if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$APPS/$f" && echo "valid: $APPS/$f"
  fi
done
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" 2>/dev/null || true
echo "Installed to $APPS and $DESK"
