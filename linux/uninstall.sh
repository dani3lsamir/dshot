#!/usr/bin/env bash
# Removes dshot for the current user and restores the Print Screen key. Distro packages
# (GTK bindings, Tesseract...) are left installed because other apps may use them.
set -uo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
PREFIX="$DATA/dshot"
LAUNCHER="$HOME/.local/bin/dshot"

"$LAUNCHER" --quit >/dev/null 2>&1 || true

schema=org.cinnamon.desktop.keybindings
# The dshot shortcut may exist without a backup (Ctrl+Alt+S only, Print Screen declined).
if command -v gsettings >/dev/null && gsettings get $schema custom-list 2>/dev/null | grep -q "'dshot'"; then
  if [ -f "$PREFIX/cinnamon-screenshot-binding.bak" ]; then
    gsettings set $schema.media-keys screenshot "$(cat "$PREFIX/cinnamon-screenshot-binding.bak")"
    echo "Restored Cinnamon's Print Screen binding."
  fi
  gsettings reset-recursively "$schema.custom-keybinding:/org/cinnamon/desktop/keybindings/custom-keybindings/dshot/" 2>/dev/null
  list="$(gsettings get $schema custom-list)"
  # An empty "as" array must be written as "@as []"; a bare "[]" is rejected by gsettings.
  list="$(python3 -c 'import ast,sys; v=sys.argv[1].replace("@as ",""); r=[x for x in ast.literal_eval(v) if x!="dshot"]; print(r if r else "@as []")' "$list")"
  gsettings set $schema custom-list "$list"
  echo "Removed the dshot keyboard shortcut."
fi

kw="$(command -v kwriteconfig6 || command -v kwriteconfig5 || true)"
[ -n "$kw" ] && "$kw" --file kglobalshortcutsrc --group services --group dshot.desktop --key Capture --delete 2>/dev/null
if [ -f "$PREFIX/kde-spectacle-binding.bak" ]; then
  if [ -n "$kw" ]; then
    previous="$(cat "$PREFIX/kde-spectacle-binding.bak")"
    if [ -n "$previous" ]; then
      "$kw" --file kglobalshortcutsrc --group services --group org.kde.spectacle.desktop --key _launch "$previous"
    else
      "$kw" --file kglobalshortcutsrc --group services --group org.kde.spectacle.desktop --key _launch --delete
    fi
    echo "Restored KDE's Print Screen shortcut (log out and back in to apply)."
  fi
fi

rm -f "$LAUNCHER" "$DATA/applications/dshot.desktop" "$DATA/icons/hicolor/256x256/apps/dshot.png" \
  "$CONFIG/autostart/dshot.desktop"
rm -rf "$PREFIX"
echo "dshot removed."
