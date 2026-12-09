"""Swing research mechanics (Dec 9 2026): exact fees on both legs, exits, payoff profile, no use of later quotes for entry decisions."""
import unittest

from btcwin import swing_research as sr


def win(quotes, y=1, o=0):
    w = sr.Win()
    w.t, w.o, w.c, w.y, w.cm, w.pr = "T", o, o + 900, y, {}, {}
    w.kb = {o + 60 * m: q for m, q in quotes.items()}
    return w


class Swing(unittest.TestCase):
    def test_fee_exact(self):
        self.assertEqual(sr.fee(0.5), 0.0175)
        self.assertEqual(sr.fee(0.2), 0.0112)

    def test_hold_and_exit_pnl(self):
        tr = {"o": 0, "side": "YES", "p": 0.3, "entry": 0.2, "entry1": 0.22, "exit": None, "exit1": None, "win": True}
        self.assertAlmostEqual(sr.trade_pnl(tr, False), 0.8 - 0.0112)
        self.assertAlmostEqual(sr.trade_pnl(tr, True), 0.78 - sr.fee(0.22))
        tr.update(exit=0.4, exit1=0.38)
        self.assertAlmostEqual(sr.trade_pnl(tr, False), 0.4 - 0.2 - 0.0112 - sr.fee(0.4))   # fees on BOTH legs
        self.assertAlmostEqual(sr.trade_pnl(tr, True), 0.38 - 0.22 - sr.fee(0.22) - sr.fee(0.38))

    def test_side_quotes_and_exit(self):
        w = win({m: (0.20 + 0.03 * m, 0.21 + 0.03 * m) for m in range(1, 16)})
        self.assertEqual(w.side_ask("NO", w.o + 120), round(1 - 0.26, 4))
        tr = {"o": 0, "side": "YES", "p": 0.4, "entry": 0.27, "entry1": 0.30, "exit": None, "exit1": None, "win": True, "min": 2}
        out = sr.with_exit(w, tr, lambda e, b: b >= 2 * e, 6)
        self.assertEqual(out["exit_min"], 12)                    # bid 0.20+0.03m first reaches 2 x 0.27 at minute 12
        self.assertAlmostEqual(out["exit"], 0.56)
        self.assertAlmostEqual(out["exit1"], 0.59)                 # one minute later

    def test_fade_buys_cheap_side_after_spike(self):
        w = win({3: (0.50, 0.51), 4: (0.84, 0.85), 5: (0.9, 0.91)}, y=0)
        tr = sr.idea_fade(w)
        self.assertEqual((tr["side"], tr["min"], tr["entry"]), ("NO", 4, 0.16))
        self.assertTrue(tr["win"])

    def test_profile(self):
        trs = [{"o": i, "side": "YES", "p": None, "entry": 0.2, "entry1": 0.2, "exit": None, "exit1": None, "win": i % 4 == 0} for i in range(8)]
        p = sr.profile(trs, False)
        self.assertEqual(p["trades"], 8)
        self.assertEqual(p["longest_losing_streak"], 3)
        self.assertAlmostEqual(p["breakeven_hit"], round(p["avg_loss"] / (p["avg_win"] + p["avg_loss"]), 4))


if __name__ == "__main__":
    unittest.main()
