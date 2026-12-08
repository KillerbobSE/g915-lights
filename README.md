# g915-lights

A small Linux driver/daemon + tray app for the **Logitech G915 X LS TKL** keyboard lighting,
written to replace Solaar for this keyboard. The daemon is pure Python 3.11+ standard library
and talks HID++ 2.0 straight to `/dev/hidraw*`; the tray uses GTK 3 + Ayatana AppIndicator.
Per-app profiles use COSMIC's Wayland protocols (other desktops: process-based profiles still work).

## Install
```sh
git clone https://github.com/KillerbobSE/g915-lights && cd g915-lights && ./install.sh
```
`install.sh` adds a udev rule (sudo), a config, the `g915-lights` user service, the tray
autostart and a *Keyboard Lighting* launcher. Quit Solaar first, or the two will fight over the
lights. Tray dependencies (Debian/Ubuntu/Pop!_OS): `python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1`.

## Why the lights kept going back to pulsing + red WASD
That is the keyboard firmware's built-in effect. It runs whenever no host software
holds *SW control* (HID++ feature 0x8071, SetSWControl). Solaar had `rgb_control: false`
(firmware in charge), and the old Valheim service handed control back to the firmware
every time the game exited. g915-lights holds SW control, **checks every 2 s** that
it still does, and repaints when the firmware took over (sleep, power switch, cable
swap, receiver reconnect). Log line: `firmware had taken the lights back ...; reclaiming`.

## Use
- **Tray icon** (keyboard glyph in the current profile's colour; autostarts at login via
  `~/.config/autostart/g915-tray.desktop`): status, *Settings…*, lighting on/off, restart service.
  Settings window (also in the app launcher as *Keyboard Lighting*, `bin/g915-tray --settings`):
  click/drag keys on a drawn ISO Swedish keyboard to paint them, per profile; profile match rules
  with an "Open apps" picker; Valheim live-state colours; power timers; mouse DPI.
  *Save & apply* writes the config and SIGHUPs the daemon (applies instantly). The tray never
  talks to the keyboard itself.
- Settings file: `~/.config/g915-lights/config.toml` (picked up within ~2 s, no restart; the
  window keeps the previous version as `config.toml.bak`).
  Template with comments: `config.example.toml`.
- `bin/g915ctl status` · `focus` (shows app ids for `when_focused`) · `keys` · `check` · `release`
- Service: `systemctl --user status g915-lights` · log: `journalctl --user -u g915-lights -f`

## What it does
| | |
|---|---|
| Default | static `#99c1f1`, logo green (`config.example.toml`) |
| Valheim | while `valheim.x86_64` runs: same keys/colours as the old `valheim-keys.service`, plus live potion/Rested/Forsaken colours from `~/.cache/valheim-keylights.txt` (QuickPotionSlot mod). Back to default on exit. |
| Per app | `when_focused` profiles follow the focused window (COSMIC Wayland protocols); `"=id"` for an exact app id |
| Steam | Steam client window focused: all keys green (`=steam`, so games aren't affected) |
| Power | on battery: dim 50 % after 60 s, off after 300 s; on cable: never |
| Mouse | keeps the MX Vertical at 1600 DPI (re-applied when it wakes/reconnects) |
| Paths | USB cable (preferred) or LIGHTSPEED receiver, switches automatically |

## Files
- `g915/hidpp.py` HID++ transport · `daemon.py` main loop · `focus.py` Wayland focus
  tracker · `keys.py` key names · `mouse.py` DPI · `ctl.py` CLI ·
  `tray.py` tray + settings window · `configio.py` config writer
- `g915-lights.service.in`, `*.desktop.in` → templates `install.sh` fills in with the checkout path
- `70-g915-lights.rules` → `/etc/udev/rules.d/` (user access to Logitech hidraw; replaced Solaar's rule)
- `tests/test_config_roundtrip.py`: saving from the window never changes the lighting.
- `tests/test_valheim_equivalence.py` proves the Valheim profile lights exactly what the
  old scripts did (old scripts kept in `tests/legacy/`).

## Undo (the author's own migration from Solaar)
Remove `~/.config/autostart/g915-tray.desktop` and `~/.local/share/applications/g915-lights.desktop` for the tray. Then
`systemctl --user disable --now g915-lights && bin/g915ctl release`, then
`sudo apt install solaar`, restore your old `~/.config/solaar/` (the author's copy lives in an
untracked `backup/` folder, not in the repo), copy
`tests/legacy/valheim-keys*` back to `~/.local/bin` (the daemon copy has a patched import line)
and `systemctl --user enable --now valheim-keys`.

## License
MIT, see `LICENSE`. Not affiliated with Logitech.
