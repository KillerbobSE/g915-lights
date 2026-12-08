"""Valheim profile must light exactly what the old valheim-keys-daemon lit.
Needs the old scripts in ~/.local/bin (or tests/legacy/) and Solaar's lib for its key table."""
import importlib.util, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "stub"))  # frozen Solaar key table
from g915 import daemon
from logitech_receiver import special_keys

legacy = os.path.join(HERE, "legacy")  # copies of the old scripts
spec = importlib.util.spec_from_file_location("vk", os.path.join(legacy, "valheim-keys.py"))
vk = importlib.util.module_from_spec(spec); spec.loader.exec_module(vk)
spec = importlib.util.spec_from_file_location("vkd", os.path.join(legacy, "valheim-keys-daemon.py"))
vkd = importlib.util.module_from_spec(spec); spec.loader.exec_module(vkd)

cfg = daemon.Config(os.path.join(os.path.dirname(HERE), "config.example.toml"))
prof = next(p for p in cfg.profiles if p.name == "Valheim")
assert prof.when_running == ["valheim.x86_64"]
assert {k: v for k, v in prof.state_colors.items()} == vkd.STATE_COLORS, "state colours differ"

samples = ["", "1=ready\n2=active\n3=empty\nB=health_ready\nF=power_cooldown\nESC=rested\n",
           "4=health_active\nF=power_ready\nESC=notrested\n5=bogus\nNOPE=ready\n"]
from g915 import keys as K
all_zones = K.ALL_ZONES  # the 117 zones the keyboard reports (old daemon used the same list)
for s in samples:
    with tempfile.NamedTemporaryFile("w", delete=False) as f:
        f.write(s)
    prof.state_file = vkd.STATE_FILE = f.name
    old = vkd.base_colors(); old.update(vkd.read_overrides())
    old = {z: old.get(z, vk.OFF) for z in all_zones}
    new = prof.colors()
    new = {z: new[z] for z in all_zones}
    diff = {z: (old[z], new[z]) for z in all_zones if old[z] != new[z]}
    assert not diff, f"state {s!r}: differs {diff}"
    os.unlink(f.name)
print("Valheim profile identical to old setup for", len(samples), "state samples,", len(all_zones), "keys")
