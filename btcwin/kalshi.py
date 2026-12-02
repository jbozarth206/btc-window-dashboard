"""Kalshi PUBLIC market-data endpoints. No keys, no account, read-only."""
import calendar
import time
from urllib.parse import urlencode

from . import config
from .http import ApiError, get_json


def _f(x):
    try:
        return None if x in (None, "") else float(x)
    except (TypeError, ValueError):
        return None


def _d(obj, key):
    """Read a dollar field whether Kalshi names it 'key_dollars' or 'key'."""
    if not isinstance(obj, dict):
        return None
    v = obj.get(key + "_dollars")
    if v is None:
        v = obj.get(key)
    return _f(v)


def iso_to_ts(s):
    if not s:
        return None
    return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))


def _get(path, **params):
    q = {k: v for k, v in params.items() if v is not None and v != ""}
    url = config.KALSHI_BASE + path + ("?" + urlencode(q) if q else "")
    return get_json(url)


def normalize(m):
    """Flatten one Kalshi market into the fields we use."""
    return {
        "ticker": m.get("ticker"),
        "status": m.get("status"),
        "open_ts": iso_to_ts(m.get("open_time")),
        "close_ts": iso_to_ts(m.get("close_time")),
        "strike": _f(m.get("floor_strike")),
        "final": _f(m.get("expiration_value")),
        "result": (m.get("result") or "").lower(),
        "settled_ts": iso_to_ts(m.get("settlement_ts")),
        "volume": _d(m, "volume_fp") if "volume_fp" in m else _f(m.get("volume")),
        "yes_bid": _d(m, "yes_bid"), "yes_ask": _d(m, "yes_ask"),
        "no_bid": _d(m, "no_bid"), "no_ask": _d(m, "no_ask"),
        "last": _d(m, "last_price"),
    }


def get_market(ticker):
    return normalize(_get(f"/markets/{ticker}")["market"])


def active_market(series=None):
    """The currently trading window of the series (soonest close in the future)."""
    series = series or config.SERIES
    d = _get("/markets", series_ticker=series, status="open", limit=5)
    now = time.time()
    ms = [normalize(m) for m in d.get("markets", [])]
    ms = [m for m in ms if m["close_ts"] and m["close_ts"] > now and m["strike"]]
    ms.sort(key=lambda m: m["close_ts"])
    return ms[0] if ms else None


def iter_markets(path="/markets", page_limit=1000, **params):
    cursor = ""
    while True:
        d = _get(path, limit=page_limit, cursor=cursor or None, **params)
        ms = d.get("markets", [])
        yield [normalize(m) for m in ms]
        cursor = d.get("cursor") or ""
        if not cursor or not ms:
            return


def historical_cutoff():
    return iso_to_ts(_get("/historical/cutoff").get("market_settled_ts"))


def candles(ticker, start_ts, end_ts, historical=False, series=None):
    """1-minute candles -> list of dicts (end_ts, yes_bid, yes_ask, price) using closes."""
    series = series or config.SERIES
    if historical:
        d = _get(f"/historical/markets/{ticker}/candlesticks", start_ts=start_ts, end_ts=end_ts, period_interval=1)
    else:
        d = _get(f"/series/{series}/markets/{ticker}/candlesticks", start_ts=start_ts, end_ts=end_ts, period_interval=1)
    out = []
    for c in d.get("candlesticks", []):
        out.append({
            "end_ts": c.get("end_period_ts"),
            "yes_bid": _d(c.get("yes_bid"), "close"),
            "yes_ask": _d(c.get("yes_ask"), "close"),
            "price": _d(c.get("price"), "close"),
        })
    return out
