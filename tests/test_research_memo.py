import unittest
from types import SimpleNamespace

import json

from stocklab.fundamentals import Fundamentals
from stocklab.memory import MemoryStore
from stocklab.profiles import make_template_profile
from stocklab.research import build_memo


class TestResearchMemo(unittest.TestCase):
    def test_memo_uses_financials(self):
        s = SimpleNamespace(close=10.0, ma20=9.5, rsi14=55.0, atr_pct=0.02,
                            pe=10.0, pb=1.0, symbol="sh600000", name="测试")
        p = make_template_profile("sh600000", "测试", "value")
        fund = Fundamentals(
            symbol="sh600000", name="测试", report_date="2026-09-30",
            report_type="三季报", org_type="银行",
            revenue=1e10, revenue_growth=5.0, net_profit=2e9,
            profit_growth=8.0, roe=12.0, debt_ratio=90.0,
            eps=1.0, bps=8.0, gross_margin=None,
        )
        memo = build_memo(s, p, fund, [])
        self.assertIn("营收同比", memo.growth)
        self.assertIn("ROE", memo.moat)
        self.assertIn("财报", memo.data_quality)
        self.assertTrue(memo.risks)

    def test_reflection_hit_and_miss(self):
        row = {"stance": "BUY_HALF",
               "reasons": json.dumps({"bull": ["低估值"], "bear": ["利润下滑"]})}
        hit = MemoryStore._reflect(row, 0.05, 0.01, 0.04, 1)
        self.assertIn("Alpha", hit)
        self.assertIn("命中", hit)
        miss = MemoryStore._reflect(row, -0.02, 0.01, -0.03, 0)
        self.assertIn("未命中", miss)
        self.assertIn("利润下滑", miss)


if __name__ == "__main__":
    unittest.main()
