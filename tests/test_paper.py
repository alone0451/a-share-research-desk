import tempfile
import unittest
from pathlib import Path

from stocklab.quant.paper import PaperAccount


class TestPaper(unittest.TestCase):
    def test_rebalance_and_reset(self):
        p = Path(tempfile.mkdtemp()) / "account.json"
        a = PaperAccount(cash=1_000_000, initial_cash=1_000_000, path=str(p))
        rec = a.rebalance(["sh600000", "sz000001"],
                          {"sh600000": 10.0, "sz000001": 20.0},
                          "2026-01-02", max_weight=0.5)
        self.assertEqual(len(a.positions), 2)
        self.assertGreater(a.cash, 0)
        self.assertIn("value", rec)
        d = a.to_dict()
        self.assertEqual(len(d["positions"]), 2)
        self.assertAlmostEqual(d["value"], 1_000_000, delta=2_000)
        a.reset(500_000)
        self.assertEqual(a.positions, {})
        self.assertEqual(a.cash, 500_000)

    def test_strategy_snapshot_persists_and_reset_keeps_it(self):
        p = Path(tempfile.mkdtemp()) / "account.json"
        a = PaperAccount(cash=100_000, initial_cash=100_000, path=str(p))
        a.strategy = {"id": "s1", "name": "测试策略", "template": "trend", "params": {"fast": 20}}
        a.save()
        b = PaperAccount.load(p)
        self.assertEqual(b.strategy["name"], "测试策略")
        self.assertEqual(b.to_dict()["strategy"]["template"], "trend")
        b.reset(200_000)
        self.assertEqual(b.strategy["id"], "s1")
        b.reset(300_000, keep_strategy=False)
        self.assertEqual(b.strategy, {})

    def test_apply_targets_same_day_is_noop(self):
        p = Path(tempfile.mkdtemp()) / "account.json"
        a = PaperAccount(cash=300_000, initial_cash=300_000, path=str(p))
        prices = {"sh600000": 10.0, "sz000001": 20.0}
        rec = a.apply_targets(["sh600000", "sz000001"], prices, "2026-12-01", max_weight=0.5)
        cash = round(a.cash, 2)
        n_tx = len(a.transactions)
        n_hist = len(a.history)
        rec2 = a.apply_targets(["sh600000", "sz000001"], prices, "2026-12-01", max_weight=0.5)
        self.assertTrue(rec2["skipped"])
        self.assertAlmostEqual(a.cash, cash, places=2)
        self.assertEqual(len(a.transactions), n_tx)
        self.assertEqual(len(a.history), n_hist)

    def test_apply_targets_only_trades_changes(self):
        p = Path(tempfile.mkdtemp()) / "account.json"
        a = PaperAccount(cash=100_000, initial_cash=100_000, path=str(p))
        a.apply_targets(["sh600000", "sz000001"],
                        {"sh600000": 10.0, "sz000001": 20.0}, "2026-12-01", max_weight=0.5)
        b_shares = a.positions["sz000001"]
        before = len(a.transactions)
        a.apply_targets(["sz000001", "sz000002"],
                        {"sh600000": 10.0, "sz000001": 20.0, "sz000002": 5.0},
                        "2026-12-02", max_weight=0.5)
        self.assertNotIn("sh600000", a.positions)
        self.assertAlmostEqual(a.positions["sz000001"], b_shares, places=6)
        self.assertIn("sz000002", a.positions)
        added = a.transactions[before:]
        self.assertTrue(any(t["side"] == "sell" and t["symbol"] == "sh600000" for t in added))
        self.assertTrue(any(t["side"] == "buy" and t["symbol"] == "sz000002" for t in added))
        self.assertFalse(any(t["side"] == "sell" and t["symbol"] == "sz000001" for t in added))


if __name__ == "__main__":
    unittest.main()
