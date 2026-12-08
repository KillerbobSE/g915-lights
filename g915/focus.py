"""Which application has keyboard focus on COSMIC (Wayland), dependency-free.

Speaks the Wayland wire protocol directly over the compositor socket and uses
ext_foreign_toplevel_list_v1 (window list + app_id) together with
zcosmic_toplevel_info_v1 v2+ (window state, including "activated").
"""
import glob
import os
import socket
import struct

STATE_ACTIVATED = 2


def _string(s):
    b = s.encode() + b"\x00"
    return struct.pack("<I", len(b)) + b + b"\x00" * (-len(b) % 4)


class FocusTracker:
    def __init__(self, on_change=None):
        self.on_change = on_change
        self.sock = None
        self.buf = b""
        self.next_id = 2
        self.registry = None
        self.ext_list = None
        self.cosmic_info = None
        self.handles = {}       # ext handle id -> {"app_id": str, "cosmic": id, "active": bool}
        self.cosmic_to_ext = {}
        self.focused = None     # app_id of the activated window, or None

    # ---- connection ------------------------------------------------------
    @staticmethod
    def _socket_path():
        rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        name = os.environ.get("WAYLAND_DISPLAY")
        if name:
            return name if name.startswith("/") else os.path.join(rt, name)
        socks = sorted(p for p in glob.glob(os.path.join(rt, "wayland-*")) if not p.endswith(".lock"))
        return socks[0] if socks else None

    def connect(self):
        path = self._socket_path()
        if not path:
            raise OSError("no Wayland socket")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(path)
        s.setblocking(False)
        self.sock = s
        self.registry = self._new_id()
        self._send(1, 1, struct.pack("<I", self.registry))  # wl_display.get_registry

    def close(self):
        if self.sock:
            self.sock.close()
        self.__init__(self.on_change)

    def fileno(self):
        return self.sock.fileno()

    def _new_id(self):
        i = self.next_id
        self.next_id += 1
        return i

    def _send(self, obj, opcode, payload=b""):
        msg = struct.pack("<II", obj, ((8 + len(payload)) << 16) | opcode) + payload
        self.sock.setblocking(True)
        try:
            self.sock.sendall(msg)
        finally:
            self.sock.setblocking(False)

    # ---- event handling ------------------------------------------------
    def process(self):
        """Read and handle everything available. Raises OSError when the compositor goes away."""
        while True:
            try:
                data = self.sock.recv(65536)
            except BlockingIOError:
                break
            if not data:
                raise OSError("Wayland connection closed")
            self.buf += data
        while len(self.buf) >= 8:
            obj, so = struct.unpack("<II", self.buf[:8])
            size, op = so >> 16, so & 0xFFFF
            if size < 8 or len(self.buf) < size:
                break
            body, self.buf = self.buf[8:size], self.buf[size:]
            self._dispatch(obj, op, body)

    def _dispatch(self, obj, op, body):
        if obj == 1:
            if op == 0:  # wl_display.error
                oid, code = struct.unpack("<II", body[:8])
                raise OSError(f"Wayland error on object {oid}: code {code}")
            return
        if obj == self.registry and op == 0:  # wl_registry.global
            name, slen = struct.unpack("<II", body[:8])
            iface = body[8:8 + slen - 1].decode()
            (ver,) = struct.unpack("<I", body[8 + slen + (-slen % 4):][:4])
            if iface == "ext_foreign_toplevel_list_v1" and self.ext_list is None:
                self.ext_list = self._bind(name, iface, 1)
            elif iface == "zcosmic_toplevel_info_v1" and self.cosmic_info is None and ver >= 2:
                self.cosmic_info = self._bind(name, iface, min(ver, 3))
                for ext_id, h in self.handles.items():
                    self._attach(ext_id, h)
            return
        if obj == self.ext_list:
            if op == 0:  # toplevel(new_id)
                (hid,) = struct.unpack("<I", body[:4])
                h = {"app_id": "", "cosmic": None, "active": False}
                self.handles[hid] = h
                if self.cosmic_info:
                    self._attach(hid, h)
            return
        if obj in self.handles:
            h = self.handles[obj]
            if op == 0:  # closed
                if h["cosmic"]:
                    self._send(h["cosmic"], 0)  # zcosmic_toplevel_handle_v1.destroy
                    self.cosmic_to_ext.pop(h["cosmic"], None)
                self._send(obj, 0)              # ext_foreign_toplevel_handle_v1.destroy
                del self.handles[obj]
                self._update()
            elif op == 3:  # app_id
                (slen,) = struct.unpack("<I", body[:4])
                h["app_id"] = body[4:4 + slen - 1].decode(errors="replace")
                self._update()
            return
        if obj in self.cosmic_to_ext and op == 8:  # zcosmic_toplevel_handle_v1.state(array)
            (alen,) = struct.unpack("<I", body[:4])
            states = struct.unpack(f"<{alen // 4}I", body[4:4 + alen - alen % 4])
            ext = self.handles.get(self.cosmic_to_ext[obj])
            if ext is not None:
                ext["active"] = STATE_ACTIVATED in states
                self._update()

    def _bind(self, name, iface, ver):
        nid = self._new_id()
        self._send(self.registry, 0, struct.pack("<I", name) + _string(iface) + struct.pack("<II", ver, nid))
        return nid

    def _attach(self, ext_id, h):
        if h["cosmic"] is None:
            cid = self._new_id()
            h["cosmic"] = cid
            self.cosmic_to_ext[cid] = ext_id
            self._send(self.cosmic_info, 1, struct.pack("<II", cid, ext_id))  # get_cosmic_toplevel

    def _update(self):
        focused = next((h["app_id"] for h in self.handles.values() if h["active"]), None)
        if focused != self.focused:
            self.focused = focused
            if self.on_change:
                self.on_change(focused)


if __name__ == "__main__":  # debug: print focus changes
    import select
    t = FocusTracker(on_change=lambda a: print("focused:", a, flush=True))
    t.connect()
    while True:
        select.select([t], [], [])
        t.process()
