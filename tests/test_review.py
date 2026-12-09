"""Review fixes (Dec 8 2026): transient data failures are deferred (never logged as permanent no_quote),
coverage ignores Kalshi's maintenance gap, the reality-check view never touches trades.jsonl, health block."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from btcwin import ghrun, ta_forward

NOW = time.time()
START = int(NOW // 900 * 900) - 900 * 8


def win(i):
    o = START + 900 * i
    return {"ticker": f"KXBTC15M-T{i}", "open_ts": o, "close_ts": o + 900, "result": "yes" if i % 2 else "no", "strike": 1.0, "final": 2.0}


def cm_for(o):
    return {k: (100.0 + (k - o) / 600.0, 100.0 + (k - o) / 600.0 + 0.5) for k in range(o - 130 * 60, o + 900, 60)}


def kb_for(o):
    return {o + 60 * e: {"yes_bid": 0.55, "yes_ask": 0.56, "price": 0.55} for e in range(1, 16)}


class ReviewFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        (self.out / "forward").mkdir()
        sh, strategies = ghrun.strategies_hash()
        (self.out / "forward" / "start.json").write_text(json.dumps({"start_ts": START, "strategies_sha256": sh, "strategies": strategies, "code_sha": "t"}))
        self.saved = (ghrun.settled_since, ghrun.coinbase_map, ghrun.kalshi_map, ta_forward.spec, ghrun.learner_spec)
        self.wins = [win(i) for i in range(3)]
        self.fail = set()
        ghrun.settled_since = lambda start, max_pages=40: list(self.wins)
        ghrun.coinbase_map = lambda lo, hi: cm_for(lo + 125 * 60)
        ghrun.kalshi_map = lambda t, o, c: {} if t in self.fail else kb_for(o)
        ta_forward.spec = lambda: None
        ghrun.learner_spec = lambda: None
        ghrun.TICK_INFO.clear()

    def tearDown(self):
        ghrun.settled_since, ghrun.coinbase_map, ghrun.kalshi_map, ta_forward.spec, ghrun.learner_spec = self.saved
        self.tmp.cleanup()

    def test_failed_quote_fetch_is_deferred_then_logged(self):
        self.fail = {"KXBTC15M-T1"}
        _, _, rows = ghrun.forward_tick(self.out)
        self.assertNotIn("KXBTC15M-T1", {r["t"] for r in rows})
        self.assertEqual(ghrun.TICK_INFO["deferred"], ["KXBTC15M-T1"])
        self.assertFalse(any(r["status"] == "no_quote" for r in rows))
        self.fail = set()
        _, _, rows = ghrun.forward_tick(self.out)
        self.assertIn("KXBTC15M-T1", {r["t"] for r in rows})
        lines = (self.out / "forward" / "trades.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 3 * 5)               # 3 windows x 5 frozen strategies, no duplicates
        h = "genesis"                                     # hash chain still valid
        import hashlib
        for ln in lines:
            r = json.loads(ln)
            hh = r.pop("h")
            self.assertEqual(hashlib.sha256((h + json.dumps(r, sort_keys=True)).encode()).hexdigest()[:16], hh)
            h = hh

    def test_old_window_with_no_quotes_is_logged_as_missing(self):
        o = int(NOW) - 72 * 3600
        o -= o % 900
        self.wins = [{"ticker": "KXBTC15M-OLD", "open_ts": o, "close_ts": o + 900, "result": "yes", "strike": 1.0, "final": 2.0}]
        sh, strategies = ghrun.strategies_hash()
        (self.out / "forward" / "start.json").write_text(json.dumps({"start_ts": o, "strategies_sha256": sh, "strategies": strategies, "code_sha": "t"}))
        self.fail = {"KXBTC15M-OLD"}
        _, _, rows = ghrun.forward_tick(self.out)
        self.assertTrue(rows and all(r["status"] == "no_quote" for r in rows))

    def test_coverage_uses_listed_windows(self):
        c = ghrun.coverage_counts(0, 900 * 20 + 5, logged=12, listed=12)
        self.assertEqual((c["missed"], c["not_listed"], c["windows_elapsed"]), (0, 8, 20))
        self.assertEqual(ghrun.coverage_counts(0, 900 * 20 + 5, logged=10, listed=12)["missed"], 2)
        self.assertEqual(ghrun.coverage_counts(0, 900 * 20 + 5, logged=12)["missed"], 8)   # old wall-clock behaviour kept without `listed`

    def test_reality_view_is_separate_and_correct(self):
        _, _, rows = ghrun.forward_tick(self.out)
        before = (self.out / "forward" / "trades.jsonl").read_text()
        real = [json.loads(x) for x in (self.out / "forward" / "realism.jsonl").read_text().splitlines()]
        self.assertEqual(len(real), sum(1 for r in rows if r.get("took")))
        r = next(r for r in rows if r.get("took") and r["side"] == "YES")
        q = next(x for x in real if x["t"] == r["t"] and x["s"] == r["s"])
        self.assertAlmostEqual(q["e1"], 0.56)
        self.assertAlmostEqual(q["ncc"], round(r["gross"] - 0.0173, 4))       # 0.07*.56*.44 = 0.017248 -> 0.0173
        ghrun.update_realism(self.out, rows, {})                               # idempotent
        self.assertEqual(len((self.out / "forward" / "realism.jsonl").read_text().splitlines()), len(real))
        self.assertEqual(before, (self.out / "forward" / "trades.jsonl").read_text())

    def test_fee_centicent(self):
        self.assertEqual(ghrun.fee_centicent(0.5), 0.0175)
        self.assertEqual(ghrun.fee_centicent(0.99), 0.0007)
        self.assertEqual(ghrun.fee_centicent(0.33), 0.0155)   # 0.015477 -> up

    def test_health_block(self):
        (self.out / "meta.json").write_text(json.dumps({"runs": [{"ts": int(NOW) - 3 * 3600, "ev": "schedule"}, {"ts": int(NOW) - 60, "ev": "workflow_dispatch"}]}))
        _, strategies, rows = ghrun.forward_tick(self.out)
        s = ghrun.build_summary(self.out, json.loads((self.out / "forward" / "start.json").read_text()), strategies, rows)
        h = s["health"]
        self.assertEqual(h["runs_24h"], 2)
        self.assertGreaterEqual(h["max_gap_24h_min"], 170)
        self.assertIn(h["status"], ("warn", "bad"))
        self.assertEqual(s["coverage"]["missed"], 0)
        self.assertIn("reality", s["strategies"][0])


class TADefer(unittest.TestCase):
    def test_ta_feed_failure_defers(self):
        import btcwin.feeds as feeds
        saved = feeds.coinbase_candles_v
        feeds.coinbase_candles_v = lambda a, b: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "ta").mkdir()
                (Path(d) / "ta" / "models.json").write_text(json.dumps({"history": [{"date": "x", "chosen_ts": 0, "ensemble": {"abstain": True}, "signals": {}}]}))
                sp = {"strategies": [{"id": "ta_ens", "kind": "ensemble", "label": "e"}]}
                m = win(1)
                with self.assertRaises(ta_forward.Defer):
                    ta_forward.rows_for_window(d, sp, {"ta_ens": 0}, m, kb_for(m["open_ts"]), log=lambda *a: None)
        finally:
            feeds.coinbase_candles_v = saved


if __name__ == "__main__":
    unittest.main()
