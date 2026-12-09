"""Dec 9 2026: walk-forward test of the 9 PRE-REGISTERED bigger-payoff ideas (research/swing_preregistration_2026-12-09.md).
PAPER ONLY. Exact Kalshi taker fees (centicent) on every leg; logged fill and +1-minute fill; last 21 days = holdout."""
import argparse
import json
import math
import sqlite3
import time
from datetime import datetime, timedelta
from statistics import NormalDist

import numpy as np

from . import learner, ta_bt

N = NormalDist()
HOLDOUT_DAYS = 21
IDEAS = ["I1 longshot_dist5", "I2 fav_vs_longshot", "I3 early_mom2", "I4 early_cal2", "I5 fade_spike", "I6 swing_early",
         "I7 longshot_double", "I8 btcd_hourly", "I9 eth15m_longshot"]
BONF_Z = 2.77


def fee(p):
    return math.ceil(round(0.07 * p * (1 - p) * 10000, 6)) / 10000 if 0 < p < 1 else 0.0


# ------------------------------------------------------------------ quotes
class Win:
    __slots__ = ("t", "o", "c", "y", "kb", "cm", "pr")

    def quote(self, t):
        """(bid, ask) from the last candle closed at or before t within the window (carry-forward), else None."""
        for k in range(t, t - 5 * 60, -60):
            q = self.kb.get(k)
            if q and q[0] is not None and q[1] is not None:
                return q
        return None

    def side_ask(self, side, t):
        q = self.quote(t)
        if not q:
            return None
        return q[1] if side == "YES" else round(1 - q[0], 4)

    def side_bid(self, side, t):
        q = self.quote(t)
        if not q:
            return None
        return q[0] if side == "YES" else round(1 - q[1], 4)

    def win(self, side):
        return (side == "YES") == (self.y == 1)


def load_15m(db, kind, since):
    con = sqlite3.connect(db)
    if kind == "btc":
        ws = con.execute("SELECT ticker,open_ts,close_ts,result FROM windows WHERE open_ts>=? AND result IN('yes','no') ORDER BY open_ts", (since,)).fetchall()
        kq = "SELECT end_ts,yes_bid,yes_ask FROM kbars WHERE ticker=?"
        sq = "SELECT ts,o,c FROM spot_1m WHERE ts>=? AND ts<=?"
    else:
        ws = con.execute("SELECT ticker,open_ts,close_ts,result FROM mk WHERE open_ts>=? AND result IN('yes','no') ORDER BY open_ts", (since,)).fetchall()
        kq = "SELECT end_ts,bid,ask FROM kb WHERE ticker=?"
        sq = "SELECT ts,o,c FROM spot WHERE ts>=? AND ts<=?"
    out = []
    for t, o, c, res in ws:
        kb = {r[0]: (r[1], r[2]) for r in con.execute(kq, (t,))}
        if not kb:
            continue
        w = Win()
        w.t, w.o, w.c, w.y, w.kb = t, o, c, 1 if res == "yes" else 0, kb
        w.cm = {r[0]: (r[1], r[2]) for r in con.execute(sq, (o - 125 * 60, c))}
        kbd = {k: {"yes_bid": v[0], "yes_ask": v[1]} for k, v in kb.items()}
        w.pr = learner.probe(w.cm, kbd, o, [2, 5])
        out.append(w)
    return out


# ------------------------------------------------------------------ trades
# A trade: dict(o, side, p (rule probability or None), entry, entry1, exit, exit1, win)  exit=None -> held to settlement

def trade_pnl(tr, plus1):
    e = tr["entry1"] if plus1 else tr["entry"]
    x = tr["exit1"] if plus1 else tr["exit"]
    if e is None or not (0.01 <= e <= 0.99):
        return None
    if x is None:
        return ((1 - e) if tr["win"] else -e) - fee(e)
    return x - e - fee(e) - fee(x)


def entry_of(w, side, e):
    t = w.o + 60 * e
    return w.side_ask(side, t), w.side_ask(side, t + 60)


def mk(w, side, p, e):
    a, a1 = entry_of(w, side, e)
    return {"o": w.o, "side": side, "p": p, "entry": a, "entry1": a1, "exit": None, "exit1": None, "win": w.win(side), "min": e}


def idea_longshot(w, e=5, lo=0.05, hi=0.45, edge=0.05):
    pr = w.pr.get(e) or {}
    if pr.get("status") != "ok":
        return None
    best = None
    for side, p in (("YES", pr["p_dist"]), ("NO", 1 - pr["p_dist"])):
        a = w.side_ask(side, w.o + 60 * e)
        if a is not None and lo <= a <= hi and p - a >= edge:
            best = (side, p)
    return mk(w, best[0], best[1], e) if best else None


def idea_fav_vs_longshot(w):
    t = w.o + 300
    for side, other in (("YES", "NO"), ("NO", "YES")):
        a = w.side_ask(other, t)
        if a is not None and 0.05 <= a <= 0.20:
            return mk(w, side, None, 5)
    return None


def idea_early_mom(w):
    pr = w.pr.get(2) or {}
    if pr.get("status") != "ok":
        return None
    side, p = ("YES", pr["p_dist"]) if pr["p_dist"] >= 0.5 else ("NO", 1 - pr["p_dist"])
    a = w.side_ask(side, w.o + 120)
    if a is not None and a <= 0.60 and p - a >= 0.05:
        return mk(w, side, p, 2)
    return None


def cal_x(w):
    pr = w.pr.get(2) or {}
    if pr.get("status") != "ok":
        return None
    mid = (pr["bid"] + pr["ask"]) / 2
    lg = lambda p: math.log(min(max(p, 1e-4), 1 - 1e-4) / (1 - min(max(p, 1e-4), 1 - 1e-4)))
    return lg(mid), lg(pr["p_dist"])


def fit_cal(train, cutoff):
    rows = [(cal_x(w), w.y, w) for w in train]
    rows = [r for r in rows if r[0]]
    if len(rows) < 500:
        return None
    val_lo = cutoff - 7 * 86400
    tr = [r for r in rows if r[2].c <= val_lo - 120]
    va = [r for r in rows if r[2].o >= val_lo]
    arr = lambda rs: (np.array([[1.0, r[0][1]] for r in rs]), np.array([r[1] for r in rs], float), np.array([r[0][0] for r in rs]))
    Xt, yt, ot = arr(tr)
    Xv, yv, ov = arr(va)
    w = ta_bt.fit_logit(Xt, yt, ot, lam=2.0)
    w0 = ta_bt.fit_logit(Xt[:, :1], yt, ot, lam=0.1)
    vll, base = ta_bt.logloss(ta_bt.sig(ov + Xv @ w), yv), ta_bt.logloss(ta_bt.sig(ov + Xv[:, :1] @ w0), yv)
    Xa, ya, oa = arr(rows)
    wa = ta_bt.fit_logit(Xa, ya, oa, lam=2.0)
    return {"a": float(wa[0]), "b": float(wa[1]), "abstain": not (vll < base - 0.0005)}


def idea_early_cal(w, m):
    if m is None or m["abstain"]:
        return None
    x = cal_x(w)
    if not x:
        return None
    pu = float(ta_bt.sig(x[0] + m["a"] + m["b"] * x[1]))
    best = None
    for side, p in (("YES", pu), ("NO", 1 - pu)):
        a = w.side_ask(side, w.o + 120)
        if a is not None and a <= 0.60 and p - a >= 0.04 and (best is None or p - a > best[2]):
            best = (side, p, p - a)
    return mk(w, best[0], best[1], 2) if best else None


def idea_fade(w):
    for e in range(3, 7):
        t = w.o + 60 * e
        for side, other in (("YES", "NO"), ("NO", "YES")):
            fa = w.side_ask(other, t)
            a = w.side_ask(side, t)
            if fa is not None and fa >= 0.80:
                if a is not None and 0.05 <= a <= 0.25:
                    return mk(w, side, None, e)
                return None
    return None


def with_exit(w, tr, rule, first_min):
    if tr is None:
        return None
    side = tr["side"]
    for m in range(first_min, 15):
        t = w.o + 60 * m
        b = w.side_bid(side, t)
        if b is None:
            continue
        if rule(tr["entry"], b):
            tr = dict(tr, exit=b, exit1=w.side_bid(side, t + 60) or b, exit_min=m)
            break
    return tr


def idea_swing(w):
    tr = idea_early_mom(w)
    if tr is None or tr["entry"] is None:
        return None
    return with_exit(w, tr, lambda e, b: b >= e + 0.15 or b <= e - 0.20, 3)


def idea_double(w):
    tr = idea_longshot(w)
    if tr is None or tr["entry"] is None:
        return None
    return with_exit(w, tr, lambda e, b: b >= 2 * e, 6)


# ------------------------------------------------------------------ KXBTCD hourly
def btcd_trades(db, spot_db, since):
    con = sqlite3.connect(db)
    sp = dict(sqlite3.connect(spot_db).execute("SELECT ts,c FROM spot_1mv WHERE ts>=?", (since - 3 * 3600,)).fetchall())
    kb = {}
    for t, e, b, a in con.execute("SELECT ticker,end_ts,bid,ask FROM kb"):
        kb.setdefault(t, {})[e] = (b, a)
    ev = {}
    for t, e, o, c, f, stype, res in con.execute("SELECT ticker,event,open_ts,close_ts,floor,stype,result FROM mk WHERE result IN('yes','no') AND close_ts>?", (since,)):
        if t in kb:
            ev.setdefault((e, c), []).append((t, f, stype, res))
    out = []
    for (e, c), ms in sorted(ev.items(), key=lambda x: x[0][1]):
        t = c - 30 * 60
        px = sp.get(t - 60)
        closes = [sp.get(t - 60 * k) for k in range(121, 0, -1)]
        rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a and b]
        if not px or len(rets) < 60:
            continue
        sig = float(np.std(rets))
        if sig <= 0:
            continue
        best = None
        for tk, K, stype, res in ms:
            q = kb[tk]
            def sa(side, tt):
                for k in range(tt, tt - 300, -60):
                    v = q.get(k)
                    if v and v[0] is not None and v[1] is not None:
                        return v[1] if side == "YES" else round(1 - v[0], 4)
                return None
            pu = N.cdf(math.log(px / K) / (sig * math.sqrt(30.5)))
            if stype not in ("greater", "greater_or_equal"):
                pu = 1 - pu if stype in ("less", "less_or_equal") else pu
            for side, p in (("YES", pu), ("NO", 1 - pu)):
                a = sa(side, t)
                if a is not None and 0.05 <= a <= 0.45 and p - a >= 0.05 and (best is None or p - a > best[0]):
                    best = (p - a, {"o": c - 3600, "side": side, "p": p, "entry": a, "entry1": sa(side, t + 60), "exit": None, "exit1": None,
                                    "win": (side == "YES") == (res == "yes"), "ticker": tk})
        if best:
            out.append(best[1])
    return out


# ------------------------------------------------------------------ evaluation
def profile(trs, plus1):
    xs = [(tr["o"], trade_pnl(tr, plus1)) for tr in trs]
    xs = [x for x in xs if x[1] is not None]
    n = len(xs)
    if not n:
        return {"trades": 0, "net": 0.0}
    v = [x[1] for x in xs]
    mu = sum(v) / n
    sd = (sum((x - mu) ** 2 for x in v) / (n - 1)) ** 0.5 if n > 1 else 0.0
    se = sd / n ** 0.5
    wins = [x for x in v if x > 0]
    losses = [x for x in v if x <= 0]
    aw = sum(wins) / len(wins) if wins else 0.0
    al = -sum(losses) / len(losses) if losses else 0.0
    c = pk = dd = 0.0
    streak = best = 0
    for x in v:
        c += x
        pk = max(pk, c)
        dd = min(dd, c - pk)
        streak = streak + 1 if x <= 0 else 0
        best = max(best, streak)
    return {"trades": n, "hit": round(len(wins) / n, 4), "net": round(sum(v), 2), "avg": round(mu, 4),
            "ci95": [round(mu - 1.96 * se, 4), round(mu + 1.96 * se, 4)], "ci_bonf": [round(mu - BONF_Z * se, 4), round(mu + BONF_Z * se, 4)],
            "avg_win": round(aw, 4), "avg_loss": round(al, 4), "breakeven_hit": round(al / (aw + al), 4) if aw + al else None,
            "max_dd": round(dd, 2), "longest_losing_streak": best}


def kelly_bankroll(trs, hist_hit=None, bankroll=100.0, frac=0.25, cap=0.05):
    """Quarter-Kelly on a $100 paper bankroll. p = the rule's model probability, or (no model) the rule's own hit rate
    over the PREVIOUS trades only (needs >= 30). Contracts = floor(stake / cost)."""
    b = bankroll
    hist = []
    peak, dd = b, 0.0
    for tr in sorted(trs, key=lambda x: x["o"]):
        pnl1 = trade_pnl(tr, False)
        if pnl1 is None:
            continue
        cost = tr["entry"] + fee(tr["entry"])
        p = tr["p"]
        if p is None:
            p = (sum(hist) / len(hist)) if len(hist) >= 30 else None
        hist.append(1 if tr["win"] else 0)
        if p is None or cost >= 1:
            continue
        f = (p - cost) / (1 - cost)
        if f <= 0:
            continue
        stake = min(frac * f, cap) * b
        n = int(stake // cost)
        if n <= 0:
            continue
        b += n * pnl1
        peak = max(peak, b)
        dd = min(dd, b - peak)
        if b <= 1:
            break
    return {"final": round(b, 2), "max_dd": round(dd, 2)}


def run(btc_db, eth_db, btcd_db, out):
    now = time.time()
    t0 = time.time()
    W = load_15m(btc_db, "btc", int(now) - 102 * 86400)
    print(f"btc windows {len(W)} in {time.time()-t0:.0f}s", flush=True)
    first = min(w.o for w in W)
    oos_from = learner.et_midnight(learner.et_midnight(first) + 29 * 86400)
    end = learner.et_midnight(int(now))                          # exclude today's partial day
    hold_from = learner.et_midnight(end - HOLDOUT_DAYS * 86400 + 3600)
    trades = {k: [] for k in IDEAS}
    day = oos_from
    cal_days = []
    while day < end:
        nxt = learner.et_midnight(day + 26 * 3600)
        past = [w for w in W if day - 28 * 86400 <= w.o and w.c <= day - 120]
        cm = fit_cal(past, day)
        cal_days.append(None if cm is None else cm["abstain"])
        for w in W:
            if not (day <= w.o < nxt):
                continue
            for k, f in (("I1 longshot_dist5", idea_longshot), ("I2 fav_vs_longshot", idea_fav_vs_longshot), ("I3 early_mom2", idea_early_mom),
                         ("I5 fade_spike", idea_fade), ("I6 swing_early", idea_swing), ("I7 longshot_double", idea_double)):
                tr = f(w)
                if tr:
                    trades[k].append(tr)
            tr = idea_early_cal(w, cm)
            if tr:
                trades["I4 early_cal2"].append(tr)
        day = nxt
    try:
        E = load_15m(eth_db, "eth", oos_from - 3 * 86400)
        trades["I9 eth15m_longshot"] = [tr for tr in (idea_longshot(w) for w in E if oos_from <= w.o < end) if tr]
        eth_n = len([w for w in E if oos_from <= w.o < end])
    except Exception as e:
        print("eth failed", e)
        eth_n = 0
    try:
        trades["I8 btcd_hourly"] = [tr for tr in btcd_trades(btcd_db, btc_db, oos_from) if tr["o"] < end]
    except Exception as e:
        print("btcd failed", e)
    table = []
    for k in IDEAS:
        trs = trades[k]
        row = {"id": k}
        for part, sel in (("all", lambda o: True), ("discovery", lambda o: o < hold_from), ("holdout", lambda o: o >= hold_from)):
            sub = [tr for tr in trs if sel(tr["o"])]
            row[part] = {"logged": profile(sub, False), "plus1": profile(sub, True)}
        row["kelly_100"] = kelly_bankroll(trs)
        row["avg_entry"] = round(sum(tr["entry"] for tr in trs if tr["entry"]) / max(1, len(trs)), 3)
        row["first_trade"] = learner.et_date(min(tr["o"] for tr in trs)) if trs else None
        d, h = row["discovery"], row["holdout"]
        row["passes"] = all(d[f]["net"] > 0 and h[f]["net"] > 0 for f in ("logged", "plus1")) and d["logged"]["trades"] >= 30 and h["logged"]["trades"] >= 15
        row["bonf_positive"] = bool(row["all"]["logged"].get("ci_bonf") and row["all"]["logged"]["ci_bonf"][0] > 0)
        table.append(row)
    res = {"generated_ts": int(now), "paper_only": True, "oos_from": learner.et_date(oos_from), "oos_to": learner.et_date(end - 1),
           "holdout_from": learner.et_date(hold_from), "btc_windows": len([w for w in W if oos_from <= w.o < end]), "eth_windows": eth_n,
           "cal_abstain_days": sum(1 for x in cal_days if x), "cal_days": len(cal_days), "table": table,
           "bonferroni": f"{len(IDEAS)} ideas: a result is only convincing if its Bonferroni interval (z={BONF_Z}) is above zero."}
    json.dump(res, open(out, "w"), indent=1)
    for r in table:
        a, d, h = r["all"], r["discovery"], r["holdout"]
        L = a["logged"]
        print(f"{r['id']:20s} n={L['trades']:5d} hit={L.get('hit')} net={L['net']:8.2f} +1m={a['plus1']['net']:8.2f} avg={L.get('avg')} ci={L.get('ci95')} "
              f"win={L.get('avg_win')} loss={L.get('avg_loss')} be={L.get('breakeven_hit')} dd={L.get('max_dd')} streak={L.get('longest_losing_streak')} | "
              f"D {d['logged']['net']}/{d['plus1']['net']} H {h['logged']['trades']} {h['logged']['net']}/{h['plus1']['net']} kelly={r['kelly_100']} entry={r['avg_entry']} pass={r['passes']}", flush=True)
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--btc", required=True)
    ap.add_argument("--eth", default="")
    ap.add_argument("--btcd", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    run(a.btc, a.eth, a.btcd, a.out)
