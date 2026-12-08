"""Editing in the settings window and saving must not change any lighting:
load config -> zone maps -> paint groups -> TOML -> daemon Config gives the same colours."""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from g915 import configio, daemon
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for src in [os.path.join(ROOT, "config.example.toml"), daemon.CONFIG]:
    with open(src, "rb") as f:
        raw = tomllib.load(f)
    edited = dict(raw)
    for p in [edited["default"]] + edited.get("profile", []):
        base = configio.parse_color(p.get("base", "#000000"))
        p["paint"] = configio.paint_groups(base, configio.zone_colors(p))
    text = configio.dumps(edited)
    with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
        f.write(text)
    a, b = daemon.Config(src), daemon.Config(f.name)
    os.unlink(f.name)
    assert (a.dim, a.battery, a.plugged, a.mouse) == (b.dim, b.battery, b.plugged, b.mouse)
    for pa, pb in zip([a.default] + a.profiles, [b.default] + b.profiles):
        pa.state_file = pb.state_file = None  # compare painted colours only
        assert pa.colors() == pb.colors(), pa.name
        assert (pa.name, pa.when_running, pa.when_focused) == (pb.name, pb.when_running, pb.when_focused)
    assert [(p.state_colors) for p in a.profiles] == [(p.state_colors) for p in b.profiles]
    print("round trip OK:", src)
