"""Read and write ~/.config/g915-lights/config.toml for the settings UI.

tomllib can only read, so this has a small writer for the config's fixed
structure. Per-profile colours are edited as {zone: colour} maps and stored
as compact `paint` groups (one line per colour).
"""
import json
import os
import shutil
import tomllib

from . import keys as K
from .daemon import CONFIG

HEADER = """\
# G915 X LS TKL lighting (g915-lights). Written by the tray settings window;
# hand edits are fine too (picked up within ~2 s). Full commented template:
# ~/Projects/g915-lights/config.example.toml
#
# Colours "#rrggbb" ("#000000" = off). Keys: names (g915ctl keys) or groups
# ALL, LETTERS, NUMBERS, FKEYS, ARROWS, MODIFIERS, MEDIA, WASD.
# Profiles are checked top to bottom; when_running beats when_focused.
"""

# One preferred name per zone (first name defined in keys.KEYS wins).
CANON = {}
for _name, _z in K.KEYS.items():
    CANON.setdefault(_z, _name)


def hexcolor(c):
    return f"#{c & 0xFFFFFF:06x}"


def parse_color(v):
    return int(str(v).strip().lstrip("#"), 16) & 0xFFFFFF


def load():
    try:
        with open(CONFIG, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}


def zone_colors(profile):
    """Explicitly painted keys of a profile dict -> {zone: colour}."""
    out = {}
    for entry in profile.get("paint", []):
        c = parse_color(entry["color"])
        for k in entry.get("keys", []):
            for z in K.zones(k):
                out[z] = c
    return out


def paint_groups(base, painted):
    """{zone: colour} -> [{"color", "keys"}] (keys equal to base are dropped)."""
    groups = {}
    for z in sorted(painted):
        c = painted[z]
        if c == base:
            continue
        groups.setdefault(c, []).append(CANON.get(z, str(z)))
    return [{"color": hexcolor(c), "keys": ks} for c, ks in groups.items()]


def _v(x):
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, str):
        return json.dumps(x)  # JSON string escapes are valid TOML basic strings
    if isinstance(x, list):
        return "[" + ", ".join(_v(i) for i in x) + "]"
    if isinstance(x, dict):
        return "{ " + ", ".join(f"{k} = {_v(v)}" for k, v in x.items()) + " }"
    raise TypeError(type(x))


def _table(lines, d, skip=()):
    for k, v in d.items():
        if k in skip or isinstance(v, dict):
            continue
        if k == "paint":
            lines.append("paint = [")
            lines.extend(f"  {_v(e)}," for e in v)
            lines.append("]")
        else:
            lines.append(f"{k} = {_v(v)}")


def dumps(cfg):
    lines = [HEADER]
    if "power" in cfg:
        lines.append("[power]")
        _table(lines, cfg["power"])
        lines.append("")
    lines.append("[default]")
    _table(lines, cfg.get("default", {"base": "#ffffff"}))
    lines.append("")
    for p in cfg.get("profile", []):
        lines.append("[[profile]]")
        order = ["name", "when_running", "when_focused", "base", "paint", "state_file"]
        _table(lines, {k: p[k] for k in order if k in p} | {k: v for k, v in p.items() if k not in order})
        if p.get("state_colors"):
            lines.append("[profile.state_colors]")
            _table(lines, p["state_colors"])
        lines.append("")
    if cfg.get("mouse"):
        lines.append("[mouse]")
        _table(lines, cfg["mouse"])
        lines.append("")
    return "\n".join(lines)


def save(cfg):
    """Validate by re-parsing, then replace the file atomically (keeps a .bak)."""
    text = dumps(cfg)
    tomllib.loads(text)
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    if os.path.exists(CONFIG):
        shutil.copy2(CONFIG, CONFIG + ".bak")
    tmp = CONFIG + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, CONFIG)
