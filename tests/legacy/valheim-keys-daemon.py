#!/usr/bin/python3
"""Keyboard lighting for Valheim on the G915 X LS TKL, kept running by systemd.

While valheim.x86_64 runs:
  * Valheim keys are lit as in valheim-keys.py (blue, Z green, rest off).
  * Potion keys follow the Quick Potion Slot mod's state file:
      ready  -> red    (press it)
      active -> green  (effect/cooldown running)
      empty  -> off    (quick slot key with no potion)
    Health potions are the other way round: ready -> green, cooldown -> red.
  * Esc shows the Rested buff: green when rested, red when not.
  * F shows the Forsaken power: green when ready, red on cooldown.
When the game exits, the keyboard's normal lighting is restored.

Only keys that change are sent to the keyboard; the full map is re-sent every
~20 s in case the keyboard slept or reconnected.
"""
import importlib.util
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stub"))

_spec = importlib.util.spec_from_file_location(
    "valheim_keys", os.path.join(os.path.dirname(os.path.abspath(__file__)), "valheim-keys.py"))
vk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vk)

from logitech_receiver import special_keys  # noqa: E402

STATE_FILE = os.path.expanduser("~/.cache/valheim-keylights.txt")
STATE_COLORS = {
    "ready": 0xFF0000,   # red: potion can be drunk
    "active": 0x00FF00,  # green: effect / cooldown running
    "empty": 0x000000,   # off: quick slot has no potion
    "health_ready": 0x00FF00,   # health potion ready: green
    "health_active": 0xFF0000,  # health potion on cooldown: red
    "power_ready": 0x00FF00,     # F green: Forsaken power ready
    "power_cooldown": 0xFF0000,  # F red: Forsaken power on cooldown
    "rested": 0x00FF00,     # Esc green: Rested buff active
    "notrested": 0xFF0000,  # Esc red: not rested
}
POLL = 0.15          # seconds between state-file checks
GAME_CHECK = 2.0     # seconds between "is Valheim running" checks
FULL_REFRESH = 20.0  # seconds between full re-sends


def log(msg):
    print(msg, flush=True)


def game_running():
    return subprocess.run(["pgrep", "-x", "valheim.x86_64"], stdout=subprocess.DEVNULL).returncode == 0


def code(name):
    return int(special_keys.KEYCODES[name])


def base_colors():
    colors = {code(k): vk.COLOR for k in vk.VALHEIM_KEYS}
    for name, col in getattr(vk, "EXTRA_KEYS", {}).items():
        colors[code(name)] = col
    return colors


def read_overrides():
    """Key code -> colour from the mod's state file."""
    out = {}
    try:
        with open(STATE_FILE) as f:
            for line in f:
                key, _, state = line.strip().partition("=")
                key = key.strip().upper()
                if key in special_keys.KEYCODES and state in STATE_COLORS:
                    out[code(key)] = STATE_COLORS[state]
    except OSError:
        pass
    return out


class Lights:
    def __init__(self):
        self.dev = self.setting = self.control = None
        self.keys = []
        self.applied = {}
        self.last_full = 0.0

    def connect(self):
        self.dev, self.setting = vk.find_setting()
        self.control = next((s for s in self.dev.settings if s.name == "rgb_control"), None)
        current = self.setting.read() or {}
        self.keys = list(current.keys()) or [int(k) for k in special_keys.KEYCODES]

    def desired(self):
        colors = base_colors()
        colors.update(read_overrides())
        return {k: colors.get(int(k), vk.OFF) for k in self.keys}

    def full(self):
        if self.control is not None:
            self.control.write(True)
        want = self.desired()
        self.setting.write(want)
        self.applied = want
        self.last_full = time.monotonic()

    def update(self):
        if time.monotonic() - self.last_full > FULL_REFRESH:
            self.full()
            return
        want = self.desired()
        for k, col in want.items():
            if self.applied.get(k) != col:
                self.setting.write_key_value(k, col, save=False)
                self.applied[k] = col

    def restore(self):
        no_change = special_keys.COLORSPLUS["No change"]
        self.setting.write({k: no_change for k in self.keys})
        if self.control is not None:
            self.control.write(False)


def main():
    lights = Lights()
    on = False
    connected = False
    next_game_check = 0.0
    running = False
    while True:
        now = time.monotonic()
        if now >= next_game_check:
            running = game_running()
            next_game_check = now + GAME_CHECK
        try:
            if running:
                if not connected:
                    lights.connect()
                    connected = True
                    lights.full()
                    if not on:
                        log("Valheim started: lighting on")
                    on = True
                else:
                    lights.update()
            elif on:
                if not connected:
                    lights.connect()
                    connected = True
                lights.restore()
                on = False
                connected = False  # reconnect fresh next session
                log("Valheim stopped: lighting restored")
        except (Exception, SystemExit) as e:  # keyboard asleep/offline: retry later
            log(f"lighting error: {e}")
            connected = False
            time.sleep(3)
        time.sleep(POLL if on else GAME_CHECK)


if __name__ == "__main__":
    main()
