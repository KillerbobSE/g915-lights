"""Print the Wayland globals the compositor advertises (debug helper)."""
import os
import socket
import struct


def main():
    path = os.path.join(os.environ["XDG_RUNTIME_DIR"], os.environ.get("WAYLAND_DISPLAY", "wayland-0"))
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(path)
    # wl_display(1).get_registry(new_id=2); wl_display.sync(new_id=3)
    s.sendall(struct.pack("<IIi", 1, (12 << 16) | 1, 2) + struct.pack("<IIi", 1, (12 << 16) | 0, 3))
    buf = b""
    while True:
        buf += s.recv(65536)
        while len(buf) >= 8:
            obj, so = struct.unpack("<II", buf[:8])
            size, op = so >> 16, so & 0xFFFF
            if len(buf) < size:
                break
            body, buf = buf[8:size], buf[size:]
            if obj == 3:
                return
            if obj == 2 and op == 0:
                name, slen = struct.unpack("<II", body[:8])
                iface = body[8:8 + slen - 1].decode()
                pad = (slen + 3) & ~3
                (ver,) = struct.unpack("<I", body[8 + pad:12 + pad])
                print(name, iface, ver)


if __name__ == "__main__":
    main()
