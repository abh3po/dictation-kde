#!/bin/bash
# Start the dictation UI. Run once at login (KDE autostart handles this).
if pgrep -f dictation_ui.py > /dev/null; then
    echo "[dictate] Already running, skipping." && exit 0
fi
cd /home/deck/Dev/dictation
exec ./venv/bin/python3 dictation_ui.py >> /tmp/dictate.log 2>&1
