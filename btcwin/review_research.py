"""Dec 8 2026 review: walk-forward, out-of-sample test of 3 PRE-DECLARED candidate improvements (paper only).

Candidates (declared before looking at results; at most these 3 are eligible for the forward test):
  learn_guard : the 'learn' grid/selection, but ABSTAIN unless the chosen params were convincingly positive in the
                lookback (one-sided 90% lower bound of avg net > 0) AND positive over its most recent 7 days.
  cal5        : market-anchored calibration at minute 5: P(up) = sigmoid(logit(mid) + a + b*z_dist), fit nightly on the
                prior 28 days of settled windows; abstains for the day unless it beat the market's log-loss on a
                7-day validation split. Trades the better side if P beats the ask by >= 3c.
  dist5e3_vol : the frozen dist5e3 rule, but only in volatility terciles (trailing 2h sigma at minute 5) whose
                dist5e3 result over the prior 28 days was positive with >= 30 trades.
Every ET day D is traded with choices made from windows that settled before D 00:00 ET.
Fills: (a) the 1-min candle close ask at the decision minute (as the forward test does) and (b) the close one
minute LATER (a slow, realistic fill). Selection rule: net > 0 in discovery AND in the 21-day holdout, under BOTH fills.
"""
import argparse
import json
import math
import sqlite3
import time
from datetime import datetime, timedelta

import numpy as np

from . import learner, model, ta_bt

MINUTES = [5, 8, 10, 12]
HOLDOUT_DAYS = 21
LEARN_SPEC = {"lookback_days": 14, "min_trades": 100, "minutes": MINUTES, "models": ["dist", "fav"],
              "min_edges": [None, 0.01, 0.02, 0.03, 0.05], "fallback": {"model": "dist", "minute": 10, "min_edge": 0.03}, "settle_lag_s": 120}
FROZEN = {"fav5": ("fav", 5, None), "dist5": ("dist", 5, None), "dist5e3": ("dist", 5, 0.03), "dist10e3": ("dist", 10, 0.03), "dist12e3": ("dist", 12, 0.03)}


def samples(con, since):
    out = []
    ws = con.execute("SELECT ticker,open_ts,close_ts,result FROM windows WHERE open_ts>=? AND result IN('yes','no') ORDER BY open_ts", (since,)).fetchall()
    for w in ws:
        kb = {r[0]: {"yes_bid": r[1], "yes_ask": r[2]} for r in con.execute("SELECT end_ts,yes_bid,yes_ask FROM kbars WHERE ticker=?", (w[0],))}
        if not kb:
            continue
        cm = {r[0]: (r[1], r[2]) for r in con.execute("SELECT ts,o,c FROM spot_1m WHERE ts>=? AND ts<=?", (w[1] - 125 * 60, w[2]))}
        pr = learner.probe(cm, kb, w[1], MINUTES)
        for e in MINUTES:
            q = kb.get(w[1] + 60 * e + 60)
            if pr[e].get("status") == "ok" and q and q["yes_bid"] is not None and q["yes_ask"] is not None:
                pr[e]["bid1"], pr[e]["ask1"] = q["yes_bid"], q["yes_ask"]
        out.append({"ticker": w[0], "open_ts": w[1], "close_ts": w[2], "result": w[3], "probes": pr})
    return out


def fill_net(side, entry, win):
    entry = min(max(entry, 0.01), 0.99)
    return ((1 - entry) if win else -entry) - model.fee(entry)


def take(pr, side, result, entry_t):
    """-> (net at decision-minute ask, net at next-minute ask) for one contract."""
    win = (side == "YES") == (result == "yes")
    if "ask1" in pr:
        e1 = pr["ask1"] if side == "YES" else 1 - pr["bid1"]
    else:
        e1 = entry_t
    return fill_net(side, entry_t, win), fill_net(side, e1, win)


def params_trade(prm, pr, result):
    d = learner.decide_params(prm, pr)
    if not d.get("took"):
        return None
    return take(pr, d["side"], result, d["entry"])


def logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def cal_features(s):
    pr = s["probes"][5]
    if pr.get("status") != "ok":
        return None
    mid = (pr["bid"] + pr["ask"]) / 2
    return logit(mid), logit(pr["p_dist"])


def fit_cal(train, cutoff):
    rows = [(cal_features(s), 1.0 if s["result"] == "yes" else 0.0, s) for s in train]
    rows = [r for r in rows if r[0]]
    if len(rows) < 500:
        return None
    val_lo = cutoff - 7 * 86400
    tr = [r for r in rows if r[2]["close_ts"] <= val_lo - 120]
    va = [r for r in rows if r[2]["open_ts"] >= val_lo]

    def arr(rs):
        return (np.array([[1.0, r[0][1]] for r in rs]), np.array([r[1] for r in rs]), np.array([r[0][0] for r in rs]))
    Xt, yt, ot = arr(tr)
    Xv, yv, ov = arr(va)
    w = ta_bt.fit_logit(Xt, yt, ot, lam=2.0)
    w0 = ta_bt.fit_logit(Xt[:, :1], yt, ot, lam=0.1)
    vll, base = ta_bt.logloss(ta_bt.sig(ov + Xv @ w), yv), ta_bt.logloss(ta_bt.sig(ov + Xv[:, :1] @ w0), yv)
    Xa, ya, oa = arr(rows)
    wa = ta_bt.fit_logit(Xa, ya, oa, lam=2.0)
    return {"a": float(wa[0]), "b": float(wa[1]), "abstain": not (vll < base - 0.0005), "val_ll": vll, "base_ll": base}


def cal_trade(m, s):
    f = cal_features(s)
    if not f or m is None or m["abstain"]:
        return None
    p = float(ta_bt.sig(f[0] + m["a"] + m["b"] * f[1]))
    pr = s["probes"][5]
    tr = ta_bt.trade_best(p, pr["bid"], pr["ask"], 0.03)
    if not tr:
        return None
    return take(pr, tr[0], s["result"], tr[1])


def guard_ok(prm, used):
    nets = [params_trade(prm, s["probes"].get(prm["minute"]), s["result"]) for s in used]
    nets = [x[0] for x in nets if x is not None]
    if len(nets) < 30:
        return False, "too few trades"
    mu = sum(nets) / len(nets)
    se = (sum((x - mu) ** 2 for x in nets) / (len(nets) - 1)) ** 0.5 / len(nets) ** 0.5
    last7 = max(s["open_ts"] for s in used) - 7 * 86400
    rec = [params_trade(prm, s["probes"].get(prm["minute"]), s["result"]) for s in used if s["open_ts"] >= last7]
    rec = sum(x[0] for x in rec if x is not None)
    ok = mu - 1.2816 * se > 0 and rec > 0
    return ok, f"lookback avg {mu*100:.2f}c (90% lower bound {100*(mu-1.2816*se):.2f}c), last 7d {rec:+.2f}"


def vol_terciles(train):
    sg = sorted(s["probes"][5]["sigma"] for s in train if s["probes"][5].get("status") == "ok")
    if len(sg) < 300:
        return None
    cuts = [sg[len(sg) // 3], sg[2 * len(sg) // 3]]
    res = [[0, 0.0], [0, 0.0], [0, 0.0]]
    for s in train:
        pr = s["probes"][5]
        if pr.get("status") != "ok":
            continue
        k = (pr["sigma"] > cuts[0]) + (pr["sigma"] > cuts[1])
        x = params_trade({"model": "dist", "minute": 5, "min_edge": 0.03}, pr, s["result"])
        if x:
            res[k][0] += 1
            res[k][1] += x[0]
    allowed = [k for k in range(3) if res[k][0] >= 30 and res[k][1] > 0]
    return {"cuts": cuts, "allowed": allowed, "train": [[n, round(v, 2)] for n, v in res]}


def vol_trade(m, s):
    pr = s["probes"][5]
    if m is None or pr.get("status") != "ok":
        return None
    k = (pr["sigma"] > m["cuts"][0]) + (pr["sigma"] > m["cuts"][1])
    if k not in m["allowed"]:
        return None
    return params_trade({"model": "dist", "minute": 5, "min_edge": 0.03}, pr, s["result"])


def stat(xs):
    n = len(xs)
    if not n:
        return {"trades": 0, "net": 0.0, "avg": None, "ci95": None}
    mu = sum(xs) / n
    sd = (sum((x - mu) ** 2 for x in xs) / (n - 1)) ** 0.5 if n > 1 else 0.0
    h = 1.96 * sd / n ** 0.5
    return {"trades": n, "net": round(sum(xs), 2), "avg": round(mu, 4), "ci95": [round(mu - h, 4), round(mu + h, 4)]}


def run(db, out):
    con = sqlite3.connect(db)
    now = int(time.time())
    t0 = time.time()
    S = samples(con, now - 99 * 86400)
    print(f"{len(S)} windows in {time.time()-t0:.0f}s")
    first = min(s["open_ts"] for s in S)
    day = learner.et_midnight(first) + 28 * 86400 + 3600
    day = learner.et_midnight(day)
    end = learner.et_midnight(max(s["open_ts"] for s in S))
    hold_from = learner.et_midnight(end - (HOLDOUT_DAYS - 1) * 86400 + 3600)
    names = list(FROZEN) + ["learn", "learn_guard", "cal5", "dist5e3_vol"]
    tr = {n: [] for n in names}
    days = []
    while day <= end:
        nxt = learner.et_midnight(int((datetime.fromtimestamp(day, learner.ET) + timedelta(days=1, hours=2)).timestamp()))
        past = [s for s in S if s["close_ts"] <= day - 120]
        today = [s for s in S if day <= s["open_ts"] < nxt]
        ch = learner.choose(past, day, LEARN_SPEC)
        lb = [s for s in past if s["open_ts"] >= day - 14 * 86400]
        gok, greason = guard_ok(ch["params"], lb) if not ch["fallback"] else (False, "fallback")
        p28 = [s for s in past if s["open_ts"] >= day - 28 * 86400]
        cm = fit_cal(p28, day)
        vm = vol_terciles(p28)
        days.append({"date": learner.et_date(day), "learn": ch["pid"], "guard": gok, "guard_reason": greason,
                     "cal_abstain": None if cm is None else cm["abstain"], "vol_allowed": None if vm is None else vm["allowed"]})
        for s in today:
            for n, (mdl, e, me) in FROZEN.items():
                x = params_trade({"model": mdl, "minute": e, "min_edge": me}, s["probes"].get(e), s["result"])
                if x:
                    tr[n].append((s["open_ts"], *x))
            x = params_trade(ch["params"], s["probes"].get(ch["params"]["minute"]), s["result"])
            if x:
                tr["learn"].append((s["open_ts"], *x))
                if gok:
                    tr["learn_guard"].append((s["open_ts"], *x))
            x = cal_trade(cm, s)
            if x:
                tr["cal5"].append((s["open_ts"], *x))
            x = vol_trade(vm, s)
            if x:
                tr["dist5e3_vol"].append((s["open_ts"], *x))
        day = nxt
    table = []
    for n in names:
        xs = tr[n]
        row = {"id": n, "candidate": n in ("learn_guard", "cal5", "dist5e3_vol")}
        for part, sel in (("all", lambda o: True), ("discovery", lambda o: o < hold_from), ("holdout", lambda o: o >= hold_from)):
            row[part] = {"fill_t": stat([x[1] for x in xs if sel(x[0])]), "fill_t_plus_1min": stat([x[2] for x in xs if sel(x[0])])}
        row["passes"] = row["candidate"] and all(row[p][f]["net"] > 0 and row[p][f]["trades"] >= 15 for p in ("discovery", "holdout") for f in ("fill_t", "fill_t_plus_1min"))
        table.append(row)
    res = {"generated_ts": now, "paper_only": True, "oos_from": days[0]["date"], "oos_to": days[-1]["date"], "oos_days": len(days),
           "holdout_from": learner.et_date(hold_from), "windows": len(S), "table": table, "days": days, "doc": __doc__}
    json.dump(res, open(out, "w"), indent=1)
    for r in table:
        a, d, h = r["all"], r["discovery"], r["holdout"]
        print(f"{r['id']:12s} ALL n={a['fill_t']['trades']:5d} net={a['fill_t']['net']:8.2f} avg={a['fill_t']['avg']} ci={a['fill_t']['ci95']} | +1min net={a['fill_t_plus_1min']['net']:8.2f} | "
              f"DISC {d['fill_t']['net']:7.2f}/{d['fill_t_plus_1min']['net']:7.2f} HOLD {h['fill_t']['trades']:4d} {h['fill_t']['net']:7.2f}/{h['fill_t_plus_1min']['net']:7.2f} pass={r['passes']}")
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    run(a.db, a.out)
