import json
import tempfile
import unittest
from pathlib import Path

from btcwin import hourly as H


def mk(ticker, strike, res="no"):
    return {"ticker": ticker, "event_ticker": "KXBTCD-X", "floor_strike": strike, "strike_type": "greater", "result": res}


class TestHourly(unittest.TestCase):
    def test_fee_exact_centicent(self):
        self.assertAlmostEqual(H.fee_cc(0.70), 0.0147, places=4)       # 0.07*.7*.3 = 0.0147 exactly
        self.assertAlmostEqual(H.fee_cc(0.69), 0.0150, places=4)       # 0.014973 -> up to 0.0150
        self.assertEqual(H.fee_cc(1.0), 0.0)

    def test_pnl_no_side(self):
        w, g, f, n = H.pnl(70, "no")
        self.assertTrue(w); self.assertEqual(g, 0.30); self.assertAlmostEqual(n, 0.30 - 0.0147, places=4)
        w, g, f, n = H.pnl(70, "yes")
        self.assertFalse(w); self.assertEqual(g, -0.70); self.assertAlmostEqual(n, -0.7147, places=4)

    def test_select_variants(self):
        cs = [{"strike": 100, "yes_ask_c": 19}, {"strike": 200, "yes_ask_c": 20}, {"strike": 300, "yes_ask_c": 33},
              {"strike": 400, "yes_ask_c": 27}, {"strike": 500, "yes_ask_c": 40}, {"strike": 600, "yes_ask_c": 41}]
        self.assertEqual([c["strike"] for c in H.select("hr_no2040", cs)], [200, 300, 400, 500])
        self.assertEqual([c["strike"] for c in H.select("hr_no2040_1pe", cs)], [300])
        tie = [{"strike": 500, "yes_ask_c": 32}, {"strike": 300, "yes_ask_c": 28}]
        self.assertEqual([c["strike"] for c in H.select("hr_no2040_1pe", tie)], [300])      # tie -> lower strike
        self.assertEqual(H.select("hr_no2040", [{"strike": 1, "yes_ask_c": 60}]), [])

    def test_quote_carry_never_after_decision(self):
        q = {1000: (60, 70), 1060: (10, 30)}
        self.assertEqual(H.quote_at(q, 1000), (60, 70))
        self.assertEqual(H.quote_at(q, 1120), (10, 30))
        self.assertIsNone(H.quote_at({1060: (10, 30)}, 1000))                   # a later candle must not be used
        self.assertIsNone(H.quote_at({1000: (60, 70)}, 1000 + 300))             # older than 4 min

    def test_decide_event_no_lookahead(self):
        d = 7200 - 0
        c = d + H.OFFSET
        sp = {"strategies": [{"id": "hr_no2040"}, {"id": "hr_no2040_1pe"}]}
        active = {"hr_no2040": 0, "hr_no2040_1pe": 0}
        ms = [mk("A", 47000.0, "no"), mk("B", 47100.0, "yes"), mk("C", 52000.0, "no")]
        quotes = {"A": {d: (68, 70), d + 60: (60, 62)},                       # YES ask 70 at d -> not a candidate (a 30c ask only appears AFTER d)
                  "B": {d: (32, 33), d + 60: (40, 41)},                       # candidate at d: YES ask 33, NO ask 1-0.32=0.68
                  "C": {d: (20, 25)}}                                         # outside the spot band -> not fetched
        orig = H.candle_map
        H.candle_map = lambda t, lo, hi: quotes[t]
        try:
            rows = H.decide_event(sp, active, c, ms, 47050.0, 1e12)
        finally:
            H.candle_map = orig
        got = [(r["s"], r["ticker"]) for r in rows]
        self.assertEqual(got, [("hr_no2040", "B"), ("hr_no2040_1pe", "B")])
        r = rows[0]
        self.assertEqual(r["entry"], 0.68); self.assertFalse(r["win"])         # B settled YES -> NO loses
        self.assertAlmostEqual(r["net"], -0.68 - H.fee_cc(0.68), places=4)
        self.assertEqual(r["entry1"], 0.60)                                    # +1 min fill = 1 - bid(40)

    def test_no_candidate_row_and_not_before_start(self):
        sp = {"strategies": [{"id": "hr_no2040"}]}
        orig = H.candle_map
        H.candle_map = lambda t, lo, hi: {7200: (10, 90)}
        try:
            rows = H.decide_event(sp, {"hr_no2040": 0}, 7200 + H.OFFSET, [mk("A", 47000.0)], 47000.0, 1e12)
            self.assertEqual(rows[0]["status"], "no_candidate")
            self.assertEqual(H.decide_event(sp, {"hr_no2040": 10 ** 9}, 7200 + H.OFFSET, [mk("A", 47000.0)], 47000.0, 1e12), [])
        finally:
            H.candle_map = orig

    def test_cluster_ci_wider_than_naive(self):
        rows = []
        for e in range(20):
            x = 0.3 if e % 2 else -0.7
            rows += [{"ev": f"e{e}", "net": x, "entry": 0.7, "fee": 0.01}] * 4        # 4 identical correlated strikes per event
        p = H.profile(rows)
        self.assertEqual((p["trades"], p["events"]), (80, 20))
        naive_se = (sum((r["net"] - p["mean"]) ** 2 for r in rows) / 79) ** 0.5 / 80 ** 0.5
        self.assertGreater(p["se"], 1.5 * naive_se)
        self.assertEqual(p["streak"], 4)
        self.assertEqual(p["hit"], 0.5)

    def test_chain_is_append_only(self):
        a = H.chain([], [{"s": "x", "took": True, "net": 0.1}, {"s": "x", "took": False}])
        b = H.chain(a, [{"s": "x", "took": True, "net": -0.3}])
        self.assertAlmostEqual(b[0]["cum"], -0.2, places=4)
        self.assertNotEqual(a[-1]["h"], b[0]["h"])

    def test_spec_is_preregistered(self):
        sp = H.spec()
        self.assertEqual([s["id"] for s in sp["strategies"]], ["hr_no2040", "hr_no2040_1pe"])
        self.assertEqual(sp["yes_ask_cents"], [20, 40])


if __name__ == "__main__":
    unittest.main()
