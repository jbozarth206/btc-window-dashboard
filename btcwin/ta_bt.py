"""Walk-forward research + nightly model fitting for the technical-analysis strategies.  PAPER TRADING ONLY.

Every TA signal gives an UP/DOWN call. Its probability is calibrated against the MARKET: P(up) = sigmoid(logit(mid) + a + b*signal),
with (a, b) re-fit each night on the trailing TRAIN_DAYS of windows that had settled before that night (ridge logistic).
A trade happens only in the signal's direction and only if that P beats the Kalshi ask by >= EDGE (same fill/fee rules as
the other strategies). The ensemble is a ridge logistic regression on all features (+ the distance model), also offset by
the market, with the penalty picked on the last VAL_DAYS of the training window; it ABSTAINS for the day if it can't beat
the market-only baseline on that validation slice.
"""
import bisect
import math
import time
from datetime import datetime, timedelta

import numpy as np

from . import config, learner, model, ta

MINUTE = 5
EDGE = 0.03
TRAIN_DAYS = 28
VAL_DAYS = 7
LAMS = (10.0, 30.0, 100.0, 300.0)
SETTLE_LAG = 120


def logit(p):
    p = min(0.98, max(0.02, p))
    return math.log(p / (1 - p))


def sig(z):
    return 1.0 / (1.0 + np.exp(-z))


# --------------------------------------------------------------------------- dataset

def window_row(bars_all, ts_index, w, kb):
    """Feature row for one window at the decision minute, or None. bars_all sorted list of (ts,o,h,l,c,v)."""
    t = w["open_ts"] + 60 * MINUTE
    k = kb.get(t)
    if not k or k["yes_bid"] is None or k["yes_ask"] is None:
        return None
    lo = bisect.bisect_left(ts_index, t - 250 * 60)
    hi = bisect.bisect_left(ts_index, t - 59)          # bars with start <= t-60 (closed by t)
    bars = bars_all[lo:hi]
    f, s = ta.features(bars, t)
    if f is None:
        return None
    cm = {b[0]: (b[1], b[4]) for b in bars}
    pr = learner.probe(cm, {t: k}, w["open_ts"], [MINUTE])[MINUTE]
    if pr.get("status") != "ok":
        return None
    bid, ask = k["yes_bid"], k["yes_ask"]
    mid = (bid + ask) / 2
    return {"t": w["ticker"], "o": w["open_ts"], "c": w["close_ts"], "y": 1 if w["result"] == "yes" else 0,
            "bid": bid, "ask": ask, "lm": logit(mid), "zd": logit(pr["p_dist"]),
            "x": [f[n] for n in ta.FEATURES], "s": [s[n] for n in ta.SIGNALS]}


def build_dataset(con, start_ts, end_ts, log=print):
    bars_all = [tuple(r) for r in con.execute("SELECT ts,o,h,l,c,v FROM spot_1mv WHERE ts>=? AND ts<? ORDER BY ts",
                                              (start_ts - 6 * 3600, end_ts))]
    ts_index = [b[0] for b in bars_all]
    ws = con.execute("SELECT ticker,open_ts,close_ts,result FROM windows WHERE open_ts>=? AND open_ts<? AND result IN('yes','no') "
                     "ORDER BY open_ts", (start_ts, end_ts)).fetchall()
    rows = []
    t0 = time.time()
    for i, w in enumerate(ws):
        t = w["open_ts"] + 60 * MINUTE
        kb = {r["end_ts"]: {"yes_bid": r["yes_bid"], "yes_ask": r["yes_ask"]}
              for r in con.execute("SELECT end_ts,yes_bid,yes_ask FROM kbars WHERE ticker=? AND end_ts=?", (w["ticker"], t))}
        r = window_row(bars_all, ts_index, dict(w), kb)
        if r:
            rows.append(r)
        if log and i and i % 2000 == 0:
            log(f"dataset {i}/{len(ws)} ({time.time() - t0:.0f}s)")
    return rows


# --------------------------------------------------------------------------- fitting

def fit_logit(X, y, off, lam, pen_intercept=0.1, iters=30):
    n, d = X.shape
    R = np.full(d, lam)
    R[0] = pen_intercept
    w = np.zeros(d)
    for _ in range(iters):
        p = sig(off + X @ w)
        g = X.T @ (p - y) + R * w
        H = (X * (p * (1 - p))[:, None]).T @ X + np.diag(R)
        step = np.linalg.solve(H, g)
        w -= step
        if np.max(np.abs(step)) < 1e-7:
            break
    return w


def logloss(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def _arrays(rows):
    y = np.array([r["y"] for r in rows], float)
    off = np.array([r["lm"] for r in rows], float)
    return y, off


def fit_signal(rows, j):
    """(a, b) for signal index j: P(up) = sigmoid(logit(mid) + a + b*s)."""
    if len(rows) < 200:
        return None
    y, off = _arrays(rows)
    X = np.column_stack([np.ones(len(rows)), np.array([r["s"][j] for r in rows], float)])
    a, b = fit_logit(X, y, off, lam=2.0)
    return {"a": round(float(a), 5), "b": round(float(b), 5), "n": len(rows), "active": int(sum(1 for r in rows if r["s"][j]))}


def ens_matrix(rows):
    return np.array([r["x"] + r["s"] + [r["zd"]] for r in rows], float)


ENS_NAMES = list(ta.FEATURES) + ["sig_" + n for n in ta.SIGNALS] + ["z_dist"]


def fit_ensemble(rows, cutoff_ts):
    """Pick lambda on the last VAL_DAYS, abstain if it can't beat the market-only baseline there, refit on everything."""
    if len(rows) < 500:
        return {"abstain": True, "reason": f"only {len(rows)} training windows"}
    val_lo = cutoff_ts - VAL_DAYS * 86400
    tr = [r for r in rows if r["c"] <= val_lo - SETTLE_LAG]
    va = [r for r in rows if r["o"] >= val_lo]
    if len(tr) < 300 or len(va) < 100:
        return {"abstain": True, "reason": "not enough train/validation windows"}
    Xt, Xv = ens_matrix(tr), ens_matrix(va)
    mu, sd = Xt.mean(0), Xt.std(0) + 1e-9
    yt, ot = _arrays(tr)
    yv, ov = _arrays(va)
    one_t, one_v = np.ones((len(tr), 1)), np.ones((len(va), 1))
    w0 = fit_logit(one_t, yt, ot, lam=0.1)
    base = logloss(sig(ov + one_v @ w0), yv)
    best = None
    for lam in LAMS:
        w = fit_logit(np.hstack([one_t, (Xt - mu) / sd]), yt, ot, lam)
        ll = logloss(sig(ov + np.hstack([one_v, (Xv - mu) / sd]) @ w), yv)
        if best is None or ll < best[1]:
            best = (lam, ll)
    lam, vll = best
    Xa = ens_matrix(rows)
    mu, sd = Xa.mean(0), Xa.std(0) + 1e-9
    ya, oa = _arrays(rows)
    w = fit_logit(np.hstack([np.ones((len(rows), 1)), (Xa - mu) / sd]), ya, oa, lam)
    abstain = not (vll < base - 0.0005)
    return {"abstain": abstain, "reason": ("validation log-loss %.4f vs market %.4f" % (vll, base)), "lam": lam,
            "val_ll": round(vll, 5), "base_ll": round(base, 5), "n": len(rows),
            "w": [round(float(v), 6) for v in w], "mu": [round(float(v), 6) for v in mu], "sd": [round(float(v), 6) for v in sd]}


def ens_prob(m, r):
    x = (np.array(r["x"] + r["s"] + [r["zd"]], float) - np.array(m["mu"])) / np.array(m["sd"])
    return float(sig(r["lm"] + m["w"][0] + float(np.dot(np.array(m["w"][1:]), x))))


# --------------------------------------------------------------------------- trading rules (same fills/fees as everything else)

def trade_dir(direction, p, bid, ask, edge=EDGE):
    """Buy in `direction` (+1 YES / -1 NO) if P beats the ask by >= edge. -> (side, entry, fee, edge) or None."""
    if direction > 0:
        side, entry, ps = "YES", ask, p
    elif direction < 0:
        side, entry, ps = "NO", 1.0 - bid, 1.0 - p
    else:
        return None
    if not (0.01 <= entry <= 0.99):
        return None
    e = ps - entry
    if e < edge:
        return None
    return side, round(entry, 4), model.fee(entry), round(e, 4)


def trade_best(p, bid, ask, edge=EDGE):
    a, b = trade_dir(1, p, bid, ask, edge), trade_dir(-1, p, bid, ask, edge)
    if a and b:
        return a if a[3] >= b[3] else b
    return a or b


def settle(tr, y):
    side, entry, fee, _ = tr
    return model.settle_trade(side, entry, fee, "yes" if y else "no")


# --------------------------------------------------------------------------- walk-forward

def _midnight_after(ts):
    # +26h then snap to ET midnight: correct on 23h/25h DST days too (a plain +86400 drifts by an hour in March/November)
    return learner.et_midnight(learner.et_midnight(ts) + 26 * 3600)


def walk_forward(rows, train_days=TRAIN_DAYS, log=print):
    """Per ET day D: fit on windows settled before D 00:00 ET (trailing train_days), trade D's windows. Out-of-sample only."""
    rows = sorted(rows, key=lambda r: r["o"])
    if not rows:
        return None
    opens = [r["o"] for r in rows]
    d = learner.et_midnight(rows[0]["o"]) + 86400 * train_days
    last = rows[-1]["o"]
    trades = {n: [] for n in ta.SIGNALS}
    trades["ensemble"] = []
    fav = []
    days = []
    while d <= last:
        nxt = int((datetime.fromtimestamp(d, learner.ET) + timedelta(days=1)).replace(hour=0, minute=0, second=0).timestamp())
        lo = bisect.bisect_left(opens, d - train_days * 86400)
        hi = bisect.bisect_left(opens, d)
        train = [r for r in rows[lo:hi] if r["c"] <= d - SETTLE_LAG]
        today = rows[hi:bisect.bisect_left(opens, nxt)]
        fits = {n: fit_signal(train, j) for j, n in enumerate(ta.SIGNALS)}
        ens = fit_ensemble(train, d)
        day = {"date": learner.et_date(d), "n": len(today), "ens_abstain": ens.get("abstain"), "lam": ens.get("lam")}
        for r in today:
            ft5 = model.make_trade((r["bid"] + r["ask"]) / 2, r["bid"], r["ask"])   # fav5 control: buy the favorite at the ask
            if ft5:
                fav.append((r["o"], model.settle_trade(ft5["side"], ft5["entry"], ft5["fee"], "yes" if r["y"] else "no")[2], r["t"]))
            for j, n in enumerate(ta.SIGNALS):
                ft = fits[n]
                sv = r["s"][j]
                if ft is None or sv == 0:
                    continue
                p = float(sig(r["lm"] + ft["a"] + ft["b"] * sv))
                tr = trade_dir(sv, p, r["bid"], r["ask"])
                if tr:
                    win, gross, net = settle(tr, r["y"])
                    trades[n].append((r["o"], net, r["t"], win))
            if not ens.get("abstain"):
                p = ens_prob(ens, r)
                tr = trade_best(p, r["bid"], r["ask"])
                if tr:
                    win, gross, net = settle(tr, r["y"])
                    trades["ensemble"].append((r["o"], net, r["t"], win))
        days.append(day)
        if log:
            log(day["date"], "train", len(train), "today", len(today), "ens", "abstain" if ens.get("abstain") else f"lam={ens.get('lam')}",
                ens.get("reason", ""))
        d = nxt
    return {"trades": trades, "fav": fav, "days": days}


def stats(tr, fav_by_ticker=None, n_tests=21):
    n = len(tr)
    nets = [x[1] for x in tr]
    out = {"trades": n, "wins": sum(x[3] for x in tr) if n else 0, "net": round(sum(nets), 2)}
    out["hit"] = round(out["wins"] / n, 4) if n else None
    if n:
        mu = sum(nets) / n
        sd = math.sqrt(sum((v - mu) ** 2 for v in nets) / (n - 1)) if n > 1 else 0.0
        z_b = 3.04 if n_tests >= 20 else 2.8
        out.update(avg=round(mu, 4), ci95=[round(mu - 1.96 * sd / math.sqrt(n), 4), round(mu + 1.96 * sd / math.sqrt(n), 4)],
                   ci_bonf=[round(mu - z_b * sd / math.sqrt(n), 4), round(mu + z_b * sd / math.sqrt(n), 4)])
        if fav_by_ticker is not None:
            same = [fav_by_ticker[x[2]] for x in tr if x[2] in fav_by_ticker]
            out["fav5_same_windows_net"] = round(sum(same), 2)
    else:
        out.update(avg=None, ci95=None, ci_bonf=None)
    return out
