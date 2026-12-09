"""Public-data fetcher for the swing research (paper only). Usage: fetch.py eth|btcd"""
import json, sqlite3, sys, time, urllib.request, urllib.parse, calendar, threading
from concurrent.futures import ThreadPoolExecutor
B = 'https://api.elections.kalshi.com/trade-api/v2'
def log(*a): print(time.strftime('%H:%M:%S'), *a, flush=True)
def get(url, tries=6):
    for a in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'paper-research'}), timeout=30) as f:
                return json.load(f)
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            time.sleep(1 + 2 * a)
        except Exception:
            time.sleep(1 + 2 * a)
    return None
ts = lambda s: calendar.timegm(time.strptime(s[:19], '%Y-%m-%dT%H:%M:%S')) if s else None
fz = lambda x: None if x in (None, '') else float(x)
CUT = None
def markets(series, since, con, extra_cols=False):
    cur = ''; n = 0
    while True:
        d = get(f'{B}/markets?' + urllib.parse.urlencode({k: v for k, v in dict(series_ticker=series, status='settled', limit=1000, cursor=cur).items() if v}))
        ms = d.get('markets', []) if d else []
        rows = [(m['ticker'], m.get('event_ticker'), ts(m.get('open_time')), ts(m.get('close_time')), m.get('floor_strike'), m.get('cap_strike'), m.get('strike_type'), (m.get('result') or '').lower(), fz(m.get('expiration_value'))) for m in ms]
        con.executemany('INSERT OR REPLACE INTO mk VALUES(?,?,?,?,?,?,?,?,?)', rows); con.commit(); n += len(rows)
        oldest = min((r[2] or 0) for r in rows) if rows else 0
        cur = d.get('cursor') if d else ''
        if not cur or not ms or oldest < since: break
        if n % 20000 < 1000: log(series, 'markets', n, time.strftime('%F', time.gmtime(oldest)))
    log(series, 'markets total', n)
def candles(series, t, lo, hi):
    hist = hi <= CUT
    u = (f'{B}/historical/markets/{t}/candlesticks' if hist else f'{B}/series/{series}/markets/{t}/candlesticks') + f'?start_ts={lo}&end_ts={hi}&period_interval=1'
    d = get(u)
    out = []
    for c in (d or {}).get('candlesticks') or []:
        out.append((t, c['end_period_ts'], fz((c.get('yes_bid') or {}).get('close_dollars')), fz((c.get('yes_ask') or {}).get('close_dollars'))))
    return t, out
def coinbase(product, start, end, con):
    t = start - start % 60
    while t < end:
        t2 = min(t + 300 * 60, end)
        u = f'https://api.exchange.coinbase.com/products/{product}/candles?granularity=60&start={time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))}&end={time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t2))}'
        d = get(u) or []
        con.executemany('INSERT OR REPLACE INTO spot VALUES(?,?,?)', [(r[0], r[3], r[4]) for r in d])
        con.commit(); t = t2; time.sleep(0.12)
def main(which):
    global CUT
    CUT = ts(get(f'{B}/historical/cutoff')['market_settled_ts'])
    db = f'/workspace/btc-swing/{which}.sqlite3'
    con = sqlite3.connect(db, check_same_thread=False)
    con.executescript('CREATE TABLE IF NOT EXISTS mk(ticker PRIMARY KEY, event, open_ts, close_ts, floor, cap, stype, result, final);'
                      'CREATE TABLE IF NOT EXISTS kb(ticker, end_ts, bid, ask, PRIMARY KEY(ticker,end_ts));'
                      'CREATE TABLE IF NOT EXISTS spot(ts PRIMARY KEY, o, c);')
    now = int(time.time())
    if which == 'eth':
        since = now - 100 * 86400
        coinbase('ETH-USD', since - 3 * 3600, now, con); log('eth spot done')
        markets('KXETH15M', since, con)
        todo = [r for r in con.execute('SELECT ticker,open_ts,close_ts FROM mk WHERE result IN ("yes","no") AND open_ts>=? AND ticker NOT IN (SELECT DISTINCT ticker FROM kb)', (since,))]
        jobs = [(t, o, c) for t, o, c in todo]
        series = 'KXETH15M'
    else:
        since = CUT
        markets('KXBTCD', since, con)
        # BTC spot from the research DB
        r = sqlite3.connect('/workspace/btc-audit/research.sqlite3')
        spot = dict(r.execute('SELECT ts,c FROM spot_1mv WHERE ts>=?', (since - 7200,)).fetchall())
        ev = {}
        for t, e, o, c, f in con.execute('SELECT ticker,event,open_ts,close_ts,floor FROM mk WHERE result IN ("yes","no") AND close_ts>? AND floor IS NOT NULL', (since,)):
            ev.setdefault((e, c), []).append((t, f))
        jobs = []
        for (e, c), ms in ev.items():
            px = spot.get(c - 31 * 60)
            if not px: continue
            for t, f in ms:
                if abs(f - px) <= 600: jobs.append((t, c - 40 * 60, c))
        jobs = [j for j in jobs if not con.execute('SELECT 1 FROM kb WHERE ticker=? LIMIT 1', (j[0],)).fetchone()]
        series = 'KXBTCD'
    log(which, 'candle jobs', len(jobs))
    done = 0
    with ThreadPoolExecutor(6) as ex:
        for t, rows in ex.map(lambda j: candles(series, j[0], j[1], j[2]), jobs):
            con.executemany('INSERT OR REPLACE INTO kb VALUES(?,?,?,?)', rows); done += 1
            if done % 500 == 0: con.commit(); log(which, 'candles', done, '/', len(jobs))
    con.commit(); log(which, 'done')
main(sys.argv[1])
