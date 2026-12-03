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


def _spec(**kw):
    s = {"lookback_days": 14, "min_trades": 5, "minutes": [5, 10], "models": ["dist", "fav"], "min_edges": [None, 0.03],
         "fallback": {"model": "dist", "minute": 10, "min_edge": 0.03}, "settle_lag_s": 120}
    s.update(kw)
    return s


def _sample(open_ts, result, p=0.8, bid=0.55, ask=0.57, minutes=(5, 10)):
    pr = {"status": "ok", "p_dist": p, "bid": bid, "ask": ask, "dist": 10.0, "sigma": 20.0}
    return {"open_ts": open_ts, "close_ts": open_ts + 900, "result": result, "probes": {m: dict(pr) for m in minutes}}


class LearnerNoLookaheadTests(unittest.TestCase):
    DAY = 86400

    def test_choice_ignores_windows_that_settle_after_the_cutoff(self):
        from btcwin import learner
        cutoff = 1_800_000_000
        past = [_sample(cutoff - 5 * self.DAY + 900 * i, "yes") for i in range(20)]       # dist (p=.8 -> buy YES) wins in the past
        future_poison = [_sample(cutoff + 900 * i, "no") for i in range(500)]              # and would lose hugely afterwards
        a = learner.choose(past, cutoff, _spec())
        b = learner.choose(past + future_poison, cutoff, _spec())
        self.assertEqual(a, b)
        # a window that opened before the cutoff but settles after (cutoff - lag) is also excluded
        straddle = [dict(_sample(cutoff - 300, "no"))]
        c = learner.choose(past + straddle, cutoff, _spec())
        self.assertEqual(a, c)

    def test_window_just_inside_lag_is_used(self):
        from btcwin import learner
        cutoff = 1_800_000_000
        s = _sample(cutoff - 900 - 120, "yes")                      # closes exactly cutoff - lag
        self.assertEqual(learner.choose([s], cutoff, _spec(min_trades=1))["sample"]["windows"], 1)
        s2 = _sample(cutoff - 900 - 119, "yes")                      # closes 1s too late
        self.assertEqual(learner.choose([s2], cutoff, _spec(min_trades=1))["sample"]["windows"], 0)

    def test_min_trades_guard_falls_back(self):
        from btcwin import learner
        cutoff = 1_800_000_000
        few = [_sample(cutoff - 2 * self.DAY + 900 * i, "yes") for i in range(3)]
        ch = learner.choose(few, cutoff, _spec(min_trades=50))
        self.assertTrue(ch["fallback"])
        self.assertEqual(ch["params"], {"model": "dist", "minute": 10, "min_edge": 0.03})
        many = [_sample(cutoff - 2 * self.DAY + 900 * i, "yes") for i in range(60)]
        ch2 = learner.choose(many, cutoff, _spec(min_trades=50))
        self.assertFalse(ch2["fallback"])

    def test_lookback_excludes_old_windows(self):
        from btcwin import learner
        cutoff = 1_800_000_000
        old = [_sample(cutoff - 20 * self.DAY + 900 * i, "yes") for i in range(30)]
        self.assertEqual(learner.choose(old, cutoff, _spec())["sample"]["windows"], 0)

    def test_params_in_effect_never_uses_a_later_entry(self):
        from btcwin import learner
        h = [{"chosen_ts": 100, "pid": "a"}, {"chosen_ts": 200, "pid": "b"}, {"chosen_ts": 300, "pid": "c"}]
        self.assertIsNone(learner.params_in_effect(h, 99))
        self.assertEqual(learner.params_in_effect(h, 100)["pid"], "a")
        self.assertEqual(learner.params_in_effect(h, 250)["pid"], "b")
        self.assertEqual(learner.params_in_effect(h, 10_000)["pid"], "c")

    def test_retune_is_once_per_et_day_and_append_only(self):
        from btcwin import learner
        now = 1_800_000_000
        e = learner.retune([], [], _spec(), now)
        self.assertIsNotNone(e)
        self.assertIsNone(learner.retune([e], [], _spec(), now + 3600))             # same ET day -> no change
        self.assertIsNotNone(learner.retune([e], [], _spec(), now + 2 * 86400))      # a later day -> new entry

    def test_walk_forward_day_does_not_depend_on_later_days(self):
        from btcwin import learner
        base = learner.et_midnight(1_800_000_000)
        spec = _spec(lookback_days=3, min_trades=3)
        def mk(flip_last):
            out = []
            for d in range(7):
                for i in range(8):
                    res = "yes"
                    if d == 6 and flip_last:
                        res = "no"
                    out.append(_sample(base + d * self.DAY + 7200 + 900 * i, res))
            return out
        a = learner.walk_forward(mk(False), spec)
        b = learner.walk_forward(mk(True), spec)
        # every day except the one whose outcomes changed is identical (its params were fixed before it started)
        self.assertEqual([x for x in a["by_day"][:-1]], [x for x in b["by_day"][:-1]])
        self.assertEqual(a["by_day"][-1]["pid"], b["by_day"][-1]["pid"])            # params for the last day came from earlier days only
        self.assertNotEqual(a["by_day"][-1]["net"], b["by_day"][-1]["net"])

    def test_probe_ignores_candles_after_the_decision_minute_and_matches_decide(self):
        from btcwin import ghrun, learner
        open_ts = 1_800_000_000 - 1_800_000_000 % 900
        cm = {open_ts + 60 * k: (60000.0 + (k % 5), 60000.0 + (k % 5) + 1.0) for k in range(-130, 20)}
        t5 = open_ts + 300
        kb = {t5: {"end_ts": t5, "yes_bid": 0.55, "yes_ask": 0.57, "price": 0.56}}
        pr = learner.probe(cm, kb, open_ts, [5])
        poisoned = dict(cm)
        for k in range(5, 20):
            poisoned[open_ts + 60 * k] = (99999.0, 99999.0)
        self.assertEqual(pr, learner.probe(poisoned, kb, open_ts, [5]))
        # same numbers as the frozen strategies' decide() for the equivalent params
        for me in (None, 0.03):
            st = {"id": "x", "model": "dist", "minute": 5, "min_edge": me}
            self.assertEqual(ghrun.decide(st, open_ts, cm, kb),
                             learner.decide_params({"model": "dist", "minute": 5, "min_edge": me}, pr[5]))
        favst = {"id": "f", "model": "fav", "minute": 5, "min_edge": None}
        self.assertEqual(ghrun.decide(favst, open_ts, cm, kb), learner.decide_params({"model": "fav", "minute": 5, "min_edge": None}, pr[5]))


class LearnerForwardTests(unittest.TestCase):
    def test_start_after_params_params_per_window_and_frozen_rows_untouched(self):
        import json as _json, tempfile, time as _t
        from pathlib import Path
        from btcwin import ghrun, learner
        now = _t.time()
        base = int(now // 900 * 900 + 900)                 # first window of the frozen test
        wins = [{"ticker": f"T{i}", "open_ts": base + 900 * i, "close_ts": base + 900 * (i + 1), "result": "yes",
                 "strike": 60000.0, "final": 60010.0} for i in range(6)]
        def cm(a, b):
            return {a + 60 * k: (60000.0 + (k % 3), 60000.0 + (k % 3) + 1) for k in range((b - a) // 60 + 1)}
        def kb(ticker, o, c):
            return {o + 60 * m: {"end_ts": o + 60 * m, "yes_bid": 0.55, "yes_ask": 0.57, "price": 0.56} for m in range(1, 16)}
        avail = [wins[0], wins[1]]
        orig = (ghrun.settled_since, ghrun.coinbase_map, ghrun.kalshi_map)
        ghrun.settled_since = lambda s, max_pages=8: list(avail); ghrun.coinbase_map = cm; ghrun.kalshi_map = kb
        try:
            with tempfile.TemporaryDirectory() as d:
                d = Path(d)
                _, strategies, rows = ghrun.forward_tick(d)                          # no params yet -> learner not started
                self.assertEqual({r["s"] for r in rows}, {s["id"] for s in strategies})
                self.assertFalse((d / "learn" / "start.json").exists())
                n_locked = len(rows)
                # first retune happens (as the daily job would) -> params in effect for later windows only
                hist = [{"date": learner.et_date(now), "chosen_ts": int(now), "pid": "dist@10/e3c", "params": {"model": "dist", "minute": 10, "min_edge": 0.03}}]
                (d / "learn").mkdir(exist_ok=True)
                (d / "learn" / "params.json").write_text(_json.dumps({"history": hist}))
                avail.extend(wins[2:4])
                _, _, rows = ghrun.forward_tick(d)
                lstart = _json.loads((d / "learn" / "start.json").read_text())
                self.assertGreaterEqual(lstart["start_ts"], int(now))
                # windows 0..3 opened before/around the learner start? only those opening >= its start may have learn rows
                learn_rows = [r for r in rows if r["s"] == "learn"]
                for r in learn_rows:
                    self.assertGreaterEqual(r["o"], lstart["start_ts"])
                    self.assertEqual(r["par"], "dist@10/e3c")
                    self.assertEqual(r["min"], 10)
                # a mid-run retune: new params apply only to windows opening after chosen_ts
                late = base + 900 * 4
                hist.append({"date": "2099-01-01", "chosen_ts": late, "pid": "dist@5/all", "params": {"model": "dist", "minute": 5, "min_edge": None}})
                (d / "learn" / "params.json").write_text(_json.dumps({"history": hist}))
                avail.extend(wins[4:])
                _, _, rows = ghrun.forward_tick(d)
                for r in [x for x in rows if x["s"] == "learn"]:
                    want = "dist@5/all" if r["o"] >= late else "dist@10/e3c"
                    self.assertEqual(r["par"], want, r["t"])
                # frozen strategies: exactly one row per window each, unchanged ids
                for sid in ("dist5", "dist5e3", "dist10e3", "dist12e3", "fav5"):
                    self.assertEqual(len([x for x in rows if x["s"] == sid]), 6)
                # idempotent
                _, _, rows2 = ghrun.forward_tick(d)
                self.assertEqual(len(rows2), len(rows))
        finally:
            ghrun.settled_since, ghrun.coinbase_map, ghrun.kalshi_map = orig

    def test_frozen_hash_ignores_learner_spec(self):
        from btcwin import ghrun
        self.assertEqual(ghrun.strategies_hash()[0], "d0b51f72ef2dc9a0")
