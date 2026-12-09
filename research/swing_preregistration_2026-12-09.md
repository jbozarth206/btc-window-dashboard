# Pre-registration: bigger-payoff ideas (written Dec 9 2026 ~5:20 AM ET, BEFORE any of them was tested)

Paper only. 9 ideas, fixed rules (no tuning after seeing results). Bonferroni across 9: z = 2.77 (two-sided 5%).

Common rules
* Quotes: Kalshi 1-min candle close bid/ask at the decision minute ("logged fill"), and the close one minute later ("+1 min fill").
  Exits: sell at the bid close of the trigger minute (logged) / one minute later (+1 min).
* Fees: Kalshi's exact taker fee 0.07*p*(1-p) per contract rounded UP to the centicent, on EVERY leg (entry and any exit). No maker fees.
* 1 contract flat; separately a $100 paper bankroll with quarter-Kelly sizing (cap 5% of bankroll per trade) using the rule's own probability.
* Walk-forward / out-of-sample: KXBTC15M from 28 days after the first stored window (Sep 28 2026) to Dec 8; the last 21 days are the holdout.
  Rules with a fitted part (I4) are refit each ET midnight on the prior 28 days of settled windows only.
* Pass bar (to enter the forward test, max 3): net > 0 in discovery AND in the holdout, at BOTH fill assumptions, with >= 30 discovery trades and >= 15 holdout trades. No lowering.
* Report: trades, hit, net, avg, 95% CI, avg win, avg loss, break-even hit, max drawdown, longest losing streak, Kelly bankroll.

Ideas
I1 longshot_dist5   KXBTC15M min 5: if a side's ask is 5-45c and the distance model's P(side) - ask >= 5c, buy that side; hold to settlement.
I2 fav_vs_longshot  KXBTC15M min 5: if a side's ask is 5-20c, buy the OTHER side (tests the favourite-longshot bias, no model); hold.
I3 early_mom2       KXBTC15M min 2: buy the side the distance model favours if its ask <= 60c and P - ask >= 5c; hold.
I4 early_cal2       KXBTC15M min 2: P = sigmoid(logit(mid) + a + b*logit(p_dist)), refit nightly (28d), abstain unless 7-day validation log-loss beats the market by 0.0005; buy a side with ask <= 60c and P - ask >= 4c; hold.
I5 fade_spike       KXBTC15M: first minute 3..6 where a side's ask >= 80c -> buy the other side if its ask is 5-25c; no model; hold.
I6 swing_early      I3 entry; sell at the bid when bid >= entry + 15c (take profit) or bid <= entry - 20c (stop), checked minutes 3..14; else hold.
I7 longshot_double  I1 entry; sell at the bid when bid >= 2 x entry (minutes 6..14); else hold.
I8 btcd_hourly      KXBTCD hourly above/below, 30 min before close: P(above K) = Phi(ln(S/K) / (sigma*sqrt(tau))) with sigma from trailing 2h of 1-min Coinbase log returns,
                    tau = 30.5 min; among strikes where a side's ask is 5-45c buy the single best side if P(side) - ask >= 5c; hold. (Data from Oct 9 on: older markets moved to Kalshi's historical archive.)
I9 eth15m_longshot  I1's rule on KXETH15M with Coinbase ETH-USD.
