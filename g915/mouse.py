"""Keep a Logitech mouse's DPI at the configured value (what Solaar used to do).

Runs in its own thread so it can never delay the keyboard lighting. Each time
the mouse (re)connects or wakes, its DPI is checked and set if needed.
"""
import threading
import time

from . import hidpp

F_ADJUSTABLE_DPI = 0x2201
CHECK_ASLEEP = 5.0     # s between attempts while the mouse is unreachable
CHECK_AWAKE = 60.0     # s between verifications while it is reachable


class MouseDpi(threading.Thread):
    def __init__(self, name_match, dpi, log):
        super().__init__(daemon=True, name="mouse-dpi")
        self.name_match = name_match
        self.dpi = dpi
        self.log = log
        self.state = "searching"
        self.stop_flag = False

    def _open(self):
        for path, idx, _ in hidpp.candidates(self.name_match):
            try:
                dev = hidpp.Device(path, 0xFF)
            except OSError:
                continue
            for i in ([idx] if idx is not None else [1, 2, 3, 4, 5, 6, 0xFF]):
                dev.index = i
                dev.drain()
                if dev.ping():
                    return dev
            dev.close()
        return None

    def _apply(self, dev):
        r = dev.call(F_ADJUSTABLE_DPI, 0x20, b"\x00")
        now = int.from_bytes(r[1:3], "big")
        if now != self.dpi:
            dev.call(F_ADJUSTABLE_DPI, 0x30, bytes([0, self.dpi >> 8, self.dpi & 255]))
            r = dev.call(F_ADJUSTABLE_DPI, 0x20, b"\x00")
            self.log(f"mouse: DPI {now} -> {int.from_bytes(r[1:3], 'big')}")

    def run(self):
        dev = None
        while not self.stop_flag:
            try:
                if dev is None:
                    dev = self._open()
                    if dev is None:
                        self.state = "asleep / not found"
                        time.sleep(CHECK_ASLEEP)
                        continue
                    self._apply(dev)
                    self.state = f"{self.dpi} DPI"
                    next_check = time.monotonic() + CHECK_AWAKE
                # Wait for a receiver connection notice (mouse woke / reconnected)
                # or the periodic check, whichever comes first.
                woke = False
                while time.monotonic() < next_check and not self.stop_flag:
                    r = dev._read(1.0)
                    if r and len(r) >= 3 and r[2] == 0x41:
                        woke = True
                        break
                if woke:
                    time.sleep(1.0)  # let the link settle
                if dev.ping():
                    self._apply(dev)
                    self.state = f"{self.dpi} DPI"
                    next_check = time.monotonic() + CHECK_AWAKE
                else:
                    next_check = time.monotonic() + CHECK_ASLEEP
            except hidpp.Gone:
                dev.close()
                dev = None
            except Exception as e:  # asleep mid-call, etc.: try again later
                self.state = f"retrying ({e})"
                if dev is not None:
                    dev.close()
                dev = None
                time.sleep(CHECK_ASLEEP)
