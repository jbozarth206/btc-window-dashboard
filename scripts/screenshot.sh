#!/usr/bin/env bash
# Headless screenshots of a running dashboard (needs Chrome/Chromium).  usage: scripts/screenshot.sh [url] [outdir]
URL=${1:-http://localhost:8787}; OUT=${2:-screenshots}; mkdir -p "$OUT"
CHROME=${CHROME:-$(command -v google-chrome || command -v chromium || command -v chromium-browser)}
COMMON="--headless=new --no-sandbox --disable-gpu --hide-scrollbars --virtual-time-budget=9000"
UA="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"
"$CHROME" $COMMON --force-device-scale-factor=1 --window-size=1920,1080 --screenshot="$OUT/desktop-1920x1080.png" "$URL" 2>/dev/null
"$CHROME" $COMMON --force-device-scale-factor=2 --window-size=430,932 --user-agent="$UA" --screenshot="$OUT/mobile-430x932.png" "$URL" 2>/dev/null
"$CHROME" $COMMON --force-device-scale-factor=1 --window-size=430,3300 --user-agent="$UA" --screenshot="$OUT/mobile-430-fullpage.png" "$URL" 2>/dev/null
echo "saved to $OUT"
