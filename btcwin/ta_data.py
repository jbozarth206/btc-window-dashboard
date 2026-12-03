"""Data for the technical-analysis research + strategies: Coinbase 1-min candles WITH volume, and Kalshi
1-min quote candles for every settled window in a date range. Public data only, no keys."""
import time
from concurrent.futures import ThreadPoolExecutor

from . import backfill, feeds, kalshi

SCHEMA = """
CREATE TABLE IF NOT EXISTS spot_1mv(ts INTEGER PRIMARY KEY, o REAL, h REAL, l REAL, c REAL, v REAL);
"""


def ensure_schema(con):
    con.executescript(SCHEMA)
    con.commit()


def sync_spot_v(con, start_ts, end_ts=None, log=print):
    ensure_schema(con)
    end = end_ts or int(time.time())
    end = end - end % 60
    start = start_ts - start_ts % 60
    have = {r[0] for r in con.execute("SELECT ts FROM spot_1mv WHERE ts>=? AND ts<?", (start, end))}
    t, chunks = start, 0
    while t < end:
        t2 = min(t + 300 * 60, end)
        missing = sum(1 for k in range(t, t2, 60) if k not in have)
        if missing > 3:
            for attempt in range(4):
                try:
                    rows = feeds.coinbase_candles_v(t, t2)
                    break
                except Exception as e:
                    time.sleep(1 + 2 * attempt)
                    rows = []
            con.executemany("INSERT OR REPLACE INTO spot_1mv(ts,o,h,l,c,v) VALUES(?,?,?,?,?,?)", rows)
            con.commit()
            chunks += 1
            if chunks % 50 == 0:
                log(f"spot_v: {chunks} chunks, at {time.strftime('%Y-%m-%d', time.gmtime(t))}")
            time.sleep(0.11)
        t = t2
    return chunks


def sync_kbars(con, start_ts, end_ts=None, threads=4, log=print):
    """Fetch Kalshi 1-min candles for settled windows in [start_ts, end_ts) that have none stored."""
    end = end_ts or int(time.time())
    rows = con.execute(
        "SELECT w.ticker,w.open_ts,w.close_ts FROM windows w WHERE w.open_ts>=? AND w.open_ts<? AND w.result IN('yes','no') "
        "AND NOT EXISTS (SELECT 1 FROM kbars k WHERE k.ticker=w.ticker) ORDER BY w.open_ts DESC", (start_ts, end)).fetchall()
    if not rows:
        return 0
    try:
        cutoff = kalshi.historical_cutoff()
    except Exception:
        cutoff = None
    done = 0
    with ThreadPoolExecutor(max_workers=threads) as pool:
        jobs = [(r[0], r[1], r[2], cutoff) for r in rows]
        for ticker, cs in pool.map(backfill._fetch_kbars, jobs):
            con.executemany("INSERT OR REPLACE INTO kbars(ticker,end_ts,yes_bid,yes_ask,price) VALUES(?,?,?,?,?)",
                            [(ticker, c["end_ts"], c["yes_bid"], c["yes_ask"], c["price"]) for c in cs])
            done += 1
            if done % 200 == 0:
                con.commit()
                log(f"kbars: {done}/{len(rows)}")
    con.commit()
    return done
