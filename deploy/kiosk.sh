#!/usr/bin/env bash
# Full-screen wall display on a Raspberry Pi (Raspberry Pi OS desktop).  Add to autostart, e.g.
#   ~/.config/autostart/btc-kiosk.desktop  ->  Exec=/home/pi/btc-window-dashboard/deploy/kiosk.sh
sleep 15
exec chromium-browser --kiosk --noerrdialogs --disable-infobars --incognito http://localhost:8787
