"""Baseline models + paper-trade bookkeeping. PAPER ONLY: nothing here places an order.

The market resolves YES ("up") if the 60s-average BRTI before the window closes is >= the
60s-average BRTI before it opened.  We can't see BRTI, but Coinbase 1-minute data is a close
proxy, and the *difference* between "now" and "the open average" cancels the exchange basis:

    d = price_now - avg(Coinbase, the minute before open)          ($ above/below the open level)

Models (each returns P(up)):
  dist  : Phi( d / (sigma * sqrt(tau + 0.33)) )  distance-to-strike vs. the volatility left to run
  mom   : Phi( 0.5 * (last-3-min move) / (sigma * sqrt(3)) )        pure momentum continuation
  blend : Phi( z_dist + 0.5 * z_mom )                               distance + momentum
sigma = std-dev of 1-minute price changes over the trailing 2 hours, tau = minutes left.
"""
import math
from statistics import NormalDist, pstdev

from . import config

_N = NormalDist()
MODELS = ("dist", "mom", "blend")
MODEL_LABELS = {
    "dist": "Distance-to-strike (vol-scaled)",
    "mom": "3-min momentum",
    "blend": "Distance + momentum",
}


def fee(price):
    """Kalshi taker fee per contract, rounded up to the cent (approximation of the public schedule)."""
    if price is None or price <= 0 or price >= 1:
        return 0.0
    return math.ceil(round(config.FEE_RATE * price * (1 - price) * 100, 6)) / 100


def clamp(p):
    return min(0.99, max(0.01, p))


def sigma_from_closes(closes):
    """Std-dev of 1-minute changes from an ordered list of 1-minute closes."""
    diffs = [b - a for a, b in zip(closes, closes[1:])]
    if len(diffs) < 20:
        return None
    s = pstdev(diffs)
    return s if s > 0 else None


def predict(d, sigma, tau_min, mom, mom_n=3):
    """-> {model: P(up)}.  d and mom in dollars, tau in minutes."""
    tau = max(tau_min, 0.05)
    z_dist = d / (sigma * math.sqrt(tau + 0.33))
    z_mom = mom / (sigma * math.sqrt(mom_n))
    return {
        "dist": clamp(_N.cdf(z_dist)),
        "mom": clamp(_N.cdf(0.5 * z_mom)),
        "blend": clamp(_N.cdf(z_dist + 0.5 * z_mom)),
    }


def make_trade(p_up, yes_bid, yes_ask):
    """The paper call: buy YES at the ask if p_up >= 0.5 else buy NO at its ask. -> dict or None."""
    if yes_ask is None or yes_bid is None:
        return None
    if p_up >= 0.5:
        side, entry, p_side = "YES", yes_ask, p_up
    else:
        side, entry, p_side = "NO", 1.0 - yes_bid, 1.0 - p_up
    if not (0.01 <= entry <= 0.99):
        return None
    return {
        "side": side, "entry": round(entry, 4), "edge": round(p_side - entry, 4),
        "fee": fee(entry), "p_mkt": round((yes_bid + yes_ask) / 2, 4),
    }


def settle_trade(side, entry, fee_paid, result):
    """-> (win, pnl_gross, pnl_net) for 1 contract."""
    win = (side == "YES" and result == "yes") or (side == "NO" and result == "no")
    gross = (1.0 - entry) if win else -entry
    return int(win), round(gross, 4), round(gross - fee_paid, 4)


# ---------- candle-based evaluation (backfill / backtest) ----------

def _candle_maps(con, lo_ts, hi_ts):
    rows = con.execute("SELECT ts,o,c FROM spot_1m WHERE ts>=? AND ts<=? ORDER BY ts", (lo_ts, hi_ts)).fetchall()
    return {r["ts"]: (r["o"], r["c"]) for r in rows}


def spot_context(cm, t):
    """Price at time t = close of the candle that started at t-60."""
    v = cm.get(t - 60)
    return v[1] if v else None


def open_average(cm, open_ts):
    v = cm.get(open_ts - 60)
    return (v[0] + v[1]) / 2 if v else None


def trailing_sigma(cm, t, minutes=120):
    closes = []
    for k in range(minutes, 0, -1):
        v = cm.get(t - 60 * k)
        if v:
            closes.append(v[1])
        else:
            closes.append(None)
    # only use consecutive pairs
    diffs = [b - a for a, b in zip(closes, closes[1:]) if a is not None and b is not None]
    if len(diffs) < 20:
        return None
    s = pstdev(diffs)
    return s if s > 0 else None


def evaluate_window(con, w, minutes=None):
    """Compute paper calls for one settled window from stored candles. Returns count of rows written."""
    minutes = minutes or config.DECISION_MINS
    open_ts, close_ts = w["open_ts"], w["close_ts"]
    cm = _candle_maps(con, open_ts - 60 * 125, close_ts)
    a_open = open_average(cm, open_ts)
    # proxy agreement (Coinbase 1-min avg vs official result)
    a_close = open_average(cm, close_ts)
    cb_agree = None
    if a_open is not None and a_close is not None and w["result"] in ("yes", "no"):
        cb_agree = int((a_close >= a_open) == (w["result"] == "yes"))
    kb = {r["end_ts"]: r for r in con.execute("SELECT * FROM kbars WHERE ticker=?", (w["ticker"],))}
    yes_open = None
    k1 = kb.get(open_ts + 60)
    if k1 and k1["yes_bid"] is not None and k1["yes_ask"] is not None:
        yes_open = round((k1["yes_bid"] + k1["yes_ask"]) / 2, 4)
    n = 0
    if a_open is not None:
        for e in minutes:
            t = open_ts + 60 * e
            k = kb.get(t)
            px = spot_context(cm, t)
            if not k or px is None:
                continue
            sg = trailing_sigma(cm, t)
            if sg is None:
                continue
            n_mom = min(3, e)
            px_prev = spot_context(cm, t - 60 * n_mom)
            mom = (px - px_prev) if px_prev is not None else 0.0
            d = px - a_open
            probs = predict(d, sg, config.WINDOW_MIN - e, mom, n_mom)
            for model, p in probs.items():
                tr = make_trade(p, k["yes_bid"], k["yes_ask"])
                if not tr:
                    continue
                win, gross, net = settle_trade(tr["side"], tr["entry"], tr["fee"], w["result"])
                con.execute(
                    "INSERT OR IGNORE INTO paper(ticker,model,minute,source,decided_ts,side,p_model,p_mkt,entry,edge,fee,"
                    "dist,sigma,result,win,pnl,pnl_net) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (w["ticker"], model, e, "backfill", t, tr["side"], round(p, 4), tr["p_mkt"], tr["entry"], tr["edge"],
                     tr["fee"], round(d, 2), round(sg, 2), w["result"], win, gross, net))
                n += 1
    con.execute(
        "UPDATE windows SET evaluated=?, cb_agree=COALESCE(cb_agree,?), yes_open=COALESCE(yes_open,?) WHERE ticker=?",
        (1 if n else 2, cb_agree, yes_open, w["ticker"]))
    return n
