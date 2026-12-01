import unittest

from stocklab.market_review import build_market_review


def _index(symbol, name, close, change, open_, high, low, prev):
    return {"symbol": symbol, "name": name, "close": close, "change_pct": change,
            "open": open_, "high": high, "low": low, "prev_close": prev}


def _payload(changes=(0.4, 0.2, -0.3), up=3000, down=1800, limit_up=70, limit_down=8, news=None):
    return {
        "market_context": {
            "indices": [
                _index("sh000001", "上证指数", 3600, changes[0], 3590, 3610, 3580, 3590),
                _index("sz399001", "深证成指", 11000, changes[1], 10980, 11020, 10950, 10980),
                _index("sz399006", "创业板指", 2400, changes[2], 2395, 2410, 2380, 2395),
            ],
            "breadth": {
                "up": up, "down": down, "flat": 80,
                "limit_up": limit_up, "limit_down": limit_down,
                "top_sectors": [{"sector": "科技", "avg_change": 1.8},
                                {"sector": "周期", "avg_change": 0.6}],
                "bottom_sectors": [{"sector": "金融", "avg_change": -0.9}],
                "as_of": "2026-12-01T10:30:00", "source": "test",
            },
            "news": news or [],
        },
    }


class MarketReviewTests(unittest.TestCase):
    def test_score_and_sections(self):
        data = build_market_review(_payload())
        self.assertIsNotNone(data["score"])
        self.assertIsInstance(data["score"], int)
        self.assertTrue(data["score_label"])
        self.assertEqual(len(data["sections"]), 6)
        self.assertTrue(data["sections"][0]["title"].startswith("一、"))
        self.assertIn("建议仓位", data["sections"][5]["body"])
        self.assertTrue(data["risks"])
        self.assertTrue(data["data_notes"])

    def test_strong_market_scores_high(self):
        data = build_market_review(_payload(changes=(2.2, 2.5, 3.0), up=4300, down=420,
                                            limit_up=120, limit_down=2))
        self.assertGreaterEqual(data["score"], 70)
        self.assertIn(data["position_range"], ("4-6成", "5-7成"))
        self.assertIn("强势", data["score_label"] + data["position_range"] + data["headline"])

    def test_weak_market_scores_low(self):
        data = build_market_review(_payload(changes=(-1.2, -1.8, -2.5), up=900, down=4200,
                                            limit_up=20, limit_down=30))
        self.assertLessEqual(data["score"], 35)
        self.assertIn("轻仓/空仓", data["score_label"] + "".join(data["risks"]))

    def test_empty_data_does_not_crash(self):
        data = build_market_review({"market_context": {}})
        self.assertIsNone(data["score"])
        self.assertEqual(data["score_label"], "数据不足")
        self.assertTrue(data["sections"])
        self.assertTrue(data["risks"])

    def test_news_is_used_and_missing_is_explicit(self):
        with_news = build_market_review(_payload(news=[
            {"date": "2026-12-01", "time": "09:30", "title": "政策利好", "source": "测试"}
        ]))
        self.assertIn("政策利好", with_news["sections"][4]["body"])
        no_news = build_market_review(_payload(news=[]))
        self.assertIn("没有取得可核验", no_news["sections"][4]["body"])

    def test_index_amplitude(self):
        data = build_market_review(_payload())
        self.assertEqual(data["indices"][0]["amplitude"], 0.84)
        self.assertEqual(data["indices"][1]["amplitude"], 0.64)


if __name__ == "__main__":
    unittest.main()
