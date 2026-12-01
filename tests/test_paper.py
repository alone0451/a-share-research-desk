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


if __name__ == "__main__":
    unittest.main()
