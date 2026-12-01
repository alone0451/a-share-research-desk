import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

import stocklab.strategy_lab as lab


def bars(n=300):
    close = pd.Series(np.linspace(10, 30, n) + np.sin(np.arange(n) / 8) * 1.5)
    return pd.DataFrame({
        "date": pd.bdate_range("2025-01-01", periods=n),
        "open": close.shift(1).fillna(close.iloc[0]),
        "high": close * 1.02,
        "low": close * 0.98,
        "close": close,
        "volume": np.full(n, 1_000_000),
    })


class TestStrategyLab(unittest.TestCase):
    def test_trend_signals(self):
        r = lab.generate_signals(bars(), "trend", {"fast": 20, "slow": 60, "stop_pct": 8, "max_hold": 60})
        self.assertTrue(r["points"])
        self.assertEqual(r["points"][0]["type"], "B")
        self.assertTrue(any(p["type"] == "S" for p in r["points"]))
        self.assertIn("date", r["points"][0])

    def test_custom_rules(self):
        rules = {
            "entry_mode": "all",
            "entry": [
                {"field": "close_above_ma20", "op": "is_true", "value": None},
                {"field": "ma20_above_ma60", "op": "is_true", "value": None},
            ],
            "exit_mode": "any",
            "exit": [{"field": "close_below_ma20", "op": "is_true", "value": None}],
        }
        r = lab.generate_signals(
            bars(), "custom",
            {"stop_pct": 8, "take_profit_pct": 20, "max_hold": 60},
            None, rules,
        )
        self.assertTrue(r["points"])
        self.assertEqual(r["points"][0]["type"], "B")
        self.assertTrue(any(p["type"] == "S" for p in r["points"]))
        with self.assertRaises(ValueError):
            lab.validate_rules({"entry": [], "exit": []})

    def test_latest_signal_exposes_current_state(self):
        lab._SIGNAL_CACHE.clear()
        fake = {
            "signals": [{"date": "2026-04-28", "type": "S", "price": 57.63, "reason": "持有满 120 日"}],
            "in_pos": False,
            "latest": {"date": "2026-04-28", "type": "S", "price": 57.63, "reason": "持有满 120 日"},
            "entry_date": None, "entry_price": None, "entry_reason": None,
            "last_exit_reason": "持有满 120 日", "last_date": "2026-11-28", "last_close": 56.2,
        }
        with patch.object(lab, "scan_symbol", return_value=fake):
            out = lab.latest_signal("sh600000", "value", {"max_pe": 20, "max_pb": 3, "min_roe": 10, "max_hold": 120})
        self.assertFalse(out["in_pos"])
        self.assertEqual(out["type"], "S")
        self.assertEqual(out["reason"], "持有满 120 日")
        self.assertEqual(out["last_exit_reason"], "持有满 120 日")
        self.assertEqual(out["as_of"], "2026-11-28")
        lab._SIGNAL_CACHE.clear()

    def test_params_are_clamped(self):
        p = lab._coerce_params("trend", {"fast": 90, "slow": 20, "stop_pct": 99})
        self.assertLess(p["fast"], p["slow"])
        self.assertLessEqual(p["stop_pct"], 20)

    def test_save_and_activate(self):
        old = lab.STRATEGY_DIR
        lab.STRATEGY_DIR = Path(tempfile.mkdtemp())
        try:
            item = lab.save_strategy({
                "name": "测试趋势", "template": "trend",
                "params": {"fast": 20, "slow": 60, "stop_pct": 8, "max_hold": 60},
                "universe": ["sh600000", "sh600036", "sh601318", "sh600519", "sh601857"],
                "days": 520, "max_positions": 5,
            })
            self.assertEqual(item["name"], "测试趋势")
            self.assertEqual(len(lab.list_strategies()), 1)
            act = lab.activate_strategy(item["id"])
            self.assertIsNotNone(act)
            self.assertTrue(act["active"])
            self.assertIsNotNone(lab.active_strategy())
        finally:
            lab.STRATEGY_DIR = old


if __name__ == "__main__":
    unittest.main()
