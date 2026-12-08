"""g915ctl: inspect and control the g915-lights daemon.

  g915ctl status     what the daemon is doing right now
  g915ctl focus      print the focused app id as you switch windows (for when_focused)
  g915ctl keys       list key names usable in the config
  g915ctl check      config syntax check
  g915ctl release    stop the daemon and give the lights back to the keyboard firmware
"""
import json
import os
import select
import subprocess
import sys
import time

from . import daemon, keys
from .focus import FocusTracker


def status():
    try:
        with open(daemon.STATUS) as f:
            s = json.load(f)
    except OSError:
        print("daemon not running (systemctl --user status g915-lights)")
        return 1
    age = time.time() - s.pop("time")
    for k, v in s.items():
        print(f"{k:10} {v}")
    print(f"{'updated':10} {age:.1f} s ago")
    return 0


def focus():
    t = FocusTracker(on_change=lambda a: print("focused:", a, flush=True))
    t.connect()
    print("switch between windows; Ctrl+C to stop")
    try:
        while True:
            select.select([t], [], [])
            t.process()
    except KeyboardInterrupt:
        return 0


def list_keys():
    by_zone = {}
    for n, z in keys.KEYS.items():
        by_zone.setdefault(z, []).append(n)
    for z in keys.ALL_ZONES:
        print(f"{z:4}  {' / '.join(by_zone.get(z, ['(unnamed)']))}")
    print("groups:", ", ".join(["ALL"] + list(keys.GROUPS)))
    return 0


def check():
    try:
        c = daemon.Config(daemon.CONFIG)
    except Exception as e:
        print(f"{daemon.CONFIG}: {e}")
        return 1
    print(f"OK: default + {[p.name for p in c.profiles]}")
    return 0


def release():
    from . import hidpp
    subprocess.run(["systemctl", "--user", "stop", "g915-lights.service"])
    dev, _ = hidpp.open_keyboard()
    if not dev:
        print("keyboard not reachable")
        return 1
    dev.call(hidpp.F_RGB_EFFECTS, 0x50, daemon.SW_RELEASE)
    if dev.has(hidpp.F_PROFILE_MANAGEMENT):
        dev.call(hidpp.F_PROFILE_MANAGEMENT, 0x60, b"\x03")
    print("lights handed back to the keyboard firmware (start again: systemctl --user start g915-lights)")
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    fn = {"status": status, "focus": focus, "keys": list_keys, "check": check, "release": release}.get(cmd)
    if fn is None:
        print(__doc__)
        return 2
    return fn()


if __name__ == "__main__":
    sys.exit(main())
