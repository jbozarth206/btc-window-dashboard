# data branch

Machine-written JSON from the `record` GitHub Actions workflow. PAPER TRADING ONLY. Don't edit by hand.

- `forward/start.json`    forward-test start time + hash of the frozen strategy rules
- `forward/trades.jsonl`  append-only, hash-chained forward paper trades (one row per window x strategy)
- `forward/summary.json`  compact summary (stable URL for checking progress)
- `live/current.json`     snapshot of the active Kalshi window
- `history/*.json`        recent results, time-of-day patterns (daily)
- `backtest/summary.json` 30-day replay backtest (daily)
