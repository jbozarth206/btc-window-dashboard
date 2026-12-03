"""Technical-analysis detectors on synthetic series + no-lookahead checks.  python -m unittest discover -s tests"""
import math
import random
import unittest

from btcwin import ta


def mk_bars(closes, t0=1_800_000_000 - 1_800_000_000 % 900, vol=1.0, wick=0.5):
    out = []
    prev = closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append((t0 + 60 * i, o, max(o, c) + wick, min(o, c) - wick, c, vol))
        prev = c
    return out


def b5(points):
    """5-min bars from (high, low, close) triples."""
    out, prev = [], points[0][2]
    for i, (h, l, c) in enumerate(points):
        out.append((i * 300, prev, h, l, c, 1.0))
        prev = c
    return out


class IndicatorTests(unittest.TestCase):
    def test_rsi_extremes(self):
        self.assertEqual(ta.rsi([float(i) for i in range(40)]), 100.0)
        self.assertLess(ta.rsi([float(40 - i) for i in range(40)]), 1.0)
        alt = [100 + (1 if i % 2 else -1) for i in range(60)]
        self.assertAlmostEqual(ta.rsi(alt), 50.0, delta=3)

    def test_macd_cross_up(self):
        xs = [100 - 0.5 * i for i in range(80)] + [60 + 1.5 * i for i in range(1, 6)]
        m = ta.macd(xs)
        hist = [h for _, _, h in m]
        self.assertLess(hist[-10], 0)
        self.assertGreater(hist[-1], hist[-2])

    def test_ema_sma_on_trend(self):
        xs = [100 + 0.3 * i for i in range(120)]
        self.assertGreater(ta.ema_series(xs, 9)[-1], ta.ema_series(xs, 21)[-1])
        self.assertGreater(ta.sma(xs, 20), ta.sma(xs, 50))

    def test_bollinger_band_break(self):
        xs = [100 + (0.2 if i % 2 else -0.2) for i in range(40)] + [97.0]
        mu, up, lo, sd = ta.bollinger(xs)
        self.assertLess(xs[-1], lo)

    def test_atr_and_vwap(self):
        bars = mk_bars([100.0] * 30, wick=1.0)
        self.assertAlmostEqual(ta.atr(bars), 2.0, places=6)
        self.assertAlmostEqual(ta.vwap(bars), 100.0, places=6)

    def test_stochastic_bottom(self):
        bars = mk_bars([100 - i for i in range(20)], wick=0.0)
        ks, d = ta.stochastic(bars)
        self.assertLess(ks[-1], 5)


class PatternTests(unittest.TestCase):
    def test_pivots_never_use_the_last_k_bars(self):
        bars = b5([(10, 9, 9.5), (11, 10, 10.5), (15, 12, 14), (11, 10, 10.5), (10, 9, 9.5), (9, 8, 8.5), (20, 19, 19.5)])
        highs, lows = ta.pivots(bars, 2)
        self.assertIn((2, 15), highs)
        self.assertTrue(all(i <= len(bars) - 3 for i, _ in highs + lows))

    def test_structure(self):
        self.assertEqual(ta.detect_structure([(2, 10), (6, 12)], [(4, 8), (8, 9)]), 1)
        self.assertEqual(ta.detect_structure([(2, 12), (6, 10)], [(4, 9), (8, 8)]), -1)
        self.assertEqual(ta.detect_structure([(2, 12), (6, 13)], [(4, 9), (8, 8)]), 0)

    def test_wedges(self):
        falling = ta.detect_wedge([(0, 120), (10, 110), (20, 102)], [(5, 100), (15, 97), (25, 95)])
        rising = ta.detect_wedge([(0, 110), (10, 112), (20, 113)], [(5, 100), (15, 105), (25, 109)])
        channel_down = ta.detect_wedge([(0, 120), (10, 115), (20, 110)], [(5, 100), (15, 92), (25, 84)])
        self.assertEqual(falling, 1)          # bull wedge
        self.assertEqual(rising, -1)          # bear wedge
        self.assertEqual(channel_down, 0)     # diverging: not a wedge

    def test_flags(self):
        pole = [(100 + 4 * i + 1, 100 + 4 * i - 1, 100 + 4 * i) for i in range(1, 8)]
        flag = [(128.5, 126.5, 127.5), (128, 126, 127), (127.5, 125.5, 126.5), (127, 125, 126)]
        bull = b5([(101, 99, 100)] * 3 + pole + flag)
        self.assertEqual(ta.detect_flag(bull, 2.0), 1)
        bear = b5([(200 - (h - 100) * 1, 200 - (l - 100) * 1, 200 - (c - 100)) for (h, l, c) in [(101, 99, 100)] * 3 + pole + flag])
        bear = [(b[0], b[1], max(b[2], b[3]), min(b[2], b[3]), b[4], b[5]) for b in bear]
        self.assertEqual(ta.detect_flag(bear, 2.0), -1)
        flat = b5([(101, 99, 100)] * 14)
        self.assertEqual(ta.detect_flag(flat, 2.0), 0)

    def test_double_bottom_and_top(self):
        self.assertEqual(ta.detect_double([(5, 110)], [(2, 100), (8, 100.3)], close=103, atr5=2.0), 1)
        self.assertEqual(ta.detect_double([(2, 110), (8, 110.2)], [(5, 100)], close=107, atr5=2.0), -1)
        self.assertEqual(ta.detect_double([(5, 110)], [(2, 100), (8, 95)], close=103, atr5=2.0), 0)

    def test_fib_bounce(self):
        up = b5([(101, 99, 100)] + [(100 + 10 * i + 1, 100 + 10 * i - 1, 100 + 10 * i) for i in range(1, 11)] +
                [(205, 195, 200), (190, 170, 175), (165, 148, 150)])
        sig, pos, near = ta.fib_context(up, 150.0, 5.0)
        self.assertEqual(sig, 1)
        self.assertLess(near, 0.06)
        down = [(b[0], b[1], 400 - b[3], 400 - b[2], 400 - b[4], b[5]) for b in up]
        sig2, _, _ = ta.fib_context(down, 250.0, 5.0)
        self.assertEqual(sig2, -1)


class NoLookaheadTests(unittest.TestCase):
    def setUp(self):
        random.seed(7)
        px, xs = 60000.0, []
        for _ in range(400):
            px += random.gauss(0, 15)
            xs.append(px)
        self.bars = mk_bars(xs, vol=1.0)
        self.bars = [(b[0], b[1], b[2], b[3], b[4], abs(random.gauss(5, 2)) + 0.1) for b in self.bars]
        self.t = self.bars[300][0]          # decision time: bars 0..299 have closed

    def test_features_ignore_future_bars(self):
        f1, s1 = ta.features(self.bars[:300], self.t)
        poisoned = self.bars[:300] + [(b[0], 1e6, 1e6, 1e6, 1e6, 1e9) for b in self.bars[300:]]
        f2, s2 = ta.features(poisoned, self.t)
        self.assertEqual((f1, s1), (f2, s2))
        self.assertEqual(set(s1), set(ta.SIGNALS))
        self.assertEqual(set(f1), set(ta.FEATURES))
        # the bar that is still open at t (starts at t-30s) must not be used either
        half = self.bars[:300] + [(self.t - 30, 1e6, 1e6, 1e6, 1e6, 1e9)]
        self.assertEqual(ta.features(half, self.t), (f1, s1))

    def test_resample_only_closed_bars(self):
        r = ta.resample(self.bars, self.t, 5, 48)
        self.assertTrue(all(b[0] + 300 <= self.t for b in r))
        self.assertEqual(r[-1][0], self.t - 300)

    def test_all_signals_in_range(self):
        for k in range(150, 399, 7):
            f, s = ta.features(self.bars, self.bars[k][0])
            if f is None:
                continue
            for v in s.values():
                self.assertIn(v, (-1, 0, 1))
            for v in f.values():
                self.assertTrue(-5 <= v <= 5 and not math.isnan(v))


class WalkForwardTests(unittest.TestCase):
    def _rows(self, flip_last_day=False):
        from btcwin import learner
        random.seed(3)
        base = learner.et_midnight(1_800_000_000) - 40 * 86400
        rows = []
        for d in range(40):
            for i in range(60):
                o = base + d * 86400 + 900 * i
                s = [random.choice((-1, 0, 1)) for _ in range(len(ta.SIGNALS))]
                y = 1 if (s[0] + random.gauss(0, 1.2)) > 0 else 0
                if flip_last_day and d == 39:
                    y = 1 - y
                rows.append({"t": f"T{d}-{i}", "o": o, "c": o + 900, "y": y, "bid": 0.48, "ask": 0.50, "lm": 0.0, "zd": 0.0,
                             "x": [random.gauss(0, 1) for _ in ta.FEATURES], "s": s})
        return rows

    def test_day_results_do_not_depend_on_later_days(self):
        from btcwin import ta_bt
        a = ta_bt.walk_forward(self._rows(False), train_days=10, log=None)
        b = ta_bt.walk_forward(self._rows(True), train_days=10, log=None)
        last_open = max(r["o"] for r in self._rows())
        cut = last_open - last_open % 86400 - 86400 * 1
        for name in a["trades"]:
            ea = [x for x in a["trades"][name] if x[0] < cut]
            eb = [x for x in b["trades"][name] if x[0] < cut]
            self.assertEqual(ea, eb, name)
        self.assertEqual(a["days"][:-1], b["days"][:-1])

    def test_signal_fit_finds_the_informative_signal(self):
        from btcwin import ta_bt
        rows = self._rows()
        f0 = ta_bt.fit_signal(rows, 0)
        f5 = ta_bt.fit_signal(rows, 5)
        self.assertGreater(f0["b"], 0.5)
        self.assertLess(abs(f5["b"]), 0.3)

    def test_trade_rules(self):
        from btcwin import ta_bt
        self.assertIsNone(ta_bt.trade_dir(1, 0.52, 0.48, 0.50))           # edge 2c < 3c
        side, entry, fee, e = ta_bt.trade_dir(1, 0.56, 0.48, 0.50)
        self.assertEqual((side, entry), ("YES", 0.5))
        side, entry, fee, e = ta_bt.trade_dir(-1, 0.40, 0.48, 0.50)
        self.assertEqual((side, entry), ("NO", 0.52))
        self.assertIsNone(ta_bt.trade_dir(-1, 0.60, 0.48, 0.50))          # signal says down but P says up: no trade


if __name__ == "__main__":
    unittest.main()
