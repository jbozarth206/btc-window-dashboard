"""KXBTCD hourly-lead rules, payoff statistics and the forward logger.  PAPER ONLY: public data, no keys, no orders.

Rule (pre-registered, see research/hourly_preregistration_2026-12-09.md and hourly_strategies.json):
  every hourly KXBTCD event (YES iff BTC settles above the strike), decision time d = close - 30 min.
  candidates = strikes whose YES ask (close of the 1-min candle ending at d; carried forward <= 4 min, never beyond d) is 20-40 cents.
  hr_no2040     buys 1 NO contract at the NO ask (= 1 - YES bid) in EVERY candidate strike, holds to Kalshi's official result.
  hr_no2040_1pe buys 1 NO in at most ONE candidate per event: the one whose YES ask is closest to 30 cents (tie -> lower strike).
Fees: Kalshi taker fee 0.07*p*(1-p) per contract, rounded UP to the centicent, charged on the NO price paid.
Second fill ("+1 min"): the NO ask one minute after d, same rule/fee.  Nothing after d is ever used to choose a trade.
"""
import hashlib
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERIES = "KXBTCD"
OFFSET = 1800
CARRY = 240            # use the last quote at most 4 min old
SPOT_BAND = 1500.0     # only fetch candles for strikes within +-$1500 of spot at d (efficiency; a 20-40c YES ask needs |strike-spot| << this)
LO_C, HI_C = 20, 40


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def fee_cc(p):
    return math.ceil(round(0.07 * p * (1 - p) * 10000, 6)) / 10000 if 0 < p < 1 else 0.0


def quote_at(q, t):
    """q: {end_ts: (yes_bid_cents, yes_ask_cents)}. Latest quote with end_ts in (t-CARRY-1, t] having both sides."""
    for k in range(t, t - CARRY - 1, -60):
        v = q.get(k)
        if v and v[0] is not None and v[1] is not None:
            return v
    return None


def select(variant, cands):
    """cands: list of dicts with yes_ask_c, strike. -> list of chosen candidates."""
    cs = sorted((c for c in cands if LO_C <= c["yes_ask_c"] <= HI_C), key=lambda c: c["strike"])
    if variant == "hr_no2040":
        return cs
    if variant == "hr_no2040_1pe":
        return [min(cs, key=lambda c: (abs(c["yes_ask_c"] - 30), c["strike"]))] if cs else []
    raise ValueError(variant)


def pnl(entry_c, res):
    """One NO contract bought at entry_c cents. -> (win, gross, fee, net) in dollars."""
    p = entry_c / 100.0
    win = res == "no"
    gross = (1 - p) if win else -p
    fee = fee_cc(p)
    return win, round(gross, 4), fee, round(gross - fee, 4)


def trade_from_quotes(c, res, q, d):
    """c: chosen candidate {ticker, strike, yes_ask_c, no_ask_c}; q: quote map for that ticker; d: decision ts."""
    win, gross, fee, net = pnl(c["no_ask_c"], res)
    out = {"ticker": c["ticker"], "strike": c["strike"], "yes_ask": c["yes_ask_c"] / 100, "entry": c["no_ask_c"] / 100,
           "fee": fee, "win": win, "gross": gross, "net": net, "entry1": None, "net1": None}
    v = quote_at(q, d + 60)
    if v:
        e1 = 100 - v[0]
        if 1 <= e1 <= 99:
            out["entry1"] = e1 / 100
            out["net1"] = pnl(e1, res)[3]
    return out


# ------------------------------------------------------------------ statistics (shared by research + PWA summary)

def profile(rows, key="net"):
    """rows: dicts with `net`-like value under `key` and `ev` (cluster id). Payoff profile + event-clustered 95% CI of the mean."""
    xs = [(r["ev"], r[key], r.get("entry"), r.get("fee", 0.0)) for r in rows if r.get(key) is not None]
    n = len(xs)
    if not n:
        return {"trades": 0, "events": 0, "net": 0.0}
    v = [x[1] for x in xs]
    mu = sum(v) / n
    wins = [x for x in v if x > 0]
    losses = [x for x in v if x <= 0]
    g = {}
    for ev, x, _, _ in xs:
        g[ev] = g.get(ev, 0.0) + (x - mu)
    G = len(g)
    se = None
    if G > 1:
        se = math.sqrt(G / (G - 1) * sum(s * s for s in g.values())) / n
    be = sum((x[2] or 0) + x[3] for x in xs) / n if all(x[2] is not None for x in xs) else None
    c = pk = dd = 0.0
    st = best = 0
    for x in v:
        c += x
        pk = max(pk, c)
        dd = min(dd, c - pk)
        st = st + 1 if x <= 0 else 0
        best = max(best, st)
    return {"trades": n, "events": G, "net": round(sum(v), 4), "mean": round(mu, 5), "hit": round(len(wins) / n, 4),
            "be_hit": round(be, 4) if be is not None else None,
            "avg_win": round(sum(wins) / len(wins), 4) if wins else 0.0,
            "avg_loss": round(-sum(losses) / len(losses), 4) if losses else 0.0,
            "se": round(se, 5) if se is not None else None,
            "ci95": [round(mu - 1.96 * se, 5), round(mu + 1.96 * se, 5)] if se is not None else None,
            "max_dd": round(dd, 4), "streak": best}


# ------------------------------------------------------------------ spec / start

def spec():
    return json.loads((ROOT / "hourly_strategies.json").read_text())


def strat_hash(sp, s):
    base = {k: v for k, v in sp.items() if k not in ("strategies", "start_decision_ts", "note")}
    return hashlib.sha256(json.dumps([base, s], sort_keys=True).encode()).hexdigest()[:16]


def jload(p, default=None):
    try:
        return json.loads(Path(p).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def jdump(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")))
    tmp.replace(p)


def ensure_start(out, sp, now):
    """Own start file. Each strategy's start_ts is the pre-registered first decision time. Returns {id: start_ts}."""
    p = Path(out) / "hourly" / "start.json"
    st = jload(p, {"strategies": {}})
    changed, active = False, {}
    for s in sp["strategies"]:
        cur = st["strategies"].get(s["id"])
        h = strat_hash(sp, s)
        if cur is None:
            cur = {"start_ts": int(sp["start_decision_ts"]), "created_ts": int(now), "hash": h,
                   "code_sha": os.environ.get("GITHUB_SHA", "local"), "backfilled": int(now) > int(sp["start_decision_ts"])}
            st["strategies"][s["id"]] = cur
            changed = True
            log("hourly strategy STARTED", s["id"], "first decision", time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(cur["start_ts"])))
        if cur["hash"] != h:
            log("hourly strategy", s["id"], "changed after its start - skipped (give it a new id)")
            continue
        active[s["id"]] = cur["start_ts"]
    if changed:
        jdump(p, st)
    return active


# ------------------------------------------------------------------ live fetch (public Kalshi + Coinbase)

def _k():
    from . import kalshi
    return kalshi


def list_event(close_ts):
    """All KXBTCD markets closing exactly at close_ts -> list of raw dicts (may be empty)."""
    k = _k()
    ms, cursor = [], ""
    while True:
        d = k._get("/markets", series_ticker=SERIES, min_close_ts=close_ts, max_close_ts=close_ts, limit=1000, cursor=cursor or None)
        ms += d.get("markets", [])
        cursor = d.get("cursor") or ""
        if not cursor or not d.get("markets"):
            return ms


def candle_map(ticker, lo, hi):
    k = _k()
    for hist in (False, True):
        try:
            cs = k.candles(ticker, lo, hi, historical=hist, series=SERIES)
        except Exception:
            continue
        if cs:
            return {c["end_ts"]: (None if c["yes_bid"] is None else round(c["yes_bid"] * 100), None if c["yes_ask"] is None else round(c["yes_ask"] * 100))
                    for c in cs}
    return {}


def spot_before(d):
    """BTC-USD (Coinbase) close of the 1-min candle that ended at or before d. None if unavailable."""
    from . import feeds
    rows = feeds.coinbase_candles(d - 300, d)
    best = None
    for ts, o, h, l, c in rows:
        if ts + 60 <= d and (best is None or ts > best[0]):
            best = (ts, c)
    return best[1] if best else None


def decide_event(sp, active, close_ts, raw_markets, spot, now):
    """Pure given inputs + candle fetches. -> list of row dicts (without chain fields)."""
    d = close_ts - OFFSET
    ev = raw_markets[0].get("event_ticker") if raw_markets else None
    near = [m for m in raw_markets if m.get("strike_type") == "greater" and m.get("floor_strike") is not None
            and abs(float(m["floor_strike"]) - spot) <= SPOT_BAND]
    res = {m["ticker"]: (m.get("result") or "").lower() for m in raw_markets}
    with ThreadPoolExecutor(max_workers=8) as ex:
        qs = dict(zip([m["ticker"] for m in near], ex.map(lambda m: candle_map(m["ticker"], d - 600, d + 180), near)))
    cands = []
    for m in near:
        v = quote_at(qs[m["ticker"]], d)
        if v and 0 <= v[0] < v[1] <= 100:
            cands.append({"ticker": m["ticker"], "strike": float(m["floor_strike"]), "yes_ask_c": v[1], "yes_bid_c": v[0], "no_ask_c": 100 - v[0]})
    rows = []
    for s in sp["strategies"]:
        if s["id"] not in active or d < active[s["id"]]:
            continue
        chosen = select(s["id"], cands)
        base = {"ev": ev, "c": close_ts, "d": d, "s": s["id"], "spot": round(spot, 2), "n_cand": len([c for c in cands if LO_C <= c["yes_ask_c"] <= HI_C])}
        if not chosen:
            rows.append(dict(base, status="no_candidate", took=False))
            continue
        for c in chosen:
            r = res[c["ticker"]]
            if r not in ("yes", "no"):
                rows.append(dict(base, status="no_result", took=False, ticker=c["ticker"]))
                continue
            t = trade_from_quotes(c, r, qs[c["ticker"]], d)
            rows.append(dict(base, status="ok", took=True, res=r, **t))
    return rows


def read_rows(p):
    p = Path(p)
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


def chain(rows, new):
    last = rows[-1]["h"] if rows else "genesis"
    cum = {}
    for r in rows:
        cum[r["s"]] = r.get("cum", 0.0)
    for r in new:
        cum[r["s"]] = round(cum.get(r["s"], 0.0) + (r["net"] if r.get("took") else 0.0), 4)
        r["cum"] = cum[r["s"]]
        r["logged"] = int(time.time())
        r["h"] = hashlib.sha256((last + json.dumps(r, sort_keys=True)).encode()).hexdigest()[:16]
        last = r["h"]
    return new


def live_capture(out, sp, active, now):
    """Observational only: store the live quotes of the event whose decision time passed <= 15 min ago, once. Never used to choose or price a trade."""
    p = Path(out) / "hourly" / "live.jsonl"
    seen = {r["c"] for r in read_rows(p)}
    start = min(active.values()) if active else None
    if start is None:
        return
    for c in ((int(now) + OFFSET) // 3600 * 3600, (int(now) + OFFSET) // 3600 * 3600 - 3600):   # event closing in 30 min .. just-passed decision
        d = c - OFFSET
        if c in seen or d < start or not (0 <= now - d <= 900):
            continue
        ms = list_event(c)
        if not ms:
            continue
        q = {}
        for m in ms:
            nm = _k().normalize(m)
            if nm["yes_bid"] is not None and nm["yes_ask"] is not None and 0.10 <= nm["yes_ask"] <= 0.50:
                q[m["ticker"]] = [round(nm["yes_bid"] * 100), round(nm["yes_ask"] * 100)]
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            f.write(json.dumps({"c": c, "d": d, "cap": int(now), "lag": int(now - d), "q": q}, separators=(",", ":")) + "\n")
        log("hourly live capture", c, "lag", int(now - d), "s;", len(q), "quotes")


def tick(out, now=None, max_events=6):
    """Log newly settled hourly events (backfilled from candles truncated at d), capture live quotes, write the summary. Never raises."""
    now = time.time() if now is None else now
    try:
        sp = spec()
        active = ensure_start(out, sp, now)
        if not active:
            return None
        try:
            live_capture(out, sp, active, now)
        except Exception as e:
            log("hourly live capture failed:", e)
        tp = Path(out) / "hourly" / "trades.jsonl"
        rows = read_rows(tp)
        done = {(r["c"]) for r in rows}
        first = min(active.values()) + OFFSET
        c = (first + 3599) // 3600 * 3600
        pending = []
        while c + 600 <= now:
            if c not in done:
                pending.append(c)
            c += 3600
        lives = {r["c"]: r for r in read_rows(Path(out) / "hourly" / "live.jsonl")}
        new = []
        for c in pending[:max_events]:
            try:
                ms = list_event(c)
                if not ms:
                    if now - c > 6 * 3600:      # Kalshi listed nothing (maintenance): record it so coverage is visible
                        new += [{"ev": None, "c": c, "d": c - OFFSET, "s": s["id"], "status": "no_event", "took": False}
                                for s in sp["strategies"] if s["id"] in active and c - OFFSET >= active[s["id"]]]
                    continue
                if now - c < 24 * 3600 and any((m.get("result") or "").lower() not in ("yes", "no") for m in ms):
                    log("hourly: event", c, "not fully settled yet"); continue
                spot = spot_before(c - OFFSET)
                if spot is None:
                    log("hourly: no spot for", c, "- deferred"); continue
                rs = decide_event(sp, active, c, ms, spot, now)
                lv = lives.get(c)
                for r in rs:
                    if lv and r.get("took") and r["ticker"] in lv["q"]:
                        r["lv_no"] = (100 - lv["q"][r["ticker"]][0]) / 100
                        r["lv_lag"] = lv["lag"]
                new += rs
                log("hourly logged", ms[0].get("event_ticker"), [(r["s"], r.get("ticker"), r.get("net")) for r in rs][:6])
            except Exception as e:
                log("hourly: event", c, "deferred:", e)
        if new:
            new = chain(rows, new)
            tp.parent.mkdir(parents=True, exist_ok=True)
            with open(tp, "a") as f:
                for r in new:
                    f.write(json.dumps(r, separators=(",", ":"), sort_keys=True) + "\n")
            rows += new
        summ = summary(out, sp, rows, now)
        jdump(Path(out) / "hourly" / "summary.json", summ)
        return summ
    except Exception as e:
        log("hourly tick failed (isolated):", repr(e))
        return None


def summary(out, sp, rows, now):
    st = jload(Path(out) / "hourly" / "start.json", {"strategies": {}})["strategies"]
    lives = read_rows(Path(out) / "hourly" / "live.jsonl")
    res = {"generated_ts": int(now), "rule": sp.get("rule"), "strategies": [], "live_captures": len(lives),
           "live_median_lag_s": sorted(l["lag"] for l in lives)[len(lives) // 2] if lives else None}
    for s in sp["strategies"]:
        mine = [r for r in rows if r["s"] == s["id"]]
        tr = [r for r in mine if r.get("took")]
        ev_logged = {r["c"] for r in mine}
        last = mine[-1] if mine else None
        e1 = [dict(r, net=r.get("net1")) for r in tr if r.get("net1") is not None]
        lvs = [r for r in tr if r.get("lv_no") is not None]
        res["strategies"].append({
            "id": s["id"], "label": s["label"], "start_ts": (st.get(s["id"]) or {}).get("start_ts"),
            "events_logged": len(ev_logged), "events_no_trade": sum(1 for r in mine if not r.get("took")),
            "profile": profile(tr), "profile_1min": profile(e1),
            "recent": [{k: r.get(k) for k in ("c", "ev", "ticker", "strike", "yes_ask", "entry", "res", "net", "cum", "lv_no")} for r in tr[-8:]],
            "cum": [[r["c"], r["cum"]] for r in mine if r.get("took")][-300:],
            "live_vs_candle_no_ask_gap_c": (round(100 * sum(r["lv_no"] - r["entry"] for r in lvs) / len(lvs), 2) if lvs else None), "live_n": len(lvs),
        })
    return res
