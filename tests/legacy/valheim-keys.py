#!/usr/bin/python3
"""Light only Valheim's keys on the G915 X LS TKL (via Solaar's library).

Usage: valheim-keys.py on    -> Valheim keys lit, everything else off
       valheim-keys.py off   -> restore normal lighting (all keys "No change")
"""
import sys

sys.path.insert(0, "/usr/share/solaar/lib")

from logitech_receiver import special_keys  # noqa: E402

DEVICE = "G915 X LS TKL"
COLOR = 0x0000FF  # blue
GREEN = 0x00FF00  # green
OFF = 0x000000

# From ~/.config/unity3d/IronGate/Valheim/prefs plus hotbar, Esc, Enter (chat)
VALHEIM_KEYS = [
    "W", "A", "S", "D", "SPACE", "LEFT SHIFT", "LEFT CTRL",
    "E", "Q", "R", "F", "G", "T", "V", "C", "X", "M", "TAB",
    ",", ".", "ESC", "ENTER", "F5",
    "1", "2", "3", "4", "5", "6", "7", "8",
]

# Keys lit in their own colour (B = Quick Potion Slot mod)
EXTRA_KEYS = {
    "B": GREEN,
}


def find_setting():
    from solaar import cli
    from solaar import configuration

    for dev in cli._find_device(list(cli._receivers_and_devices()), DEVICE.lower()):
        if not dev.ping():
            continue
        configuration.attach_to(dev)
        for s in dev.settings:
            if s.name == "per-key-lighting":
                return dev, s
    sys.exit(f"{DEVICE}: not online or per-key-lighting not found")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "on"
    dev, setting = find_setting()
    control = next((s for s in dev.settings if s.name == "rgb_control"), None)
    no_change = special_keys.COLORSPLUS["No change"]
    current = setting.read() or {}
    keys = list(current.keys()) or [int(k) for k in special_keys.KEYCODES]
    if mode == "on":
        if control is not None:
            control.write(True)  # software (Solaar) takes over the LEDs
        colors = {int(special_keys.KEYCODES[k]): COLOR for k in VALHEIM_KEYS}
        for name, col in EXTRA_KEYS.items():
            colors[int(special_keys.KEYCODES[name])] = col
        new = {k: colors.get(int(k), OFF) for k in keys}
        setting.write(new)
    else:
        # Clear our per-key paint, then hand the LEDs back to the
        # keyboard's own onboard lighting (its normal look).
        setting.write({k: no_change for k in keys})
        if control is not None:
            control.write(False)
    print(f"{DEVICE}: Valheim lighting {mode}")


if __name__ == "__main__":
    main()
