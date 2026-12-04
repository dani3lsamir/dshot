#!/usr/bin/env bash
# dshot installer for Linux. Installs for the current user only (no files outside $HOME except
# distro packages). Tested targets: Arch/CachyOS (pacman) and Linux Mint/Ubuntu/Debian (apt).
# dshot uses GTK 3 through the distribution's Python, so nothing is downloaded with pip.
#
#   ./install.sh                 interactive
#   ./install.sh --yes           accept defaults (start at login, bind Print Screen)
#   ./install.sh --no-deps       skip installing distro packages
#   ./install.sh --on-demand     capture and exit, without a background tray process
set -euo pipefail

ASSUME_YES=0
INSTALL_DEPS=1
ON_DEMAND=0
for arg in "$@"; do
  case "$arg" in
    -y|--yes) ASSUME_YES=1 ;;
    --no-deps) INSTALL_DEPS=0 ;;
    --on-demand) ON_DEMAND=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
PREFIX="$DATA/dshot"
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/dshot"
APPS="$DATA/applications"
ICON_DIR="$DATA/icons/hicolor/256x256/apps"
CAPTURE_ARGS=--capture
LAUNCH_ARGS=
if [ "$ON_DEMAND" = 1 ]; then
  CAPTURE_ARGS=--once
  LAUNCH_ARGS=" --once"
fi

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
ask() {  # ask "question" default(y/n)
  local answer default="$2"
  if [ "$ASSUME_YES" = 1 ] || [ ! -t 0 ]; then [ "$default" = y ]; return; fi
  read -r -p "$1 [$( [ "$default" = y ] && echo Y/n || echo y/N )] " answer
  answer="${answer:-$default}"
  [[ "$answer" =~ ^[Yy] ]]
}

install_packages() {
  # The tray icon uses XApp on Cinnamon/MATE/Xfce and AppIndicator elsewhere (KDE Plasma, GNOME).
  local xapp_desktop=0
  local clipboard=()
  if [ -n "${WAYLAND_DISPLAY:-}" ] || [ "${XDG_SESSION_TYPE:-}" = wayland ]; then
    clipboard=(wl-clipboard)
  fi
  case "${XDG_CURRENT_DESKTOP:-}" in *Cinnamon*|*CINNAMON*|*MATE*|*XFCE*) xapp_desktop=1 ;; esac
  if command -v pacman >/dev/null; then
    say "Installing packages with pacman (Arch / CachyOS)"
    local tray=()
    if [ "$ON_DEMAND" = 0 ]; then
      tray=(libayatana-appindicator)
      [ "$xapp_desktop" = 1 ] && tray=(xapp)
    fi
    sudo pacman -S --needed --noconfirm python python-gobject python-cairo gtk3 librsvg "${tray[@]}" "${clipboard[@]}" \
      tesseract tesseract-data-eng tesseract-data-spa
  elif command -v apt-get >/dev/null; then
    say "Installing packages with apt (Linux Mint / Ubuntu / Debian)"
    local tray=()
    if [ "$ON_DEMAND" = 0 ]; then
      tray=(gir1.2-ayatanaappindicator3-0.1)
      [ "$xapp_desktop" = 1 ] && tray=(gir1.2-xapp-1.0)
    fi
    sudo apt-get update -qq
    # On Linux Mint all of these except Tesseract's language data come preinstalled.
    sudo apt-get install -y python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 librsvg2-common "${tray[@]}" "${clipboard[@]}" \
      tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa
  elif command -v dnf >/dev/null; then
    say "Installing packages with dnf (Fedora)"
    local tray=()
    [ "$ON_DEMAND" = 1 ] || tray=(libayatana-appindicator-gtk3)
    sudo dnf install -y python3-gobject python3-cairo gtk3 librsvg2 "${tray[@]}" "${clipboard[@]}" \
      tesseract tesseract-langpack-eng tesseract-langpack-spa
  else
    echo "Unknown distribution: install Python 3 with PyGObject (GTK 3), pycairo and Tesseract (eng, spa) yourself." >&2
  fi
}

python_ok() {
  "$1" -c 'import gi, gi._gi_cairo, cairo
for name, version in (("Gtk", "3.0"), ("Gdk", "3.0"), ("PangoCairo", "1.0"), ("GdkPixbuf", "2.0")):
    gi.require_version(name, version)' 2>/dev/null
}

[ "$INSTALL_DEPS" = 1 ] && install_packages

say "Checking Python"
# The distribution's own Python has the GTK bindings; a pyenv/conda python3 first in PATH, or a
# second Python version installed next to the system one, would not. Use the first that works.
PY=""
for candidate in /usr/bin/python3 "$(command -v python3 || true)" /usr/bin/python3.[0-9]*; do
  case "$candidate" in ""|*-config) continue ;; esac
  if [ -x "$candidate" ] && python_ok "$candidate"; then PY="$candidate"; break; fi
done
if [ -z "$PY" ]; then
  echo "Python's GTK 3 bindings are missing. Install PyGObject (GTK 3), pycairo, then run this again." >&2
  exit 1
fi
echo "Using $PY with GTK 3 (no extra download)."

# Versions before 0.10 used Qt in a private Python environment; GTK needs none of it.
if [ -d "$PREFIX/venv" ] && ask "Remove the Qt environment left by the previous dshot ($(du -sh "$PREFIX/venv" 2>/dev/null | cut -f1), no longer used)?" y; then
  "$LAUNCHER" --quit >/dev/null 2>&1 || true
  rm -rf "$PREFIX/venv"
  echo "Removed $PREFIX/venv."
fi

say "Installing dshot to $PREFIX"
"$LAUNCHER" --quit >/dev/null 2>&1 || true  # Stop a running copy before replacing it.
mkdir -p "$PREFIX" "$BIN_DIR" "$APPS" "$ICON_DIR"
rm -rf "$PREFIX/app"
mkdir -p "$PREFIX/app"
cp -r "$SRC/dshot" "$PREFIX/app/"
find "$PREFIX/app" -name '__pycache__' -prune -exec rm -rf {} +
cp "$SRC/uninstall.sh" "$PREFIX/uninstall.sh"
chmod +x "$PREFIX/uninstall.sh"

cat > "$LAUNCHER" <<EOF
#!/bin/sh
# dshot launcher (generated by install.sh)
export DSHOT_LAUNCHER="$LAUNCHER"
if [ -x "$PREFIX/bin/wl-copy" ]; then
  export PATH="$PREFIX/bin:\$PATH"
fi
if [ -d "$PREFIX/tessdata" ]; then
  export TESSDATA_PREFIX="$PREFIX/tessdata"
fi
export PYTHONPATH="$PREFIX/app\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$PY" -m dshot "\$@"
EOF
chmod +x "$LAUNCHER"

cp "$SRC/dshot/assets/dshot.png" "$ICON_DIR/dshot.png"
cat > "$APPS/dshot.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=dshot
GenericName=Screenshot tool
Comment=Screenshot, annotation and OCR
Exec="$LAUNCHER"$LAUNCH_ARGS
Icon=dshot
Terminal=false
StartupNotify=false
Categories=Utility;Graphics;
Keywords=screenshot;capture;ocr;
Actions=Capture;

[Desktop Action Capture]
Name=Capture
X-KDE-Shortcuts=Ctrl+Alt+S
Exec="$LAUNCHER" $CAPTURE_ARGS
EOF
if command -v update-desktop-database >/dev/null; then update-desktop-database -q "$APPS" 2>/dev/null || true; fi
if command -v gtk-update-icon-cache >/dev/null; then gtk-update-icon-cache -q -t "$DATA/icons/hicolor" 2>/dev/null || true; fi

if [ "$ON_DEMAND" = 0 ] && ask "Start dshot automatically at login?" y; then
  mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
  cat > "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/dshot.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=dshot
Comment=Screenshot, annotation and OCR
Exec="$LAUNCHER"
Icon=dshot
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
fi

# ----- Shortcuts: Ctrl+Alt+S always (as on Windows), Print Screen if accepted -----
# $1 = 1 to also take Print Screen from the desktop's screenshot tool.
bind_cinnamon() {
  local with_print="$1"
  local schema=org.cinnamon.desktop.keybindings
  local path=/org/cinnamon/desktop/keybindings/custom-keybindings/dshot/
  gsettings list-schemas 2>/dev/null | grep -qx "$schema" || return 1
  local keys="['<Primary><Alt>s']"
  if [ "$with_print" = 1 ]; then
    keys="['Print', '<Primary><Alt>s']"
    # Remember Cinnamon's own screenshot key once, so a reinstall never overwrites the original.
    [ -f "$PREFIX/cinnamon-screenshot-binding.bak" ] ||
      gsettings get $schema.media-keys screenshot > "$PREFIX/cinnamon-screenshot-binding.bak" || return 1
  fi
  gsettings set "$schema.custom-keybinding:$path" name 'dshot' || return 1
  gsettings set "$schema.custom-keybinding:$path" command "$LAUNCHER $CAPTURE_ARGS" || return 1
  gsettings set "$schema.custom-keybinding:$path" binding "$keys" || return 1
  local list
  list="$(gsettings get $schema custom-list)" || return 1
  list="$("$PY" -c 'import ast,sys; v=sys.argv[1].replace("@as ",""); l=ast.literal_eval(v); l+=[] if "dshot" in l else ["dshot"]; print(l)' "$list")" || return 1
  gsettings set $schema custom-list "$list" || return 1
  if [ "$with_print" = 1 ]; then
    gsettings set $schema.media-keys screenshot "@as []" || return 1  # Free Print (uninstall.sh restores it).
    echo "Print Screen and Ctrl+Alt+S now open dshot."
  else
    echo "Ctrl+Alt+S now opens dshot."
  fi
}

bind_kde() {
  local with_print="$1" kw kr
  kw="$(command -v kwriteconfig6 || command -v kwriteconfig5 || true)"
  kr="$(command -v kreadconfig6 || command -v kreadconfig5 || true)"
  [ -n "$kw" ] && [ -n "$kr" ] || return 1
  if [ "$with_print" = 1 ]; then
    # Remember Spectacle's key once (empty means "default"), so uninstall.sh can put it back.
    [ -f "$PREFIX/kde-spectacle-binding.bak" ] ||
      "$kr" --file kglobalshortcutsrc --group services --group org.kde.spectacle.desktop --key _launch \
        > "$PREFIX/kde-spectacle-binding.bak" || return 1
    # Several keys for one action are separated by a tab in kglobalshortcutsrc.
    "$kw" --file kglobalshortcutsrc --group services --group dshot.desktop --key Capture "$(printf 'Print\tCtrl+Alt+S')" || return 1
    "$kw" --file kglobalshortcutsrc --group services --group org.kde.spectacle.desktop --key _launch "none" || return 1
    echo "Print Screen and Ctrl+Alt+S are set to dshot; they take effect after you log out and back in."
  else
    "$kw" --file kglobalshortcutsrc --group services --group dshot.desktop --key Capture "Ctrl+Alt+S" || return 1
    echo "Ctrl+Alt+S is set to dshot; it takes effect after you log out and back in."
  fi
}

print_manual_binding() {
  cat <<EOF
To capture with a key, add a custom shortcut in your desktop's keyboard settings:
  command:  $LAUNCHER $CAPTURE_ARGS
  keys:     Ctrl+Alt+S and/or Print   (remove Print from the built-in screenshot tool first)
EOF
}

DESKTOP="${XDG_CURRENT_DESKTOP:-}"
WITH_PRINT=0
ask "Use the Print Screen key for dshot (replaces the desktop's screenshot key)? Ctrl+Alt+S is set either way." y && WITH_PRINT=1
case "$DESKTOP" in
  *Cinnamon*|*CINNAMON*) bind_cinnamon "$WITH_PRINT" || print_manual_binding ;;
  *KDE*) bind_kde "$WITH_PRINT" || print_manual_binding ;;
  *) print_manual_binding ;;
esac

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "Note: $BIN_DIR is not in your PATH; use the app menu or the full path $LAUNCHER." ;;
esac

if [ "$ON_DEMAND" = 1 ]; then
  rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/dshot.desktop"
  echo "Done. Open dshot from the app menu or use its capture shortcut."
else
  say "Starting dshot"
  nohup "$LAUNCHER" >/dev/null 2>&1 &
  echo "Done. Left-click the dshot tray icon or press Ctrl+Alt+S (or Print Screen) to capture."
fi
echo "To uninstall: $PREFIX/uninstall.sh"
