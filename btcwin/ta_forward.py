"""Forward paper trading for the technical-analysis strategies (the TA ensemble + the signals picked by the research).
PAPER ONLY. Each strategy has its own start time (ta/start.json); models are re-fit once per ET day on windows that had
settled before the fit (ta/models.json, append-only); each forward row records the model date it used."""
import hashlib
import json
import os
import time
from pathlib import Path

from . import config, feeds, learner, ta_bt

ROOT = Path(__file__).resolve().parent.parent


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


DEFER_MAX_S = 48 * 3600          # retry a window whose data fetch failed for up to 48h before logging it as missing


class Defer(Exception):
    """Data for this window could not be fetched right now - log nothing for it and retry on the next tick."""


def spec():
    p = ROOT / "ta_strategies.json"
    return json.loads(p.read_text()) if p.exists() else None


def strat_hash(st):
    return hashlib.sha256(json.dumps(st, sort_keys=True).encode()).hexdigest()[:16]


def ensure_start(out, sp, now, log=print):
    """Each TA strategy starts at the first quarter-hour after models exist. Returns {id: start_ts} of active strategies."""
    if not sp:
        return {}
    hist = jload(Path(out) / "ta" / "models.json", {"history": []})["history"]
    st = jload(Path(out) / "ta" / "start.json", {"strategies": {}})
    changed = False
    active = {}
    for s in sp["strategies"]:
        cur = st["strategies"].get(s["id"])
        if cur is None:
            if not hist:
                continue
            cur = {"start_ts": int(now // 900 * 900 + 900), "created_ts": int(now), "hash": strat_hash(s),
                   "code_sha": os.environ.get("GITHUB_SHA", "local")}
            st["strategies"][s["id"]] = cur
            changed = True
            log("TA strategy STARTED", s["id"], "first eligible window opens", time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(cur["start_ts"])))
        if cur["hash"] != strat_hash(s):
            log("TA strategy", s["id"], "changed after its start - skipped (give it a new id instead)")
            continue
        active[s["id"]] = cur["start_ts"]
    if changed:
        jdump(Path(out) / "ta" / "start.json", st)
    return active


def rows_for_window(out, sp, active, m, kb, log=print):
    """Decide every active TA strategy for one settled window m, using only data up to the decision minute."""
    if not active:
        return []
    todo = [s for s in sp["strategies"] if s["id"] in active and m["open_ts"] >= active[s["id"]]]
    if not todo:
        return []
    hist = jload(Path(out) / "ta" / "models.json", {"history": []})["history"]
    mh = learner.params_in_effect(hist, m["open_ts"])           # model fitted at/before the window opened
    t = m["open_ts"] + 60 * ta_bt.MINUTE
    base = {"t": m["ticker"], "o": m["open_ts"], "min": ta_bt.MINUTE, "res": m["result"], "strike": m["strike"], "final": m["final"]}
    row = None
    status = None
    if mh is None:
        status = "no_model"
    else:
        try:
            bars = feeds.coinbase_candles_v(t - 250 * 60, t)
            bars.sort()
        except Exception as e:
            # a transient feed error must not become a permanent "no_data" row: defer the whole window (review fix, Dec 8)
            if time.time() - m["close_ts"] < DEFER_MAX_S:
                raise Defer(f"TA candles failed for {m['ticker']}: {e}")
            log("TA: candles failed for", m["ticker"], e)
            bars = []
        row = ta_bt.window_row(bars, [b[0] for b in bars], m, kb) if bars else None
        if row is None:
            status = "no_data"
    out_rows = []
    for s in todo:
        r = dict(base, s=s["id"], m=s["kind"], took=False)
        if mh:
            r["md"] = mh["date"]
        if status:
            r["status"] = status
            out_rows.append(r)
            continue
        mid = (row["bid"] + row["ask"]) / 2
        tr, p = None, None
        if s["kind"] == "ensemble":
            em = mh.get("ensemble") or {}
            if em.get("abstain") or "w" not in em:
                r["status"] = "abstain"
                out_rows.append(r)
                continue
            p = ta_bt.ens_prob(em, row)
            tr = ta_bt.trade_best(p, row["bid"], row["ask"], sp.get("edge", ta_bt.EDGE))
        else:
            j = list(ta_bt.ta.SIGNALS).index(s["signal"])
            sv = row["s"][j]
            r["sv"] = sv
            fit = (mh.get("signals") or {}).get(s["signal"])
            if sv == 0 or fit is None:
                r["status"] = "no_signal" if sv == 0 else "no_model"
                out_rows.append(r)
                continue
            p = float(ta_bt.sig(row["lm"] + fit["a"] + fit["b"] * sv))
            tr = ta_bt.trade_dir(sv, p, row["bid"], row["ask"], sp.get("edge", ta_bt.EDGE))
        r.update(p=round(p, 4), pm=round(mid, 4))
        if not tr:
            r["status"] = "skip_edge"
        else:
            side, entry, fee, edge = tr
            win, gross, net = ta_bt.settle(tr, row["y"])
            r.update(status="ok", took=True, side=side, entry=entry, fee=fee, edge=edge, win=win, gross=gross, net=net)
        out_rows.append(r)
    return out_rows


def nightly(con, out, sp, now, log=print):
    """Fit the day's models (once per ET date) on the trailing train_days of windows settled before now."""
    if not sp:
        return None
    hp = Path(out) / "ta" / "models.json"
    hist = jload(hp, {"history": []})["history"]
    day = learner.et_date(now)
    if any(h["date"] == day for h in hist):
        log("TA: models already fitted for", day)
        return None
    from . import ta_data
    td = sp.get("train_days", ta_bt.TRAIN_DAYS)
    t0 = time.time()
    ta_data.sync_spot_v(con, int(now) - (td + 1) * 86400 - 6 * 3600, log=log)
    log(f"TA: spot+volume synced in {time.time() - t0:.0f}s")
    t0 = time.time()
    rows = ta_bt.build_dataset(con, int(now) - td * 86400, int(now), log=log)
    rows = [r for r in rows if r["c"] <= now - ta_bt.SETTLE_LAG]
    log(f"TA: {len(rows)} training windows built in {time.time() - t0:.0f}s")
    t0 = time.time()
    ens = ta_bt.fit_ensemble(rows, now)
    sigs = {}
    for s in sp["strategies"]:
        if s["kind"] == "signal":
            j = list(ta_bt.ta.SIGNALS).index(s["signal"])
            sigs[s["signal"]] = ta_bt.fit_signal(rows, j)
    entry = {"date": day, "chosen_ts": int(now), "data_cutoff_ts": int(now) - ta_bt.SETTLE_LAG, "n_train": len(rows),
             "train_from": learner.et_date(rows[0]["o"]) if rows else None, "ensemble": ens, "signals": sigs, "features": ta_bt.ENS_NAMES}
    hist.append(entry)
    jdump(hp, {"note": "append-only: models fitted once per ET day on windows settled before chosen_ts", "history": hist})
    log(f"TA: fitted in {time.time() - t0:.0f}s; ensemble", "ABSTAIN" if ens.get("abstain") else f"lam={ens.get('lam')}", ens.get("reason"))
    return entry


def summary_block(out, sp, active):
    if not sp:
        return None
    hist = jload(Path(out) / "ta" / "models.json", {"history": []})["history"]
    st = jload(Path(out) / "ta" / "start.json", {"strategies": {}})["strategies"]
    cur = hist[-1] if hist else None
    research = jload(Path(out) / "ta" / "backtest.json")
    cm = None
    if cur:
        e = cur.get("ensemble") or {}
        cm = {"date": cur["date"], "chosen_ts": cur["chosen_ts"], "n_train": cur.get("n_train"), "train_from": cur.get("train_from"),
              "ensemble": {k: e.get(k) for k in ("abstain", "reason", "lam", "val_ll", "base_ll", "n")},
              "signals": cur.get("signals")}
        if e.get("w"):
            ranked = sorted(zip(ta_bt.ENS_NAMES, e["w"][1:]), key=lambda kv: -abs(kv[1]))[:6]
            cm["ensemble"]["top_weights"] = [[k, round(v, 3)] for k, v in ranked]
    return {"strategies": [dict(s, start_ts=(st.get(s["id"]) or {}).get("start_ts")) for s in sp["strategies"]],
            "current_model": cm, "n_fits": len(hist),
            "model_history": [{"date": h["date"], "abstain": (h.get("ensemble") or {}).get("abstain"), "lam": (h.get("ensemble") or {}).get("lam"),
                               "n_train": h.get("n_train")} for h in hist[-14:]],
            "research": ({k: research[k] for k in ("oos_from", "oos_to", "oos_days", "holdout_from", "picked", "pick_rule", "windows")}
                         if research else None)}
