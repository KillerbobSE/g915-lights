"""g915-lights daemon: keeps the G915 X LS TKL showing *our* lighting.

Why the keyboard kept going back to its pulsing default: when no host
software holds "SW control" (HID++ 0x8071 SetSWControl), the firmware runs
its onboard effect. Solaar was configured to leave the firmware in charge,
and the old Valheim service handed control back to the firmware whenever
the game exited. This daemon:

  * claims SW control and paints every key itself;
  * re-checks every 2 s that it still holds control (sleep, wake, cable
    swap, receiver reconnect, power cycle) and repaints if not;
  * reconnects automatically (USB cable or LIGHTSPEED receiver);
  * switches profiles by running process (e.g. Valheim) or focused app;
  * drives the Valheim mod's live key colours from its state file;
  * dims / turns off when idle on battery, never while charging.
"""
import json
import os
import select
import signal
import sys
import time
import tomllib

from . import hidpp
from . import keys as K
from .focus import FocusTracker
from .mouse import MouseDpi

CONFIG = os.path.expanduser("~/.config/g915-lights/config.toml")
STATUS = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "g915-lights.json")

WATCHDOG = 2.0        # s between "do we still own the LEDs" checks
FULL_REPAINT = 30.0   # s between full repaints (invisible, belt and braces)
PROC_CHECK = 2.0      # s between running-process checks
STATE_POLL = 0.15     # s between state-file checks while a profile uses one
RECONNECT = 3.0       # s between attempts while the keyboard is unreachable

SW_ACTIVE = b"\x01\x03\x04"   # SetSWControl: host owns LEDs, firmware reports idle
SW_IDLE = b"\x01\x03\x02"     # host owns LEDs, firmware reports activity
SW_RELEASE = b"\x01\x00\x00"

ACTIVE, IDLE, OFF = "active", "idle", "off"


def log(msg):
    print(msg, flush=True)


def color(v):
    if isinstance(v, int):
        return v & 0xFFFFFF
    s = str(v).strip().lstrip("#")
    return int(s, 16) & 0xFFFFFF


def scale(c, pct):
    return (((c >> 16) & 255) * pct // 100) << 16 | (((c >> 8) & 255) * pct // 100) << 8 | ((c & 255) * pct // 100)


# ---------------------------------------------------------------- config
class Profile:
    def __init__(self, d, name="default"):
        self.name = d.get("name", name)
        self.base = color(d.get("base", "#000000"))
        self.paint = []
        for entry in d.get("paint", []):
            c = color(entry["color"])
            for k in entry.get("keys", []):
                for z in K.zones(k):
                    self.paint.append((z, c))
        run = d.get("when_running", [])
        foc = d.get("when_focused", [])
        self.when_running = [run] if isinstance(run, str) else list(run)
        self.when_focused = [s.lower() for s in ([foc] if isinstance(foc, str) else foc)]
        sf = d.get("state_file")
        self.state_file = os.path.expanduser(sf) if sf else None
        self.state_colors = {k: color(v) for k, v in d.get("state_colors", {}).items()}

    def colors(self):
        out = {z: self.base for z in K.ALL_ZONES}
        for z, c in self.paint:
            out[z] = c
        if self.state_file:
            try:
                with open(self.state_file) as f:
                    for line in f:
                        key, _, state = line.strip().partition("=")
                        if not key or state not in self.state_colors:
                            continue
                        try:
                            out[K.zone(key)] = self.state_colors[state]
                        except KeyError:
                            pass
            except OSError:
                pass
        return out


class Config:
    def __init__(self, path):
        with open(path, "rb") as f:
            d = tomllib.load(f)
        p = d.get("power", {})
        self.dim = int(p.get("dim_percent", 50))
        self.battery = (int(p.get("battery_idle", 60)), int(p.get("battery_off", 300)))
        self.plugged = (int(p.get("plugged_idle", 0)), int(p.get("plugged_off", 0)))
        self.default = Profile(d.get("default", {"base": "#ffffff"}), "default")
        self.profiles = [Profile(x, f"profile{i}") for i, x in enumerate(d.get("profile", []))]
        m = d.get("mouse", {})
        self.mouse = (m["name"], int(m["dpi"])) if m.get("name") and m.get("dpi") else None


# ---------------------------------------------------------------- keyboard
class Keyboard:
    """One connection to the keyboard plus the colours currently on it."""

    def __init__(self, dev, path_label):
        self.dev = dev
        self.label = path_label
        self.applied = {}
        self.fi_rgb = dev.feature_index(hidpp.F_RGB_EFFECTS)
        self.fi_batt = dev.feature_index(hidpp.F_UNIFIED_BATTERY)
        self.has_pm = dev.has(hidpp.F_PROFILE_MANAGEMENT)

    def claim(self):
        if self.has_pm:
            self.dev.call(hidpp.F_PROFILE_MANAGEMENT, 0x60, b"\x05")
        self.dev.call(hidpp.F_RGB_EFFECTS, 0x50, SW_ACTIVE)
        self.applied = {}

    def release(self):
        self.dev.call(hidpp.F_RGB_EFFECTS, 0x50, SW_RELEASE)
        if self.has_pm:
            self.dev.call(hidpp.F_PROFILE_MANAGEMENT, 0x60, b"\x03")

    def sw_mode(self):
        r = self.dev.call(hidpp.F_RGB_EFFECTS, 0x50, b"\x00", retries=1, timeout=0.8)
        return r[1]

    def set_timers(self, idle, off):
        idle = 65535 if idle <= 0 else min(idle, 65535)
        off = 65535 if off <= 0 else min(off, 65535)
        self.dev.call(hidpp.F_RGB_EFFECTS, 0x70, bytes([1, 0, 0, idle >> 8, idle & 255, off >> 8, off & 255]))

    def plugged(self):
        """True when charging / full / on external power."""
        r = self.dev.call(hidpp.F_UNIFIED_BATTERY, 0x10)
        return r[2] in (1, 2, 3, 4) or bool(r[3] & 1)

    def lights_off(self):
        self.dev.call(hidpp.F_RGB_EFFECTS, 0x80, b"\x01\x03\x00")

    def lights_on(self):
        for attempt in range(3):
            try:
                self.dev.call(hidpp.F_RGB_EFFECTS, 0x80, b"\x01\x01\x00")
                return
            except (hidpp.HidppError, TimeoutError):
                time.sleep(0.1)

    def paint(self, want, full=False):
        """Push `want` (zone -> colour). Only changed keys unless full."""
        changed = {z: c for z, c in want.items() if full or self.applied.get(z) != c}
        if not changed:
            return False
        if len(changed) > 8:
            groups = {}
            for z, c in changed.items():
                groups.setdefault(c, []).append(z)
            for c, zs in groups.items():
                rgb = bytes([(c >> 16) & 255, (c >> 8) & 255, c & 255])
                for i in range(0, len(zs), 13):
                    self.dev.call(hidpp.F_PER_KEY, 0x60, rgb + bytes(zs[i:i + 13]))
        else:
            items = list(changed.items())
            for i in range(0, len(items), 4):
                data = b"".join(bytes([z, (c >> 16) & 255, (c >> 8) & 255, c & 255]) for z, c in items[i:i + 4])
                self.dev.call(hidpp.F_PER_KEY, 0x10, data)
        self.dev.call(hidpp.F_PER_KEY, 0x70, b"\x00")  # FrameEnd: show it
        self.applied.update(changed)
        return True


# ---------------------------------------------------------------- daemon
class Daemon:
    def __init__(self):
        self.cfg = None
        self.cfg_mtime = None
        self.kb = None
        self.next_connect = 0.0
        self.focus = None
        self.next_focus_try = 0.0
        self.focused = None
        self.running = set()
        self.next_proc = 0.0
        self.next_watchdog = 0.0
        self.last_full = 0.0
        self.state = ACTIVE
        self.off_at = None
        self.plugged = True
        self.profile = None
        self.reclaims = 0
        self.mouse = None
        self.reload = False
        self.stop = False

    # -- config / profile selection
    def load_config(self, force=False):
        try:
            mtime = os.stat(CONFIG).st_mtime
        except OSError:
            if self.cfg is None:
                log(f"no config at {CONFIG}; using plain white")
                self.cfg = Config.__new__(Config)
                self.cfg.dim, self.cfg.battery, self.cfg.plugged = 50, (60, 300), (0, 0)
                self.cfg.default, self.cfg.profiles = Profile({"base": "#ffffff"}), []
                self.cfg.mouse = None
            return
        if not force and mtime == self.cfg_mtime:
            return
        try:
            self.cfg = Config(CONFIG)
            self.cfg_mtime = mtime
            log(f"config loaded: default + {len(self.cfg.profiles)} profile(s)")
            self.update_mouse()
            if self.kb:
                self.kb.applied = {}  # repaint with new colours
                try:
                    self.apply_power_policy()
                except Exception as e:  # keyboard busy/asleep: the watchdog sorts it out
                    log(f"power policy not applied yet: {e}")
        except Exception as e:  # keep the last good config
            self.cfg_mtime = mtime
            log(f"config error, keeping previous settings: {e}")

    def update_mouse(self):
        want = self.cfg.mouse
        have = (self.mouse.name_match, self.mouse.dpi) if self.mouse else None
        if want == have:
            return
        if self.mouse:
            self.mouse.stop_flag = True
            self.mouse = None
        if want:
            self.mouse = MouseDpi(want[0], want[1], log)
            self.mouse.start()
            log(f"mouse: keeping '{want[0]}' at {want[1]} DPI")

    def running_processes(self):
        names = set()
        wanted = {n for p in self.cfg.profiles for n in p.when_running}
        if not wanted:
            return names
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/comm") as f:
                    comm = f.read().strip()
            except OSError:
                continue
            for n in wanted:
                if comm == n or comm == n[:15]:
                    names.add(n)
        return names

    def choose_profile(self):
        for p in self.cfg.profiles:
            if any(n in self.running for n in p.when_running):
                return p
        app = (self.focused or "").lower()
        if app:
            for p in self.cfg.profiles:
                if any(app == s[1:] if s.startswith("=") else s in app
                       for s in p.when_focused):
                    return p
        return self.cfg.default

    # -- keyboard lifecycle
    def connect(self):
        dev, label = hidpp.open_keyboard()
        if dev is None:
            return False
        try:
            self.kb = Keyboard(dev, label)
            self.kb.claim()
            self.state, self.off_at = ACTIVE, None
            self.apply_power_policy()
            self.paint(full=True)
            log(f"keyboard connected via {label} ({dev.path}); lighting claimed")
            return True
        except Exception as e:
            log(f"connect failed: {e}")
            dev.close()
            self.kb = None
            return False

    def disconnect(self, why):
        if self.kb:
            log(f"keyboard lost ({why}); will reconnect")
            self.kb.dev.close()
        self.kb = None
        self.next_connect = time.monotonic() + 1.0

    def apply_power_policy(self):
        self.plugged = self.kb.plugged()
        idle, off = self.cfg.plugged if self.plugged else self.cfg.battery
        self.kb.set_timers(idle, off)
        if (idle <= 0) and self.state != ACTIVE:
            self.wake()

    def desired(self):
        want = self.profile.colors()
        if self.state == IDLE:
            want = {z: scale(c, self.cfg.dim) for z, c in want.items()}
        return want

    def paint(self, full=False):
        if self.state == OFF or not self.kb:
            return
        new = self.choose_profile()
        if new is not self.profile:
            if self.profile is not None and self.profile.name != new.name:
                log(f"profile: {self.profile.name} -> {new.name}")
            self.profile = new
        if full:
            self.last_full = time.monotonic()
        self.kb.paint(self.desired(), full=full)

    # -- idle handling (firmware onUserActivity events)
    def on_idle(self):
        idle, off = self.cfg.plugged if self.plugged else self.cfg.battery
        if self.state != ACTIVE or idle <= 0:
            return
        self.kb.dev.call(hidpp.F_RGB_EFFECTS, 0x50, SW_IDLE)
        self.state = IDLE
        self.paint()
        self.off_at = time.monotonic() + max(off - idle, 0) if off > 0 else None
        log("idle: dimmed")

    def wake(self):
        if self.state == ACTIVE:
            return
        if self.state == OFF:
            self.kb.lights_on()
        self.kb.dev.call(hidpp.F_RGB_EFFECTS, 0x50, SW_ACTIVE)
        self.state, self.off_at = ACTIVE, None
        self.paint(full=True)
        log("active: full brightness")

    def handle_events(self, events):
        for fi, fn, data in events:
            if fi == self.kb.fi_rgb and fn == 0x10:        # onUserActivity
                if data and data[0] == 0:
                    self.on_idle()
                else:
                    self.wake()
            elif fi == self.kb.fi_batt and fn == 0x00:     # battery status changed
                was = self.plugged
                self.apply_power_policy()
                if was != self.plugged:
                    log("power: " + ("charging / cable" if self.plugged else "battery"))

    # -- focus tracking
    def focus_fd(self):
        now = time.monotonic()
        if self.focus is None and now >= self.next_focus_try:
            try:
                self.focus = FocusTracker(on_change=self.on_focus)
                self.focus.connect()
                log("focus tracking: connected to compositor")
            except OSError as e:
                self.focus = None
                self.next_focus_try = now + 10
                log(f"focus tracking unavailable ({e}); retrying")
        return self.focus

    def on_focus(self, app_id):
        self.focused = app_id

    # -- status for g915ctl
    def write_status(self):
        s = {
            "connected": bool(self.kb), "via": self.kb.label if self.kb else None,
            "profile": self.profile.name if self.profile else None,
            "focused": self.focused, "running": sorted(self.running),
            "power": "plugged" if self.plugged else "battery", "state": self.state,
            "reclaims": self.reclaims,
            "mouse": self.mouse.state if self.mouse else "not managed", "pid": os.getpid(), "time": time.time(),
        }
        tmp = STATUS + ".tmp"
        with open(tmp, "w") as f:
            json.dump(s, f)
        os.replace(tmp, STATUS)

    # -- main loop
    def run(self):
        signal.signal(signal.SIGTERM, lambda *a: setattr(self, "stop", True))
        signal.signal(signal.SIGHUP, lambda *a: setattr(self, "reload", True))  # g915-tray: "apply now"
        self.load_config(force=True)
        self.running = self.running_processes()
        log("g915-lights started")
        while not self.stop:
            now = time.monotonic()
            if self.kb is None and now >= self.next_connect:
                if not self.connect():
                    self.next_connect = now + RECONNECT

            fds = []
            if self.kb:
                fds.append(self.kb.dev.fd)
            ft = self.focus_fd()
            if ft:
                fds.append(ft)
            uses_state = self.profile is not None and self.profile.state_file and self.state != OFF
            timeout = STATE_POLL if uses_state else 0.5
            try:
                r, _, _ = select.select(fds, [], [], timeout)
            except InterruptedError:
                continue

            if ft and ft in r:
                try:
                    ft.process()
                except OSError as e:
                    log(f"focus tracking lost: {e}")
                    ft.close()
                    self.focus = None
                    self.next_focus_try = time.monotonic() + 5
                    self.focused = None

            now = time.monotonic()
            if self.reload:
                self.reload = False
                self.load_config(force=True)
                self.next_proc = now  # refresh status file right away
            if now >= self.next_proc:
                self.load_config()
                self.running = self.running_processes()
                self.next_proc = now + PROC_CHECK
                try:
                    self.write_status()
                except OSError:
                    pass

            if not self.kb:
                continue
            try:
                events = self.kb.dev.poll_events(0)
                if events:
                    self.handle_events(events)
                if now >= self.next_watchdog:
                    self.next_watchdog = now + WATCHDOG
                    if self.state != OFF:
                        mode = self.kb.sw_mode()
                        if mode != 3:
                            self.reclaims += 1
                            log(f"firmware had taken the lights back (mode {mode}); reclaiming")
                            self.kb.claim()
                            self.state, self.off_at = ACTIVE, None
                            self.apply_power_policy()
                            self.paint(full=True)
                if self.off_at is not None and now >= self.off_at and self.state == IDLE:
                    self.kb.lights_off()
                    self.state, self.off_at = OFF, None
                    log("idle: lights off")
                self.paint(full=(now - self.last_full) > FULL_REPAINT)
            except hidpp.Gone as e:
                self.disconnect(e)
            except (TimeoutError, hidpp.HidppError, OSError) as e:
                # Asleep, out of range, or switched path: check it is still there.
                if not self.kb.dev.ping():
                    self.disconnect(e)
                else:
                    log(f"transient error: {e}")
        log("g915-lights stopping (lighting left as is)")
        try:
            os.unlink(STATUS)
        except OSError:
            pass


def main():
    Daemon().run()


if __name__ == "__main__":
    sys.exit(main())
