#!/usr/bin/env bash
# Backstop for GitHub's scheduled workflows, which fire only every ~6-13 h on this repo.
# Dispatches `record` if no run was created in the last 8 minutes. No secrets here;
# uses the box user's existing `gh` login (workflow scope). Never places orders.
set -u
export HOME=/home/box
export PATH="/usr/local/bin:/usr/bin:/bin:$HOME/.local/bin:$PATH"
export TZ=America/New_York
LOG=/home/box/logs/btc-window-record-watch.log
mkdir -p "$(dirname "$LOG")"
stamp=/tmp/btc-window-record.dispatch
exec 9>/tmp/btc-window-record.lock
flock -n 9 || { echo "$(date '+%Y-%m-%d %H:%M:%S %Z') already running" >>"$LOG"; exit 0; }

{
  echo "$(date '+%Y-%m-%d %H:%M:%S %Z') check"
  repo=jbozarth206/btc-window-dashboard
  # skip if a run is in flight or was created <8 min ago
  js=$(gh run list -R "$repo" --workflow record.yml --limit 3 --json status,createdAt,event,databaseId 2>&1) || { echo "gh list failed: $js"; exit 0; }
  python3 - "$js" <<'PY' || exit 0
import json,sys,datetime
runs=json.loads(sys.argv[1])
now=datetime.datetime.now(datetime.timezone.utc)
for r in runs:
    st=r.get("status") or ""
    if st in ("in_progress","queued","pending","waiting"):
        print(f"skip: run {r.get('databaseId')} is {st}"); sys.exit(2)
    created=datetime.datetime.fromisoformat(r["createdAt"].replace("Z","+00:00"))
    age=(now-created).total_seconds()
    if age < 8*60:
        print(f"skip: run {r.get('databaseId')} ({r.get('event')}) is {int(age)}s old"); sys.exit(2)
sys.exit(0)
PY
  echo "dispatching record"
  gh workflow run record.yml -R "$repo" && date +%s >"$stamp" && echo "dispatched ok"
} >>"$LOG" 2>&1
