# BTC // KXBTC15M — window recorder, paper-trading model & dashboard

> **PAPER TRADING ONLY.** This project never places an order. It has no Kalshi account, no API keys and no
> money anywhere near it. It reads Kalshi's **public** market data and free public BTC prices, records them,
> and shows what a simple model *would* have done.

![desktop](screenshots/desktop-1920x1080.png)

It records Kalshi's **"BTC price up in next 15 mins?"** markets (series `KXBTC15M`) 24/7: every window's
target price, yes/no bid & ask, the market's implied chance of "up", and live BTC from four exchanges. When a
window settles it stores the result. A dark web dashboard shows it live, and a baseline model makes a paper
call every window so you can see paper P&L, hit rate and calibration versus the market.

**Zero dependencies.** Pure Python 3.9+ standard library (SQLite for storage). Nothing to `pip install`,
no Node, no build step. Works on Windows, macOS, Linux and a Raspberry Pi.


---

## 0. Phone version (free, from anywhere): GitHub Pages + GitHub Actions

Live app: **https://jbozarth206.github.io/btc-window-dashboard/**  (Add to Home Screen on iPhone: Share → Add to Home Screen.)

Kalshi's API refuses browser (CORS) requests from any site except kalshi.com, so a phone web page cannot read Kalshi
directly. The design therefore splits the work:

| Piece | Where it runs | Refresh |
|---|---|---|
| BTC price (Coinbase/Kraken/Gemini), countdown, live model P(up), chart | **In the phone's browser** | every 4 s |
| Kalshi target price + market quote snapshot, results | **GitHub Actions** → JSON on the `data` branch | every ~10 min (GitHub cron may be late) |
| **Forward paper-test log** (frozen rules, append-only, hash-chained) | GitHub Actions | every ~10 min |
| History (time-of-day charts) + 30-day backtest | GitHub Actions | daily |

The PWA (`docs/`, served by Pages) reads the JSON from
`https://raw.githubusercontent.com/jbozarth206/btc-window-dashboard/data/...`. No keys or secrets exist anywhere; the
workflow uses only the built-in `GITHUB_TOKEN` to commit JSON to the `data` branch.

**Forward test.** `strategies.json` is frozen; `forward/start.json` stores its hash and the start time. Only windows that
open after the start count. Each is logged once, after it settles, by replaying Kalshi's 1-minute quote candles and
Coinbase's 1-minute candles *truncated at the decision minute* (unit-tested: future candles can't change a decision).
Rows go to `forward/trades.jsonl` (append-only, each row hash-chained to the previous one; git history is the audit
trail). Compact summary: `forward/summary.json`. Strategies: default (distance model, minute 5, every window),
min-5 / min-10 / min-12 edge ≥ 3¢ filters, and a control that just buys the market favorite.
A window logs as `no_quote` when the quote is missing *or* the entry price would be above 99¢ (no trade is possible there).
Changing the rules after the start makes the logger refuse to run - restart deliberately by deleting `forward/` on the data branch.

**Self-learning strategy (`learn`, added Dec 2, 2026).** A 6th forward strategy retunes once per America/New_York day
(first daily job after midnight ET) by maximizing fee-adjusted net P&L over the trailing 14 days of windows that had
already settled before the retune (grid: model dist/favorite × decision minute 5/8/10/12 × min edge none/1/2/3/5¢).
Guard: a parameter set needs >= 100 trades in the tuning sample, otherwise the fallback (dist @ minute 10, edge >= 3¢).
It has its own start time (`learn/start.json`), an append-only params history (`learn/params.json`), and every forward row
records the params used (`par`, `pd`). The five frozen strategies and their hash are untouched. A 30-day walk-forward
reference (retune each day on the prior 14 days, trade that day) is in `learn/walkforward.json` and is labeled BACKTEST.
Unit tests (`tests/test_model.py`) cover: future windows can't change a choice, the settle lag, the min-trades guard, params
in effect never come from a later entry, and walk-forward days don't depend on later days.

Stable summary URL: `https://raw.githubusercontent.com/jbozarth206/btc-window-dashboard/data/forward/summary.json`
(GitHub's CDN may cache it up to ~5 min).

Limits: GitHub scheduled workflows are best-effort and on this repo the `schedule` event did not fire at all for many
hours, so a cron/loop on the project box also dispatches the same workflow every ~10 minutes (best effort: the box only runs it while it is awake). Missed windows are still
logged on the next run because replay uses 1-minute candles, and `coverage.missed` is wall-clock (elapsed vs logged),
so gaps are visible; the market quote in the app is a
snapshot, not tick-level; if the repo is inactive for 60 days GitHub pauses schedules (the bot's commits count as activity).

---

## 1. Run it (2 minutes)

```bash
cd btc-window-dashboard
python3 run.py            # Windows: python run.py
```

Open **http://localhost:8787**. That's it.

What happens on first start:

| Step | What | Time |
|---|---|---|
| 1 | Recorder starts logging a sample every 5 s | instant |
| 2 | Backfills **every settled `KXBTC15M` window** from Kalshi (live API + the historical archive back to Dec 2025, ~33,000 windows) | ~10 s |
| 3 | Downloads 30 days of Coinbase 1-minute candles (≈144 small requests) | ~30 s |
| 4 | Downloads Kalshi 1-minute price candles for each of the last 30 days' ~2,900 windows and runs the model on each (the backtest) | ~2-5 min |

So the time-of-day charts and the backtest are populated from the first minute, while the live recording
(the 7-day goal) starts from zero. Run with `python3 run.py --no-web` for a headless logger, or
`python3 run.py --no-record` to open the dashboard on an existing database.

Tests: `python3 -m unittest discover -s tests -v` (no network needed).

### Settings (environment variables, all optional)

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8787` | Dashboard port |
| `HOST` | `127.0.0.1` | Set `0.0.0.0` to view from your phone/other computers on your LAN |
| `DATA_DIR` | `./data` | Where `btcwin.sqlite3` lives |
| `RECORD_INTERVAL` | `5` | Seconds between samples (5-10 is plenty) |
| `BACKFILL_DAYS` | `30` | Days of candles used for the backtest (more = longer first-run download) |
| `DECISION_MIN` | `5` | The paper call is made this many minutes into each window |
| `PRIMARY_MODEL` | `dist` | `dist`, `mom` or `blend` — which model drives the main numbers |
| `MIN_EDGE` | `0.03` | "Edge-filtered" trades need model probability − price ≥ this (3¢) |
| `GOAL_DAYS` | `7` | Recording-goal progress bar |
| `TZ_NAME` | *your PC's timezone* | e.g. `America/New_York` for the time-of-day charts |
| `KALSHI_BASE` | `https://api.elections.kalshi.com/trade-api/v2` | Kalshi public API base (checked against docs.kalshi.com, Dec 2026) |

Example: `HOST=0.0.0.0 PORT=8080 TZ_NAME=America/New_York python3 run.py`

---

## 2. What the dashboard shows

* **Header** — live BTC "stand-in" price (median of Coinbase, Kraken, Bitstamp, Gemini), countdown to the
  window close, what a YES (up) contract costs and the market's chance of up, local clock, recorder status.
* **BTC LIVE chart** — price line, the window's **target** (strike) in amber, past windows shaded green/red
  (▲ up / ▼ down). Chips under it show distance to target, the model's current P(up) vs the market's, and
  the paper call once it's made.
* **Scoreboard** — windows recorded, % up, model hit rate (next to "just buy the market favourite"), paper
  P&L, how often our stand-in agrees with Kalshi's official result, and the average dollar gap at close.
* **Recording goal** — progress toward 7 days of logged rows (counts rows actually written, so gaps don't count).
* **Results grid** — latest 35 windows: green = went up, red = went down, big number = yes price (¢) near the
  open, small number = paper P&L of the model's call, ✓/✗ = call right/wrong.
* **When does it go up?** — ring chart (angle = time of day, one ring per weekday, spikes = distance of the
  up-rate from 50%) plus up-rate by hour and by weekday, with a grey band showing how much a *fair coin*
  would wobble at that sample size. (Spoiler: nearly everything sits inside the band.)
* **Paper model / backtest** — cumulative paper P&L for three models, calibration of model vs market,
  leaderboard, and a sensitivity table by decision time.
* **Recorder** — each feed live/dead with its price, rows logged, last write, backfill status.

Mobile: the page collapses to a single column (add it to your iPhone home screen if you like).

---

## 3. How it works

**Data sources (all free, no keys)**

* Kalshi public market data: `GET /markets?series_ticker=KXBTC15M&status=open` (active window),
  `GET /markets/{ticker}` (fresh quote every sample), `GET /markets?status=settled` and
  `GET /historical/markets` (history), `.../candlesticks` (1-minute bid/ask history).
  Both `api.elections.kalshi.com` and `external-api.kalshi.com` are documented bases.
* BTC spot: Coinbase, Kraken, Bitstamp and Gemini public tickers, plus Coinbase 1-minute candles.
* There is **no 30-minute up/down series**. Kalshi's hourly BTC products (`KXBTCD` above/below, `KXBTC`
  range) are strike *ladders*, not a single up/down market, so they're not recorded here.

**A window** opens at :00/:15/:30/:45. Its target (`floor_strike`) is the CF Benchmarks BRTI averaged over the
60 s before the open; it resolves **YES if the 60 s BRTI average before the close is ≥ the target**. The next
window's target equals the previous window's final value (verified: 30,472 of 30,473 stored results match
`final ≥ strike`).

**Stand-in index.** BRTI itself is licensed, so we use the median of four exchanges. In the live recorder
the "stand-in agrees" tile applies Kalshi's exact rule to our own prices and compares with the official
result, and "stand-in gap" is the average dollar difference at close. For backfilled windows a
Coinbase 1-minute proxy is used (it agrees with the official result ~96-97% of the time).

**Models** (`btcwin/model.py`) — each returns P(up) at the decision minute:

| Model | Idea |
|---|---|
| `dist` (default) | Distance from the open level vs the volatility still to come: `Φ(d / (σ·√(τ+⅓)))`, `d` = price now − Coinbase average of the minute before open (the exchange-vs-BRTI basis cancels out), σ = 2-hour std-dev of 1-minute moves, τ = minutes left |
| `mom` | 3-minute momentum continuation |
| `blend` | distance + momentum |

**Paper trades.** At minute `DECISION_MIN` (default 5) each model makes a call: if P(up) ≥ 50% buy **YES at
the ask**, else buy **NO at its ask**, 1 contract, **entry at the real market price at that moment**. P&L is
`1 − price` if right, `−price` if wrong, minus Kalshi's taker fee (≈ `⌈7% × p × (1−p)⌉` per contract —
close to the public schedule; check Kalshi's fee page). "Edge-filtered" shows only trades where
model probability − price ≥ 3¢. **Calibration** bins P(up) and compares with how often "up" actually
happened — for the model and for the market's implied probability.

Live windows get their call from live ticks in real time; backfilled windows are replayed from stored
1-minute candles (decision uses the candle close at that minute). Both paths share the same model code.

**Storage** (`data/btcwin.sqlite3`, WAL mode — safe to copy while running): `ticks` (every sample),
`windows` (one row per window incl. result), `paper` (every paper call), `spot_1m` / `kbars` (candles used
by the backtest). Live ticks are roughly 17,000 rows/day ≈ 2-3 MB/day; the 30-day backtest data adds ~25 MB.

**JSON API** (same port): `/api/state`, `/api/chart?minutes=90`, `/api/scoreboard`, `/api/results?n=35`,
`/api/patterns`, `/api/backtest?minute=5` — handy if you want to chart it elsewhere.

---

## 4. Keep it running 24/7

Pick one. The recorder only records while the computer is **on and awake**, so disable sleep.

### Raspberry Pi (recommended: cheap, silent, always on)

```bash
# Raspberry Pi OS already has Python 3. Copy the folder to the Pi, then:
cd ~/btc-window-dashboard
python3 run.py                      # quick test
sudo cp deploy/btc-window.service /etc/systemd/system/
sudo nano /etc/systemd/system/btc-window.service   # set User= and the 2 paths if yours differ
sudo systemctl daemon-reload
sudo systemctl enable --now btc-window
journalctl -u btc-window -f         # live log: you'll see "SETTLED ..." and "PAPER CALL ..." lines
```

* It listens on all interfaces (`HOST=0.0.0.0` in the unit). Open `http://<pi-ip>:8787` from your phone/PC.
  There is **no login** — keep it on your home network (or use Tailscale); never port-forward it.
* Wall display on the Pi's own screen: `deploy/kiosk.sh` launches Chromium full-screen.
* SD cards wear out under constant writes; for a multi-month run put `DATA_DIR` on a USB SSD/stick.
* A Pi 3 or newer is plenty (the recorder idles; the first backtest takes a few minutes).

### Windows or macOS with pm2

```bash
npm install -g pm2
pm2 start deploy/ecosystem.config.js
pm2 save
pm2 startup          # run the command it prints so it restarts after reboot
pm2 logs btc-window
```

(pm2 just supervises the Python process.) Alternatives: Windows **Task Scheduler** → "At startup" →
`python C:\path\run.py`; macOS **launchd** or simply `caffeinate -i python3 run.py` in a terminal.
Turn off sleep (Windows: Power & sleep → Never; macOS: `sudo pmset -a sleep 0`).

### Is it healthy?

* Header pill says **RECORDER LIVE** (amber = a feed is down, red = no recent writes).
* Recorder panel: "last write" stays under ~5 s, "rows logged" climbs ~17,000/day.
* If your computer sleeps or loses internet, the recorder just resumes and unsettled windows are settled on
  the next start; the gap is simply not counted toward the 7-day goal.

---

## 4b. Technical-analysis bots (paper only)

`btcwin/ta.py` computes classic day-trading indicators on Coinbase 1-minute BTC candles, using only candles that had **closed before the decision minute** (tests poison future bars to prove it):
RSI, MACD, EMA 9/21 and SMA 20/50 crosses, Bollinger bands + squeeze, VWAP distance, ATR / volatility regime, Stochastic, momentum (ROC), volume spikes,
Fibonacci retracement (38.2/50/61.8 % of the last swing), swing support/resistance, and chart patterns from pivot geometry
(higher-highs/lower-lows structure, rising/falling wedge, bull/bear flag, double top/bottom). Each one is a "signal" that says UP or DOWN.

* **Single signals** are calibrated against the market: `P(up) = sigmoid(logit(market mid) + a + b*signal)`, fit nightly, trade only in the signal's direction and only if P beats the Kalshi ask by >= 3 cents (same fee/fill rules as everything else, minute 5).
* **TA ensemble**: ridge logistic regression on all 21 features + all 20 signals + the distance model, offset by the market price; lambda picked on the last 7 training days; **abstains** for the day if it cannot beat the market's own log-loss on that validation week.
* **Research** (`python -m btcwin.ta_research --db data/research.sqlite3 --out research/ta_backtest_2026-12-02.json`): 91 days of data, walk-forward by ET day (each day traded with models fit on the prior 28 days only), 64 out-of-sample days. The last 21 days are a holdout. A signal goes forward only if it was positive in discovery (>= 30 trades) **and** the holdout (>= 15 trades); max 3.
* **Multiple testing:** 21 strategies were tested, so ~1 will look "significant" at 95 % by luck. The table shows a Bonferroni-style interval; nothing passed it. The forward test is the real check.
* Result on 2026-12-02: only **ATR breakout** passed the rule; it and the ensemble (which lost in the backtest - it is kept as the honest "learn everything" baseline) are forward-tested from 8:30 PM ET Dec 2 as `ta_atr_breakout` and `ta_ens`. Trend-following signals (MACD/EMA/SMA/VWAP trend, wedge, S/R break) never reached a 3c edge - their fitted effect was <= 0, i.e. the market price already contains them.
* Forward plumbing: `ta_strategies.json` (frozen once started), `data:ta/models.json` (append-only nightly fits), `data:ta/start.json`, `data:ta/backtest.json`. Rows go into the same hash-chained `forward/trades.jsonl`. The original 5 strategies and `learn` are untouched.

## 4c. Adversarial review (Dec 8, 2026) - what was checked and changed

Full findings: the **ADVERSARIAL REVIEW** card in the app (`docs/review.json`); research: `python -m btcwin.review_research --db <db> --out research/review_2026-12-08.json`.

* **Integrity:** the hash chain is intact and there are no duplicates. All 641 results, strikes and finals match Kalshi's official records. An independent re-implementation, cut off at the decision minute, reproduced all 2,351 frozen decisions exactly. Learn/TA trades only ever used settings fitted before the window opened.
* **Fills/fees:** KXBTC15M is fee_type `quadratic`, multiplier 1, no maker fee. We round the fee up to the cent (Kalshi's 1-contract table / FCM accounts). Direct accounts are rounded to 1/100c, so our P&L is slightly conservative. The spread was always 1c. A **reality check** (`forward/realism.jsonl`, a separate append-only file; `trades.jsonl` is never edited) re-prices every trade at the ask one minute later and with the exact fee.
* **Fixes:**
  - A failed or empty data fetch now defers the window (retried for up to 48 h) instead of logging a permanent `no_quote`/`no_data`.
  - Coverage counts the windows Kalshi actually listed. Its Thursday 3-5 AM ET maintenance is not a gap.
  - TA day stepping is now DST-safe.
  - A **RECORDER HEALTH** watchdog in the app uses run history in `meta.json` and `summary.health`, and turns red when data is more than 45 min old.
* **Scheduling, corrected:** GitHub's schedule *does* fire on this repo, but only every ~6-13 h (14 runs Dec 3-8). The box poller only runs while the box is awake, and it was gone from Dec 3 evening until it was restarted on Dec 8. Results back-fill, so no window was lost, but the app lagged.
* **New strategies:** none. Three ideas were declared in advance (an abstaining learner, a market-anchored calibration, a volatility-regime filter). All three failed the 72-day walk-forward test (it needs a positive net in discovery and in the last 21 days, at both fills).

## 4d. Bigger-payoff ideas (Dec 9, 2026) - pre-registered, none passed

`research/swing_preregistration_2026-12-09.md` lists 9 ideas, written and committed (c793e65) before any of them was tested: longshot buys, the reverse favourite bet, early-minute entries, fading spikes, selling before settlement (fees on both trades), KXBTCD hourly price levels, and KXETH15M. The quarter-Kelly $100 bankroll was reported for each.
Run with `python -m btcwin.swing_research --btc <db> --eth <db> --btcd <db> --out research/swing_2026-12-09.json` (fetcher: public Kalshi and Coinbase data only).
None was positive both before and during the 21-day holdout at both fill assumptions, so **no new forward strategies were added**. Results are in the app's BIGGER-PAYOFF card (`docs/swing.json`).

## 4e. Hourly lead forward test (Dec 9, 2026) - `hr_no2040`, `hr_no2040_1pe`

Pre-registered in `research/hourly_preregistration_2026-12-09.md` + `hourly_strategies.json` (commit e63e5a4), before the first decision at 06:30 ET.
KXBTCD hourly markets, 30 min before close: buy 1 NO at the NO ask in strikes whose YES ask is 20-40c (`hr_no2040`: every such strike; `hr_no2040_1pe`: the one closest to 30c). Hold to Kalshi's official result; exact fees.
The tick (`btcwin/hourly.py`, called at the end of `ghrun tick`, failures isolated) logs each settled hourly event once to `hourly/trades.jsonl` (append-only, hash-chained) by replaying 1-min candles truncated at the decision time, so a missed tick is backfilled with no look-ahead. `hourly/live.jsonl` stores a live-quote snapshot taken at the first tick after the decision (observational only). `hourly/summary.json` feeds the HOURLY LEAD card (payoff profile, event-clustered 95% CI, +1 min fill, backtest reference `docs/hourly_reference.json`).
The idea was found in the same data after the 9 swing ideas failed, so its backtest is in-sample; only the forward rows are evidence. Wins ~+26c, losses ~-72c: small edge, not a big-swing strategy.
Box robustness: `scripts/box/btc-window-watchdog.sh` (installed as `/home/box/bin/btc-window-watchdog.sh`) restarts cron and the dispatch poller if they are dead; cron runs it every minute and at @reboot, and `~/.profile`/`~/.bashrc` run it on any new shell. The box has no init system, so after a full box restart it comes back at the next shell/session start.

## 5. Limits, quirks & honesty

* **15-minute BTC direction is close to a coin flip.** Across ~33,000 settled windows the up-rate is
  ~49.7%, and in the data I tested with, none of the 24 hours or 7 weekdays falls outside the 95% noise band of a fair coin. A
  simple model gets the *direction* right ~70% of the time by minute 5 — but so does just buying the
  market favourite, because **the market already prices in exactly that information** (the calibration
  chart hugs the diagonal). Our model's accuracy is real but it is not an *edge*.
* **Fees and spread matter more than any signal here.** Buying at the ask and paying Kalshi's taker fee costs
  a few cents per contract on a contract worth $0-$1; in the backtest every model's paper P&L is negative once
  fees are included. "Edge-filtered" trades are roughly break-even at minute 5 (495 trades, +$0.97 total). A couple of
  later decision minutes show small positives (e.g. minute 10: 264 trades, +$6.66) but with a few hundred
  trades at ~45¢ risk each that is well inside random noise — a result like that needs months of *live*
  paper trading before it means anything.
* **The backtest is optimistic in several ways**: one contract with no price impact, entry at the candle's
  closing ask (real fills can be worse or unavailable), a Coinbase proxy instead of BRTI, no outages, and
  the parameters (decision minute, model form) were fixed before looking but you can see all of them in the
  sensitivity table, so don't cherry-pick the best cell. Treat any positive number with suspicion.
* The recorder only has live data from the day you start it. History comes from Kalshi's archive plus
  candle data, which is **minute-level**, not tick-level.
* **API limits.** No key is used. Kalshi's public endpoints are rate-limited separately for unauthenticated
  use (the docs don't publish a number); the recorder makes about 1-2 Kalshi requests per 5 s and the
  backfill uses 4 parallel requests with exponential back-off on HTTP 429. Kalshi notes that responses can
  lag the exchange by a few seconds. Coinbase's candle endpoint returns max 300 candles per call.
* Kalshi's market data model evolves (field names, e.g. `*_dollars`); `btcwin/kalshi.py` is the only file
  that parses it. The docs are at <https://docs.kalshi.com>.
* Data and prices are for research; this is not financial advice. If you ever *do* trade real money on
  anything, size it as money you can lose — that is a separate decision this project deliberately doesn't
  make for you.

---

## 6. Files

```
run.py                   starts recorder + backfill + web server
btcwin/config.py         settings (env vars)
btcwin/kalshi.py         Kalshi public API client (markets, history, candles)
btcwin/feeds.py          Coinbase / Kraken / Bitstamp / Gemini spot feeds
btcwin/recorder.py       the 5 s loop: log, settle windows, make the live paper call
btcwin/backfill.py       history + candles + backtest evaluation
btcwin/model.py          the three baseline models, fees, paper-trade maths
btcwin/stats.py          queries behind the dashboard
btcwin/server.py         stdlib HTTP server + JSON API
web/                     the dashboard (HTML/CSS/JS + canvas, no libraries, works offline)
deploy/                  systemd unit, pm2 config, Pi kiosk script
scripts/screenshot.sh    headless Chrome screenshots (desktop + mobile)
tests/                   unit tests (stdlib unittest)
```
