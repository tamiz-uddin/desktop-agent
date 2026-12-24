#!/bin/sh
# Install Desktop Agent for this user only, or remove it with --uninstall.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
data="${XDG_DATA_HOME:-$HOME/.local/share}"
app="$data/desktop-agent"
menu="$data/applications/desktop-agent.desktop"
icon="$data/icons/hicolor/scalable/apps/desktop-agent.svg"
command="$HOME/.local/bin/desktop-agent"
login="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/desktop-agent.desktop"

if [ "${1:-}" = "--uninstall" ]; then
    rm -rf "$app/venv"
    rmdir "$app" 2>/dev/null || true
    rm -f "$menu" "$icon" "$login"
    if [ -L "$command" ]; then rm "$command"; fi
    echo "Removed. Your settings, keys and history are still in"
    echo "  ${XDG_CONFIG_HOME:-$HOME/.config}/desktop-agent"
    echo "  ${XDG_STATE_HOME:-$HOME/.local/state}/desktop-agent"
    exit 0
fi

if ! /usr/bin/python3 -c 'import gi; gi.require_version("Atspi", "2.0")' 2>/dev/null; then
    echo "Install AT-SPI and its Python bindings first. On Arch-based systems:" >&2
    echo "  sudo pacman -S at-spi2-core python-gobject" >&2
    exit 1
fi
if [ -e "$command" ] && [ ! -L "$command" ]; then
    echo "$command already exists and isn't ours, so nothing was installed." >&2
    exit 1
fi

mkdir -p "$app" "$(dirname "$menu")" "$(dirname "$icon")" "$(dirname "$command")"
# System packages are needed for AT-SPI, which pip can't provide.
/usr/bin/python3 -m venv --system-site-packages "$app/venv"
"$app/venv/bin/python" -m pip install --quiet --upgrade --force-reinstall --no-deps "$here"
"$app/venv/bin/python" -m pip install --quiet "$here"
cp "$here/desktop_agent/icon.svg" "$icon"
ln -sf "$app/venv/bin/desktop-agent" "$command"
cat >"$menu" <<EOF
[Desktop Entry]
Type=Application
Name=Desktop Agent
Comment=Do typed and spoken tasks on this computer
Exec="$app/venv/bin/desktop-agent-app"
Icon=desktop-agent
Categories=Utility;
EOF
echo "Installed. Open Desktop Agent from your app menu."
