import json
import sqlite3
import time

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS ticks(
  ts REAL NOT NULL, ticker TEXT, strike REAL,
  yes_bid REAL, yes_ask REAL, no_bid REAL, no_ask REAL, last REAL, p_mid REAL,
  spot REAL, cb REAL, kr REAL, bs REAL, gm REAL,
  feeds_ok INTEGER, feeds_total INTEGER, kalshi_ok INTEGER, secs_left REAL
);
CREATE INDEX IF NOT EXISTS ticks_ts ON ticks(ts);
CREATE INDEX IF NOT EXISTS ticks_ticker ON ticks(ticker);
CREATE TABLE IF NOT EXISTS windows(
  ticker TEXT PRIMARY KEY, series TEXT, open_ts INTEGER, close_ts INTEGER,
  strike REAL, final REAL, result TEXT, settled_ts INTEGER, volume REAL,
  source TEXT, yes_open REAL,
  standin_open REAL, standin_close REAL, standin_agree INTEGER, standin_gap REAL,
  cb_agree INTEGER, evaluated INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS windows_open ON windows(open_ts);
CREATE TABLE IF NOT EXISTS spot_1m(ts INTEGER PRIMARY KEY, o REAL, h REAL, l REAL, c REAL);
CREATE TABLE IF NOT EXISTS kbars(
  ticker TEXT, end_ts INTEGER, yes_bid REAL, yes_ask REAL, price REAL,
  PRIMARY KEY(ticker, end_ts)
);
CREATE TABLE IF NOT EXISTS paper(
  ticker TEXT, model TEXT, minute INTEGER, source TEXT,
  decided_ts REAL, side TEXT, p_model REAL, p_mkt REAL, entry REAL, edge REAL, fee REAL,
  dist REAL, sigma REAL, result TEXT, win INTEGER, pnl REAL, pnl_net REAL,
  PRIMARY KEY(ticker, model, minute)
);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA busy_timeout=30000")
    return con


def init():
    con = connect()
    con.executescript(SCHEMA)
    con.commit()
    if get_meta(con, "first_tick_ts") is None:
        pass
    return con


def get_meta(con, key, default=None):
    r = con.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return json.loads(r["v"]) if r else default


def set_meta(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (key, json.dumps(value)))
    con.commit()


def now():
    return time.time()
