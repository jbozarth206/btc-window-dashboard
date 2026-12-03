"""Free public BTC spot feeds (no keys). The recorder polls all of them each tick."""
import time
from concurrent.futures import ThreadPoolExecutor
from statistics import median

from . import config
from .http import get_json

COINBASE = "https://api.exchange.coinbase.com/products/{p}/"


def _coinbase():
    return float(get_json(COINBASE.format(p=config.PRODUCT) + "ticker", timeout=4, retries=1)["price"])


def _kraken():
    d = get_json("https://api.kraken.com/0/public/Ticker?pair=XBTUSD", timeout=4, retries=1)
    return float(next(iter(d["result"].values()))["c"][0])


def _bitstamp():
    return float(get_json("https://www.bitstamp.net/api/v2/ticker/btcusd/", timeout=4, retries=1)["last"])


def _gemini():
    return float(get_json("https://api.gemini.com/v1/pubticker/btcusd", timeout=4, retries=1)["last"])


FEEDS = {"cb": _coinbase, "kr": _kraken, "bs": _bitstamp, "gm": _gemini}
FEED_NAMES = {"cb": "Coinbase", "kr": "Kraken", "bs": "Bitstamp", "gm": "Gemini"}
_pool = ThreadPoolExecutor(max_workers=len(FEEDS))


def poll():
    """Return ({feed: price|None}, standin) where standin = median of live feeds."""
    futs = {k: _pool.submit(fn) for k, fn in FEEDS.items()}
    prices = {}
    for k, f in futs.items():
        try:
            v = f.result(timeout=6)
            prices[k] = v if v and v > 0 else None
        except Exception:
            prices[k] = None
    live = [v for v in prices.values() if v]
    return prices, (median(live) if live else None)


def coinbase_candles(start_ts, end_ts):
    """Coinbase 1-minute candles [start_ts, end_ts) -> list of (start_ts, o, h, l, c). Max 300 per call."""
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    url = COINBASE.format(p=config.PRODUCT) + f"candles?granularity=60&start={iso(start_ts)}&end={iso(end_ts)}"
    rows = get_json(url, timeout=10)
    # Coinbase rows are [time, low, high, open, close, volume]
    return [(int(r[0]), float(r[3]), float(r[2]), float(r[1]), float(r[4])) for r in rows]


def coinbase_candles_v(start_ts, end_ts):
    """Like coinbase_candles but keeps volume: -> list of (start_ts, o, h, l, c, v). Max 300 per call."""
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    url = COINBASE.format(p=config.PRODUCT) + f"candles?granularity=60&start={iso(start_ts)}&end={iso(end_ts)}"
    rows = get_json(url, timeout=10)
    return [(int(r[0]), float(r[3]), float(r[2]), float(r[1]), float(r[4]), float(r[5])) for r in rows]
