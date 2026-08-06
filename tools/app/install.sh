#!/usr/bin/env bash
# =============================================================================
# Install the JIHAD desktop icons (start / stop) into your applications menu.
#
#   tools/app/install.sh            # install "JIHAD" + "Stop JIHAD" launchers
#   tools/app/install.sh --desktop  # also drop a "JIHAD" icon on your Desktop
#   tools/app/install.sh --uninstall
#
# After install, search "JIHAD" in your app launcher. The icons call the
# absolute path of jihad.sh, so they work from anywhere.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JIHAD_SH="$SCRIPT_DIR/jihad.sh"
ICON="$SCRIPT_DIR/jihad-icon.svg"
APPS_DIR="$HOME/.local/share/applications"
START_FILE="$APPS_DIR/jihad-start.desktop"
STOP_FILE="$APPS_DIR/jihad-stop.desktop"

if [ "${1:-}" = "--uninstall" ]; then
  rm -f "$START_FILE" "$STOP_FILE" "$HOME/Desktop/jihad-start.desktop"
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" 2>/dev/null || true
  echo "[install] removed JIHAD launchers."
  exit 0
fi

chmod +x "$JIHAD_SH"
mkdir -p "$APPS_DIR"

cat > "$START_FILE" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=JIHAD
GenericName=Mission Control
Comment=Start the JIHAD backend + frontend and open the app
Exec=$JIHAD_SH start
Icon=$ICON
Terminal=false
Categories=Development;
Keywords=jihad;rocket;simulation;mission;
StartupNotify=true
EOF

cat > "$STOP_FILE" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=Stop JIHAD
GenericName=Mission Control
Comment=Stop the JIHAD backend + frontend and free the ports
Exec=$JIHAD_SH stop
Icon=$ICON
Terminal=false
Categories=Development;
Keywords=jihad;stop;shutdown;
StartupNotify=false
EOF

chmod +x "$START_FILE" "$STOP_FILE"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" 2>/dev/null || true

echo "[install] installed launchers:"
echo "  • JIHAD        → $JIHAD_SH start"
echo "  • Stop JIHAD   → $JIHAD_SH stop"
echo "[install] search \"JIHAD\" in your application menu."

# Optional: a double-clickable icon on the Desktop.
if [ "${1:-}" = "--desktop" ] && [ -d "$HOME/Desktop" ]; then
  cp -f "$START_FILE" "$HOME/Desktop/jihad-start.desktop"
  chmod +x "$HOME/Desktop/jihad-start.desktop"
  # GNOME/Nautilus: mark trusted so it launches on double-click without a prompt.
  command -v gio >/dev/null 2>&1 && gio set "$HOME/Desktop/jihad-start.desktop" metadata::trusted true 2>/dev/null || true
  echo "  • Desktop icon → $HOME/Desktop/jihad-start.desktop"
fi
