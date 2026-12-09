"""Backtest REFERENCE numbers for the pre-registered hourly rules (labelled 'backtest' everywhere). Public data, paper only.
Uses the exact registered rule from btcwin.hourly on the KXBTCD data collected for the swing research (Oct 9 -> Dec 8, 2026):
   python3 -m btcwin.hourly_reference --btcd /workspace/btc-swing/btcd.sqlite3 --out hourly_reference.json
Caveats: the 20-40c NO-side idea was FOUND in this same data (exploratory, after the 9 pre-registered swing ideas failed), so
these numbers are in-sample for the idea itself; only the forward test is evidence. Candle data exists only for strikes within
$600 of spot (research fetch band)."""
import argparse
import json
import sqlite3
import time

from . import hourly as H

HOLDOUT_FROM = 1795050000       # 2026-11-18 00:00 ET (same holdout as the swing research)


def run(db):
    con = sqlite3.connect(db)
    kb = {}
    for t, e, b, a in con.execute("SELECT ticker,end_ts,bid,ask FROM kb"):
        kb.setdefault(t, {})[e] = (None if b is None else round(b * 100), None if a is None else round(a * 100))
    ev = {}
    for t, e, o, c, f, stype, res in con.execute("SELECT ticker,event,open_ts,close_ts,floor,stype,result FROM mk WHERE result IN('yes','no')"):
        if t in kb and stype == "greater":
            ev.setdefault((e, c), []).append((t, f, res))
    sp = dict(sqlite3.connect("/workspace/btc-audit/research.sqlite3").execute("SELECT ts,c FROM spot_1mv").fetchall())
    out = {"pre": {}, "hold": {}}
    allrows = {s: [] for s in ("hr_no2040", "hr_no2040_1pe")}
    n_events = 0
    for (e, c), ms in sorted(ev.items(), key=lambda x: x[0][1]):
        d = c - H.OFFSET
        px = sp.get(d - 60)
        if not px:
            continue
        cands = []
        for t, f, res in ms:
            if abs(f - px) > 600:
                continue
            v = H.quote_at(kb[t], d)
            if v and 0 <= v[0] < v[1] <= 100:
                cands.append({"ticker": t, "strike": f, "yes_ask_c": v[1], "no_ask_c": 100 - v[0], "res": res})
        n_events += 1
        for s in allrows:
            for cd in H.select(s, cands):
                tr = H.trade_from_quotes(cd, cd["res"], kb[cd["ticker"]], d)
                allrows[s].append(dict(tr, ev=e, c=c))
    for s, rows in allrows.items():
        for name, sel in (("pre", [r for r in rows if r["c"] - H.OFFSET < HOLDOUT_FROM]), ("hold", [r for r in rows if r["c"] - H.OFFSET >= HOLDOUT_FROM])):
            out[name][s] = {"logged_fill": H.profile(sel, "net"), "plus1min_fill": H.profile([r for r in sel if r["net1"] is not None] and
                            [dict(r, net=r["net1"], entry=r["entry1"]) for r in sel if r["net1"] is not None], "net")}
    out["events"] = n_events
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--btcd", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    r = run(a.btcd)
    r["label"] = "BACKTEST reference - not forward evidence"
    r["generated"] = time.strftime("%Y-%m-%d %H:%M ET")
    r["periods"] = {"pre": "2026-10-09 -> 2026-11-17", "hold": "2026-11-18 -> 2026-12-08 (last 21 days)"}
    json.dump(r, open(a.out, "w"), indent=1)
    for per in ("pre", "hold"):
        for s, v in r[per].items():
            for fill in ("logged_fill", "plus1min_fill"):
                p = v[fill]
                print(per, s, fill, {k: p.get(k) for k in ("trades", "events", "net", "mean", "hit", "be_hit", "avg_win", "avg_loss", "ci95", "max_dd", "streak")})


if __name__ == "__main__":
    main()
