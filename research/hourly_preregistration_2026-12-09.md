# Pre-registration: hourly KXBTCD "buy NO at 20-40c" forward paper test  (written 2026-12-09, before its start)

Paper trading only. Public data, no keys, no orders. Existing strategies, their rules and logs are untouched.
Authorised by the owner's instruction (pt10u, "do whatever you have to ... help and teach it to trade profitably"), then confirmed as
"set up the forward paper test of the hourly lead".

## Where the idea came from (honest status)
It was NOT one of the 9 ideas pre-registered earlier today (all 9 failed; research/swing_preregistration_2026-12-09.md). It was spotted
afterwards in the same KXBTCD data (Oct 9 - Dec 8): 30 min before the close, "above" strikes priced 20-40c settled YES a bit less often than
priced. So the backtest numbers below are in-sample for the idea itself. Only the forward test counts as evidence.

## Rule (exact; code = btcwin/hourly.py, parameters = hourly_strategies.json)
- Market family: KXBTCD hourly "BTC above strike" events (YES iff the settlement value is above the strike; strikes every $100).
- Decision time d = event close - 30 minutes. The quote is the 1-minute candle ending at d (carried forward at most 4 minutes; never after d).
- Candidate strike: YES ask between 20 and 40 cents inclusive (strike_type "greater" only).
- **hr_no2040**: buy 1 NO contract at the NO ask (= 1 - YES bid) in EVERY candidate strike of the event; hold to Kalshi's official result.
- **hr_no2040_1pe**: same, but at most ONE trade per event: the candidate whose YES ask is closest to 30c (tie -> lower strike).
- Fees: Kalshi taker fee 0.07 * p * (1-p) per contract, rounded up to the centicent, on the NO price paid. No maker orders assumed.
- Second fill ("+1 min"): NO ask one minute after d, same fee rule. The main P&L is the logged fill; the +1 min fill is shown beside it.
- Spot (BTC-USD, Coinbase, 1-minute close before d) is used ONLY to decide which strikes to download candles for (within $1,500); it never
  changes which strikes qualify.
- Start: first decision time **2026-12-09 06:30 ET** (event closing 07:00 ET) for both ids (hourly_strategies.json: start_decision_ts).
  Events whose decision time is earlier are never traded. If the recorder is late, a decision is rebuilt from candles truncated at d (no look-ahead).
- Settlement: Kalshi's official market result only.
- Logging: hourly/trades.jsonl on the data branch, append-only, hash-chained; hourly/live.jsonl keeps a live quote snapshot taken at the next
  tick after d (observational: compares the candle replay with a live quote; never used to pick or price a trade).

## Reporting rules (fixed now)
- Per id: trades, events, hit vs break-even hit, avg win $, avg loss $, net, max drawdown, longest losing streak, at both fills.
- 95% CI of the mean net per trade uses errors clustered by hourly event (strikes of one event are correlated); shown only with >= 10 events.
- Backtest reference (research/hourly_reference_2026-12-09.json, labelled BACKTEST on the card): Oct 9 - Nov 17 and the last 21 days (Nov 18 - Dec 8).
- A real conclusion needs far more than a week: at ~24 events/day the 1-per-event id needs roughly 3-4 weeks before its CI can exclude zero
  if the true edge is ~2c/trade. No early declaration of success; no change of rule; failure is reported as plainly as success.
- Payoff shape (known in advance): wins are ~+26c, losses ~-72c, hit rate ~75%. This is NOT a big-swing strategy; it is a small-edge one.
