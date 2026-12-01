import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

from stocklab.indicators import atr, rsi, sma, snapshot


class TestIndicators(unittest.TestCase):
    def test_sma(self):
        s = pd.Series([1, 2, 3, 4, 5], dtype=float)
        self.assertAlmostEqual(float(sma(s, 3).iloc[-1]), 4.0)

    def test_rsi_monotonic(self):
        s = pd.Series(np.arange(1, 40, dtype=float))
        self.assertGreater(float(rsi(s, 14).iloc[-1]), 99.0)

    def test_atr_constant_range(self):
        n = 40
        close = pd.Series([10.0] * n)
        df = pd.DataFrame({
            "close": close,
            "high": close + 1.0,
            "low": close - 1.0,
        })
        self.assertAlmostEqual(float(atr(df, 14).iloc[-1]), 2.0, places=5)

    def test_snapshot(self):
        n = 120
        close = pd.Series(np.linspace(10, 15, n))
        df = pd.DataFrame({
            "date": pd.date_range("2025-01-01", periods=n),
            "open": close - 0.1,
            "high": close + 0.2,
            "low": close - 0.2,
            "close": close,
            "volume": np.full(n, 1_000_000.0),
        })
        q = SimpleNamespace(
            price=15.0, change_pct=1.0, pe=10.0, pb=1.2,
            total_cap=1000.0, turnover=2.0, volume_ratio=1.1,
        )
        s = snapshot(df, "sh000000", "测试", None, q)
        self.assertAlmostEqual(s.close, 15.0)
        self.assertEqual(s.trend, "bull")
        self.assertGreater(s.ma20, 0)
        self.assertGreater(s.rsi14, 50)
        self.assertGreater(s.atr14, 0)


if __name__ == "__main__":
    unittest.main()
