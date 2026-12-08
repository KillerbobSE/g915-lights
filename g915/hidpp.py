"""Minimal HID++ 2.0 transport for the Logitech G915 X LS TKL over /dev/hidraw.

No dependencies beyond the standard library. Talks either to the keyboard's
own USB interface (cable plugged in, device index 0xFF) or through the
LIGHTSPEED receiver's per-device hidraw node (device index = receiver slot).
"""
import errno
import os
import select
import time

LONG = 0x11
SHORT = 0x10
SWID = 0x0A           # software id we stamp on requests (1..15), avoids clashes with other tools
VENDOR = "046D"

# HID++ 2.0 feature ids used here
F_ROOT = 0x0000
F_FEATURE_SET = 0x0001
F_DEVICE_NAME = 0x0005
F_UNIFIED_BATTERY = 0x1004
F_RGB_EFFECTS = 0x8071
F_PER_KEY = 0x8081
F_ONBOARD_PROFILES = 0x8100
F_PROFILE_MANAGEMENT = 0x8101

ERR_BUSY = 0x08


class HidppError(Exception):
    def __init__(self, feature, function, code):
        super().__init__(f"feature 0x{feature:04x} fn 0x{function:02x}: device error 0x{code:02x}")
        self.code = code


class Gone(Exception):
    """The hidraw node disappeared (unplugged / receiver lost the keyboard)."""


def _uevent(node):
    out = {}
    try:
        with open(f"/sys/class/hidraw/{node}/device/uevent") as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                out[k] = v
    except OSError:
        pass
    return out


def _has_hidpp(node):
    """True when the node's report descriptor declares HID++ long reports."""
    try:
        with open(f"/sys/class/hidraw/{node}/device/report_descriptor", "rb") as f:
            desc = f.read()
    except OSError:
        return False
    return b"\x06\x00\xff" in desc and b"\x85\x11" in desc


def candidates(name_match="G915"):
    """Yield (path, device_index, label) for hidraw nodes that may be the keyboard.

    Direct USB nodes come first (cable is the most reliable path), then
    receiver children (logitech-dj exposes one hidraw per paired device; the
    receiver slot is read from the HID++ reply itself, so we try 1..6 lazily
    via 0xFF first — dj children accept the slot number only)."""
    direct, wireless = [], []
    for node in sorted(os.listdir("/sys/class/hidraw"), key=lambda n: int(n[6:])):
        ev = _uevent(node)
        hid_id = ev.get("HID_ID", "").upper()   # e.g. 0003:0000046D:0000C357
        if f":0000{VENDOR}:" not in hid_id:
            continue
        if name_match.upper() not in ev.get("HID_NAME", "").upper():
            continue
        if not _has_hidpp(node):
            continue
        path = f"/dev/{node}"
        if "LS TKL" in ev.get("HID_NAME", "") and ev.get("HID_ID", "").upper().endswith("C357"):
            direct.append((path, 0xFF, "usb"))
        else:
            wireless.append((path, None, "lightspeed"))
    return direct + wireless


class Device:
    def __init__(self, path, index):
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.index = index
        self._features = {}
        self.events = []   # unsolicited HID++ 2.0 notifications: (feat_index, function, payload)

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass

    # ---- raw I/O -------------------------------------------------------
    def _write(self, data):
        try:
            os.write(self.fd, data)
        except OSError as e:
            if e.errno in (errno.ENODEV, errno.EIO, errno.EPIPE, errno.ENXIO):
                raise Gone(str(e))
            raise

    def _read(self, timeout):
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return None
        try:
            return os.read(self.fd, 64)
        except BlockingIOError:
            return None
        except OSError as e:
            if e.errno in (errno.ENODEV, errno.EIO, errno.ENXIO):
                raise Gone(str(e))
            raise

    def drain(self):
        while self._read(0) is not None:
            pass

    def poll_events(self, timeout=0.0):
        """Collect notifications that arrive within `timeout` seconds."""
        deadline = time.monotonic() + timeout
        while True:
            r = self._read(max(0.0, deadline - time.monotonic()))
            if r is None:
                break
            if len(r) >= 4 and r[0] in (LONG, SHORT) and r[1] == self.index \
                    and r[2] not in (0xFF, 0x8F) and (r[3] & 0x0F) == 0:
                self.events.append((r[2], r[3] & 0xF0, r[4:]))
        out, self.events = self.events, []
        return out

    def request(self, feat_index, function, params=b"", timeout=1.0, index=None):
        """Send a long HID++ 2.0 request and wait for its matching reply."""
        idx = self.index if index is None else index
        msg = bytes([LONG, idx, feat_index, (function & 0xF0) | SWID]) + bytes(params)
        msg = msg[:20].ljust(20, b"\x00")
        self._write(msg)
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            r = self._read(left)
            if r is None:
                return None
            if len(r) < 4 or r[0] not in (LONG, SHORT) or r[1] != idx:
                continue
            if r[2] not in (0xFF, 0x8F) and (r[3] & 0x0F) == 0:  # swid 0 = notification
                self.events.append((r[2], r[3] & 0xF0, r[4:]))
                continue
            if r[2] == 0xFF and len(r) >= 6 and r[3] == feat_index and r[4] == ((function & 0xF0) | SWID):
                raise HidppError(self._feat_id_of(feat_index), function, r[5])
            if r[2] == 0x8F and r[3] == feat_index:  # HID++ 1.0 style error
                raise HidppError(self._feat_id_of(feat_index), function, r[5] if len(r) > 5 else 0)
            if r[2] == feat_index and r[3] == ((function & 0xF0) | SWID):
                return r[4:]

    def _feat_id_of(self, feat_index):
        for fid, fi in self._features.items():
            if fi == feat_index:
                return fid
        return feat_index

    # ---- features ------------------------------------------------------
    def feature_index(self, feature_id):
        if feature_id in self._features:
            return self._features[feature_id]
        r = self.request(0x00, 0x00, bytes([feature_id >> 8, feature_id & 0xFF]))
        if r is None:
            raise TimeoutError("no reply to root.getFeature")
        fi = r[0] or None
        self._features[feature_id] = fi
        return fi

    def has(self, feature_id):
        return self.feature_index(feature_id) is not None

    def call(self, feature_id, function, params=b"", retries=3, timeout=1.0):
        """Feature call with BUSY / timeout retries. Returns reply payload."""
        fi = self.feature_index(feature_id)
        if fi is None:
            raise HidppError(feature_id, function, 0x02)  # unsupported
        busy = 0
        for attempt in range(retries + 1):
            try:
                r = self.request(fi, function, params, timeout=timeout)
            except HidppError as e:
                if e.code == ERR_BUSY and busy < 3:
                    busy += 1
                    time.sleep(0.03 * busy)
                    continue
                raise
            if r is not None:
                return r
        raise TimeoutError(f"feature 0x{feature_id:04x} fn 0x{function:02x}: no reply")

    def ping(self):
        """Root.ping: returns protocol (major, minor) or None if asleep/offline."""
        try:
            r = self.request(0x00, 0x10, b"\x00\x00\x5a", timeout=0.6)
        except HidppError:
            return None
        return (r[0], r[1]) if r else None

    def name(self):
        n = self.call(F_DEVICE_NAME, 0x00)[0]
        out = b""
        while len(out) < n:
            out += self.call(F_DEVICE_NAME, 0x10, bytes([len(out)]))
        return out[:n].decode(errors="replace")

    def all_features(self):
        count = self.call(F_FEATURE_SET, 0x00)[0]
        out = []
        for i in range(1, count + 1):
            r = self.call(F_FEATURE_SET, 0x10, bytes([i]))
            out.append((i, (r[0] << 8) | r[1], r[2], r[3]))
        return out


def open_keyboard(name_match="G915", verbose=False):
    """Open the first reachable keyboard path. Returns (Device, label) or (None, None)."""
    for path, idx, label in candidates(name_match):
        try:
            dev = Device(path, idx if idx is not None else 0xFF)
        except OSError:
            continue
        indexes = [dev.index] if idx is not None else [0xFF, 1, 2, 3, 4, 5, 6]
        for i in indexes:
            dev.index = i
            dev.drain()
            if dev.ping():
                if verbose:
                    print(f"using {path} ({label}, index 0x{i:02x})")
                return dev, label
        dev.close()
    return None, None
