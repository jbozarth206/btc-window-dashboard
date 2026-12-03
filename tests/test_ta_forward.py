"""Forward-test plumbing for the TA strategies: start times, model-in-effect, and no peeking past the decision minute."""
import json
import math
import tempfile
import unittest
from pathlib import Path

from btcwin import feeds, ta_bt, ta_forward

OPEN = 1_800_000_000 // 900 * 900
SP = {"edge": 0.03, "train_days": 28, "strategies": [
    {"id": "ta_ens", "kind": "ensemble", "label": "ens"},
    {"id": "ta_atr_breakout", "kind": "signal", "signal": "atr_breakout", "label": "atr"}]}


def fake_bars(start, end):
    out, px = [], 90000.0
    for ts in range(start // 60 * 60, end, 60):
        px += 20 * math.sin(ts / 600.0)
        out.append((ts, px, px + 5, px - 5, px + 1, 3.0))
    return out


class TAForward(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        (self.out / "ta").mkdir()
        self.calls = []
        self._orig = feeds.coinbase_candles_v

        def fake(start, end):
            self.calls.append((start, end))
            return fake_bars(start, end)
        feeds.coinbase_candles_v = fake

    def tearDown(self):
        feeds.coinbase_candles_v = self._orig
        self.tmp.cleanup()

    def write_models(self, entries):
        (self.out / "ta" / "models.json").write_text(json.dumps({"history": entries}))

    def window(self):
        t = OPEN + 60 * ta_bt.MINUTE
        m = {"ticker": "KXBTC15M-TEST", "open_ts": OPEN, "close_ts": OPEN + 900, "result": "yes", "strike": 90000.0, "final": 90010.0}
        kb = {t: {"yes_bid": 0.40, "yes_ask": 0.42}}
        return m, kb

    def test_no_start_without_models(self):
        self.assertEqual(ta_forward.ensure_start(self.out, SP, OPEN - 3000, log=lambda *a: None), {})

    def test_start_is_next_quarter_hour_and_sticky(self):
        self.write_models([{"date": "x", "chosen_ts": OPEN - 7200, "ensemble": {"abstain": True}, "signals": {}}])
        now = OPEN - 1000
        a = ta_forward.ensure_start(self.out, SP, now, log=lambda *a: None)
        self.assertEqual(set(a), {"ta_ens", "ta_atr_breakout"})
        self.assertTrue(all(v > now and v % 900 == 0 for v in a.values()))
        b = ta_forward.ensure_start(self.out, SP, now + 5000, log=lambda *a: None)
        self.assertEqual(a, b)
        changed = json.loads(json.dumps(SP)); changed["strategies"][1]["signal"] = "flag"
        c = ta_forward.ensure_start(self.out, changed, now + 5000, log=lambda *a: None)
        self.assertNotIn("ta_atr_breakout", c)          # edited after start -> not traded

    def test_uses_model_in_effect_at_open_and_no_future_bars(self):
        w = [0.0] * (len(ta_bt.ENS_NAMES) + 1)
        early = {"date": "early", "chosen_ts": OPEN - 3600, "ensemble": {"abstain": True, "reason": "t"},
                 "signals": {"atr_breakout": {"a": 0.0, "b": 2.0, "n": 500, "active": 50}}}
        late = {"date": "late", "chosen_ts": OPEN + 60, "ensemble": {"abstain": False, "w": w, "mu": [0] * len(ta_bt.ENS_NAMES),
                "sd": [1] * len(ta_bt.ENS_NAMES), "lam": 10}, "signals": {}}
        self.write_models([early, late])
        m, kb = self.window()
        rows = ta_forward.rows_for_window(self.out, SP, {"ta_ens": OPEN, "ta_atr_breakout": OPEN}, m, kb, log=lambda *a: None)
        self.assertEqual({r["s"] for r in rows}, {"ta_ens", "ta_atr_breakout"})
        for r in rows:
            self.assertEqual(r["md"], "early")            # the model fitted after the open is never used
        self.assertEqual(next(r for r in rows if r["s"] == "ta_ens")["status"], "abstain")
        t = OPEN + 60 * ta_bt.MINUTE
        self.assertTrue(all(end <= t for _, end in self.calls))

    def test_not_before_start(self):
        self.write_models([{"date": "e", "chosen_ts": OPEN - 3600, "ensemble": {"abstain": True}, "signals": {}}])
        m, kb = self.window()
        self.assertEqual(ta_forward.rows_for_window(self.out, SP, {"ta_ens": OPEN + 900}, m, kb, log=lambda *a: None), [])

    def test_no_model_yet(self):
        m, kb = self.window()
        rows = ta_forward.rows_for_window(self.out, SP, {"ta_ens": OPEN}, m, kb, log=lambda *a: None)
        self.assertEqual(rows[0]["status"], "no_model")


if __name__ == "__main__":
    unittest.main()
