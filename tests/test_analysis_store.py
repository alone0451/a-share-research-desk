import json
import tempfile
import unittest
from pathlib import Path

from stocklab import analysis_store as store


class AnalysisStoreTest(unittest.TestCase):
    def test_save_list_get(self):
        with tempfile.TemporaryDirectory() as td:
            old = store.REPORT_DIR
            store.REPORT_DIR = Path(td)
            try:
                meta = store.save(
                    {"symbol": "sh600000", "code": "600000", "name": "浦发银行",
                     "price": 10.0, "composite": 61.2, "stance": "HOLD",
                     "memo": {"data_quality": "财报 + 公告 + 行情", "summary": "test"}},
                    [{"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1}],
                    {"strategy": {"name": "s"}, "signals": []},
                )
                self.assertTrue(meta["id"])
                items = store.list_reports()
                self.assertEqual(len(items), 1)
                data = store.get_report(meta["id"])
                self.assertEqual(data["result"]["symbol"], "sh600000")
                self.assertEqual(data["kline"][0]["close"], 1)
                self.assertIsNone(store.get_report("../bad"))
            finally:
                store.REPORT_DIR = old

    def test_all_report_kinds_and_filter(self):
        with tempfile.TemporaryDirectory() as td:
            old = store.REPORT_DIR
            store.REPORT_DIR = Path(td)
            try:
                m = store.save_market({"headline": "普跌", "score": 37, "score_label": "偏弱，防守",
                                       "sections": [], "indices": [], "breadth": {}}, session="手动")
                b = store.save_batch(["r1", "r2"], symbols=["sz000651", "sh601318"])
                sc = store.save_screen([{"symbol": "sz000651", "name": "格力电器", "composite": 61.0}],
                                       strategy={"name": "趋势"})
                self.assertEqual(store.latest_screen_pool()["codes"], ["sz000651"])
                self.assertEqual(m["kind"], "market")
                self.assertEqual(b["kind"], "batch")
                self.assertEqual(sc["kind"], "screen")
                self.assertEqual(len(store.list_reports(kind="market")), 1)
                self.assertEqual(len(store.list_reports(kind="batch")), 1)
                self.assertEqual(len(store.list_reports(kind="screen")), 1)
                self.assertEqual(store.list_reports(kind="screen", q="格力")[0]["kind"], "screen")
                self.assertEqual(store.get_report(m["id"])["kind"], "market")
                self.assertEqual(store.get_report(b["id"])["report_ids"], ["r1", "r2"])
            finally:
                store.REPORT_DIR = old

    def test_prune_keeps_upper_bound(self):
        with tempfile.TemporaryDirectory() as td:
            old_dir, old_max = store.REPORT_DIR, store.MAX_REPORTS
            store.REPORT_DIR = Path(td)
            store.MAX_REPORTS = 3
            try:
                for i in range(6):
                    store.save({"symbol": f"sh60000{i}", "name": f"测试{i}", "price": 10.0})
                self.assertEqual(len(list(Path(td).glob("*.json"))), 3)
                self.assertEqual(len(store.list_reports(limit=10)), 3)
            finally:
                store.REPORT_DIR, store.MAX_REPORTS = old_dir, old_max


if __name__ == "__main__":
    unittest.main()
