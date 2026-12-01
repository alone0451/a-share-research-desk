import unittest

from stocklab.screener import MarketRow, ScreenFilters, apply_filters, parse_filters, sector_hint


class TestScreener(unittest.TestCase):
    def test_filters_exclude_st_and_bad_pe(self):
        rows = [
            MarketRow("sh600000", "浦发银行", 10.0, 1.0, 6.0, 0.9, 600000, 580000, 1.2),
            MarketRow("sz000001", "平安银行", 11.0, 1.0, 5.0, 0.8, 800000, 720000, 1.0),
            MarketRow("sz000002", "ST某某", 3.0, 1.0, 10.0, 1.0, 700000, 680000, 1.0),
            MarketRow("sh688001", "华兴源创", 40.0, 1.0, 60.0, 5.0, 600000, 400000, 2.0),
        ]
        f = ScreenFilters(min_cap_yi=50, max_pe=40, max_pb=8, min_turnover=0.5,
                          prefilter_n=10, top_n=5)
        out = apply_filters(rows, f)
        symbols = [r.symbol for r in out]
        self.assertNotIn("sz000002", symbols)  # ST
        self.assertNotIn("sh688001", symbols)  # PE > 40
        self.assertIn("sh600000", symbols)
        self.assertIn("sz000001", symbols)

    def test_sector_hint(self):
        self.assertEqual(sector_hint("浦发银行"), "银行")
        self.assertEqual(sector_hint("燕京啤酒"), "食品饮料")
        self.assertEqual(sector_hint("中国建筑"), "建筑")
        self.assertEqual(sector_hint("某某科技"), "科技")

    def test_parse_filters_types(self):
        f = parse_filters({"top_n": "5", "prefilter_n": "15", "include_bj": True})
        self.assertEqual(f.top_n, 5)
        self.assertEqual(f.prefilter_n, 15)
        self.assertTrue(f.include_bj)


if __name__ == "__main__":
    unittest.main()
