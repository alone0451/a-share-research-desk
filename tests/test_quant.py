import unittest

import numpy as np
import pandas as pd

from stocklab.quant.engine import run_backtest
from stocklab.quant.factors import compute_factors, cross_section
from stocklab.quant.metrics import perf


def make_bars(n=220, start=10.0, drift=0.0008, seed=0):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    ret = rng.normal(drift, 0.01, n)
    close = start * np.cumprod(1 + ret)
    return pd.DataFrame({
        "date": dates,
        "open": close * (1 + rng.normal(0, 0.002, n)),
        "high": close * 1.01,
        "low": close * 0.99,
        "close": close,
        "volume": rng.uniform(1e6, 3e6, n),
    })


class TestQuant(unittest.TestCase):
    def test_factors_use_only_past(self):
        bars = make_bars(180, seed=1)
        asof = bars["date"].iloc[120]
        full = compute_factors(bars, asof)
        truncated = compute_factors(bars[bars["date"] <= asof], asof)
        self.assertIsNotNone(full)
        self.assertEqual(set(full), set(truncated))
        for k in full:
            if np.isnan(full[k]) and np.isnan(truncated[k]):
                continue
            self.assertAlmostEqual(full[k], truncated[k], places=10)

    def test_cross_section_ranking(self):
        rows = {
            "a": {"mom20": 0.2, "mom60": 0.3, "trend20": 0.1, "trend60": 0.1,
                  "lowvol": -0.1, "rev5": -0.1, "liq": 20.0},
            "b": {"mom20": 0.05, "mom60": 0.05, "trend20": 0.0, "trend60": 0.0,
                  "lowvol": -0.3, "rev5": -0.01, "liq": 19.0},
            "c": {"mom20": -0.1, "mom60": -0.1, "trend20": -0.1, "trend60": -0.1,
                  "lowvol": -0.5, "rev5": 0.1, "liq": 18.0},
        }
        cs = cross_section(rows)
        self.assertEqual(list(cs["symbol"]), ["a", "b", "c"])
        self.assertGreater(cs["composite"].iloc[0], cs["composite"].iloc[-1])

    def test_backtest_runs_and_has_metrics(self):
        panel = {f"sh60000{i}": make_bars(220, drift=0.0005 + i * 0.0001, seed=i)
                 for i in range(5)}
        bench = make_bars(220, drift=0.0003, seed=99)
        res = run_backtest(panel, bench, top_n=2, rebalance=20, start=120)
        self.assertFalse(res.equity.empty)
        self.assertIn("cagr", res.metrics)
        self.assertIn("max_drawdown", res.metrics)
        self.assertLessEqual(res.metrics["max_drawdown"], 0)
        self.assertGreaterEqual(len(res.ic), 1)

    def test_perf_drawdown(self):
        dates = pd.date_range("2024-01-01", periods=100, freq="B")
        eq = pd.DataFrame({"date": dates, "value": np.linspace(1.0, 1.2, 100)})
        bm = pd.DataFrame({"date": dates, "value": np.linspace(1.0, 1.1, 100)})
        m = perf(eq, bm)
        self.assertGreater(m["cagr"], 0)
        self.assertLessEqual(m["max_drawdown"], 0)


if __name__ == "__main__":
    unittest.main()
