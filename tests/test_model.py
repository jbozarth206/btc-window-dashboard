"""Run:  python3 -m unittest discover -s tests -v      (stdlib only, no network)"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DATA_DIR"] = tempfile.mkdtemp()

from btcwin import db, kalshi, model, stats  # noqa: E402


class ModelTests(unittest.TestCase):
    def test_fee_is_rounded_up_to_cent(self):
        self.assertEqual(model.fee(0.50), 0.02)   # 0.07*.25 = 1.75c -> 2c
        self.assertEqual(model.fee(0.99), 0.01)
        self.assertEqual(model.fee(0.10), 0.01)   # 0.63c -> 1c

    def test_predict_is_monotonic_in_distance(self):
        lo = model.predict(-30, 25, 8, 0)["dist"]
        mid = model.predict(0, 25, 8, 0)["dist"]
        hi = model.predict(30, 25, 8, 0)["dist"]
        self.assertTrue(lo < mid < hi)
        self.assertAlmostEqual(mid, 0.5, places=2)

    def test_less_time_makes_lead_more_certain(self):
        self.assertGreater(model.predict(20, 25, 2, 0)["dist"], model.predict(20, 25, 12, 0)["dist"])

    def test_trade_picks_side_and_prices_it_at_the_ask(self):
        t = model.make_trade(0.70, 0.60, 0.62)
        self.assertEqual((t["side"], t["entry"]), ("YES", 0.62))
        t = model.make_trade(0.30, 0.60, 0.62)
        self.assertEqual((t["side"], t["entry"]), ("NO", 0.40))   # no ask = 1 - yes bid

    def test_settle_trade(self):
        self.assertEqual(model.settle_trade("YES", 0.60, 0.02, "yes"), (1, 0.40, 0.38))
        self.assertEqual(model.settle_trade("NO", 0.40, 0.02, "yes"), (0, -0.40, -0.42))

    def test_no_trade_when_book_is_empty(self):
        self.assertIsNone(model.make_trade(0.9, 0.0, 1.0))
        self.assertIsNone(model.make_trade(0.9, None, 0.5))


class KalshiParseTests(unittest.TestCase):
    def test_normalize_handles_dollar_fields(self):
        m = kalshi.normalize({"ticker": "KXBTC15M-X", "open_time": "2026-12-02T06:00:00Z", "close_time": "2026-12-02T06:15:00Z",
                              "floor_strike": 59847.42, "yes_bid_dollars": "0.4300", "yes_ask_dollars": "0.4400",
                              "no_bid_dollars": "0.5600", "no_ask_dollars": "0.5700", "result": "", "expiration_value": ""})
        self.assertEqual(m["close_ts"] - m["open_ts"], 900)
        self.assertEqual((m["yes_bid"], m["yes_ask"], m["no_ask"]), (0.43, 0.44, 0.57))
        self.assertIsNone(m["final"])


class DbStatsSmoke(unittest.TestCase):
    def test_empty_db_endpoints_do_not_crash(self):
        con = db.init()
        self.assertEqual(stats.scoreboard(con)["windows"], 0)
        self.assertEqual(stats.backtest(con)["n"], 0)
        self.assertIn("recorder", stats.state(con))
        self.assertEqual(len(stats.patterns(con)["grid"]), 7)


if __name__ == "__main__":
    unittest.main()


class ForwardLogicTests(unittest.TestCase):
    """The forward logger must never use data from after the decision minute."""
    def setUp(self):
        from btcwin import ghrun
        self.ghrun = ghrun
        self.open_ts = 1_800_000_000 - 1_800_000_000 % 900
        self.cm = {}
        px = 60000.0
        for k in range(-130, 20):
            ts = self.open_ts + 60 * k
            self.cm[ts] = (px, px + (1.0 if k % 2 else -1.0))
        t5 = self.open_ts + 300
        self.kb = {t5: {"end_ts": t5, "yes_bid": 0.55, "yes_ask": 0.57, "price": 0.56}}
        self.st = {"id": "x", "model": "dist", "minute": 5, "min_edge": None}

    def test_future_candles_do_not_change_the_decision(self):
        a = self.ghrun.decide(self.st, self.open_ts, self.cm, self.kb)
        poisoned = dict(self.cm)
        for k in range(5, 20):                      # candles that start at/after the decision time
            poisoned[self.open_ts + 60 * k] = (90000.0, 90000.0)
        b = self.ghrun.decide(self.st, self.open_ts, poisoned, self.kb)
        self.assertEqual(a, b)
        self.assertEqual(a["status"], "ok")

    def test_edge_filter_skips(self):
        st = dict(self.st, min_edge=0.5)
        self.assertEqual(self.ghrun.decide(st, self.open_ts, self.cm, self.kb)["status"], "skip_edge")

    def test_missing_quote(self):
        self.assertEqual(self.ghrun.decide(self.st, self.open_ts, self.cm, {})["status"], "no_quote")


class ForwardTickTests(unittest.TestCase):
    def test_idempotent_append_and_chain(self):
        import tempfile, time as _t
        from pathlib import Path
        from btcwin import ghrun
        base = int(_t.time() // 900 * 900 + 900)
        wins = [{"ticker": f"T{i}", "open_ts": base + 900 * i, "close_ts": base + 900 * (i + 1), "result": "yes",
                 "strike": 60000.0, "final": 60010.0} for i in range(3)]
        def cm(a, b):
            return {a + 60 * k: (60000.0 + (k % 3), 60000.0 + (k % 3) + 1) for k in range((b - a) // 60 + 1)}
        def kb(ticker, o, c):
            return {o + 60 * m: {"end_ts": o + 60 * m, "yes_bid": 0.55, "yes_ask": 0.57, "price": 0.56} for m in range(1, 16)}
        avail = [wins[0]]
        orig = (ghrun.settled_since, ghrun.coinbase_map, ghrun.kalshi_map)
        ghrun.settled_since = lambda s, max_pages=8: list(avail); ghrun.coinbase_map = cm; ghrun.kalshi_map = kb
        try:
            with tempfile.TemporaryDirectory() as d:
                _, strategies, rows = ghrun.forward_tick(d)
                self.assertEqual(len(rows), len(strategies))
                _, _, rows = ghrun.forward_tick(d)                     # second run: nothing new
                self.assertEqual(len(rows), len(strategies))
                avail.append(wins[1]); avail.append(wins[2])
                _, _, rows = ghrun.forward_tick(d)                     # catches up on missed windows
                self.assertEqual(len(rows), 3 * len(strategies))
                self.assertEqual(len(ghrun.read_trades(Path(d) / "forward" / "trades.jsonl")), 3 * len(strategies))
                self.assertEqual(len({r["h"] for r in rows}), len(rows))   # every row has its own chained hash
        finally:
            ghrun.settled_since, ghrun.coinbase_map, ghrun.kalshi_map = orig



class CoverageCountsTests(unittest.TestCase):
    def test_elapsed_is_wall_clock_not_log_size(self):
        from btcwin.ghrun import coverage_counts
        start = 1_000_000_000
        # first window (open=start) settles at start+900
        self.assertEqual(coverage_counts(start, start + 899, 0)["windows_elapsed"], 0)
        self.assertEqual(coverage_counts(start, start + 900, 0)["windows_elapsed"], 1)
        self.assertEqual(coverage_counts(start, start + 900, 0)["missed"], 1)
        self.assertEqual(coverage_counts(start, start + 15 * 900, 2),
                         {"windows_logged": 2, "windows_elapsed": 15, "missed": 13})
        # a caught-up log hides nothing
        self.assertEqual(coverage_counts(start, start + 15 * 900, 15)["missed"], 0)
