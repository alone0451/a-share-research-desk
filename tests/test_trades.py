import unittest

from stocklab.trades import rebuild


class TradeImportTest(unittest.TestCase):
    def test_rebuild_remaining_position_and_realized(self):
        trades = [
            {"date": "2026-01-01", "symbol": "sh600519", "name": "贵州茅台", "side": "buy", "qty": 100, "price": 1400, "fee": 5},
            {"date": "2026-01-10", "symbol": "sh600519", "name": "贵州茅台", "side": "sell", "qty": 40, "price": 1500, "fee": 5},
        ]
        r = rebuild(trades)
        self.assertEqual(r["positions"]["sh600519"]["quantity"], 60)
        self.assertEqual(r["positions"]["sh600519"]["cost"], 1400)
        self.assertEqual(r["summary"]["trades"], 2)
        self.assertEqual(r["summary"]["sells"], 1)
        self.assertAlmostEqual(r["realized"], 3995.0)

    def test_rebuild_rejects_oversell(self):
        trades = [
            {"date": "2026-01-01", "symbol": "sh600519", "name": "贵州茅台", "side": "buy", "qty": 10, "price": 1400, "fee": 5},
            {"date": "2026-01-02", "symbol": "sh600519", "name": "贵州茅台", "side": "sell", "qty": 20, "price": 1500, "fee": 5},
        ]
        with self.assertRaises(ValueError):
            rebuild(trades)


if __name__ == "__main__":
    unittest.main()
