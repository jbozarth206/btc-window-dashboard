"""One-off (re-runnable) walk-forward research over the backfill: every TA signal + the ensemble, out-of-sample only,
split into a discovery period and a final holdout. Writes ta_backtest.json.   PAPER ONLY.

    DATA_DB=data/research.sqlite3 python -m btcwin.ta_research --out ta_backtest.json
"""
import argparse
import json
import os
import pickle
import sqlite3
import time

from . import learner, ta, ta_bt

HOLDOUT_DAYS = 21


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def run(db_path, out, days=91, cache=None):
    con = sqlite3.connect(db_path, timeout=60)
    con.row_factory = sqlite3.Row
    now = int(time.time())
    start = now - days * 86400
    if cache and os.path.exists(cache):
        rows = pickle.load(open(cache, "rb"))
        log("dataset from cache", len(rows))
    else:
        t0 = time.time()
        rows = ta_bt.build_dataset(con, start, now, log=log)
        log(f"dataset: {len(rows)} windows in {time.time() - t0:.0f}s")
        if cache:
            pickle.dump(rows, open(cache, "wb"))
    t0 = time.time()
    wf = ta_bt.walk_forward(rows, log=None)
    log(f"walk-forward in {time.time() - t0:.0f}s over {len(wf['days'])} days")
    oos_days = [d["date"] for d in wf["days"]]
    hold_from = oos_days[-HOLDOUT_DAYS] if len(oos_days) > HOLDOUT_DAYS else oos_days[0]
    hold_ts = int(learner.datetime.strptime(hold_from, "%Y-%m-%d").replace(tzinfo=learner.ET).timestamp())
    fav_all = {t: n for (_, n, t) in wf["fav"]}
    def split(tr):
        return [x for x in tr if x[0] < hold_ts], [x for x in tr if x[0] >= hold_ts]
    fav_tr = [(o, n, t, 1 if n > 0 else 0) for (o, n, t) in wf["fav"]]
    fd, fh = split(fav_tr)
    table = []
    for name in list(ta.SIGNALS) + ["ensemble"]:
        tr = wf["trades"][name]
        d, h = split(tr)
        full = ta_bt.stats(tr, fav_all)
        sd, sh = ta_bt.stats(d, fav_all), ta_bt.stats(h, fav_all)
        title, info = ta.SIGNAL_INFO.get(name, ("TA ensemble", "Ridge logistic regression on every feature above + the distance model, offset by the market price; retrained nightly; abstains when it can't beat the market on validation."))
        fav_pt = (sum(x[1] for x in fav_tr) / len(fav_tr)) if fav_tr else None
        table.append({"id": name, "title": title, "info": info, "full": full, "discovery": sd, "holdout": sh,
                      "beats_fav5": bool(full["trades"] and fav_pt is not None and full["avg"] > fav_pt),
                      "bonf_positive": bool(full["trades"] > 1 and full["ci_bonf"] and full["ci_bonf"][0] > 0)})
    singles = [r for r in table if r["id"] != "ensemble"]
    cands = [r for r in singles if r["discovery"]["trades"] >= 30 and r["discovery"]["net"] > 0
             and r["holdout"]["trades"] >= 15 and r["holdout"]["net"] > 0]
    cands.sort(key=lambda r: -r["holdout"]["net"])
    picked = [r["id"] for r in cands[:3]]
    ens_days = [d for d in wf["days"]]
    res = {
        "generated_ts": now, "paper_only": True, "minute": ta_bt.MINUTE, "edge": ta_bt.EDGE, "train_days": ta_bt.TRAIN_DAYS,
        "data_from": learner.et_date(rows[0]["o"]), "data_to": learner.et_date(rows[-1]["o"]), "windows": len(rows),
        "oos_from": oos_days[0], "oos_to": oos_days[-1], "oos_days": len(oos_days),
        "holdout_from": hold_from, "holdout_days": min(HOLDOUT_DAYS, len(oos_days)),
        "fav5": {"full": ta_bt.stats(fav_tr), "discovery": ta_bt.stats(fd), "holdout": ta_bt.stats(fh)},
        "signals": table, "picked": picked,
        "pick_rule": "positive net in discovery (>=30 trades) AND positive net in the holdout (>=15 trades); top 3 by holdout net",
        "multiple_testing": (f"{len(table)} strategies were tested. At 95% confidence about 1 in 20 looks 'significant' by pure luck, "
                             "so single good numbers mean little. ci_bonf is a Bonferroni-style interval (z~3.04) for 21 tests; "
                             "only a positive lower bound there would be real evidence. The holdout was also used to pick, so the forward test is the real check."),
        "ensemble_days": [{"date": d["date"], "abstain": d["ens_abstain"], "lam": d["lam"]} for d in ens_days],
        "ensemble_abstain_days": sum(1 for d in ens_days if d["ens_abstain"]),
        "method": ("Walk-forward, out-of-sample only: each ET day is traded with models fit on the prior %d days of windows that had settled "
                   "before that midnight. Decision at minute %d of each 15-min window, 1 contract at the Kalshi 1-min candle close ask, "
                   "taker fee deducted, trade only if P beats the ask by >= %d cents." % (ta_bt.TRAIN_DAYS, ta_bt.MINUTE, round(ta_bt.EDGE * 100))),
    }
    json.dump(res, open(out, "w"), indent=1)
    log("picked:", picked)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("DATA_DB", "data/research.sqlite3"))
    ap.add_argument("--out", default="ta_backtest.json")
    ap.add_argument("--days", type=int, default=91)
    ap.add_argument("--cache", default="/tmp/ta_rows.pkl")
    a = ap.parse_args()
    run(a.db, a.out, a.days, a.cache)


if __name__ == "__main__":
    main()
