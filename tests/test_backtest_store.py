import tempfile
import unittest
from pathlib import Path

from stocklab import backtest_store as store


def sample_result():
    return {
        "template": "trend",
        "template_name": "趋势跟随",
        "params": {"fast": 20, "slow": 60, "stop_pct": 8, "max_hold": 60},
        "rules": None,
        "days": 700,
        "max_positions": 5,
        "effective_positions": 5,
        "universe_size": 40,
        "signals_count": 1967,
        "skipped": [],
        "metrics": {"cagr": 0.056, "max_drawdown": -0.18, "sharpe": 0.44, "excess_cagr": 0.069},
        "train": {"cagr": 0.04, "max_drawdown": -0.16},
        "test": {"cagr": 0.09, "max_drawdown": -0.21},
        "trade_stats": {"trades": 55, "win_rate": 0.4182, "profit_factor": 1.38,
                        "avg_hold_days": 93.8, "sample_sufficient": True},
        "verdict": "有超额但风险偏高",
        "plain": "跑赢基准，但回撤不达标。",
        "exposure": 0.649,
        "turnover_annual": 2.9,
        "trades": [{"symbol": "sh601318", "entry_date": "2026-01-01",
                    "exit_date": "2026-03-01", "entry_price": 50, "exit_price": 55,
                    "return_pct": 0.1, "hold_days": 30}],
        "equity": [{"date": "2026-01-01", "value": 1.0}, {"date": "2026-01-02", "value": 1.01}],
        "benchmark": [{"date": "2026-01-01", "value": 1.0}, {"date": "2026-01-02", "value": 1.0}],
        "limitations": ["回测不代表未来收益"],
    }


class BacktestStoreTest(unittest.TestCase):
    def test_save_list_get_delete(self):
        with tempfile.TemporaryDirectory() as td:
            old = store.BACKTEST_DIR
            store.BACKTEST_DIR = Path(td)
            try:
                meta = store.save_run(sample_result(), strategy_id="s1",
                                      strategy_name="测试趋势", universe_mode="default",
                                      universe_codes=["sh600519", "sz000651"])
                self.assertTrue(meta["id"].startswith("bt-"))
                self.assertEqual(meta["strategy_name"], "测试趋势")
                items = store.list_runs()
                self.assertEqual(len(items), 1)
                self.assertNotIn("equity", items[0])
                self.assertNotIn("trades", items[0])
                full = store.get_run(meta["id"])
                self.assertEqual(len(full["equity"]), 2)
                self.assertEqual(full["universe_codes"], ["sh600519", "sz000651"])
                self.assertTrue(store.delete_run(meta["id"]))
                self.assertIsNone(store.get_run(meta["id"]))
                self.assertEqual(store.list_runs(), [])
            finally:
                store.BACKTEST_DIR = old

    def test_invalid_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            old = store.BACKTEST_DIR
            store.BACKTEST_DIR = Path(td)
            try:
                self.assertIsNone(store.get_run("../secret"))
                self.assertFalse(store.delete_run("not-a-run"))
            finally:
                store.BACKTEST_DIR = old

    def test_prune_keeps_newest_count(self):
        with tempfile.TemporaryDirectory() as td:
            old = store.BACKTEST_DIR
            store.BACKTEST_DIR = Path(td)
            try:
                ids = []
                for i in range(5):
                    ids.append(store.save_run(sample_result(), strategy_name=f"策略{i}",
                                               max_runs=3)["id"])
                items = store.list_runs(limit=10)
                self.assertEqual(len(items), 3)
                self.assertNotIn(ids[0], [x["id"] for x in items])
            finally:
                store.BACKTEST_DIR = old


if __name__ == "__main__":
    unittest.main()
