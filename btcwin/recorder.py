"""Background recorder: every few seconds logs the active window + BTC spot, makes the paper call,
and stores the result when a window settles."""
import logging
import threading
import time

from . import config, db, feeds, kalshi, model

log = logging.getLogger("recorder")


def refresh_spot_candles(con, lookback_min=12):
    now = int(time.time())
    end = now - now % 60 + 60
    rows = feeds.coinbase_candles(end - 60 * lookback_min, end)
    con.executemany("INSERT OR REPLACE INTO spot_1m(ts,o,h,l,c) VALUES(?,?,?,?,?)", rows)
    con.commit()
    return len(rows)


def seed_spot_candles(con, hours=5):
    """One call (<=300 candles) so sigma is available right at startup."""
    now = int(time.time())
    end = now - now % 60 + 60
    rows = feeds.coinbase_candles(end - 60 * min(300, hours * 60), end)
    con.executemany("INSERT OR REPLACE INTO spot_1m(ts,o,h,l,c) VALUES(?,?,?,?,?)", rows)
    con.commit()
    return len(rows)


def avg_ticks(con, lo, hi, col="spot"):
    r = con.execute(f"SELECT AVG({col}) a, COUNT({col}) n FROM ticks WHERE ts>=? AND ts<? AND {col} IS NOT NULL", (lo, hi)).fetchone()
    return (r["a"], r["n"])


class Recorder(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="recorder")
        self.stop = threading.Event()
        self.cur = None          # active market dict
        self.pending = {}        # ticker -> window dict waiting for settlement
        self.last_candle_min = 0
        self.errors = 0

    # ---- helpers
    def _ensure_window(self, con, m):
        con.execute(
            "INSERT OR IGNORE INTO windows(ticker,series,open_ts,close_ts,strike,source) VALUES(?,?,?,?,?,'live')",
            (m["ticker"], config.SERIES, m["open_ts"], m["close_ts"], m["strike"]))
        con.execute("UPDATE windows SET strike=COALESCE(strike,?) WHERE ticker=?", (m["strike"], m["ticker"]))

    def _find_active(self):
        try:
            return kalshi.active_market()
        except Exception as e:
            log.warning("active market lookup failed: %s", e)
            return None

    def _refresh_market(self):
        """Fresh quote for the current window; rolls over to the next window when needed."""
        now = time.time()
        if self.cur and now >= self.cur["close_ts"]:
            self.pending[self.cur["ticker"]] = dict(self.cur)
            log.info("window %s closed; waiting for settlement", self.cur["ticker"])
            self.cur = None
        if self.cur is None:
            self.cur = self._find_active()
            return self.cur
        try:
            q = kalshi.get_market(self.cur["ticker"])
            for k in ("yes_bid", "yes_ask", "no_bid", "no_ask", "last"):
                self.cur[k] = q[k]
            self.cur["status"] = q["status"]
            if q["strike"]:
                self.cur["strike"] = q["strike"]
        except Exception as e:
            log.warning("market quote failed: %s", e)
            return None
        return self.cur

    def _settle_pending(self, con):
        for t, w in list(self.pending.items()):
            try:
                m = kalshi.get_market(t)
            except Exception as e:
                log.warning("settle lookup %s failed: %s", t, e)
                continue
            if m["result"] not in ("yes", "no") or m["final"] is None:
                if time.time() - w["close_ts"] > 3600:
                    log.error("giving up on %s", t)
                    del self.pending[t]
                continue
            open_ts, close_ts = w["open_ts"], w["close_ts"]
            s_open, n1 = avg_ticks(con, open_ts - 60, open_ts)
            s_close, n2 = avg_ticks(con, close_ts - 60, close_ts)
            agree = gap = None
            if n1 >= 3 and n2 >= 3:
                agree = int((s_close >= s_open) == (m["result"] == "yes"))
                gap = round(abs(s_close - m["final"]), 2)
            con.execute(
                "UPDATE windows SET final=?, result=?, settled_ts=?, volume=?, standin_open=?, standin_close=?,"
                " standin_agree=?, standin_gap=? WHERE ticker=?",
                (m["final"], m["result"], m["settled_ts"] or int(time.time()), m["volume"], s_open, s_close, agree, gap, t))
            for r in con.execute("SELECT model,minute,side,entry,fee FROM paper WHERE ticker=? AND result IS NULL", (t,)).fetchall():
                win, gross, net = model.settle_trade(r["side"], r["entry"], r["fee"], m["result"])
                con.execute("UPDATE paper SET result=?,win=?,pnl=?,pnl_net=? WHERE ticker=? AND model=? AND minute=?",
                            (m["result"], win, gross, net, t, r["model"], r["minute"]))
            con.commit()
            log.info("SETTLED %s -> %s (strike %.2f final %.2f) stand-in agree=%s gap=%s",
                     t, m["result"].upper(), w["strike"], m["final"], agree, gap)
            del self.pending[t]

    def _maybe_decide(self, con, tick):
        m = self.cur
        if not m or tick["cb"] is None and tick["spot"] is None:
            return
        e = config.DECISION_MIN
        elapsed = tick["ts"] - m["open_ts"]
        if not (e * 60 <= elapsed < e * 60 + 50):
            return
        if con.execute("SELECT 1 FROM paper WHERE ticker=? AND minute=? AND model='dist'", (m["ticker"], e)).fetchone():
            return
        if m["yes_bid"] is None or m["yes_ask"] is None:
            return
        cmap = model._candle_maps(con, m["open_ts"] - 60 * 125, int(tick["ts"]))
        a_open = model.open_average(cmap, m["open_ts"])
        sg = model.trailing_sigma(cmap, m["open_ts"] + e * 60)
        px = tick["cb"] or tick["spot"]
        if a_open is None or sg is None:
            log.warning("not enough candle data for a decision yet")
            return
        n_mom = min(3, e)
        prev = model.spot_context(cmap, m["open_ts"] + (e - n_mom) * 60)
        mom = (px - prev) if prev is not None else 0.0
        d = px - a_open
        probs = model.predict(d, sg, (m["close_ts"] - tick["ts"]) / 60, mom, n_mom)
        for name, p in probs.items():
            tr = model.make_trade(p, m["yes_bid"], m["yes_ask"])
            if not tr:
                continue
            con.execute(
                "INSERT OR IGNORE INTO paper(ticker,model,minute,source,decided_ts,side,p_model,p_mkt,entry,edge,fee,dist,sigma)"
                " VALUES(?,?,?,'live',?,?,?,?,?,?,?,?,?)",
                (m["ticker"], name, e, tick["ts"], tr["side"], round(p, 4), tr["p_mkt"], tr["entry"], tr["edge"], tr["fee"],
                 round(d, 2), round(sg, 2)))
        con.commit()
        log.info("PAPER CALL %s @%dm: dist model P(up)=%.2f vs market %.2f  d=%+.1f sigma=%.1f",
                 m["ticker"], e, probs["dist"], (m["yes_bid"] + m["yes_ask"]) / 2, d, sg)

    # ---- main loop
    def run(self):
        con = db.init()
        try:
            n = seed_spot_candles(con)
            log.info("seeded %d Coinbase 1-minute candles", n)
        except Exception as e:
            log.warning("candle seed failed: %s", e)
        if db.get_meta(con, "first_tick_ts") is None:
            db.set_meta(con, "first_tick_ts", time.time())
        # resume: unsettled live windows from a previous run
        for r in con.execute("SELECT * FROM windows WHERE source='live' AND result IS NULL AND close_ts<?", (time.time(),)):
            self.pending[r["ticker"]] = dict(r)
        nxt = time.time()
        while not self.stop.is_set():
            try:
                self.tick(con)
            except Exception:
                self.errors += 1
                log.exception("tick failed")
            nxt += config.INTERVAL
            delay = nxt - time.time()
            if delay < -config.INTERVAL:   # fell behind (sleep/suspend): resync
                nxt = time.time()
                delay = 0
            self.stop.wait(max(0, delay))

    def tick(self, con):
        now = time.time()
        prices, standin = feeds.poll()
        n_ok = sum(1 for v in prices.values() if v)
        m = self._refresh_market()
        # keep 1-minute candles fresh just after each minute boundary
        cur_min = int(now // 60)
        if cur_min > self.last_candle_min and now % 60 >= 2:
            try:
                refresh_spot_candles(con)
                self.last_candle_min = cur_min
            except Exception as e:
                log.warning("candle refresh failed: %s", e)
        tick = {"ts": now, "cb": prices.get("cb"), "spot": standin}
        yb = ya = None
        if m:
            self._ensure_window(con, m)
            yb, ya = m["yes_bid"], m["yes_ask"]
            mid = (yb + ya) / 2 if yb is not None and ya is not None else m["last"]
            con.execute(
                "INSERT INTO ticks(ts,ticker,strike,yes_bid,yes_ask,no_bid,no_ask,last,p_mid,spot,cb,kr,bs,gm,feeds_ok,feeds_total,kalshi_ok,secs_left)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                (now, m["ticker"], m["strike"], yb, ya, m["no_bid"], m["no_ask"], m["last"], mid, standin,
                 prices.get("cb"), prices.get("kr"), prices.get("bs"), prices.get("gm"), n_ok, len(prices),
                 max(0.0, m["close_ts"] - now)))
            if 20 < now - m["open_ts"] <= 90:   # yes price near the open (later joins are filled from candles)
                con.execute("UPDATE windows SET yes_open=? WHERE ticker=? AND yes_open IS NULL AND ?<0.99 AND ?>0.01",
                            (mid, m["ticker"], mid or 1, mid or 0))
        else:
            con.execute(
                "INSERT INTO ticks(ts,spot,cb,kr,bs,gm,feeds_ok,feeds_total,kalshi_ok) VALUES(?,?,?,?,?,?,?,?,0)",
                (now, standin, prices.get("cb"), prices.get("kr"), prices.get("bs"), prices.get("gm"), n_ok, len(prices)))
        con.commit()
        self._maybe_decide(con, tick)
        self._settle_pending(con)
