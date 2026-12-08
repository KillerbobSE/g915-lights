"""Key names -> G915 X per-key lighting zone ids (HID++ feature 0x8081).

For ordinary keys the zone id is the USB HID usage minus 3 (A = 0x04 -> 1).
Names match the ones the old Solaar-based Valheim scripts used, so the
Valheim key list keeps lighting exactly the same keys.
"""

KEYS = {}

for i, ch in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
    KEYS[ch] = 1 + i
for i, ch in enumerate("1234567890"):
    KEYS[ch] = 27 + i

KEYS.update({
    "ENTER": 37, "ESC": 38, "BACKSPACE": 39, "TAB": 40, "SPACE": 41,
    "-": 42, "=": 43, "[": 44, "]": 45, "\\": 46, "#": 47, "~": 47,
    ";": 48, "'": 49, "`": 50, ",": 51, ".": 52, "/": 53, "CAPS LOCK": 54,
    "PRINT": 67, "SCROLL LOCK": 68, "PAUSE": 69,
    "INSERT": 70, "HOME": 71, "PAGE UP": 72, "DELETE": 73, "END": 74, "PAGE DOWN": 75,
    "RIGHT": 76, "LEFT": 77, "DOWN": 78, "UP": 79,
    "<": 97, "ISO <": 97, "MENU": 98, "COMPOSE": 98, "POWER": 99,
    "LEFT CTRL": 104, "LEFT SHIFT": 105, "LEFT ALT": 106, "LEFT WINDOWS": 107, "LEFT SUPER": 107,
    "RIGHT CTRL": 108, "RIGHT SHIFT": 109, "RIGHT ALT": 110, "RIGHT ALTGR": 110, "ALTGR": 110,
    "RIGHT WINDOWS": 111, "RIGHT SUPER": 111,
    "BRIGHTNESS": 153, "PLAY": 155, "MUTE": 156, "NEXT": 157, "PREVIOUS": 158,
    "LOGO": 210,
})
for i in range(12):
    KEYS[f"F{i + 1}"] = 55 + i

# Every zone the G915 X LS TKL reports in its 0x8081 key bitmap.
ALL_ZONES = list(range(1, 112)) + [153, 155, 156, 157, 158, 210]

# Named groups usable in the config
GROUPS = {
    "LETTERS": [KEYS[c] for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"],
    "NUMBERS": [KEYS[c] for c in "1234567890"],
    "FKEYS": [KEYS[f"F{i + 1}"] for i in range(12)],
    "ARROWS": [KEYS[k] for k in ("UP", "DOWN", "LEFT", "RIGHT")],
    "MODIFIERS": list(range(104, 112)),
    "MEDIA": [153, 155, 156, 157, 158],
    "WASD": [KEYS[c] for c in "WASD"],
}


def zone(name):
    """Zone id for a key name (case-insensitive) or a raw number."""
    if isinstance(name, int):
        return name
    n = str(name).strip().upper()
    if n in KEYS:
        return KEYS[n]
    if n.isdigit() and len(n) > 1:
        return int(n)
    raise KeyError(f"unknown key name: {name!r}")


def zones(spec):
    """Expand a key name or group name into a list of zone ids."""
    n = str(spec).strip().upper()
    if n == "ALL":
        return list(ALL_ZONES)
    if n in GROUPS:
        return list(GROUPS[n])
    return [zone(spec)]
