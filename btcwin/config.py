"""All settings come from environment variables so nothing needs editing."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name, default, cast=str):
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    try:
        return cast(v)
    except ValueError:
        raise SystemExit(f"Bad value for {name}: {v!r}")


KALSHI_BASE = _env("KALSHI_BASE", "https://api.elections.kalshi.com/trade-api/v2")
SERIES = _env("SERIES", "KXBTC15M")                     # 15-minute BTC up/down series
WINDOW_MIN = 15                                          # window length in minutes
DATA_DIR = Path(_env("DATA_DIR", str(ROOT / "data")))
DB_PATH = DATA_DIR / "btcwin.sqlite3"
HOST = _env("HOST", "127.0.0.1")                         # use 0.0.0.0 to open to your LAN
PORT = _env("PORT", 8787, int)
INTERVAL = _env("RECORD_INTERVAL", 5.0, float)           # seconds between recorder samples
BACKFILL_DAYS = _env("BACKFILL_DAYS", 30, int)           # days of candles used for the backtest
DECISION_MIN = _env("DECISION_MIN", 5, int)              # paper call is made this many minutes into a window
DECISION_MINS = sorted({3, 5, 8, 10, 12, DECISION_MIN})  # minutes evaluated in backtest sensitivity table
PRIMARY_MODEL = _env("PRIMARY_MODEL", "dist")            # dist | mom | blend
MIN_EDGE = _env("MIN_EDGE", 0.03, float)                 # edge (model prob - price) needed for the 'edge-filtered' trades
GOAL_DAYS = _env("GOAL_DAYS", 7, int)                    # recording goal
TZ_NAME = _env("TZ_NAME", "", str)                       # e.g. America/New_York; blank = this computer's timezone
FEE_RATE = 0.07                                          # Kalshi taker fee: ceil(0.07 * P * (1-P)) per contract
USER_AGENT = "btc-window-dashboard/1.0 (paper-trading research; public data only)"
PRODUCT = "BTC-USD"
