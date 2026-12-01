import unittest

import numpy as np
import pandas as pd

from stocklab.backtest import technical_score_series


def make_bars(n=220, seed=7):
    rng = np.random.default_rng(seed)
    ret = rng.normal(0.0005, 0.018, n)
    close = 10 * np.exp(np.cumsum(ret))
    high = close * (1 + rng.uniform(0.002, 0.02, n))
    low = close * (1 - rng.uniform(0.002, 0.02, n))
    open_ = close * (1 + rng.normal(0, 0.005, n))
    vol = rng.uniform(1e6, 3e6, n)
    dates = pd.date_range("2025-01-01", periods=n, freq="B")
    return pd.DataFrame({
        "date": dates, "open": open_, "high": high, "low": low,
        "close": close, "volume": vol,
    })


class TestNoLookAhead(unittest.TestCase):
    def test_score_at_t_matches_truncated_series(self):
        bars = make_bars()
        index = make_bars(seed=11)
        full = technical_score_series(bars, index, forward_days=20)
        for t in (80, 120, 160, 200):
            trunc = technical_score_series(
                bars.iloc[: t + 1].copy(), index.iloc[: t + 1].copy(), forward_days=20
            )
            self.assertAlmostEqual(
                float(full["score"].iloc[t]),
                float(trunc["score"].iloc[-1]),
                places=9,
                msg=f"score at t={t} changed when future bars were removed -> look-ahead",
            )


if __name__ == "__main__":
    unittest.main()
