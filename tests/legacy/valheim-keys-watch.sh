#!/bin/bash
# Light Valheim keys while valheim.x86_64 is running; restore when it exits.
# While running, re-apply every ~20s in case the keyboard slept/reconnected
# and dropped the per-key colours.
state=off
tick=0
while true; do
  if pgrep -x valheim.x86_64 >/dev/null; then now=on; else now=off; fi
  if [ "$now" != "$state" ] || { [ "$now" = on ] && [ $tick -ge 7 ]; }; then
    /usr/bin/python3 -I "$HOME/.local/bin/valheim-keys.py" "$now" >/dev/null 2>&1 && state=$now
    tick=0
  fi
  tick=$((tick+1))
  sleep 3
done
