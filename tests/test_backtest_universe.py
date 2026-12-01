import tempfile
import unittest
from pathlib import Path

from stocklab.quant.universe import (
    DEFAULT_CODES,
    load_backtest_universe,
    save_backtest_universe,
)


class BacktestUniverseTest(unittest.TestCase):
    def test_default_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "pool.json"
            self.assertEqual(load_backtest_universe(path), DEFAULT_CODES)

    def test_save_and_reload(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "pool.json"
            saved = save_backtest_universe(["sh600000", "600036", "sh600000"], path)
            self.assertEqual(saved, ["sh600000", "sh600036"])
            self.assertEqual(load_backtest_universe(path), saved)

    def test_rejects_too_small_pool(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                save_backtest_universe(["sh600000"], Path(d) / "pool.json")


if __name__ == "__main__":
    unittest.main()
