#!/bin/sh
# Install g915-lights for the current user from this checkout.
# Needs sudo once, for the udev rule that lets your user open Logitech hidraw devices.
set -e
DIR=$(cd "$(dirname "$0")" && pwd)

# udev: user access to Logitech HID++ devices (skip if Solaar's rule already does it)
sudo install -m 644 "$DIR/70-g915-lights.rules" /etc/udev/rules.d/70-g915-lights.rules
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=hidraw --action=change

# config (never overwrites an existing one)
mkdir -p "$HOME/.config/g915-lights"
[ -e "$HOME/.config/g915-lights/config.toml" ] || cp "$DIR/config.example.toml" "$HOME/.config/g915-lights/config.toml"

# daemon (user service)
mkdir -p "$HOME/.config/systemd/user"
sed "s|@DIR@|$DIR|g" "$DIR/g915-lights.service.in" > "$HOME/.config/systemd/user/g915-lights.service"
systemctl --user daemon-reload
systemctl --user enable --now g915-lights.service

# tray icon (autostart) + "Keyboard Lighting" launcher
mkdir -p "$HOME/.config/autostart" "$HOME/.local/share/applications"
sed "s|@DIR@|$DIR|g" "$DIR/g915-tray.autostart.desktop.in" > "$HOME/.config/autostart/g915-tray.desktop"
sed "s|@DIR@|$DIR|g" "$DIR/g915-lights.desktop.in" > "$HOME/.local/share/applications/g915-lights.desktop"

echo "Installed. Status: $DIR/bin/g915ctl status   Tray: $DIR/bin/g915-tray &"
