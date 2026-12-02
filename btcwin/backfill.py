"""History: pulls every settled window of the series (live + Kalshi's historical archive) and, for the
last N days, 1-minute Kalshi + Coinbase candles so the model can be back-tested from day one."""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import config, db, feeds, kalshi, model

log = logging.getLogger("backfill")


def _store_windows(con, ms):
    n = 0
    for m in ms:
        # strike/final are missing on some archived markets; the up/down result is still valid
        if m["result"] not in ("yes", "no") or not m["open_ts"] or not m["close_ts"]:
            continue
        cur = con.execute(
            "INSERT OR IGNORE INTO windows(ticker,series,open_ts,close_ts,strike,final,result,settled_ts,volume,source)"
            " VALUES(?,?,?,?,?,?,?,?,?,'backfill')",
            (m["ticker"], config.SERIES, m["open_ts"], m["close_ts"], m["strike"], m["final"], m["result"], m["settled_ts"], m["volume"]))
        n += cur.rowcount
    con.commit()
    return n


def sync_windows(con, full_history=False):
    total = 0
    # 1) recently settled (live API, newest first). Stop once a whole page is already known.
    for page in kalshi.iter_markets(series_ticker=config.SERIES, status="settled"):
        new = _store_windows(con, page)
        total += new
        if new == 0 and not full_history:
            break
    # 2) archived markets (before the historical cutoff) - only needed once
    if db.get_meta(con, "hist_done") is None or full_history:
        for page in kalshi.iter_markets("/historical/markets", series_ticker=config.SERIES):
            total += _store_windows(con, page)
        db.set_meta(con, "hist_done", time.time())
    return total


def sync_spot(con, days):
    """Coinbase 1-minute candles from now-days back to now (fills gaps only)."""
    now = int(time.time())
    end = now - now % 60 + 60
    start = end - 86400 * days - 3 * 3600
    have = {r[0] for r in con.execute("SELECT ts FROM spot_1m WHERE ts>=?", (start,))}
    t = start
    chunks = 0
    while t < end:
        t2 = min(t + 300 * 60, end)
        # skip chunks that are already (almost) fully present
        missing = sum(1 for k in range(t, t2, 60) if k not in have)
        if missing > 3:
            rows = feeds.coinbase_candles(t, t2)
            con.executemany("INSERT OR REPLACE INTO spot_1m(ts,o,h,l,c) VALUES(?,?,?,?,?)", rows)
            con.commit()
            chunks += 1
            time.sleep(0.12)
        t = t2
    return chunks


def _fetch_kbars(args):
    ticker, open_ts, close_ts, cutoff = args
    hist = cutoff is not None and close_ts < cutoff
    for attempt_hist in (hist, not hist):
        try:
            cs = kalshi.candles(ticker, open_ts, close_ts, historical=attempt_hist)
            if cs:
                return ticker, cs
        except Exception:
            continue
    return ticker, []


def evaluate_pending(con, days, progress=None):
    since = int(time.time()) - 86400 * days
    rows = con.execute(
        "SELECT * FROM windows WHERE open_ts>=? AND result IN('yes','no') AND evaluated=0 ORDER BY open_ts DESC", (since,)
    ).fetchall()
    if not rows:
        return 0
    try:
        cutoff = kalshi.historical_cutoff()
    except Exception:
        cutoff = None
    by_ticker = {r["ticker"]: r for r in rows}
    done = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [(r["ticker"], r["open_ts"], r["close_ts"], cutoff) for r in rows]
        for ticker, cs in pool.map(_fetch_kbars, jobs):
            w = by_ticker[ticker]
            con.executemany(
                "INSERT OR REPLACE INTO kbars(ticker,end_ts,yes_bid,yes_ask,price) VALUES(?,?,?,?,?)",
                [(ticker, c["end_ts"], c["yes_bid"], c["yes_ask"], c["price"]) for c in cs])
            model.evaluate_window(con, w)
            con.commit()   # short write transactions so the live recorder never waits on us
            done += 1
            if done % 100 == 0 and progress:
                progress(done, len(rows))
    con.commit()
    return done


class Backfiller(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="backfill")
        self.stop = threading.Event()

    def _state(self, con, phase, done=0, total=0):
        db.set_meta(con, "backfill", {"phase": phase, "done": done, "total": total, "ts": time.time()})

    def run(self):
        con = db.init()
        first = True
        while not self.stop.is_set():
            try:
                self._state(con, "windows")
                n = sync_windows(con)
                log.info("synced settled windows (+%d)", n)
                self._state(con, "spot")
                c = sync_spot(con, config.BACKFILL_DAYS)
                log.info("spot candles synced (%d chunks)", c)
                self._state(con, "evaluating")
                total = con.execute("SELECT COUNT(*) FROM windows WHERE evaluated=0 AND result IN('yes','no') AND open_ts>=?",
                                    (int(time.time()) - 86400 * config.BACKFILL_DAYS,)).fetchone()[0]
                done = evaluate_pending(con, config.BACKFILL_DAYS, lambda d, t: self._state(con, "evaluating", d, t))
                log.info("evaluated %d/%d windows for the backtest", done, total)
                self._state(con, "idle", done, total)
            except Exception:
                log.exception("backfill pass failed")
            self.stop.wait(300 if not first else 300)
            first = False
