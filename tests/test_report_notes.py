import unittest

from stocklab.report_notes import build_notes


def bars(n=70, closes=None, last_volume=120):
    closes = closes or [10.0] * n
    out = []
    for i, close in enumerate(closes[:n]):
        out.append({
            "date": f"2026-01-{i + 1:02d}",
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": last_volume if i == n - 1 else 100,
        })
    return out


def base_result(**overrides):
    result = {
        "name": "测试股份",
        "price": 9.8,
        "stop": 9.0,
        "risk_flags": [],
        "memo": {
            "valuation": "PE 10.0，PB 1.2；估值偏低",
            "growth": "营收同比 +8.0%，归母净利同比 +12.0%",
            "risks": [],
            "catalysts": ["公告：关于股份回购进展的公告", "PE 10.0，低估值区间"],
        },
        "news": [
            {"date": "2026-11-01", "title": "关于股份回购进展的公告", "score": 2, "event": "回购"},
        ],
        "public_news": [],
        "reports": {"基本面": {"score": 72.0}},
    }
    result.update(overrides)
    return result


def base_enriched(**overrides):
    enriched = {
        "levels": {"ma20": 9.5, "ma60": 9.0, "volume_ratio": 1.2},
        "money": {"big_net": 120_000_000, "total_net": 80_000_000},
        "sector": {"name": "家电", "avg_change": 1.0, "relative": 3.0},
        "coverage": {
            "行情技术": True, "财报": True, "公告": True,
            "公开新闻": True, "资金流": True, "板块": True,
        },
        "public_news": [],
    }
    enriched.update(overrides)
    return enriched


class TestReportNotes(unittest.TestCase):
    def test_healthy_case_passes_checklist(self):
        result = base_result()
        enriched = base_enriched()
        notes = build_notes(result, bars(), enriched)

        checks = {c["name"]: c["status"] for c in notes["checks"]}
        self.assertEqual(checks["趋势"], "pass")
        self.assertEqual(checks["资金"], "pass")
        self.assertEqual(checks["量能"], "pass")
        self.assertEqual(checks["估值/增长"], "pass")
        self.assertEqual(checks["事件面"], "pass")
        self.assertEqual(checks["数据完整"], "pass")
        self.assertFalse(notes["risk_alerts"])
        self.assertTrue(notes["catalysts"])

    def test_weak_case_builds_risks_and_failing_checks(self):
        result = base_result(
            price=9.2,
            stop=9.5,
            risk_flags=["单票仓位超过风控上限"],
            memo={
                "valuation": "PE 10.0，PB 1.2；估值偏低",
                "growth": "营收同比 -9.0%，归母净利同比 -15.0%",
                "risks": ["营收同比 -9.0%，收入承压", "归母净利同比 -15.0%，利润下滑"],
                "catalysts": [],
            },
            news=[
                {"date": "2026-11-01", "title": "关于股东减持计划的公告", "score": -2, "event": "减持"},
            ],
        )
        closes = [10.0] * 65 + [9.9, 9.8, 9.6, 9.4, 9.2]
        enriched = base_enriched(
            levels={"ma20": 10.2, "ma60": 10.5, "volume_ratio": 0.6},
            money={"big_net": -250_000_000},
            sector={"name": "家电", "relative": -4.2},
        )

        notes = build_notes(result, bars(70, closes), enriched)
        risk_text = " ".join(x["text"] for x in notes["risk_alerts"])
        self.assertIn("跌破止损", risk_text)
        self.assertIn("减持", risk_text)

        checks = {c["name"]: c["status"] for c in notes["checks"]}
        self.assertEqual(checks["趋势"], "fail")
        self.assertEqual(checks["资金"], "warn")
        self.assertEqual(checks["量能"], "warn")
        self.assertEqual(checks["估值/增长"], "warn")
        self.assertEqual(checks["事件面"], "fail")

    def test_money_outflow_is_a_risk(self):
        notes = build_notes(
            base_result(),
            bars(),
            base_enriched(money={"big_net": -250_000_000}),
        )
        self.assertTrue(any(x["source"] == "资金" for x in notes["risk_alerts"]))

    def test_dedupe_and_cap(self):
        result = base_result(
            memo={
                "valuation": "PE 10.0，估值偏低",
                "growth": "营收同比 +2.0%",
                "risks": ["收入承压"] * 5 + ["利润下滑", "估值偏高", "减持公告"],
                "catalysts": [f"公告：催化 {i}" for i in range(8)],
            },
        )
        notes = build_notes(result, bars(), base_enriched())
        self.assertLessEqual(len(notes["risk_alerts"]), 4)
        self.assertLessEqual(len(notes["catalysts"]), 4)
        texts = [x["text"] for x in notes["risk_alerts"]]
        self.assertEqual(len(texts), len(set(texts)))

    def test_data_limits_for_missing_data_and_short_kline(self):
        result = base_result(memo={}, news=[])
        enriched = base_enriched(
            levels={}, money={}, sector={},
            coverage={}, public_news=[],
        )
        notes = build_notes(result, bars(20), enriched)
        items = {x["item"] for x in notes["data_limits"]}
        self.assertIn("财报", items)
        self.assertIn("公告", items)
        self.assertIn("资金流", items)
        self.assertIn("板块", items)
        self.assertIn("历史 K 线", items)
        self.assertIn("Level-2 / 筹码", items)
        checks = {c["name"]: c["status"] for c in notes["checks"]}
        self.assertEqual(checks["趋势"], "unknown")
        self.assertEqual(checks["资金"], "unknown")
        self.assertEqual(checks["事件面"], "unknown")

    def test_full_coverage_lists_inherent_limits(self):
        notes = build_notes(base_result(), bars(), base_enriched())
        items = {x["item"] for x in notes["data_limits"]}
        self.assertIn("财报口径", items)
        self.assertIn("公告/新闻", items)
        self.assertIn("行情深度", items)

    def test_empty_result_does_not_crash(self):
        notes = build_notes({}, [], {})
        self.assertEqual(len(notes["checks"]), 6)
        self.assertTrue(notes["data_limits"])
        self.assertEqual(notes["risk_alerts"], [])
        self.assertEqual(notes["catalysts"], [])


if __name__ == "__main__":
    unittest.main()
