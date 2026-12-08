#!/bin/bash
# Launch Valheim with the r2modman "Enhanced" profile and the G915 Valheim key lighting.
# Key lighting: valheim-keys.service watches for valheim.x86_64 and lights the keys
# while it runs (restores normal lighting on exit). Make sure it's running.
systemctl --user start valheim-keys.service
# Steam's Valheim launch options already route through r2modman's linux_wrapper.sh,
# which picks the profile from --r2profile.
exec steam -applaunch 892970 --r2profile Enhanced
