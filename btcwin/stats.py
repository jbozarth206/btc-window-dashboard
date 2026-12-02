"""Read-only queries that feed the dashboard API."""
import time
from datetime import datetime

from . import config, feeds, model

try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo(config.TZ_NAME) if config.TZ_NAME else None
except Exception:  # missing tzdata on Windows etc.
    _TZ = None


def local(ts):
    return datetime.fromtimestamp(ts, _TZ) if _TZ else datetime.fromtimestamp(ts).astimezone()


def tz_label():
    return local(time.time()).tzname() or "local"


def tz_off():
    return int(local(time.time()).utcoffset().total_seconds())


def _rows(con, sql, args=()):
    return [dict(r) for r in con.execute(sql, args).fetchall()]


# --------------------------------------------------------------------------- live state

def live_model(con, w, tick):
    """What each model says right now for the current window (display only)."""
    if not w or not tick or tick.get("strike") is None:
        return None
    now = time.time()
    px = tick["cb"] or tick["spot"]
    if px is None:
        return None
    cm = model._candle_maps(con, w["open_ts"] - 60 * 125, int(now))
    a_open = model.open_average(cm, w["open_ts"])
    sg = model.trailing_sigma(cm, int(now // 60 * 60))
    if a_open is None or sg is None:
        return None
    prev = model.spot_context(cm, int((now - 180) // 60 * 60))
    mom = (px - prev) if prev is not None else 0.0
    d = px - a_open
    probs = model.predict(d, sg, max(0.0, (w["close_ts"] - now) / 60), mom, 3)
    return {"p": {k: round(v, 4) for k, v in probs.items()}, "dist": round(d, 2), "sigma": round(sg, 2),
            "basis": round(a_open - tick["strike"], 2)}


def state(con):
    now = time.time()
    last = con.execute("SELECT * FROM ticks ORDER BY ts DESC LIMIT 1").fetchone()
    last = dict(last) if last else None
    first_ts = None
    r = con.execute("SELECT v FROM meta WHERE k='first_tick_ts'").fetchone()
    if r:
        first_ts = float(r["v"])
    ticks_total = con.execute("SELECT COUNT(*) FROM ticks").fetchone()[0]
    ticks_24h = con.execute("SELECT COUNT(*) FROM ticks WHERE ts>?", (now - 86400,)).fetchone()[0]
    ticker_ticks = con.execute("SELECT COUNT(*) FROM ticks WHERE ticker IS NOT NULL").fetchone()[0]
    live_windows = con.execute("SELECT COUNT(*) FROM windows WHERE source='live' AND result IN('yes','no')").fetchone()[0]
    age = (now - last["ts"]) if last else None
    feed_list = []
    for k, name in feeds.FEED_NAMES.items():
        v = last.get(k) if last else None
        feed_list.append({"key": k, "name": name, "price": v, "ok": v is not None and age is not None and age < 20})
    rec = {
        "last_tick_age": age, "live": bool(last and age < max(20, config.INTERVAL * 3)),
        "ticks_total": ticks_total, "ticks_24h": ticks_24h, "ticker_ticks": ticker_ticks,
        "live_windows": live_windows, "first_tick_ts": first_ts,
        "elapsed_days": ((now - first_ts) / 86400) if first_ts else 0.0, "goal_days": config.GOAL_DAYS,
        "interval": config.INTERVAL,
    }
    # recording progress counts only time the recorder actually logged (ticks / expected ticks per day)
    cur = None
    cw = None
    if last and last["ticker"] and age < 60 and last["secs_left"] is not None:
        cw = con.execute("SELECT * FROM windows WHERE ticker=?", (last["ticker"],)).fetchone()
        cw = dict(cw) if cw else None
    if cw:
        secs_left = max(0.0, cw["close_ts"] - now)
        mid = last["p_mid"]
        cur = {
            "ticker": cw["ticker"], "open_ts": cw["open_ts"], "close_ts": cw["close_ts"], "secs_left": secs_left,
            "strike": cw["strike"], "yes_bid": last["yes_bid"], "yes_ask": last["yes_ask"], "no_bid": last["no_bid"],
            "no_ask": last["no_ask"], "last": last["last"], "p_mid": mid,
            "spot": last["spot"], "cb": last["cb"],
            "vs_strike": (last["spot"] - cw["strike"]) if last["spot"] and cw["strike"] else None,
            "elapsed": now - cw["open_ts"],
            "model": live_model(con, cw, last),
        }
        pr = con.execute("SELECT * FROM paper WHERE ticker=? AND minute=? AND model=?",
                         (cw["ticker"], config.DECISION_MIN, config.PRIMARY_MODEL)).fetchone()
        cur["paper"] = dict(pr) if pr else None
        cur["decision_in"] = max(0.0, cw["open_ts"] + config.DECISION_MIN * 60 - now)
    strip = _rows(con, "SELECT ticker,open_ts,close_ts,strike,final,result FROM windows WHERE result IN('yes','no') "
                       "ORDER BY close_ts DESC LIMIT 14")
    for s in strip:
        s["label"] = local(s["open_ts"]).strftime("%H:%M")
    bf = con.execute("SELECT v FROM meta WHERE k='backfill'").fetchone()
    import json
    return {
        "now": now, "tz": tz_label(), "tz_off": tz_off(), "clock": local(now).strftime("%H:%M:%S"), "series": config.SERIES,
        "decision_min": config.DECISION_MIN, "primary": config.PRIMARY_MODEL, "min_edge": config.MIN_EDGE,
        "recorder": rec, "feeds": feed_list, "spot": last["spot"] if last else None,
        "feeds_ok": sum(1 for f in feed_list if f["ok"]), "feeds_total": len(feed_list),
        "window": cur, "strip": strip, "backfill": json.loads(bf["v"]) if bf else None,
    }


def chart(con, minutes=90):
    now = time.time()
    lo = now - minutes * 60
    pts = _rows(con, "SELECT ts, spot, cb FROM ticks WHERE ts>=? AND spot IS NOT NULL ORDER BY ts", (lo,))
    first_tick = pts[0]["ts"] if pts else now
    candles = _rows(con, "SELECT ts+60 AS t, c FROM spot_1m WHERE ts+60>=? AND ts+60<? ORDER BY ts", (lo, first_tick))
    series = [[r["t"], r["c"]] for r in candles]
    step = max(1, len(pts) // 500)
    series += [[p["ts"], p["spot"]] for p in pts[::step]]
    if pts and pts[-1] is not pts[::step][-1]:
        series.append([pts[-1]["ts"], pts[-1]["spot"]])
    wins = _rows(con, "SELECT ticker,open_ts,close_ts,strike,result FROM windows WHERE close_ts>=? AND open_ts<=? ORDER BY open_ts",
                 (lo, now + 900))
    return {"now": now, "from": lo, "series": series, "windows": wins, "tz": tz_label(), "tz_off": tz_off()}


# --------------------------------------------------------------------------- scoreboard / results

def _agg_paper(rows, min_edge):
    n = len(rows)
    if not n:
        return {"n": 0}
    wins = sum(r["win"] for r in rows)
    gross = sum(r["pnl"] for r in rows)
    net = sum(r["pnl_net"] for r in rows)
    fav = [r for r in rows if r["p_mkt"] != 0.5]
    fav_hit = sum(1 for r in fav if (r["p_mkt"] > 0.5) == (r["result"] == "yes"))
    edge = [r for r in rows if r["edge"] >= min_edge]
    ew = sum(r["win"] for r in edge)
    return {
        "n": n, "wins": wins, "hit": wins / n, "gross": round(gross, 2), "net": round(net, 2),
        "avg_net": round(net / n, 4), "avg_entry": round(sum(r["entry"] for r in rows) / n, 4),
        "fee_total": round(sum(r["fee"] for r in rows), 2),
        "mkt_hit": (fav_hit / len(fav)) if fav else None,
        "edge_n": len(edge), "edge_hit": (ew / len(edge)) if edge else None,
        "edge_net": round(sum(r["pnl_net"] for r in edge), 2),
        "edge_avg_net": round(sum(r["pnl_net"] for r in edge) / len(edge), 4) if edge else None,
    }


def paper_rows(con, mdl=None, minute=None):
    return _rows(con, "SELECT p.*, w.open_ts FROM paper p JOIN windows w ON w.ticker=p.ticker "
                      "WHERE p.model=? AND p.minute=? AND p.result IN('yes','no') ORDER BY w.open_ts",
                 (mdl or config.PRIMARY_MODEL, minute or config.DECISION_MIN))


def scoreboard(con):
    tot = con.execute("SELECT COUNT(*) n, SUM(result='yes') up, SUM(source='live') live, MIN(open_ts) lo, MAX(open_ts) hi "
                      "FROM windows WHERE result IN('yes','no')").fetchone()
    n, up = tot["n"] or 0, tot["up"] or 0
    ag = con.execute("SELECT COUNT(cb_agree) n, SUM(cb_agree) a FROM windows").fetchone()
    sa = con.execute("SELECT COUNT(standin_agree) n, SUM(standin_agree) a, AVG(standin_gap) g, MAX(standin_gap) mx "
                     "FROM windows WHERE standin_agree IS NOT NULL").fetchone()
    # last 7 days up-rate (more current than the full history)
    wk = con.execute("SELECT COUNT(*) n, SUM(result='yes') up FROM windows WHERE result IN('yes','no') AND open_ts>?",
                     (time.time() - 7 * 86400,)).fetchone()
    return {
        "windows": n, "up": up, "down": n - up, "up_rate": (up / n) if n else None,
        "live_windows": tot["live"] or 0, "backfilled": n - (tot["live"] or 0),
        "first": tot["lo"], "last": tot["hi"],
        "week_n": wk["n"], "week_up_rate": (wk["up"] / wk["n"]) if wk["n"] else None,
        "proxy_agree": (ag["a"] / ag["n"]) if ag["n"] else None, "proxy_n": ag["n"],
        "standin_agree": (sa["a"] / sa["n"]) if sa["n"] else None, "standin_n": sa["n"],
        "standin_gap": sa["g"], "standin_gap_max": sa["mx"],
        "model": _agg_paper(paper_rows(con), config.MIN_EDGE),
        "model_live": _agg_paper([r for r in paper_rows(con) if r["source"] == "live"], config.MIN_EDGE),
        "primary": config.PRIMARY_MODEL, "minute": config.DECISION_MIN, "min_edge": config.MIN_EDGE,
    }


def results(con, n=35):
    rows = _rows(con, """
      SELECT w.ticker, w.open_ts, w.close_ts, w.strike, w.final, w.result, w.yes_open, w.source,
             p.side, p.entry, p.p_model, p.win, p.pnl_net, p.edge
      FROM windows w LEFT JOIN paper p ON p.ticker=w.ticker AND p.model=? AND p.minute=?
      WHERE w.result IN('yes','no') ORDER BY w.open_ts DESC LIMIT ?""", (config.PRIMARY_MODEL, config.DECISION_MIN, n))
    for r in rows:
        r["label"] = local(r["open_ts"]).strftime("%H:%M")
    return {"rows": rows, "tz": tz_label(), "decision_min": config.DECISION_MIN}


# --------------------------------------------------------------------------- time-of-day patterns

_pat_cache = {"key": None, "val": None}


def patterns(con):
    key = con.execute("SELECT COUNT(*), MAX(open_ts) FROM windows WHERE result IN('yes','no')").fetchone()
    key = tuple(key)
    if _pat_cache["key"] == key:
        return _pat_cache["val"]
    grid = [[[0, 0] for _ in range(96)] for _ in range(7)]
    for r in con.execute("SELECT open_ts, result FROM windows WHERE result IN('yes','no')"):
        d = local(r["open_ts"])
        slot = d.hour * 4 + d.minute // 15
        c = grid[d.weekday()][slot]
        c[1] += 1
        if r["result"] == "yes":
            c[0] += 1
    by_hour = [[0, 0] for _ in range(24)]
    by_dow = [[0, 0] for _ in range(7)]
    for dow in range(7):
        for slot in range(96):
            up, n = grid[dow][slot]
            by_hour[slot // 4][0] += up
            by_hour[slot // 4][1] += n
            by_dow[dow][0] += up
            by_dow[dow][1] += n
    val = {"grid": grid, "by_hour": by_hour, "by_dow": by_dow, "tz": tz_label()}
    _pat_cache.update(key=key, val=val)
    return val


# --------------------------------------------------------------------------- backtest

def _brier(pairs):
    return sum((p - y) ** 2 for p, y in pairs) / len(pairs) if pairs else None


def _calib(pairs, bins=10):
    out = []
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        sel = [(p, y) for p, y in pairs if (lo <= p < hi) or (b == bins - 1 and p == 1.0)]
        if sel:
            out.append({"lo": lo, "hi": hi, "pred": sum(p for p, _ in sel) / len(sel),
                        "real": sum(y for _, y in sel) / len(sel), "n": len(sel)})
    return out


def backtest(con, minute=None):
    minute = minute or config.DECISION_MIN
    prim = paper_rows(con, config.PRIMARY_MODEL, minute)
    models = []
    curves = {}
    for m in model.MODELS:
        rows = paper_rows(con, m, minute)
        agg = _agg_paper(rows, config.MIN_EDGE)
        pairs = [(r["p_model"], 1 if r["result"] == "yes" else 0) for r in rows]
        agg.update(model=m, label=model.MODEL_LABELS[m], brier=_brier(pairs))
        models.append(agg)
        cum, c = 0.0, []
        step = max(1, len(rows) // 300)
        for i, r in enumerate(rows):
            cum += r["pnl_net"]
            if i % step == 0 or i == len(rows) - 1:
                c.append([r["open_ts"], round(cum, 2)])
        curves[m] = c
    mk_pairs = [(r["p_mkt"], 1 if r["result"] == "yes" else 0) for r in prim]
    md_pairs = [(r["p_model"], 1 if r["result"] == "yes" else 0) for r in prim]
    ups = sum(y for _, y in mk_pairs)
    sens = []
    for e in config.DECISION_MINS:
        rows = paper_rows(con, config.PRIMARY_MODEL, e)
        a = _agg_paper(rows, config.MIN_EDGE)
        a["minute"] = e
        sens.append(a)
    srcs = {}
    for r in prim:
        srcs[r["source"]] = srcs.get(r["source"], 0) + 1
    return {
        "minute": minute, "primary": config.PRIMARY_MODEL, "n": len(prim), "models": models, "curves": curves,
        "market_brier": _brier(mk_pairs), "model_brier": _brier(md_pairs), "coin_brier": 0.25,
        "always_up": (ups / len(prim)) if prim else None,
        "calib_model": _calib(md_pairs), "calib_market": _calib(mk_pairs),
        "sensitivity": sens, "sources": srcs, "min_edge": config.MIN_EDGE,
        "first": prim[0]["open_ts"] if prim else None, "last": prim[-1]["open_ts"] if prim else None,
        "fee_rate": config.FEE_RATE,
    }
