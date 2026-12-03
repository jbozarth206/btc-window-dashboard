"""GitHub Actions runner.  PAPER TRADING ONLY - public data, no keys, no orders.

  python -m btcwin.ghrun tick  --out ghdata        every run (~10 min): forward paper-test log + current-window snapshot
  python -m btcwin.ghrun daily --out ghdata        history aggregates + 30-day backtest (skips unless >20h old, --force to override)

FORWARD TEST.  strategies.json is frozen; forward/start.json records its hash and the start time. Only windows that
OPENED after start_ts are logged. Each window is logged once, after it settles, by replaying Kalshi's 1-minute quote
candles and Coinbase 1-minute candles TRUNCATED to what existed at the decision minute (no look-ahead), then appended
to forward/trades.jsonl with a hash chain. Rows are never rewritten; git history is the audit trail.
"""
import argparse
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

from . import config, feeds, kalshi, learner, model, ta_forward

ROOT = Path(__file__).resolve().parent.parent
GOAL_DAYS = int(os.environ.get("FORWARD_DAYS", "14"))


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def jload(p, default=None):
    try:
        return json.loads(Path(p).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def jdump(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":"), sort_keys=False))
    tmp.replace(p)


def strategies_hash():
    raw = json.loads((ROOT / "strategies.json").read_text())
    return hashlib.sha256(json.dumps(raw["strategies"], sort_keys=True).encode()).hexdigest()[:16], raw["strategies"]


def learner_spec():
    return json.loads((ROOT / "strategies.json").read_text()).get("learner")


# --------------------------------------------------------------------------- decisions (no look-ahead)

def coinbase_map(lo, hi):
    """{candle_start: (open, close)} for [lo, hi); chunks of <=300 candles."""
    out = {}
    t = lo - lo % 60
    while t < hi:
        t2 = min(t + 300 * 60, hi)
        for ts, o, h, l, c in feeds.coinbase_candles(t, t2):
            out[ts] = (o, c)
        t = t2
    return out


def kalshi_map(ticker, open_ts, close_ts):
    for hist in (False, True):
        try:
            cs = kalshi.candles(ticker, open_ts, close_ts, historical=hist)
        except Exception:
            continue
        if cs:
            return {c["end_ts"]: c for c in cs}
    return {}


def decide(st, open_ts, cm_all, kb):
    """-> dict(status, side, entry, fee, p_model, p_mkt, edge, took) using ONLY data up to the decision minute."""
    e = st["minute"]
    t = open_ts + 60 * e
    cm = {k: v for k, v in cm_all.items() if k <= t - 60}      # candle starts at or before t-60 => closes at or before t
    a_open = model.open_average(cm, open_ts)
    px = model.spot_context(cm, t)
    sg = model.trailing_sigma(cm, t)
    if a_open is None or px is None or sg is None:
        return {"status": "no_spot_data"}
    k = kb.get(t)
    if not k or k["yes_bid"] is None or k["yes_ask"] is None:
        return {"status": "no_quote"}
    n_mom = min(3, e)
    prev = model.spot_context(cm, t - 60 * n_mom)
    probs = model.predict(px - a_open, sg, config.WINDOW_MIN - e, (px - prev) if prev is not None else 0.0, n_mom)
    if st["model"] == "fav":
        p = (k["yes_bid"] + k["yes_ask"]) / 2
    else:
        p = probs[st["model"]]
    tr = model.make_trade(p, k["yes_bid"], k["yes_ask"])
    if not tr:
        return {"status": "no_quote"}
    took = st["min_edge"] is None or tr["edge"] >= st["min_edge"]
    return {"status": "ok" if took else "skip_edge", "took": took, "side": tr["side"], "entry": tr["entry"], "fee": tr["fee"],
            "p_model": round(p, 4), "p_mkt": tr["p_mkt"], "edge": tr["edge"], "dist": round(px - a_open, 2), "sigma": round(sg, 2)}


# --------------------------------------------------------------------------- forward log

def read_trades(path):
    rows = []
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def settled_since(start_ts, max_pages=40):
    """Every settled KXBTC15M window opened at/after start_ts, oldest first.

    Pages newest-first until a page's oldest open is before start_ts. The page cap is only a
    safety brake (~8000 markets); do not stop early while we are still inside the test window.
    """
    found = {}
    pages = 0
    for page in kalshi.iter_markets(page_limit=200, series_ticker=config.SERIES, status="settled"):
        pages += 1
        for m in page:
            if m["result"] in ("yes", "no") and m["open_ts"] and m["open_ts"] >= start_ts:
                found[m["ticker"]] = m
        oldest = min((m["open_ts"] or 0) for m in page) if page else 0
        if oldest and oldest < start_ts:
            break
        if pages >= max_pages:
            log("settled_since: hit page cap", max_pages, "with", len(found), "windows")
            break
    return sorted(found.values(), key=lambda m: m["open_ts"])


def coverage_counts(start_ts, now, logged):
    """How many 15-min windows have already closed since start_ts, vs how many we logged.

    Wall-clock: a window that opens at start_ts settles at start_ts+900, so at time `now`
    the settled count is max(0, (now-start_ts)//900). Independent of the log, so gaps show up.
    """
    elapsed = max(0, int((now - start_ts) // 900))
    return {"windows_logged": int(logged), "windows_elapsed": elapsed, "missed": max(0, elapsed - int(logged))}


def forward_tick(out):
    out = Path(out)
    sh, strategies = strategies_hash()
    start_p = out / "forward" / "start.json"
    start = jload(start_p)
    now = time.time()
    if start is None:
        start_ts = int(now // 900 * 900 + 900)       # first window that opens after this moment
        start = {"start_ts": start_ts, "created_ts": int(now), "strategies_sha256": sh, "strategies": strategies,
                 "code_sha": os.environ.get("GITHUB_SHA", "local"), "goal_days": GOAL_DAYS,
                 "rules": "forward-only: windows opened at/after start_ts, logged after settlement from quote/price candles truncated at the decision minute; rows append-only + hash-chained"}
        jdump(start_p, start)
        log("forward test STARTED, first eligible window opens", time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(start_ts)))
    if start["strategies_sha256"] != sh:
        raise SystemExit("strategies.json changed after the forward test started - refusing to log (delete forward/ to restart deliberately)")

    # ---- self-learning strategy: its own start time + append-only params history (the 5 above are unaffected)
    lspec = learner_spec()
    lstart, lhist = None, []
    if lspec:
        lhist = jload(out / "learn" / "params.json", {"history": []})["history"]
        lstart = jload(out / "learn" / "start.json")
        if lstart is None and lhist:
            lstart = {"start_ts": int(now // 900 * 900 + 900), "created_ts": int(now), "spec_sha256": learner.spec_hash(lspec), "spec": lspec,
                      "code_sha": os.environ.get("GITHUB_SHA", "local"),
                      "rules": "own forward start; trades only windows that open at/after start_ts with the params in effect when the window opened"}
            jdump(out / "learn" / "start.json", lstart)
            log("learner STARTED, first eligible window opens", time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(lstart["start_ts"])))
        if lstart and lstart["spec_sha256"] != learner.spec_hash(lspec):
            log("learner spec changed after its start - learner rows disabled this run (delete learn/ to restart deliberately)")
            lstart = None

    # ---- technical-analysis strategies: own start times, nightly models (the strategies above are unaffected)
    tsp = ta_forward.spec()
    tactive = ta_forward.ensure_start(out, tsp, now, log)

    trades_p = out / "forward" / "trades.jsonl"
    rows = read_trades(trades_p)
    done = {r["t"] for r in rows}
    cum = {}
    last_h = "genesis"
    for r in rows:
        cum[r["s"]] = r["cum"]
        last_h = r["h"]
    todo = [m for m in settled_since(start["start_ts"]) if m["ticker"] not in done]
    log(f"{len(rows)} rows logged, {len(todo)} newly settled windows to log")
    new_rows = []
    for m in todo:
        cm = coinbase_map(m["open_ts"] - 125 * 60, m["close_ts"])
        kb = kalshi_map(m["ticker"], m["open_ts"], m["close_ts"])
        for st in strategies:
            d = decide(st, m["open_ts"], cm, kb)
            row = {"t": m["ticker"], "o": m["open_ts"], "s": st["id"], "m": st["model"], "min": st["minute"], "res": m["result"],
                   "strike": m["strike"], "final": m["final"], "status": d["status"], "took": bool(d.get("took"))}
            if d["status"] in ("ok", "skip_edge"):
                win, gross, net = model.settle_trade(d["side"], d["entry"], d["fee"], m["result"])
                row.update(side=d["side"], entry=d["entry"], fee=d["fee"], p=d["p_model"], pm=d["p_mkt"], edge=d["edge"],
                           dist=d["dist"], sig=d["sigma"])
                if d["took"]:
                    row.update(win=win, gross=gross, net=net)
                    cum[st["id"]] = round(cum.get(st["id"], 0.0) + net, 4)
            row["cum"] = round(cum.get(st["id"], 0.0), 4)
            row["logged"] = int(time.time())
            row["h"] = hashlib.sha256((last_h + json.dumps(row, sort_keys=True)).encode()).hexdigest()[:16]
            last_h = row["h"]
            new_rows.append(row)
        if lstart and m["open_ts"] >= lstart["start_ts"]:
            ph = learner.params_in_effect(lhist, m["open_ts"])      # params chosen at/before the window opened - never later
            if ph:
                prm = ph["params"]
                d = learner.decide_params(prm, learner.probe(cm, kb, m["open_ts"], [prm["minute"]]).get(prm["minute"]))
                row = {"t": m["ticker"], "o": m["open_ts"], "s": "learn", "m": prm["model"], "min": prm["minute"], "res": m["result"],
                       "strike": m["strike"], "final": m["final"], "status": d["status"], "took": bool(d.get("took")),
                       "par": ph["pid"], "pd": ph["date"]}
                if d["status"] in ("ok", "skip_edge"):
                    win, gross, net = model.settle_trade(d["side"], d["entry"], d["fee"], m["result"])
                    row.update(side=d["side"], entry=d["entry"], fee=d["fee"], p=d["p_model"], pm=d["p_mkt"], edge=d["edge"],
                               dist=d["dist"], sig=d["sigma"])
                    if d["took"]:
                        row.update(win=win, gross=gross, net=net)
                        cum["learn"] = round(cum.get("learn", 0.0) + net, 4)
                row["cum"] = round(cum.get("learn", 0.0), 4)
                row["logged"] = int(time.time())
                row["h"] = hashlib.sha256((last_h + json.dumps(row, sort_keys=True)).encode()).hexdigest()[:16]
                last_h = row["h"]
                new_rows.append(row)
        for row in ta_forward.rows_for_window(out, tsp, tactive, m, kb, log):
            sid = row["s"]
            if row.get("took"):
                cum[sid] = round(cum.get(sid, 0.0) + row["net"], 4)
            row["cum"] = round(cum.get(sid, 0.0), 4)
            row["logged"] = int(time.time())
            row["h"] = hashlib.sha256((last_h + json.dumps(row, sort_keys=True)).encode()).hexdigest()[:16]
            last_h = row["h"]
            new_rows.append(row)
        log("logged", m["ticker"], m["result"].upper(), {r["s"]: (r["status"], r.get("net")) for r in new_rows if r["t"] == m["ticker"]})
    if new_rows:
        with open(trades_p, "a") as f:
            for r in new_rows:
                f.write(json.dumps(r, separators=(",", ":"), sort_keys=True) + "\n")
        rows += new_rows
    return start, strategies, rows


def build_summary(out, start, strategies, rows):
    now = time.time()
    lspec = learner_spec()
    lstart = jload(Path(out) / "learn" / "start.json")
    lhist = jload(Path(out) / "learn" / "params.json", {"history": []})["history"]
    strategies = list(strategies)
    if lspec and lstart:
        strategies.append({"id": "learn", "label": lspec["label"], "role": "learner", "model": "learn", "minute": None, "min_edge": None})
    tsp = ta_forward.spec()
    tst = jload(Path(out) / "ta" / "start.json", {"strategies": {}})["strategies"]
    for tsx in (tsp or {}).get("strategies", []):
        if tsx["id"] in tst:
            strategies.append({"id": tsx["id"], "label": tsx["label"], "role": "ta", "model": tsx["kind"], "minute": ta_forward.ta_bt.MINUTE,
                               "min_edge": (tsp or {}).get("edge")})
    by = {s["id"]: [] for s in strategies}
    for r in rows:
        if r["s"] in by:
            by[r["s"]].append(r)
    res = []
    curves = {}
    for st in strategies:
        rs = by[st["id"]]
        taken = [r for r in rs if r.get("took")]
        nets = [r["net"] for r in taken]
        n = len(nets)
        mean = sum(nets) / n if n else None
        sd = math.sqrt(sum((x - mean) ** 2 for x in nets) / (n - 1)) if n > 1 else None
        ci = 1.96 * sd / math.sqrt(n) if sd is not None else None
        peak = dd = c = 0.0
        pts = []
        for r in rs:
            c = r["cum"]
            peak = max(peak, c)
            dd = min(dd, c - peak)
            if r.get("took") or not pts:
                pts.append([r["o"], c])
        if pts and rs and pts[-1][0] != rs[-1]["o"]:
            pts.append([rs[-1]["o"], rs[-1]["cum"]])
        risked = sum(r["entry"] for r in taken)
        res.append({
            "id": st["id"], "label": st["label"], "role": st["role"], "model": st["model"], "minute": st["minute"], "min_edge": st["min_edge"],
            "windows": len(rs), "trades": n, "wins": sum(r["win"] for r in taken), "hit": (sum(r["win"] for r in taken) / n) if n else None,
            "gross": round(sum(r["gross"] for r in taken), 2), "fees": round(sum(r["fee"] for r in taken), 2), "net": round(sum(nets), 2),
            "avg_net": round(mean, 4) if mean is not None else None, "ci95": round(ci, 4) if ci is not None else None,
            "roi": round(sum(nets) / risked, 4) if risked else None, "max_dd": round(dd, 2),
            "skipped": sum(1 for r in rs if r["status"] == "skip_edge"), "no_data": sum(1 for r in rs if r["status"] in ("no_quote", "no_spot_data")),
        })
        curves[st["id"]] = pts[-700:]
    logged = len({r["t"] for r in rows})
    cov = coverage_counts(start["start_ts"], now, logged)
    recent = [r for r in rows if r["s"] == "dist5"][-40:]
    recent = [{k: r.get(k) for k in ("t", "o", "res", "strike", "final", "status", "took", "side", "entry", "fee", "p", "pm", "edge", "win", "net", "cum")} for r in recent]
    d = next((x for x in res if x["id"] == "dist5"), None)
    n = d["trades"] if d else 0
    if n < 300:
        evidence = f"Too early: {n} default-strategy trades so far (need several hundred before a result means much)."
    elif d["avg_net"] is not None and d["ci95"] is not None and d["avg_net"] - d["ci95"] > 0:
        evidence = "Default strategy net P&L per trade is positive with the 95% interval above zero so far - keep going, re-check the control."
    else:
        evidence = "Default strategy is not distinguishable from a loss/zero after fees (95% interval includes or sits below zero)."
    if cov["missed"]:
        evidence += f" Coverage gap: logged {cov['windows_logged']} of {cov['windows_elapsed']} settled windows ({cov['missed']} missed)."
    learner_block = None
    if lspec:
        wf = jload(Path(out) / "learn" / "walkforward.json")
        cur = lhist[-1] if lhist else None
        learner_block = {
            "id": "learn", "label": lspec["label"], "started": bool(lstart), "start_ts": lstart["start_ts"] if lstart else None,
            "spec_sha256": learner.spec_hash(lspec),
            "spec": {k: lspec[k] for k in ("lookback_days", "min_trades", "minutes", "models", "min_edges", "fallback", "retune")},
            "current": cur, "history": lhist[-14:], "n_retunes": len(lhist),
            "walk_forward": ({k: v for k, v in wf.items() if k != "curve"} if wf else None),
            "note": "Params are re-picked once per ET day on windows that settled before the retune moment; each forward trade records the params used (par/pd). Own start time; the other five strategies are frozen and unaffected.",
        }
    ta_block = ta_forward.summary_block(out, tsp, {k: v["start_ts"] for k, v in tst.items()}) if tsp else None
    summary = {
        "ta": ta_block,
        "learner": learner_block,
        "generated_ts": int(now), "start_ts": start["start_ts"], "goal_end_ts": start["start_ts"] + GOAL_DAYS * 86400,
        "days_elapsed": round(max(0, now - start["start_ts"]) / 86400, 3), "goal_days": GOAL_DAYS,
        "strategies_sha256": start["strategies_sha256"], "code_sha": start["code_sha"], "chain_head": rows[-1]["h"] if rows else None,
        "coverage": cov,
        "paper_only": True, "evidence": evidence, "strategies": res, "curves": curves, "recent": recent,
        "assumptions": "1 contract/trade at the Kalshi 1-min candle close ask at the decision minute (not a tick-level fill), taker fee ~ceil(7%*p*(1-p)), Coinbase 1-min price proxy for the settlement index, no slippage.",
    }
    jdump(Path(out) / "forward" / "summary.json", summary)
    return summary


# --------------------------------------------------------------------------- current window snapshot + recent results

def snapshot(out, strategies):
    now = time.time()
    try:
        m = kalshi.active_market()
    except Exception as e:
        log("snapshot: no active market:", e)
        m = None
    cur = {"snapshot_ts": int(now), "paper_only": True}
    if m:
        cur.update(ticker=m["ticker"], open_ts=m["open_ts"], close_ts=m["close_ts"], strike=m["strike"], yes_bid=m["yes_bid"], yes_ask=m["yes_ask"],
                   no_bid=m["no_bid"], no_ask=m["no_ask"], last=m["last"],
                   p_mid=round((m["yes_bid"] + m["yes_ask"]) / 2, 4) if m["yes_bid"] is not None and m["yes_ask"] is not None else None)
        pend = []
        try:
            cm = coinbase_map(m["open_ts"] - 125 * 60, int(now) + 60)
            kb = kalshi_map(m["ticker"], m["open_ts"], int(now))
            for st in strategies:
                if now >= m["open_ts"] + st["minute"] * 60 + 5:
                    d = decide(st, m["open_ts"], cm, kb)
                    pend.append({"id": st["id"], **{k: d.get(k) for k in ("status", "side", "entry", "p_model", "p_mkt", "edge", "took")}})
            lst = jload(Path(out) / "learn" / "start.json")
            lh = jload(Path(out) / "learn" / "params.json", {"history": []})["history"]
            ph = learner.params_in_effect(lh, m["open_ts"]) if lst and m["open_ts"] >= lst["start_ts"] else None
            if ph and now >= m["open_ts"] + ph["params"]["minute"] * 60 + 5:
                pm = ph["params"]
                d = learner.decide_params(pm, learner.probe(cm, kb, m["open_ts"], [pm["minute"]]).get(pm["minute"]))
                pend.append({"id": "learn", "par": ph["pid"], **{k: d.get(k) for k in ("status", "side", "entry", "p_model", "p_mkt", "edge", "took")}})
        except Exception as e:
            log("snapshot: pending calls failed:", e)
        cur["pending"] = pend
    jdump(Path(out) / "live" / "current.json", cur)


def update_recent(out, rows):
    """Keep recent.json (latest 200 windows): daily mode seeds it with replayed results, ticks add forward ones."""
    p = Path(out) / "history" / "recent.json"
    recent = jload(p, {"rows": []})
    byt = {r["t"]: r for r in recent["rows"]}
    fw = {r["t"]: r for r in rows if r["s"] == "dist5"}
    try:
        for page in kalshi.iter_markets(page_limit=60, series_ticker=config.SERIES, status="settled"):
            for m in page:
                if m["result"] in ("yes", "no"):
                    r = byt.setdefault(m["ticker"], {"t": m["ticker"], "o": m["open_ts"]})
                    r.update(c=m["close_ts"], k=m["strike"], f=m["final"], r=m["result"])
            break
    except Exception as e:
        log("recent: settled list failed:", e)
    for t, r in fw.items():
        if t in byt:
            byt[t].update(src="forward", side=r.get("side"), ent=r.get("entry"), win=r.get("win"), net=r.get("net"), took=r.get("took"))
    out_rows = sorted(byt.values(), key=lambda r: -r["o"])[:200]
    jdump(p, {"generated_ts": int(time.time()), "rows": out_rows})


# --------------------------------------------------------------------------- daily: history + backtest

def daily(out, force=False):
    out = Path(out)
    meta_p = out / "meta.json"
    meta = jload(meta_p, {})
    now0 = time.time()
    if not force:
        # once per America/New_York calendar day: the first run after midnight ET (also keeps the learner's retune on a daily clock)
        if learner.et_date(meta.get("last_daily_ts", 0)) == learner.et_date(now0):
            log("daily: already done for", learner.et_date(now0), "- skipping")
            return
        if now0 - meta.get("last_daily_attempt_ts", 0) < 3 * 3600 and meta.get("last_daily_attempt_ts", 0) > meta.get("last_daily_ts", 0):
            log("daily: last attempt failed less than 3h ago - skipping")
            return
    meta["last_daily_attempt_ts"] = int(now0)
    jdump(meta_p, meta)
    from . import backfill, db, stats          # these read DATA_DIR (temp dir set by the workflow)
    con = db.init()
    t_daily = time.time()
    fresh_db = db.get_meta(con, "hist_done") is None
    log("daily: syncing settled windows", "(full history: new DB)" if fresh_db else "(incremental: cached DB)")
    backfill.sync_windows(con, full_history=fresh_db)
    log(f"daily: windows synced at +{time.time() - t_daily:.0f}s")
    log("daily: Coinbase candles")
    backfill.sync_spot(con, config.BACKFILL_DAYS)
    log("daily: replaying windows for the backtest")
    n = backfill.evaluate_pending(con, config.BACKFILL_DAYS)
    log(f"daily: evaluated {n} windows")
    bt = stats.backtest(con)
    bt["generated_ts"] = int(time.time())
    jdump(out / "backtest" / "summary.json", bt)
    pat = stats.patterns(con)
    pat["generated_ts"] = int(time.time())
    jdump(out / "history" / "patterns.json", pat)
    sb = stats.scoreboard(con)
    sb["generated_ts"] = int(time.time())
    jdump(out / "history" / "scoreboard.json", sb)
    # seed recent.json with replayed dist@5 results (flagged replay) for windows not yet forward-logged
    rec = jload(out / "history" / "recent.json", {"rows": []})
    keep = {r["t"]: r for r in rec["rows"] if r.get("src") == "forward"}
    for r in stats.results(con, 200)["rows"]:
        if r["ticker"] in keep:
            continue
        keep[r["ticker"]] = {"t": r["ticker"], "o": r["open_ts"], "c": r["close_ts"], "k": r["strike"], "f": r["final"], "r": r["result"],
                             "src": "replay", "yo": r["yes_open"], "side": r["side"], "ent": r["entry"], "win": r["win"], "net": r["pnl_net"]}
    jdump(out / "history" / "recent.json", {"generated_ts": int(time.time()),
          "rows": sorted(keep.values(), key=lambda r: -r["o"])[:200]})
    # ---- self-learning strategy: retune once per ET day on windows settled before now, plus a walk-forward reference backtest
    try:
        lspec = learner_spec()
        if lspec:
            log("daily: learner - building tuning samples")
            samples = learner.samples_from_db(con, int(time.time()) - 86400 * (config.BACKFILL_DAYS + 1), lspec["minutes"])
            hist_p = out / "learn" / "params.json"
            hist = jload(hist_p, {"history": []})["history"]
            entry = learner.retune(hist, samples, lspec, time.time())
            if entry:
                hist.append(entry)
                jdump(hist_p, {"note": "append-only: params chosen once per ET day using only windows settled before chosen_ts", "history": hist})
                log("daily: learner retuned ->", entry["pid"], "fallback" if entry["fallback"] else "", entry["sample"])
            else:
                log("daily: learner already retuned for", learner.et_date(time.time()))
            wf = learner.walk_forward(samples, lspec)
            if wf:
                wf["generated_ts"] = int(time.time())
                jdump(out / "learn" / "walkforward.json", wf)
                log("daily: learner walk-forward", {k: wf[k] for k in ("days", "trades", "net")})
    except Exception as e:
        log("daily: learner step failed (backtest outputs still written):", repr(e))
    # ---- technical-analysis models: fit once per ET day on windows settled before now
    try:
        log(f"daily: TA nightly fit at +{time.time() - t_daily:.0f}s")
        ta_forward.nightly(con, out, ta_forward.spec(), time.time(), log=log)
    except Exception as e:
        log("daily: TA nightly failed (other outputs still written):", repr(e))
    meta["last_daily_ts"] = int(time.time())
    meta["last_daily_secs"] = int(time.time() - t_daily)
    jdump(meta_p, meta)
    log(f"daily: done in {time.time() - t_daily:.0f}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["tick", "daily", "daily-due"])
    ap.add_argument("--out", default="ghdata")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.mode == "tick":
        start, strategies, rows = forward_tick(out)
        summary = build_summary(out, start, strategies, rows)
        snapshot(out, strategies)
        update_recent(out, rows)
        meta = jload(out / "meta.json", {})
        meta.update(last_tick_ts=int(time.time()), run_id=os.environ.get("GITHUB_RUN_ID"))
        jdump(out / "meta.json", meta)
        log("tick done; default strategy:", next(s for s in summary["strategies"] if s["id"] == "dist5")["trades"], "trades")
    elif a.mode == "daily-due":
        meta = jload(out / "meta.json", {})
        now0 = time.time()
        due = a.force or (learner.et_date(meta.get("last_daily_ts", 0)) != learner.et_date(now0) and not (
            now0 - meta.get("last_daily_attempt_ts", 0) < 3 * 3600 and meta.get("last_daily_attempt_ts", 0) > meta.get("last_daily_ts", 0)))
        print("true" if due else "false")
    else:
        daily(out, a.force)


if __name__ == "__main__":
    sys.exit(main())
