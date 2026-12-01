import unittest
from pathlib import Path

from stocklab import auction_tracker as at


class AuctionTrackerTest(unittest.TestCase):
    def setUp(self):
        self.date = "2000-01-01"
        self.path = at._path(self.date)

    def tearDown(self):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def test_paths_and_last5(self):
        at._save({"date": self.date, "samples": {
            "sh600000": [
                {"t": "09:15:03", "price": 10.0, "prev_close": 9.9, "change_pct": 1.0, "volume": 100},
                {"t": "09:20:03", "price": 10.5, "prev_close": 9.9, "change_pct": 6.0, "volume": 300},
                {"t": "09:24:03", "price": 10.1, "prev_close": 9.9, "change_pct": 2.0, "volume": 500},
                {"t": "09:25:03", "price": 10.2, "prev_close": 9.9, "change_pct": 3.0, "volume": 600},
            ],
            "sz000001": [
                {"t": "09:15:03", "price": 10.0, "prev_close": 10.2, "change_pct": -1.9, "volume": 100},
                {"t": "09:20:03", "price": 9.5, "prev_close": 10.2, "change_pct": -6.8, "volume": 300},
                {"t": "09:25:03", "price": 9.9, "prev_close": 10.2, "change_pct": -2.9, "volume": 500},
            ],
        }})
        out = at.summarize(self.date)
        self.assertEqual(out["sh600000"]["path"], "冲高回落")
        self.assertEqual(out["sz000001"]["path"], "探底回升")
        self.assertIn("最后5分钟", out["sh600000"]["note"])
        self.assertEqual(out["sh600000"]["points"], 4)

    def test_window(self):
        from datetime import datetime
        self.assertTrue(at._in_window(datetime(2026, 11, 27, 9, 15)))
        self.assertTrue(at._in_window(datetime(2026, 11, 27, 9, 25, 30)))
        self.assertFalse(at._in_window(datetime(2026, 11, 27, 9, 26)))
        self.assertFalse(at._in_window(datetime(2026, 11, 28, 9, 20)))


if __name__ == "__main__":
    unittest.main()
