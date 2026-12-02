#!/usr/bin/env bash
# Commit whatever changed in the checked-out data branch (ghdata/) and push, retrying on races.
set -u
cd ghdata
git config user.name "btc-window-bot"
git config user.email "btc-window-bot@users.noreply.github.com"
git add -A
if git diff --cached --quiet; then echo "no data changes"; exit 0; fi
git commit -q -m "$1 $(date -u +%Y-%m-%dT%H:%MZ)"
for i in 1 2 3 4; do
  git push -q origin HEAD:data && { echo "pushed"; exit 0; }
  git pull -q --rebase origin data || true
  sleep $((i * 3))
done
echo "push failed" >&2; exit 1
