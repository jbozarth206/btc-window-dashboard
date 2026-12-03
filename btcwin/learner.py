"""Self-learning paper strategy ("learn").  PAPER TRADING ONLY - nothing here places an order.

Once per ET day the daily job re-picks (model, decision minute, min edge) by maximizing fee-adjusted net P&L
over the trailing LOOKBACK days of windows that had ALREADY SETTLED before the retune moment.  Forward windows are
then traded with whichever parameter set was in effect when the window opened.  Guards:
  * strictly past data: only windows with close_ts <= cutoff - settle_lag are used (unit-tested with poisoned future data)
  * minimum number of trades in the tuning sample, otherwise the fallback (dist @ minute 10, edge >= 3c)
  * parameter history is append-only; every forward trade records the params that produced it
The five frozen strategies in strategies.json are not touched by any of this.
"""
import hashlib
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config, model

ET = ZoneInfo("America/New_York")


# --------------------------------------------------------------------------- spec / params

def spec_hash(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]


def grid(spec):
    return [{"model": m, "minute": e, "min_edge": me}
            for m in spec["models"] for e in spec["minutes"] for me in spec["min_edges"]]


def param_id(p):
    me = p.get("min_edge")
    return f"{p['model']}@{p['minute']}/" + ("all" if me is None else f"e{round(me * 100)}c")


def et_date(ts):
    return datetime.fromtimestamp(ts, ET).strftime("%Y-%m-%d")


def et_midnight(ts):
    d = datetime.fromtimestamp(ts, ET).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def params_in_effect(history, ts):
    """Latest history entry whose chosen_ts <= ts (never a later one), else None."""
    best = None
    for h in history:
        if h["chosen_ts"] <= ts and (best is None or h["chosen_ts"] >= best["chosen_ts"]):
            best = h
    return best


# --------------------------------------------------------------------------- decisions (shared by tuning and forward trading)

def probe(cm_all, kb, open_ts, minutes):
    """{minute: {p_dist, bid, ask, dist, sigma}} using ONLY candles that had closed by the decision minute."""
    out = {}
    for e in minutes:
        t = open_ts + 60 * e
        cm = {k: v for k, v in cm_all.items() if k <= t - 60}
        a_open = model.open_average(cm, open_ts)
        px = model.spot_context(cm, t)
        sg = model.trailing_sigma(cm, t)
        k = kb.get(t)
        if a_open is None or px is None or sg is None:
            out[e] = {"status": "no_spot_data"}
            continue
        if not k or k["yes_bid"] is None or k["yes_ask"] is None:
            out[e] = {"status": "no_quote"}
            continue
        n_mom = min(3, e)
        prev = model.spot_context(cm, t - 60 * n_mom)
        probs = model.predict(px - a_open, sg, config.WINDOW_MIN - e, (px - prev) if prev is not None else 0.0, n_mom)
        out[e] = {"status": "ok", "p_dist": probs["dist"], "bid": k["yes_bid"], "ask": k["yes_ask"],
                  "dist": round(px - a_open, 2), "sigma": round(sg, 2)}
    return out


def decide_params(params, pr):
    """-> same shape as ghrun.decide. `pr` is probe()[minute] for params['minute']."""
    if pr is None or pr.get("status") != "ok":
        return {"status": (pr or {}).get("status", "no_quote")}
    p = pr["p_dist"] if params["model"] == "dist" else (pr["bid"] + pr["ask"]) / 2
    tr = model.make_trade(p, pr["bid"], pr["ask"])
    if not tr:
        return {"status": "no_quote"}
    me = params.get("min_edge")
    took = me is None or tr["edge"] >= me
    return {"status": "ok" if took else "skip_edge", "took": took, "side": tr["side"], "entry": tr["entry"], "fee": tr["fee"],
            "p_model": round(p, 4), "p_mkt": tr["p_mkt"], "edge": tr["edge"], "dist": pr["dist"], "sigma": pr["sigma"]}


def trade_result(params, pr, result):
    """(win, net P&L for 1 contract) or None if no trade."""
    d = decide_params(params, pr)
    if not d.get("took"):
        return None
    win, _gross, net = model.settle_trade(d["side"], d["entry"], d["fee"], result)
    return win, net


def trade_net(params, pr, result):
    r = trade_result(params, pr, result)
    return None if r is None else r[1]


# --------------------------------------------------------------------------- tuning

def evaluate_grid(samples, spec):
    """samples: [{open_ts, close_ts, result, probes:{minute:probe}}] -> one stats dict per parameter set."""
    res = []
    for prm in grid(spec):
        n = wins = 0
        net = 0.0
        for s in samples:
            r = trade_result(prm, s["probes"].get(prm["minute"]), s["result"])
            if r is None:
                continue
            n += 1
            wins += r[0]
            net += r[1]
        res.append({**prm, "id": param_id(prm), "trades": n, "wins": wins, "net": round(net, 2),
                    "avg_net": round(net / n, 4) if n else None})
    return res


def choose(samples, cutoff_ts, spec):
    """Pick parameters as of cutoff_ts using ONLY samples that settled by cutoff_ts - settle_lag."""
    lag = spec.get("settle_lag_s", 120)
    lo = cutoff_ts - spec["lookback_days"] * 86400
    used = [s for s in samples if s["close_ts"] <= cutoff_ts - lag and s["open_ts"] >= lo]
    stats = evaluate_grid(used, spec)
    ok = [x for x in stats if x["trades"] >= spec["min_trades"]]
    fb = dict(spec["fallback"])
    if not ok:
        chosen, fallback = fb, True
        best = next((x for x in stats if x["model"] == fb["model"] and x["minute"] == fb["minute"] and x["min_edge"] == fb["min_edge"]), None)
        reason = f"no parameter set had >= {spec['min_trades']} trades in the {len(used)}-window tuning sample; using fallback {param_id(fb)}"
    else:
        best = max(ok, key=lambda x: (x["net"], x["avg_net"] or -9, x["trades"]))
        chosen, fallback = {k: best[k] for k in ("model", "minute", "min_edge")}, False
        reason = f"best fee-adjusted net over {len(used)} settled windows ({spec['lookback_days']}d lookback), >= {spec['min_trades']} trades required"
    top = sorted(ok, key=lambda x: -x["net"])[:5] if ok else []
    return {"params": chosen, "pid": param_id(chosen), "fallback": fallback, "reason": reason,
            "sample": {"windows": len(used), "lookback_days": spec["lookback_days"], "first_open": min((s["open_ts"] for s in used), default=None),
                       "last_close": max((s["close_ts"] for s in used), default=None),
                       "trades": best["trades"] if best else 0, "net": best["net"] if best else 0.0, "avg_net": best["avg_net"] if best else None},
            "top": [{k: x[k] for k in ("id", "trades", "net", "avg_net")} for x in top]}


def retune(history, samples, spec, now):
    """Append-only: returns the new history entry if none exists for today's ET date, else None."""
    day = et_date(now)
    if any(h["date"] == day for h in history):
        return None
    ch = choose(samples, now, spec)
    return {"date": day, "chosen_ts": int(now), "data_cutoff_ts": int(now) - spec.get("settle_lag_s", 120), **ch}


# --------------------------------------------------------------------------- data from the backfill DB

def samples_from_db(con, since_ts, minutes):
    """Settled windows (open_ts >= since_ts) with probes at each decision minute, from stored candles."""
    out = []
    rows = con.execute("SELECT ticker,open_ts,close_ts,result FROM windows WHERE open_ts>=? AND result IN('yes','no') ORDER BY open_ts", (since_ts,)).fetchall()
    for w in rows:
        kb = {r["end_ts"]: {"yes_bid": r["yes_bid"], "yes_ask": r["yes_ask"]} for r in
              con.execute("SELECT end_ts,yes_bid,yes_ask FROM kbars WHERE ticker=?", (w["ticker"],))}
        if not kb:
            continue
        cm = model._candle_maps(con, w["open_ts"] - 125 * 60, w["close_ts"])
        out.append({"ticker": w["ticker"], "open_ts": w["open_ts"], "close_ts": w["close_ts"], "result": w["result"],
                    "probes": probe(cm, kb, w["open_ts"], minutes)})
    return out


# --------------------------------------------------------------------------- walk-forward backtest (reference only)

def walk_forward(samples, spec):
    """For each ET day D with a full lookback behind it: tune at D 00:00 ET on windows settled before then, trade day D's windows."""
    if not samples:
        return None
    first = min(s["open_ts"] for s in samples)
    last = max(s["open_ts"] for s in samples)
    day0 = et_midnight(first) + 86400 * spec["lookback_days"]
    days, curve, cum = [], [], 0.0
    tot_n = tot_w = 0
    base = {"dist5": 0.0, "dist10e3": 0.0, "fav5": 0.0}
    base_defs = {"dist5": {"model": "dist", "minute": 5, "min_edge": None}, "dist10e3": {"model": "dist", "minute": 10, "min_edge": 0.03},
                 "fav5": {"model": "fav", "minute": 5, "min_edge": None}}
    d = day0
    while d <= et_midnight(last):
        nxt = int((datetime.fromtimestamp(d, ET) + timedelta(days=1)).replace(hour=0, minute=0, second=0).timestamp())
        ch = choose(samples, d, spec)
        todays = [s for s in samples if d <= s["open_ts"] < nxt]
        n = w = 0
        net = 0.0
        for s in todays:
            r = trade_result(ch["params"], s["probes"].get(ch["params"]["minute"]), s["result"])
            if r is not None:
                n += 1
                w += r[0]
                net += r[1]
                cum += r[1]
                curve.append([s["open_ts"], round(cum, 2)])
            for k, bp in base_defs.items():
                y = trade_net(bp, s["probes"].get(bp["minute"]), s["result"])
                if y is not None:
                    base[k] += y
        days.append({"date": et_date(d), "pid": ch["pid"], "fallback": ch["fallback"], "trades": n, "net": round(net, 2)})
        tot_n += n
        tot_w += w
        d = nxt
    if not days:
        return None
    step = max(1, len(curve) // 200)
    return {"label": "BACKTEST (walk-forward, reference only - in-sample era, NOT forward results)",
            "lookback_days": spec["lookback_days"], "days": len(days), "from": days[0]["date"], "to": days[-1]["date"],
            "trades": tot_n, "wins": tot_w, "hit": (tot_w / tot_n) if tot_n else None, "net": round(cum, 2),
            "avg_net": round(cum / tot_n, 4) if tot_n else None,
            "same_period_baselines_net": {k: round(v, 2) for k, v in base.items()},
            "by_day": days, "curve": curve[::step] + ([curve[-1]] if curve and (len(curve) - 1) % step else [])}
