#!/usr/bin/env bash
# Idempotent watchdog: (re)start cron (no systemd here) and the record-dispatch poller if either is not running.
# Called from cron every minute, from @reboot, and from ~/.profile/.bashrc on any new shell. Public data only; no keys.
export HOME=/home/box
export PATH="/usr/local/bin:/usr/bin:/bin:$HOME/.local/bin:$PATH"
export TZ=America/New_York
LOG=/home/box/logs/btc-window-watchdog.log
exec 8>/tmp/btc-window-watchdog.lock
flock -n 8 || exit 0
if ! pgrep -x cron >/dev/null 2>&1; then
  sudo -n /usr/sbin/cron >/dev/null 2>&1 && echo "$(date '+%F %T %Z') started cron" >>"$LOG"
fi
if ! pgrep -f "btc-window-record-loop.py" >/dev/null 2>&1; then
  setsid nohup /home/box/bin/btc-window-record-loop.sh >>/home/box/logs/btc-window-record-loop.out 2>&1 < /dev/null &
  echo "$(date '+%F %T %Z') restarted poller" >>"$LOG"
fi
# keep the log small
[ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 200000 ] && tail -n 200 "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit 0
